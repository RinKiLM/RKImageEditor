"""Comic Studio backend: Book/Page persistence, multi-outfit cast assets, external Skill card importer,
deterministic rk_storyboard_card_v1 compiler, and per-panel multi-backend AI translator. No GUI imports."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import rk_chat
import rk_danbooru_dict as danbooru
import rk_nai_card as nai_card
import rk_paths
import rk_prompts
import rk_secrets
from rk_comic_layout import default_layout, layout_from_template, load_all_templates, normalize_layout

BOOK_SCHEMA = 'rk_comic_book_v1'
PAGE_SCHEMA = 'rk_comic_page_v1'

DEFAULT_COLOR_STYLE = (
    'full color, color manga page, cel shading, full-bleed comic page, edge-to-edge panels, '
    'no outer white margin, thin white gutters between panels only, right-to-left reading order, '
    'vertical Japanese text'
)
DEFAULT_MONO_STYLE = (
    'monochrome, greyscale, manga, screentones, high contrast ink lineart, full-bleed comic page, '
    'edge-to-edge panels, no outer white margin, thin white gutters between panels only, '
    'right-to-left reading order, vertical Japanese text'
)
DEFAULT_COLOR_UC = (
    'lowres, bad anatomy, bad hands, extra digits, fused fingers, blurry, white border, '
    'thick border, outer margin, page margin, framing, letterboxed, wide gutters, '
    'monochrome, greyscale, furigana, ruby text, ふりがな, ルビ, overlapping speech bubbles, '
    'watermark, signature'
)
DEFAULT_MONO_UC = (
    'lowres, bad anatomy, bad hands, extra digits, fused fingers, blurry, white border, '
    'thick border, outer margin, page margin, framing, letterboxed, wide gutters, '
    'color, full color, furigana, ruby text, ふりがな, ルビ, overlapping speech bubbles, '
    'watermark, signature'
)

LOCAL_PROVIDER_KEY = '本地 LM Studio (Qwen3.5)'
DEFAULT_LOCAL_URL = 'http://127.0.0.1:1234/v1'
DEFAULT_LOCAL_MODEL = 'qwen3.5-9b-uncensored-hauhaucs-aggressive'

SHOT_PRESETS = [
    '自动 / 自定义',
    '面部特写（不拍服装下装）',
    '眼部极近特写',
    '胸部以上半身（upper body）',
    '七分身中景（cowboy shot）',
    '全身中远景（full body）',
    '双人半身中景',
    '背影 / 回眸（looking back）',
]

BACKEND_CHOICES = [
    'DeepSeek',
    'OpenRouter',
    'Grok（xAI）',
    'OpenAI',
    LOCAL_PROVIDER_KEY,
    '自定义兼容服务',
]


class ContentRefusalError(RuntimeError):
    """Raised when a cloud provider rejects or safety-filters a panel prompt."""


def comics_dir() -> Path:
    return rk_paths.BASE / 'runtime/comics'


def books_dir() -> Path:
    return comics_dir() / 'books'


def _safe_id(raw: str, prefix: str = 'id') -> str:
    cleaned = re.sub(r'[^a-zA-Z0-9_-]', '', str(raw or ''))
    return cleaned or f'{prefix}_{uuid.uuid4().hex[:8]}'


def _write_json_atomic(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return copy.deepcopy(default)


def book_dir(book_id: str) -> Path:
    return books_dir() / _safe_id(book_id, 'book')


def book_json_path(book_id: str) -> Path:
    return book_dir(book_id) / 'book.json'


def page_json_path(book_id: str, page_id: str) -> Path:
    return book_dir(book_id) / 'pages' / f'{_safe_id(page_id, "page")}.json'


def exports_dir(book_id: str) -> Path:
    return book_dir(book_id) / 'exports'


# ---------------------------------------------------------------------------
# Normalization Helpers (Book / Cast / Outfits / Scenes / Pages)
# ---------------------------------------------------------------------------

def normalize_outfit(item: dict) -> dict:
    if not isinstance(item, dict):
        item = {}
    name = str(item.get('name') or '默认服装').strip() or '默认服装'
    return {
        'id': _safe_id(item.get('id') or f'outfit_{uuid.uuid4().hex[:6]}', 'outfit'),
        'name': name,
        'zh': str(item.get('zh') or '').strip(),
        'tags': str(item.get('tags') or '').strip(),
    }


def normalize_cast_member(item: dict) -> dict:
    if not isinstance(item, dict):
        raise ValueError('角色条目必须是 JSON 对象。')
    name = str(item.get('name') or '').strip()
    if not name:
        raise ValueError('角色名称不能为空。')
    outfits = []
    seen_oids = set()
    for raw_o in item.get('outfits') or []:
        if not isinstance(raw_o, dict):
            continue
        o = normalize_outfit(raw_o)
        if o['id'] in seen_oids:
            o['id'] = f"{o['id']}_{uuid.uuid4().hex[:4]}"
        seen_oids.add(o['id'])
        outfits.append(o)
    return {
        'id': _safe_id(item.get('id') or f'char_{uuid.uuid4().hex[:6]}', 'char'),
        'name': name,
        'base_tags': str(item.get('base_tags') or item.get('appearance_tags') or '').strip(),
        'undesired': str(item.get('undesired') or '').strip(),
        'persona': str(item.get('persona') or '').strip(),
        'outfits': outfits,
    }


def normalize_scene_preset(item: dict) -> dict:
    if not isinstance(item, dict):
        raise ValueError('场景条目必须是 JSON 对象。')
    name = str(item.get('name') or '').strip()
    if not name:
        raise ValueError('场景名称不能为空。')
    return {
        'id': _safe_id(item.get('id') or f'scene_{uuid.uuid4().hex[:6]}', 'scene'),
        'name': name,
        'zh': str(item.get('zh') or '').strip(),
        'tags': str(item.get('tags') or '').strip(),
    }


def normalize_actor_slot(item: dict, default_slot_id: int = 1, rect: dict | None = None) -> dict:
    if not isinstance(item, dict):
        item = {}
    pos = str(item.get('position') or 'center').strip().lower()
    if pos not in ('center', 'left', 'right'):
        pos = 'center'
    btype = str(item.get('bubble_type') or 'speech').strip().lower()
    if btype not in ('speech', 'narration', 'none'):
        btype = 'speech'
    dx, dy = compute_slot_xy(rect, pos, 1, 0) if rect else (0.5, 0.5)
    try:
        x = round(max(0.05, min(0.95, float(item.get('x', dx)))), 3)
    except (TypeError, ValueError):
        x = dx
    try:
        y = round(max(0.05, min(0.95, float(item.get('y', dy)))), 3)
    except (TypeError, ValueError):
        y = dy
    return {
        'slot_id': int(item.get('slot_id') or default_slot_id),
        'char_id': str(item.get('char_id') or '').strip(),
        'custom_name': str(item.get('custom_name') or '').strip(),
        'custom_base_tags': str(item.get('custom_base_tags') or '').strip(),
        'outfit_id': str(item.get('outfit_id') or '').strip(),
        'custom_outfit_zh': str(item.get('custom_outfit_zh') or '').strip(),
        'outfit_tags': str(item.get('outfit_tags') or '').strip(),
        'position': pos,
        'x': x,
        'y': y,
        'intent_zh': str(item.get('intent_zh') or '').strip(),
        'action_tags': str(item.get('action_tags') or '').strip(),
        'uc': str(item.get('uc') or '').strip(),
        'bubble_type': btype,
        'dialogue_intent_zh': str(item.get('dialogue_intent_zh') or '').strip(),
        'dialogue_ja': str(item.get('dialogue_ja') or '').strip(),
    }


def normalize_panel_state(item: dict, panel: dict | None = None) -> dict:
    if not isinstance(item, dict):
        item = {}
    pid = str(item.get('panel_id') or (panel or {}).get('id') or f'panel_{uuid.uuid4().hex[:6]}').strip()
    rect = (panel or {}).get('rect')
    actors = []
    for idx, raw_a in enumerate(item.get('actors') or [], 1):
        actors.append(normalize_actor_slot(raw_a, default_slot_id=idx, rect=rect))
    return {
        'panel_id': pid,
        'scene_preset_id': str(item.get('scene_preset_id') or '').strip(),
        'scene_zh': str(item.get('scene_zh') or '').strip(),
        'scene_tags': str(item.get('scene_tags') or '').strip(),
        'shot_zh': str(item.get('shot_zh') or '').strip(),
        'backend_override': str(item.get('backend_override') or '').strip(),
        'actors': actors,
    }


def compute_slot_xy(rect: dict | None, position: str = 'center', total_in_panel: int = 1, idx_in_panel: int = 0) -> tuple[float, float]:
    if not isinstance(rect, dict):
        return 0.5, 0.5
    rx = float(rect.get('x', 0.0))
    ry = float(rect.get('y', 0.0))
    rw = float(rect.get('w', 1.0))
    rh = float(rect.get('h', 1.0))
    pos = (position or 'center').strip().lower()
    if total_in_panel <= 1:
        x_ratio = 0.50 if pos == 'center' else (0.33 if pos == 'left' else 0.67)
    else:
        if pos == 'left':
            x_ratio = 0.28
        elif pos == 'right':
            x_ratio = 0.72
        else:
            x_ratio = 0.30 if idx_in_panel == 0 else 0.70
    x = round(max(0.05, min(0.95, rx + rw * x_ratio)), 3)
    y = round(max(0.05, min(0.95, ry + rh * 0.54)), 3)
    return x, y


def sync_page_panel_states(page: dict) -> dict:
    """Keep page['panel_states'] strictly aligned with page['layout']['panels'] without losing edits."""
    layout = normalize_layout(page.get('layout') or default_layout())
    page['layout'] = layout
    existing_by_id = {}
    existing_list = []
    for raw in page.get('panel_states') or []:
        if isinstance(raw, dict):
            existing_list.append(raw)
            pid = str(raw.get('panel_id') or '').strip()
            if pid:
                existing_by_id[pid] = raw

    synced = []
    for idx, panel in enumerate(layout['panels']):
        pid = panel['id']
        src = existing_by_id.get(pid)
        if src is None and idx < len(existing_list) and existing_list[idx].get('panel_id') not in {p['id'] for p in layout['panels']}:
            src = dict(existing_list[idx])
            src['panel_id'] = pid
        state = normalize_panel_state(src or {'panel_id': pid}, panel=panel)
        if not state['scene_zh'] and panel.get('role') and not re.match(r'^(上|中|下|左|右|顶|底|第).*[：:]', str(panel.get('role'))):
            state['scene_zh'] = str(panel.get('role') or '')
        synced.append(state)
    page['panel_states'] = synced
    return page


def new_book(
    title: str = '新建漫画册',
    *,
    series_tag: str = '',
    color_mode: str = 'color',
    default_provider: str = 'DeepSeek',
    default_model: str = 'deepseek-chat',
    local_url: str = DEFAULT_LOCAL_URL,
    local_model: str = DEFAULT_LOCAL_MODEL,
) -> dict:
    now = time.time()
    is_mono = str(color_mode).lower() == 'mono'
    return {
        'schema': BOOK_SCHEMA,
        'id': f'book_{uuid.uuid4().hex[:8]}',
        'title': str(title or '新建漫画册').strip() or '新建漫画册',
        'series_tag': str(series_tag or '').strip(),
        'color_mode': 'mono' if is_mono else 'color',
        'style_header': DEFAULT_MONO_STYLE if is_mono else DEFAULT_COLOR_STYLE,
        'default_uc': DEFAULT_MONO_UC if is_mono else DEFAULT_COLOR_UC,
        'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
        'steps': 28,
        'scale': 5.5,
        'default_provider': default_provider or 'DeepSeek',
        'default_model': default_model or 'deepseek-chat',
        'local_url': local_url or DEFAULT_LOCAL_URL,
        'local_model': local_model or DEFAULT_LOCAL_MODEL,
        'cast': [],
        'scenes': [],
        'page_ids': [],
        'created_at': now,
        'updated_at': now,
    }


def normalize_book(raw: dict) -> dict:
    base = new_book(raw.get('title', '未命名漫画册') if isinstance(raw, dict) else '未命名漫画册')
    if not isinstance(raw, dict):
        return base
    base['id'] = _safe_id(raw.get('id') or base['id'], 'book')
    base['title'] = str(raw.get('title') or base['title']).strip() or '未命名漫画册'
    base['series_tag'] = str(raw.get('series_tag') or '').strip()
    base['color_mode'] = 'mono' if str(raw.get('color_mode') or '').lower() == 'mono' else 'color'
    base['style_header'] = str(raw.get('style_header') or (DEFAULT_MONO_STYLE if base['color_mode'] == 'mono' else DEFAULT_COLOR_STYLE)).strip()
    base['default_uc'] = str(raw.get('default_uc') or (DEFAULT_MONO_UC if base['color_mode'] == 'mono' else DEFAULT_COLOR_UC)).strip()
    if isinstance(raw.get('canvas'), dict):
        c = raw['canvas']
        base['canvas'] = {
            'width': int(c.get('width', 832) or 832),
            'height': int(c.get('height', 1216) or 1216),
            'reading_order': 'ltr' if str(c.get('reading_order', 'rtl')).lower() == 'ltr' else 'rtl',
            'bleed': bool(c.get('bleed', True)),
            'margin_px': int(c.get('margin_px', 0) or 0),
            'gutter_px': int(c.get('gutter_px', 14) or 14),
        }
    base['steps'] = int(raw.get('steps', 28) or 28)
    try:
        base['scale'] = round(float(raw.get('scale', 5.5)), 2)
    except (TypeError, ValueError):
        base['scale'] = 5.5
    base['default_provider'] = str(raw.get('default_provider') or 'DeepSeek').strip()
    base['default_model'] = str(raw.get('default_model') or '').strip()
    base['local_url'] = str(raw.get('local_url') or DEFAULT_LOCAL_URL).strip() or DEFAULT_LOCAL_URL
    base['local_model'] = str(raw.get('local_model') or DEFAULT_LOCAL_MODEL).strip() or DEFAULT_LOCAL_MODEL

    cast = []
    seen_cids = set()
    for item in raw.get('cast') or []:
        try:
            c = normalize_cast_member(item)
        except ValueError:
            continue
        if c['id'] in seen_cids:
            c['id'] = f"{c['id']}_{uuid.uuid4().hex[:4]}"
        seen_cids.add(c['id'])
        cast.append(c)
    base['cast'] = cast

    scenes = []
    seen_sids = set()
    for item in raw.get('scenes') or []:
        try:
            s = normalize_scene_preset(item)
        except ValueError:
            continue
        if s['id'] in seen_sids:
            s['id'] = f"{s['id']}_{uuid.uuid4().hex[:4]}"
        seen_sids.add(s['id'])
        scenes.append(s)
    base['scenes'] = scenes

    base['page_ids'] = [_safe_id(pid, 'page') for pid in (raw.get('page_ids') or []) if str(pid).strip()]
    base['created_at'] = float(raw.get('created_at') or base['created_at'])
    base['updated_at'] = float(raw.get('updated_at') or time.time())
    return base


def new_page(
    book: dict,
    *,
    title: str = '',
    template_id: str = '4_manga_rhythm_1_2_1',
    layout: dict | None = None,
    inherit_from: dict | None = None,
    source_kind: str = 'studio_authored',
) -> dict:
    now = time.time()
    page_num = len(book.get('page_ids') or []) + 1
    if layout is not None:
        lay = normalize_layout(layout)
    else:
        templates = load_all_templates()
        lay = layout_from_template(template_id, templates=templates) if template_id else default_layout()
        if not lay.get('panels'):
            lay = layout_from_template('4_manga_rhythm_1_2_1', templates=templates)
        if isinstance(book.get('canvas'), dict):
            lay['canvas'].update(book['canvas'])
            lay = normalize_layout(lay)

    page = {
        'schema': PAGE_SCHEMA,
        'id': f'page_{uuid.uuid4().hex[:8]}',
        'page_number': page_num,
        'title': str(title or f'第 {page_num} 页').strip() or f'第 {page_num} 页',
        'summary_zh': '',
        'source_kind': source_kind,
        'layout': lay,
        'panel_states': [],
        'uc_override': '',
        'exported_png': '',
        'exported_json': '',
        'generated_art': '',
        'created_at': now,
        'updated_at': now,
    }
    sync_page_panel_states(page)

    # Optionally carry forward the last panel's active scene & character outfits from previous page.
    if isinstance(inherit_from, dict):
        prev_states = inherit_from.get('panel_states') or []
        last_non_empty = next((ps for ps in reversed(prev_states) if ps.get('actors') or ps.get('scene_zh')), None)
        if last_non_empty and page['panel_states']:
            first_ps = page['panel_states'][0]
            first_ps['scene_preset_id'] = last_non_empty.get('scene_preset_id', '')
            first_ps['scene_zh'] = last_non_empty.get('scene_zh', '')
            first_ps['scene_tags'] = last_non_empty.get('scene_tags', '')
            rect = page['layout']['panels'][0]['rect']
            inherited_actors = []
            prev_actors = last_non_empty.get('actors') or []
            for idx, pa in enumerate(prev_actors[:2], 1):
                x, y = compute_slot_xy(rect, pa.get('position', 'center'), len(prev_actors[:2]), idx - 1)
                inherited_actors.append(normalize_actor_slot({
                    'slot_id': idx,
                    'char_id': pa.get('char_id', ''),
                    'custom_name': pa.get('custom_name', ''),
                    'custom_base_tags': pa.get('custom_base_tags', ''),
                    'outfit_id': pa.get('outfit_id', ''),
                    'custom_outfit_zh': pa.get('custom_outfit_zh', ''),
                    'outfit_tags': pa.get('outfit_tags', ''),
                    'position': pa.get('position', 'center'),
                    'x': x,
                    'y': y,
                    'bubble_type': 'speech',
                }, default_slot_id=idx, rect=rect))
            first_ps['actors'] = inherited_actors
    return page


# ---------------------------------------------------------------------------
# Persistence API
# ---------------------------------------------------------------------------

def save_book(book: dict) -> dict:
    clean = normalize_book(book)
    clean['updated_at'] = time.time()
    _write_json_atomic(book_json_path(clean['id']), clean)
    return clean


def load_book(book_id: str) -> dict:
    path = book_json_path(book_id)
    if not path.is_file():
        raise FileNotFoundError(f'未找到漫画册：{book_id}')
    raw = _read_json(path, None)
    if not isinstance(raw, dict):
        raise ValueError('漫画册数据损坏。')
    return normalize_book(raw)


def list_books() -> list[dict]:
    root = books_dir()
    if not root.is_dir():
        return []
    result = []
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        bpath = folder / 'book.json'
        if not bpath.is_file():
            continue
        raw = _read_json(bpath, None)
        if not isinstance(raw, dict):
            continue
        b = normalize_book(raw)
        result.append({
            'id': b['id'],
            'title': b['title'],
            'series_tag': b['series_tag'],
            'page_count': len(b['page_ids']),
            'cast_count': len(b['cast']),
            'updated_at': b['updated_at'],
        })
    result.sort(key=lambda item: item.get('updated_at', 0.0), reverse=True)
    return result


def delete_book(book_id: str) -> None:
    folder = book_dir(book_id)
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)


def save_page(book_id: str, page: dict) -> dict:
    clean = copy.deepcopy(page)
    clean['schema'] = PAGE_SCHEMA
    clean['id'] = _safe_id(clean.get('id') or f'page_{uuid.uuid4().hex[:8]}', 'page')
    clean['updated_at'] = time.time()
    sync_page_panel_states(clean)
    _write_json_atomic(page_json_path(book_id, clean['id']), clean)
    return clean


def load_page(book_id: str, page_id: str) -> dict:
    path = page_json_path(book_id, page_id)
    if not path.is_file():
        raise FileNotFoundError(f'未找到页面：{page_id}')
    raw = _read_json(path, None)
    if not isinstance(raw, dict):
        raise ValueError('页面数据损坏。')
    return sync_page_panel_states(raw)


def delete_page(book: dict, page_id: str) -> dict:
    pid = _safe_id(page_id, 'page')
    path = page_json_path(book['id'], pid)
    path.unlink(missing_ok=True)
    book['page_ids'] = [x for x in book.get('page_ids', []) if x != pid]
    return save_book(book)


def import_chat_characters_into_book(book: dict) -> int:
    """Import existing Creative Assistant characters (runtime/chat/characters.json) into this book."""
    existing_names = {c['name'].casefold() for c in book.get('cast') or []}
    added = 0
    for ch in rk_chat.load_characters():
        name = str(ch.get('name') or '').strip()
        if not name or name.casefold() in existing_names:
            continue
        book['cast'].append(normalize_cast_member({
            'name': name,
            'base_tags': ch.get('appearance_tags', ''),
            'undesired': ch.get('undesired', ''),
            'persona': ch.get('persona', ''),
            'outfits': [],
        }))
        existing_names.add(name.casefold())
        added += 1
    if added:
        save_book(book)
    return added


# ---------------------------------------------------------------------------
# External Flagship Skill Card Importer (JSON / PNG / Markdown)
# ---------------------------------------------------------------------------

_BASE_TRAIT_PATTERNS = re.compile(
    r'^(?:1girl|1boy|2girls|solo|'
    r'.*\bhair\b.*|.*\beyes\b.*|.*\bbangs\b.*|.*\btails\b.*|.*\bbraid\b.*|.*\bponytail\b.*|'
    r'.*\bglasses\b.*|.*\beyewear\b.*|.*\bbandage\w*\b.*|.*\bchoker\b.*|.*\bhorns?\b.*|.*\bears?\b.*|.*\btail\b.*)$',
    re.I,
)
_OUTFIT_PATTERNS = re.compile(
    r'\b(?:shirt|blouse|cardigan|sweater|knit|hoodie|jacket|blazer|coat|dress|skirt|shorts|pants|jeans|'
    r'uniform|serafuku|sailor|swimsuit|bikini|towel|yukata|kimono|pajamas|ribbon|tie|scarf|collar|sleeve|'
    r'apron|vest|stockings|socks|boots|shoes|bag|strap|hat|cap)\b',
    re.I,
)


def _split_external_char_prompt(prompt: str, label: str = '') -> dict:
    """Split a NovelAI V5 character prompt into identity base_tags, outfit_tags, action_tags, and dialogue."""
    text = str(prompt or '').strip()
    btype = 'none'
    dialogue = ''
    m_speech = re.search(r'White speech bubble\s*:\s*"([^"]*)"', text, re.I)
    m_narr = re.search(r'Rectangular narration box\s*:\s*"([^"]*)"', text, re.I)
    if m_speech:
        btype = 'speech'
        dialogue = m_speech.group(1).strip()
        text = text[:m_speech.start()] + text[m_speech.end():]
    elif m_narr:
        btype = 'narration'
        dialogue = m_narr.group(1).strip()
        text = text[:m_narr.start()] + text[m_narr.end():]

    # Drop leading "Panel N ..." prefix
    text = re.sub(r'^\s*Panel\s*\d+[^,]*,\s*', '', text, flags=re.I)

    vocab = danbooru.load_vocab()
    base_tokens: list[str] = []
    outfit_tokens: list[str] = []
    action_tokens: list[str] = []
    detected_char_tag = ''

    for tok in danbooru.split_prompt_tags(text):
        low = tok.lower().strip()
        if low == 'no text':
            btype = 'none'
            continue
        key = low.replace(' ', '_')
        vinfo = vocab.get(key)
        if vinfo and vinfo.get('category') == '4':
            detected_char_tag = low
            base_tokens.append(tok)
        elif _BASE_TRAIT_PATTERNS.match(low):
            base_tokens.append(tok)
        elif _OUTFIT_PATTERNS.search(low):
            outfit_tokens.append(tok)
        else:
            action_tokens.append(tok)

    # Infer human-readable name from label parentheses e.g. "Panel 1 top-right (Aoi front)" or char tag
    inferred_name = ''
    m_paren = re.search(r'\(([^)]+)\)', str(label or ''))
    if m_paren:
        inferred_name = m_paren.group(1).strip().split()[0]
    if not inferred_name and detected_char_tag:
        inferred_name = ' '.join(w.capitalize() for w in detected_char_tag.split())
    if not inferred_name:
        inferred_name = str(label or '角色').strip()

    return {
        'name': inferred_name,
        'char_tag': detected_char_tag,
        'base_tags': ', '.join(base_tokens),
        'outfit_tags': ', '.join(outfit_tokens),
        'action_tags': ', '.join(action_tokens),
        'bubble_type': btype,
        'dialogue_ja': dialogue,
    }


def _extract_panel_scenes_from_base(base_prompt: str) -> tuple[str, str, dict[int, str]]:
    """Extract (style_header, series_tag, {panel_index: scene_tags}) from an external Base Prompt."""
    text = str(base_prompt or '').strip()
    panel_scenes: dict[int, str] = {}
    matches = list(re.finditer(r'Panel\s*(\d+)\s*(?:\([^)]*\))?\s*:', text, re.I))
    prefix = text[:matches[0].start()].strip(' ,;') if matches else text
    for i, m in enumerate(matches):
        pnum = int(m.group(1))
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        panel_scenes[pnum] = text[start:end].strip(' ,;')

    # Detect style header (strip layout count tail like "5 panels arranged in ...")
    style_header = re.sub(r',?\s*\d+\s+panels\b.*$', '', prefix, flags=re.I).strip(' ,')
    series_tag = ''
    # Look for series tag after vertical Japanese text
    m_after = re.search(r'vertical Japanese text\s*,\s*([^,]+)', style_header, re.I)
    if m_after:
        cand = m_after.group(1).strip()
        if cand and not re.match(r'^\d+\s+panels', cand, re.I):
            series_tag = cand
            style_header = style_header.replace(', ' + cand, '').strip(' ,')
    return style_header, series_tag, panel_scenes


def inspect_external_card(source_path: str | Path) -> dict:
    """Parse an external rk_storyboard_card_v1 (.json/.png/.md/.txt) and extract page + reusable book assets."""
    path = Path(source_path)
    templates = load_all_templates()
    parsed = nai_card.parse_external_storyboard_file(path, templates=templates)
    recipe = parsed.get('recipe')
    layout = parsed.get('effective_layout') or parsed.get('layout')
    if recipe is None:
        raise ValueError('未能从该文件解析出有效的 NovelAI 分镜配方。')

    # Raw JSON title if available
    title = path.stem
    if path.suffix.lower() == '.json':
        raw_obj = _read_json(path, {})
        if isinstance(raw_obj, dict) and raw_obj.get('title'):
            title = str(raw_obj['title']).strip()

    lay = normalize_layout(layout) if layout else default_layout()
    style_header, series_tag, panel_scenes = _extract_panel_scenes_from_base(recipe.get('base_prompt', ''))

    # Map each character slot to a panel index
    panels = lay['panels']
    panel_actors: dict[int, list[dict]] = {p['index']: [] for p in panels}
    unique_chars: dict[str, dict] = {}

    for ch in recipe.get('characters') or []:
        label = str(ch.get('label') or '')
        prompt = str(ch.get('prompt') or '')
        x = float(ch.get('x', 0.5))
        y = float(ch.get('y', 0.5))
        info = _split_external_char_prompt(prompt, label)

        # Match panel by explicit "Panel N" or by (x, y) inside panel rect
        p_idx = None
        m_p = re.search(r'Panel\s*(\d+)', f'{label} {prompt}', re.I)
        if m_p:
            cand_idx = int(m_p.group(1))
            if cand_idx in panel_actors:
                p_idx = cand_idx
        if p_idx is None:
            for p in panels:
                r = p['rect']
                if r['x'] - 0.03 <= x <= r['x'] + r['w'] + 0.03 and r['y'] - 0.03 <= y <= r['y'] + r['h'] + 0.03:
                    p_idx = p['index']
                    break
        if p_idx is None and panels:
            p_idx = panels[0]['index']

        dedupe_key = (info['char_tag'] or info['name']).lower()
        if dedupe_key not in unique_chars:
            unique_chars[dedupe_key] = {
                'key': dedupe_key,
                'name': info['name'],
                'char_tag': info['char_tag'],
                'base_tags': info['base_tags'],
                'outfit_tags': info['outfit_tags'],
                'undesired': str(ch.get('uc') or '').strip(),
                'persona': '',
            }
        else:
            # Prefer richer base_tags / outfit_tags across multiple panels
            if len(info['base_tags']) > len(unique_chars[dedupe_key]['base_tags']):
                unique_chars[dedupe_key]['base_tags'] = info['base_tags']
            if len(info['outfit_tags']) > len(unique_chars[dedupe_key]['outfit_tags']):
                unique_chars[dedupe_key]['outfit_tags'] = info['outfit_tags']

        if p_idx is not None:
            rect = next((p['rect'] for p in panels if p['index'] == p_idx), None)
            pos = 'center'
            if rect:
                rel_x = (x - rect['x']) / max(rect['w'], 1e-4)
                if rel_x < 0.40:
                    pos = 'left'
                elif rel_x > 0.60:
                    pos = 'right'
            panel_actors[p_idx].append({
                'char_key': dedupe_key,
                'custom_name': info['name'],
                'custom_base_tags': info['base_tags'],
                'outfit_tags': info['outfit_tags'],
                'action_tags': info['action_tags'],
                'uc': str(ch.get('uc') or '').strip(),
                'bubble_type': info['bubble_type'],
                'dialogue_ja': info['dialogue_ja'],
                'position': pos,
                'x': x,
                'y': y,
            })

    return {
        'source_path': str(path),
        'title': title,
        'layout': lay,
        'style_header': style_header,
        'series_tag': series_tag,
        'uc': str(recipe.get('uc') or '').strip(),
        'width': int(recipe.get('width') or lay['canvas']['width']),
        'height': int(recipe.get('height') or lay['canvas']['height']),
        'steps': int(recipe.get('steps') or 28),
        'scale': float(recipe.get('scale') or 5.5),
        'panel_scenes': panel_scenes,
        'panel_actors': panel_actors,
        'extracted_characters': list(unique_chars.values()),
        'summary': parsed.get('summary') or '',
    }


def apply_external_import_to_book(
    book: dict,
    extracted: dict,
    *,
    selected_char_keys: list[str] | None = None,
    apply_style: bool = True,
) -> tuple[dict, dict]:
    """Add an inspected external Skill card into the book as a new Page and optionally register extracted cast."""
    if apply_style:
        if extracted.get('style_header'):
            book['style_header'] = extracted['style_header']
        if extracted.get('series_tag'):
            book['series_tag'] = extracted['series_tag']
        if extracted.get('uc'):
            book['default_uc'] = extracted['uc']

    # Map char_key -> book cast member id (reusing existing cast by char_tag or name)
    key_to_cid: dict[str, str] = {}
    key_to_oid: dict[str, str] = {}
    selected_set = None if selected_char_keys is None else set(selected_char_keys)

    for cand in extracted.get('extracted_characters') or []:
        ckey = cand['key']
        existing = None
        for member in book.get('cast') or []:
            bt_low = member.get('base_tags', '').lower()
            if (cand.get('char_tag') and cand['char_tag'] in bt_low) or member['name'].casefold() == cand['name'].casefold():
                existing = member
                break
        if existing is not None:
            key_to_cid[ckey] = existing['id']
            if cand.get('outfit_tags'):
                match_o = next((o for o in existing.get('outfits') or [] if o.get('tags', '').lower() == cand['outfit_tags'].lower()), None)
                if match_o:
                    key_to_oid[ckey] = match_o['id']
                elif selected_set is None or ckey in selected_set:
                    new_o = normalize_outfit({
                        'name': f'导入服装 ({extracted.get("title", "页")[:12]})',
                        'zh': '',
                        'tags': cand['outfit_tags'],
                    })
                    existing['outfits'].append(new_o)
                    key_to_oid[ckey] = new_o['id']
        elif selected_set is None or ckey in selected_set:
            outfits = []
            if cand.get('outfit_tags'):
                o = normalize_outfit({'name': '默认私服（导入）', 'zh': '', 'tags': cand['outfit_tags']})
                outfits.append(o)
                key_to_oid[ckey] = o['id']
            member = normalize_cast_member({
                'name': cand['name'],
                'base_tags': cand['base_tags'],
                'undesired': cand.get('undesired', ''),
                'persona': cand.get('persona', ''),
                'outfits': outfits,
            })
            book['cast'].append(member)
            key_to_cid[ckey] = member['id']

    page = new_page(book, title=extracted.get('title') or '', layout=extracted['layout'], source_kind='external_import')
    panel_scenes = extracted.get('panel_scenes') or {}
    panel_actors = extracted.get('panel_actors') or {}
    for ps, lp in zip(page['panel_states'], page['layout']['panels']):
        p_idx = lp['index']
        ps['scene_tags'] = str(panel_scenes.get(p_idx) or '').strip()
        if lp.get('role'):
            ps['scene_zh'] = str(lp['role'])
        built_actors = []
        for s_idx, raw_a in enumerate(panel_actors.get(p_idx) or [], 1):
            ckey = raw_a.get('char_key', '')
            cid = key_to_cid.get(ckey, '')
            oid = key_to_oid.get(ckey, '') if cid else ''
            built_actors.append(normalize_actor_slot({
                'slot_id': s_idx,
                'char_id': cid,
                'custom_name': '' if cid else raw_a.get('custom_name', ''),
                'custom_base_tags': '' if cid else raw_a.get('custom_base_tags', ''),
                'outfit_id': oid,
                'outfit_tags': raw_a.get('outfit_tags', ''),
                'action_tags': raw_a.get('action_tags', ''),
                'uc': raw_a.get('uc', ''),
                'bubble_type': raw_a.get('bubble_type', 'none'),
                'dialogue_ja': raw_a.get('dialogue_ja', ''),
                'position': raw_a.get('position', 'center'),
                'x': raw_a.get('x', 0.5),
                'y': raw_a.get('y', 0.5),
            }, default_slot_id=s_idx, rect=lp['rect']))
        ps['actors'] = built_actors

    page = save_page(book['id'], page)
    if page['id'] not in book['page_ids']:
        book['page_ids'].append(page['id'])
    book = save_book(book)
    return book, page


# ---------------------------------------------------------------------------
# Deterministic Compiler & Validator -> rk_storyboard_card_v1
# ---------------------------------------------------------------------------

def describe_layout_rows(layout: dict) -> str:
    panels = layout.get('panels') or []
    if not panels:
        return ''
    rows: list[list[dict]] = []
    for p in sorted(panels, key=lambda item: (round(float(item['rect']['y']), 2), -float(item['rect']['x']))):
        if not rows or abs(float(p['rect']['y']) - float(rows[-1][0]['rect']['y'])) > 0.06:
            rows.append([p])
        else:
            rows[-1].append(p)
    parts = [f"row {i} has {len(r)} panel{'s' if len(r) > 1 else ''}" for i, r in enumerate(rows, 1)]
    return f"{len(panels)} panels arranged in {len(rows)} rows ({', '.join(parts)})"


def _estimate_tokens(text: str) -> int:
    words = [w for w in re.split(r'[\s,]+', str(text or '').strip()) if w]
    return int(round(len(words) * 1.25))


def resolve_actor_assets(book: dict, actor: dict) -> tuple[str, str, str, str, str]:
    """Return (display_name, base_tags, outfit_tags, char_uc, persona)."""
    cast_map = {c['id']: c for c in book.get('cast') or []}
    member = cast_map.get(actor.get('char_id', ''))
    if member is not None:
        name = member['name']
        base_tags = member.get('base_tags', '')
        char_uc = actor.get('uc') or member.get('undesired', '')
        persona = member.get('persona', '')
        outfit_tags = str(actor.get('outfit_tags') or '').strip()
        if not outfit_tags and actor.get('outfit_id'):
            outfit = next((o for o in member.get('outfits') or [] if o['id'] == actor['outfit_id']), None)
            if outfit:
                outfit_tags = outfit.get('tags', '')
        return name, base_tags, outfit_tags, char_uc, persona
    return (
        actor.get('custom_name') or '未命名角色',
        actor.get('custom_base_tags', ''),
        actor.get('outfit_tags', ''),
        actor.get('uc', ''),
        '',
    )


def compile_page_card(book: dict, page: dict) -> dict:
    """Deterministically compile Book + Page panel states into a validated rk_storyboard_card_v1 dict."""
    sync_page_panel_states(page)
    layout = copy.deepcopy(page['layout'])
    panels = layout['panels']
    states = page['panel_states']
    warnings: list[str] = []

    scene_map = {s['id']: s for s in book.get('scenes') or []}

    # 1. Base Prompt
    header_parts = [str(book.get('style_header') or DEFAULT_COLOR_STYLE).strip()]
    if book.get('series_tag'):
        header_parts.append(str(book['series_tag']).strip())
    row_summary = describe_layout_rows(layout)
    if row_summary:
        header_parts.append(row_summary)

    panel_clauses = []
    for lp, ps in zip(panels, states):
        scene_tags = str(ps.get('scene_tags') or '').strip()
        if not scene_tags and ps.get('scene_preset_id') in scene_map:
            scene_tags = scene_map[ps['scene_preset_id']].get('tags', '')
        actors = ps.get('actors') or []
        if not scene_tags and actors:
            scene_tags = f'{len(actors)}girl' if len(actors) == 1 else f'{len(actors)}girls'
        if actors and all(a.get('bubble_type') == 'none' for a in actors):
            if 'no text' not in scene_tags.lower():
                scene_tags = (scene_tags + ', no text').strip(', ')
        if scene_tags:
            panel_clauses.append(f"Panel {lp['index']} ({lp.get('position_en', 'panel')}): {scene_tags}")

    base_prompt = ', '.join(p for p in header_parts if p)
    if panel_clauses:
        base_prompt = base_prompt + ', ' + '; '.join(panel_clauses)

    # 2. Characters (one slot per actor per panel)
    characters = []
    all_tag_audit_chunks = []
    for lp, ps in zip(panels, states):
        p_idx = lp['index']
        rect = lp['rect']
        actors = ps.get('actors') or []
        pos_base = f"Panel {p_idx} {lp.get('position_en', '')}".replace(' panel', '').strip()
        for actor in actors:
            name, base_tags, outfit_tags, char_uc, _ = resolve_actor_assets(book, actor)
            pos_tag = pos_base
            if len(actors) > 1 and actor.get('position') in ('left', 'right'):
                pos_tag = f"{pos_base} {actor['position']}"

            base_tokens = danbooru.split_prompt_tags(base_tags)
            norm_outfit = danbooru.normalize_tags_text(outfit_tags, exclude_tags=base_tokens)
            norm_action = danbooru.normalize_tags_text(actor.get('action_tags', ''), exclude_tags=base_tokens)

            parts = [pos_tag]
            seen_low = set()
            for chunk in (base_tags, norm_outfit, norm_action):
                for tok in danbooru.split_prompt_tags(chunk):
                    low = tok.lower()
                    if low not in seen_low:
                        seen_low.add(low)
                        parts.append(tok)

            all_tag_audit_chunks.extend([norm_outfit, norm_action])

            btype = actor.get('bubble_type', 'none')
            dialogue = str(actor.get('dialogue_ja') or '').strip().strip('"')
            if btype == 'speech' and dialogue:
                parts.append(f'White speech bubble: "{dialogue}"')
            elif btype == 'narration' and dialogue:
                parts.append(f'Rectangular narration box: "{dialogue}"')
            elif btype == 'none' and 'no text' not in seen_low:
                parts.append('no text')

            x = float(actor.get('x', 0.5))
            y = float(actor.get('y', 0.5))
            if not (rect['x'] - 0.02 <= x <= rect['x'] + rect['w'] + 0.02 and rect['y'] - 0.02 <= y <= rect['y'] + rect['h'] + 0.02):
                warnings.append(f'第 {p_idx} 格角色「{name}」坐标 ({x:.2f}, {y:.2f}) 超出该格范围。')

            characters.append({
                'label': f'{pos_tag} ({name})',
                'prompt': ', '.join(parts),
                'uc': char_uc,
                'x': round(max(0.05, min(0.95, x)), 3),
                'y': round(max(0.05, min(0.95, y)), 3),
            })

    if len(characters) > 6:
        warnings.append(f'当前页共有 {len(characters)} 个角色槽，超过 NovelAI V5 推荐上限（6 槽）。')

    est_base = _estimate_tokens(base_prompt)
    est_chars = sum(_estimate_tokens(c['prompt']) for c in characters)
    est_total = est_base + est_chars
    if est_total > 950:
        warnings.append(f'整页估算约 {est_total} Token，偏高（推荐安全区 600–900 Token），建议按景别精简。')

    uc = str(page.get('uc_override') or book.get('default_uc') or DEFAULT_COLOR_UC).strip()
    card = {
        'schema': nai_card.STORYBOARD_CARD_SCHEMA,
        'title': f"{book.get('title', '漫画')} · {page.get('title', '')}".strip(' ·'),
        'mode': 'comic',
        'layout': layout,
        'nai': {
            'base_prompt': base_prompt,
            'uc': uc,
            'width': int(layout['canvas'].get('width', 832)),
            'height': int(layout['canvas'].get('height', 1216)),
            'steps': int(book.get('steps', 28)),
            'scale': float(book.get('scale', 5.5)),
            'characters': characters,
        },
    }
    vocab_audit = danbooru.audit_tags_text(', '.join(c for c in all_tag_audit_chunks if c))
    return {
        'card': card,
        'warnings': warnings,
        'est_base_tokens': est_base,
        'est_total_tokens': est_total,
        'char_slot_count': len(characters),
        'vocab_audit': vocab_audit,
    }


def export_page_card(book: dict, page: dict, destination_png: Path | None = None, destination_json: Path | None = None) -> dict:
    """Compile and export verified NovelAI PNG + rk_storyboard_card_v1 JSON for a page."""
    compiled = compile_page_card(book, page)
    card = compiled['card']
    slug = f"p{int(page.get('page_number', 1)):03d}_{_safe_id(page['id'], 'page')}"
    out_dir = exports_dir(book['id'])
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = Path(destination_json) if destination_json else (out_dir / f'{slug}.json')
    png_path = Path(destination_png) if destination_png else (out_dir / f'{slug}.png')
    _write_json_atomic(json_path, card)
    written = nai_card.write_nai_png(card['nai'], destination=png_path, layout=card['layout'])
    page['exported_json'] = str(json_path.resolve())
    page['exported_png'] = str(Path(written['path']).resolve())
    save_page(book['id'], page)
    return {
        'json_path': page['exported_json'],
        'png_path': page['exported_png'],
        'verified': bool(written.get('verified')),
        'warnings': compiled['warnings'],
        'summary': f"已导出 {Path(page['exported_png']).name}（{compiled['char_slot_count']} 槽 · ~{compiled['est_total_tokens']} Token）",
    }


# ---------------------------------------------------------------------------
# Per-Panel & Page AI Translator (Multi-Backend + Local Uncensored Fallback)
# ---------------------------------------------------------------------------

PANEL_TRANSLATE_SYSTEM = (
    '你是专精 NovelAI Diffusion V5 的单格漫画提示词转译与日语对白润色器。\n'
    '用户已选定本格的场景、出场角色底卡、服装状态与中文意图。你**只输出一个严格合法的 UTF-8 JSON 对象**，不要任何解释或 Markdown。\n\n'
    '## 输出 JSON 结构\n'
    '{\n'
    '  "scene_tags": "纯英文逗号分隔的 Danbooru 场景/光影/人数标签（严禁包含任何角色名、发色或服装）",\n'
    '  "actors": [\n'
    '    {\n'
    '      "slot_id": 1,\n'
    '      "outfit_tags": "本格当前可见服装的纯 Danbooru 空格标签（按景别裁减不可见部位，不重复角色名/发色/瞳色/绷带）",\n'
    '      "action_tags": "景别、视角、可观测的眉眼/嘴型/脸红/手势/肢体互动纯 Danbooru 空格标签",\n'
    '      "dialogue_ja": "地道自然的日漫竖排气泡口语（严守该角色口癖，10-16字以内，避开繁难生僻汉字；无对白留空）"\n'
    '    }\n'
    '  ]\n'
    '}\n\n'
    '## 硬性规则\n'
    '1. **优先直接选用附带的「专属候选 Danbooru 标签」**，每个概念独立用逗号分隔，**禁止用 and / with 拼英文长句**，禁止抽象情绪词，全部拆解为可画出的物理微动作。\n'
    '2. **严格克制、严禁串词**：不要添加与本格服装/剧情无关的标签。\n'
    '3. **双人分槽清晰**：双人格中，每个槽位只写该角色自身动作与手部位置，忠实还原用户的互动或福利描写，不擅自弱化。'
)

DIALOGUE_ONLY_SYSTEM = (
    '你是漫画日语对白编辑。请根据每个角色的人设口癖与中文台词大意，润色出地道、自然、简短（10-16字以内，避开繁难生僻汉字）的日漫竖排气泡对白。\n'
    '你**只输出严格合法的 UTF-8 JSON 对象**：{"actors": [{"slot_id": 1, "dialogue_ja": "..."}]}，不要任何多余文字。'
)


def resolve_backend_config(
    provider: str,
    book: dict,
    app_settings: dict | None = None,
    *,
    model_override: str = '',
    url_override: str = '',
    api_key_override: str = '',
) -> dict:
    """Resolve endpoint URL, model, protocol, API key, and local flag for a chosen provider."""
    prov = str(provider or book.get('default_provider') or 'DeepSeek').strip()
    is_local = prov == LOCAL_PROVIDER_KEY
    chat_profiles = ((app_settings or {}).get('chat_tools') or {}).get('profiles') or {}
    saved_keys = rk_secrets.load_keys()

    if is_local:
        url = (url_override or book.get('local_url') or DEFAULT_LOCAL_URL).strip()
        model = (model_override or book.get('local_model') or DEFAULT_LOCAL_MODEL).strip()
        return {
            'provider': prov,
            'url': url,
            'model': model,
            'protocol': 'chat',
            'api_key': api_key_override or '',
            'is_local': True,
        }

    prof = chat_profiles.get(prov) or {}
    base_cfg = rk_chat.CHAT_PROVIDERS.get(prov) or rk_chat.CHAT_PROVIDERS['自定义兼容服务']
    url = (url_override or prof.get('url') or base_cfg.get('url') or '').strip()
    model = (model_override or prof.get('model') or book.get('default_model') or base_cfg.get('model') or '').strip()
    protocol = str(prof.get('protocol') or base_cfg.get('protocol') or 'chat').strip()
    if protocol not in ('chat', 'responses'):
        protocol = 'chat'

    api_key = str(api_key_override or '').strip()
    if not api_key:
        api_key = str(saved_keys.get(prov) or saved_keys.get('chat:' + prov) or os.environ.get(base_cfg.get('env', ''), '') or '').strip()

    parsed_host = urllib.parse.urlsplit(url).hostname or ''
    local_host = parsed_host in ('127.0.0.1', 'localhost', '::1')
    return {
        'provider': prov,
        'url': url,
        'model': model,
        'protocol': 'chat' if local_host else protocol,
        'api_key': api_key,
        'is_local': local_host,
    }


def _extract_json_object(raw_text: str) -> dict:
    text = re.sub(r'<think>.*?</think>', '', str(raw_text or ''), flags=re.S).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    m = re.search(r'```(?:json)?\s*(\{.*\})\s*```', text, flags=re.S)
    if m:
        obj = json.loads(m.group(1))
        if isinstance(obj, dict):
            return obj
    start = text.find('{')
    end = text.rfind('}')
    if start != -1 and end > start:
        obj = json.loads(text[start:end + 1])
        if isinstance(obj, dict):
            return obj
    raise RuntimeError('模型返回内容中未检测到合法 JSON 对象。')


def _is_refusal_text(text: str) -> bool:
    low = str(text or '').lower()
    markers = (
        'content exists risk',
        'content_filter',
        'safety_filter',
        'i cannot fulfill',
        'i can\'t fulfill',
        'i cannot assist',
        'cannot generate explicit',
        'violates our usage policy',
        '内容存在风险',
        '无法协助生成',
        '抱歉，我无法',
    )
    return any(m in low for m in markers)


def _call_llm_json(cfg: dict, messages: list[dict], *, stop: threading.Event | None = None, timeout: int = 90) -> dict:
    if stop is not None and stop.is_set():
        raise RuntimeError('任务已取消。')
    if not cfg.get('url'):
        raise ValueError(f'服务「{cfg.get("provider")}」未配置 API 地址。')
    if not cfg.get('model'):
        raise ValueError(f'服务「{cfg.get("provider")}」未填写模型 ID。')
    if not cfg.get('is_local') and not cfg.get('api_key'):
        raise ValueError(f'未检测到「{cfg.get("provider")}」的 API Key，请先在「创作助手」或「提示词」中保存密钥，或改用本地 LM Studio。')

    protocol = cfg.get('protocol', 'chat')
    endpoint = rk_prompts.api_endpoint(cfg['url'], protocol)

    if protocol == 'responses':
        payload = {
            'model': cfg['model'],
            'store': False,
            'max_output_tokens': 1100,
            'input': [{'role': m['role'], 'content': [{'type': 'input_text', 'text': m['content']}]} for m in messages],
        }
    else:
        payload = {
            'model': cfg['model'],
            'messages': messages,
            'temperature': 0.45,
            'top_p': 0.9,
            'max_tokens': 1100,
        }
        if cfg.get('is_local'):
            # Benchmark-verified: local Qwen3.5-9B MUST disable thinking for structured JSON speed & stability.
            payload['reasoning_effort'] = 'none'
            payload['chat_template_kwargs'] = {'enable_thinking': False}
        else:
            host = urllib.parse.urlsplit(endpoint).hostname or ''
            if host in ('api.deepseek.com', 'openrouter.ai', 'api.openai.com'):
                payload['response_format'] = {'type': 'json_object'}
            if host == 'api.deepseek.com':
                payload['thinking'] = {'type': 'disabled'}

    headers = {'Content-Type': 'application/json'}
    if cfg.get('api_key'):
        headers['Authorization'] = f"Bearer {cfg['api_key']}"

    req = urllib.request.Request(endpoint, data=json.dumps(payload).encode('utf-8'), headers=headers)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        err_text = ''
        try:
            err_text = exc.read().decode('utf-8', errors='replace')[:500]
        except Exception:
            pass
        safe_err = rk_chat.redact_secret(err_text, cfg.get('api_key', ''))
        if exc.code in (400, 403, 451) and _is_refusal_text(safe_err):
            raise ContentRefusalError(f'云端服务（{cfg["provider"]}）因内容安全策略拒绝了本格请求（HTTP {exc.code}）。') from None
        raise RuntimeError(f'{cfg["provider"]} 请求失败（HTTP {exc.code}）：{safe_err or exc.reason}') from None
    except urllib.error.URLError as exc:
        if cfg.get('is_local'):
            raise RuntimeError(f'无法连接本地 LM Studio（{cfg["url"]}），请确认已启动本地服务并加载模型。') from None
        raise RuntimeError(f'{cfg["provider"]} 网络请求失败：{exc.reason}') from None

    latency = round(time.monotonic() - t0, 2)
    if body.get('error'):
        err_msg = rk_chat.redact_secret(str(body['error']), cfg.get('api_key', ''))
        if _is_refusal_text(err_msg):
            raise ContentRefusalError(f'云端服务（{cfg["provider"]}）拒绝处理本格内容。')
        raise RuntimeError(f'{cfg["provider"]} 返回错误：{err_msg}')

    content = ''
    if protocol == 'responses':
        for item in body.get('output') or []:
            if not isinstance(item, dict):
                continue
            for part in item.get('content') or []:
                if isinstance(part, dict):
                    if part.get('type') == 'refusal':
                        raise ContentRefusalError(f'云端服务（{cfg["provider"]}）拒绝了本格请求。')
                    if part.get('type') in ('output_text', 'text'):
                        content += str(part.get('text') or '')
    else:
        choice = (body.get('choices') or [{}])[0]
        if choice.get('finish_reason') == 'content_filter':
            raise ContentRefusalError(f'云端服务（{cfg["provider"]}）触发内容过滤（content_filter）。')
        msg = choice.get('message') or {}
        if msg.get('refusal'):
            raise ContentRefusalError(f'云端服务（{cfg["provider"]}）拒绝了本格请求。')
        content = str(msg.get('content') or '')

    if _is_refusal_text(content):
        raise ContentRefusalError(f'云端服务（{cfg["provider"]}）返回了安全拒答，建议切换本地无审查模型。')

    obj = _extract_json_object(content)
    return {'obj': obj, 'latency_s': latency, 'provider': cfg['provider'], 'model': cfg['model'], 'is_local': cfg['is_local']}


def build_panel_translation_messages(book: dict, page: dict, panel_index: int, *, mode: str = 'full') -> tuple[list[dict], dict]:
    """Build isolated per-panel prompt messages with static Danbooru candidate retrieval."""
    sync_page_panel_states(page)
    if not (0 <= panel_index < len(page['panel_states'])):
        raise IndexError('分格索引越界。')
    ps = page['panel_states'][panel_index]
    lp = page['layout']['panels'][panel_index]
    scene_map = {s['id']: s for s in book.get('scenes') or []}

    scene_zh = str(ps.get('scene_zh') or '').strip()
    if not scene_zh and ps.get('scene_preset_id') in scene_map:
        scene_zh = scene_map[ps['scene_preset_id']].get('zh') or scene_map[ps['scene_preset_id']].get('name') or ''
    shot_zh = str(ps.get('shot_zh') or '').strip()
    if shot_zh == SHOT_PRESETS[0]:
        shot_zh = ''

    scene_cands = [c['tag'] for c in danbooru.retrieve_candidates(f'{scene_zh} {shot_zh}', limit=12)]
    actors = ps.get('actors') or []

    if mode == 'dialogue_only':
        lines = [f'## 第 {lp["index"]} 格场景：{scene_zh or "（未填写）"}']
        for a in actors:
            name, _, _, _, persona = resolve_actor_assets(book, a)
            if a.get('bubble_type') == 'none':
                continue
            lines.append(
                f"- slot_id={a['slot_id']} | 角色：{name} | 性格口癖：{persona or '自然日漫口语'}\n"
                f"  动作背景：{a.get('intent_zh') or '无'} | 气泡类型：{a.get('bubble_type')} | "
                f"台词意图：{a.get('dialogue_intent_zh') or a.get('dialogue_ja') or '按情境自然补一句简短台词'}"
            )
        return [
            {'role': 'system', 'content': DIALOGUE_ONLY_SYSTEM},
            {'role': 'user', 'content': '\n'.join(lines) + '\n\n请直接输出纯 JSON。'},
        ], {'scene_candidates': [], 'actor_candidates': {}}

    actor_blocks = []
    actor_cands_map: dict[int, list[str]] = {}
    cast_map = {c['id']: c for c in book.get('cast') or []}

    for a in actors:
        name, base_tags, preset_outfit_tags, _, persona = resolve_actor_assets(book, a)
        member = cast_map.get(a.get('char_id', ''))
        outfit_zh = str(a.get('custom_outfit_zh') or '').strip()
        if not outfit_zh and member and a.get('outfit_id'):
            o = next((x for x in member.get('outfits') or [] if x['id'] == a['outfit_id']), None)
            if o:
                outfit_zh = o.get('zh') or o.get('name') or ''
        intent_zh = str(a.get('intent_zh') or '').strip()
        dial_zh = str(a.get('dialogue_intent_zh') or '').strip()
        cands = [c['tag'] for c in danbooru.retrieve_candidates(f'{shot_zh} {outfit_zh} {intent_zh}', limit=18)]
        actor_cands_map[a['slot_id']] = cands
        actor_blocks.append(
            f"- slot_id={a['slot_id']} | 角色：{name}（位置：{a.get('position', 'center')}）\n"
            f"  固定底卡（勿重复写）：`{base_tags or '未填写'}`\n"
            f"  性格与口癖：{persona or '自然日漫口语'}\n"
            f"  本格服装：{outfit_zh or '沿用预设'}（已有参考词：`{preset_outfit_tags or '无'}`）\n"
            f"  动作与表情意图：{intent_zh or '自然站姿与神态'}\n"
            f"  气泡类型：{a.get('bubble_type', 'speech')} | 台词大意：{dial_zh or ('无对白，留空' if a.get('bubble_type') == 'none' else '按性格自然写一句简短日语')}\n"
            f"  专属候选 Danbooru 词：{', '.join(cands) if cands else '按标准 Danbooru 空格标签填写'}"
        )

    user_text = (
        f"## 第 {lp['index']} 格场景与景别\n"
        f"- 场景：{scene_zh or '室内日常场景'}\n"
        f"- 景别：{shot_zh or '自然适配'}\n"
        f"- 本格出场人数：{len(actors)} 人\n"
        f"- 场景候选 Danbooru 词：{', '.join(scene_cands) if scene_cands else '无'}\n\n"
        f"## 本格出场角色槽（共 {len(actors)} 槽）\n"
        + ('\n'.join(actor_blocks) if actor_blocks else '（本格暂无角色，纯空镜，actors 返回空数组）')
        + '\n\n请直接输出纯 JSON。'
    )
    return [
        {'role': 'system', 'content': PANEL_TRANSLATE_SYSTEM},
        {'role': 'user', 'content': user_text},
    ], {'scene_candidates': scene_cands, 'actor_candidates': actor_cands_map}


def translate_panel(
    book: dict,
    page: dict,
    panel_index: int,
    *,
    provider: str = '',
    model_override: str = '',
    app_settings: dict | None = None,
    mode: str = 'full',
    stop: threading.Event | None = None,
    llm_caller=None,
) -> dict:
    """Translate one panel's Chinese intent into normalized Danbooru tags + Japanese dialogue."""
    sync_page_panel_states(page)
    ps = copy.deepcopy(page['panel_states'][panel_index])
    chosen_provider = provider or ps.get('backend_override') or book.get('default_provider') or 'DeepSeek'
    cfg = resolve_backend_config(chosen_provider, book, app_settings, model_override=model_override)
    messages, cand_meta = build_panel_translation_messages(book, page, panel_index, mode=mode)

    caller = llm_caller or _call_llm_json
    resp = caller(cfg, messages, stop=stop)
    obj = resp['obj']

    if mode == 'full' and isinstance(obj.get('scene_tags'), str) and obj['scene_tags'].strip():
        ps['scene_tags'] = danbooru.normalize_tags_text(obj['scene_tags'])

    by_slot = {}
    for item in obj.get('actors') or []:
        if isinstance(item, dict) and item.get('slot_id') is not None:
            try:
                by_slot[int(item['slot_id'])] = item
            except (TypeError, ValueError):
                pass

    for idx, actor in enumerate(ps['actors']):
        item = by_slot.get(actor['slot_id'])
        if item is None and idx < len(obj.get('actors') or []):
            cand_item = (obj.get('actors') or [])[idx]
            if isinstance(cand_item, dict):
                item = cand_item
        if not item:
            continue
        _, base_tags, _, _, _ = resolve_actor_assets(book, actor)
        base_exclude = danbooru.split_prompt_tags(base_tags)
        if mode == 'full':
            if isinstance(item.get('outfit_tags'), str):
                actor['outfit_tags'] = danbooru.normalize_tags_text(item['outfit_tags'], exclude_tags=base_exclude)
            if isinstance(item.get('action_tags'), str):
                actor['action_tags'] = danbooru.normalize_tags_text(item['action_tags'], exclude_tags=base_exclude)
        if actor.get('bubble_type') != 'none' and isinstance(item.get('dialogue_ja'), str):
            actor['dialogue_ja'] = item['dialogue_ja'].strip().strip('"「」')

    audit_text = ', '.join(
        part for a in ps['actors'] for part in (a.get('outfit_tags', ''), a.get('action_tags', '')) if part
    )
    return {
        'panel_index': panel_index,
        'panel_state': ps,
        'latency_s': resp.get('latency_s', 0.0),
        'provider': resp.get('provider', chosen_provider),
        'model': resp.get('model', cfg['model']),
        'is_local': bool(resp.get('is_local', cfg['is_local'])),
        'vocab_audit': danbooru.audit_tags_text(audit_text),
        'candidates': cand_meta,
    }


def translate_page_panels(
    book: dict,
    page: dict,
    *,
    only_empty: bool = False,
    provider: str = '',
    app_settings: dict | None = None,
    stop: threading.Event | None = None,
    progress=lambda s: None,
    llm_caller=None,
) -> dict:
    """Translate multiple panels of a page sequentially, reporting progress and supporting cancellation."""
    sync_page_panel_states(page)
    updated_states = copy.deepcopy(page['panel_states'])
    translated_indices = []
    refused_indices = []
    total = len(updated_states)

    for idx, ps in enumerate(updated_states):
        if stop is not None and stop.is_set():
            break
        if only_empty:
            has_tags = bool(ps.get('scene_tags', '').strip()) and all(
                bool(a.get('action_tags', '').strip()) for a in (ps.get('actors') or [])
            )
            if has_tags:
                continue
        if not ps.get('scene_zh') and not ps.get('actors'):
            continue
        progress(f'正在转译第 {idx + 1} / {total} 格…')
        try:
            res = translate_panel(
                book,
                page,
                idx,
                provider=provider,
                app_settings=app_settings,
                stop=stop,
                llm_caller=llm_caller,
            )
            updated_states[idx] = res['panel_state']
            translated_indices.append(idx)
        except ContentRefusalError as exc:
            refused_indices.append({'panel_index': idx, 'message': str(exc)})

    return {
        'panel_states': updated_states,
        'translated_indices': translated_indices,
        'refused_indices': refused_indices,
        'stopped': bool(stop is not None and stop.is_set()),
    }
