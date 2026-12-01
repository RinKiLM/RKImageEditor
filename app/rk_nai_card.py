"""Parse AI comic/single prompts and generate NovelAI-importable PNG files with V4/V5 multi-character metadata. No GUI imports."""
import io
import json
import os
import random
import re
import time
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import nai_metadata_tool as meta_core
import rk_paths
from rk_prompts import inspect_image

STORYBOARD_CARD_SCHEMA = 'rk_storyboard_card_v1'

DEFAULT_UC = (
    'lowres, bad anatomy, bad hands, extra digits, fused fingers, blurry, white border, '
    'thick border, outer margin, page margin, framing, letterboxed, wide gutters, '
    'monochrome, greyscale, gradient shading, soft glow, gibberish text, blurred text, '
    'furigana, ruby text, ふりがな, ルビ, overlapping speech bubbles, watermark, signature'
)

MARKER_COLORS = [
    (30, 215, 96),
    (59, 130, 246),
    (245, 158, 11),
    (236, 72, 153),
    (168, 85, 247),
    (20, 184, 166),
    (239, 68, 68),
    (234, 179, 8),
]


def nai_cards_dir():
    return rk_paths.BASE / 'runtime/chat/nai_cards'


def _clamp_coord(value, default=0.5):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return round(max(0.05, min(0.95, num)), 2)


def _clamp_dim(value, default):
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    num = max(256, min(2048, num))
    # NovelAI dimensions are multiples of 64.
    return max(256, int(round(num / 64.0) * 64))


def _clean_prompt(text):
    value = str(text or '').strip()
    value = re.sub(r'^```[a-zA-Z0-9_-]*\s*|\s*```$', '', value).strip()
    return value


def _layout_panel_center(hint_text, layout):
    """If a standardized comic layout is provided and hint mentions Panel N, use that panel's exact center."""
    if not isinstance(layout, dict):
        return None
    panels = layout.get('panels') or []
    if not panels:
        return None
    m = re.search(r'panel\s*(\d+)|第\s*(\d+)\s*格', str(hint_text or ''), re.I)
    if not m:
        return None
    pnum = int(m.group(1) or m.group(2))
    for p in panels:
        if isinstance(p, dict) and int(p.get('index', 0)) == pnum and isinstance(p.get('center'), dict):
            return _clamp_coord(p['center'].get('x', 0.5)), _clamp_coord(p['center'].get('y', 0.5))
    return None


def _infer_coords(hint_text, index, total, layout=None):
    """Infer normalized NovelAI (x, y) coordinates from explicit numbers, active comic layout, or positional phrases."""
    text = str(hint_text or '')
    m = re.search(r'\(?\s*(?:x\s*[:=]\s*)?(0?\.\d+|1\.0)\s*[,，/]\s*(?:y\s*[:=]\s*)?(0?\.\d+|1\.0)\s*\)?', text, re.I)
    if m:
        return _clamp_coord(m.group(1)), _clamp_coord(m.group(2))

    # Prefer exact center from active comic layout when panel number is referenced
    panel_center = _layout_panel_center(text, layout)
    if panel_center is not None:
        return panel_center

    # Also recognize explicit NAI 5x5 grid anchors like A1..E5
    anchor_m = re.search(r'\b([A-E])([1-5])\b', text)
    if anchor_m:
        col = 'ABCDE'.index(anchor_m.group(1))
        row = int(anchor_m.group(2)) - 1
        return _clamp_coord((col + 0.5) / 5.0), _clamp_coord((row + 0.5) / 5.0)

    low = text.lower()
    x, y = None, None
    if any(k in low for k in ('top right', 'upper right', '右上')):
        x, y = 0.75, 0.25
    elif any(k in low for k in ('top left', 'upper left', '左上')):
        x, y = 0.25, 0.25
    elif any(k in low for k in ('bottom right', 'lower right', '右下')):
        x, y = 0.75, 0.75
    elif any(k in low for k in ('bottom left', 'lower left', '左下')):
        x, y = 0.25, 0.75
    else:
        if any(k in low for k in ('top', 'upper', '上格', '上排')):
            y = 0.25
        elif any(k in low for k in ('middle', 'mid', '中格', '中排')):
            y = 0.5
        elif any(k in low for k in ('bottom', 'lower', '下格', '下排')):
            y = 0.75
        if any(k in low for k in ('right', '右格', '右侧', '右边')):
            x = 0.75
        elif any(k in low for k in ('left', '左格', '左侧', '左边')):
            x = 0.25
        elif any(k in low for k in ('center', '中央', '居中')):
            x = 0.5

    # Panel number fallback for standard right-to-left manga grid
    panel_m = re.search(r'panel\s*(\d+)|第\s*(\d+)\s*格', low)
    if panel_m and (x is None or y is None):
        pnum = int(panel_m.group(1) or panel_m.group(2))
        rtl_grid = {1: (0.75, 0.25), 2: (0.25, 0.25), 3: (0.75, 0.75), 4: (0.25, 0.75)}
        gx, gy = rtl_grid.get(pnum, (0.5, min(0.85, 0.2 + 0.15 * (pnum - 1))))
        if x is None:
            x = gx
        if y is None:
            y = gy

    if x is None:
        x = round((index + 1) / (max(1, total) + 1), 2)
    if y is None:
        y = 0.5
    return _clamp_coord(x), _clamp_coord(y)


def normalize_recipe(data, layout=None):
    """Validate and normalize a NovelAI V4/V5 prompt recipe dict."""
    if not isinstance(data, dict):
        raise ValueError('NAI 提示词数据必须是对象。')
    base = _clean_prompt(data.get('base_prompt') or data.get('prompt') or data.get('base_caption') or '')
    uc = _clean_prompt(
        data.get('uc')
        or data.get('negative_prompt')
        or data.get('undesired')
        or data.get('undesired_content')
        or ''
    )
    default_w = int((layout or {}).get('canvas', {}).get('width', 832)) if isinstance(layout, dict) else 832
    default_h = int((layout or {}).get('canvas', {}).get('height', 1216)) if isinstance(layout, dict) else 1216
    width = _clamp_dim(data.get('width', default_w), default_w)
    height = _clamp_dim(data.get('height', default_h), default_h)
    try:
        steps = max(1, min(50, int(data.get('steps', 28))))
    except (TypeError, ValueError):
        steps = 28
    try:
        scale = round(max(1.0, min(15.0, float(data.get('scale', data.get('guidance', data.get('cfg', 5.5)))))), 2)
    except (TypeError, ValueError):
        scale = 5.5
    raw_chars = data.get('characters') or data.get('character_prompts') or data.get('char_prompts') or []
    if not isinstance(raw_chars, list):
        raw_chars = []
    characters = []
    total = len(raw_chars)
    for idx, ch in enumerate(raw_chars[:22]):
        if isinstance(ch, str):
            prompt = _clean_prompt(ch)
            if not prompt:
                continue
            x, y = _infer_coords(prompt, idx, total, layout=layout)
            characters.append({'label': f'Character {idx + 1}', 'prompt': prompt, 'uc': '', 'x': x, 'y': y})
            continue
        if not isinstance(ch, dict):
            continue
        prompt = _clean_prompt(ch.get('prompt') or ch.get('char_caption') or ch.get('positive') or '')
        if not prompt:
            continue
        label = str(ch.get('label') or ch.get('name') or f'Character {idx + 1}').strip()
        ch_uc = _clean_prompt(ch.get('uc') or ch.get('negative_prompt') or ch.get('undesired') or '')
        if 'x' in ch and 'y' in ch and ch['x'] is not None and ch['y'] is not None:
            x, y = _clamp_coord(ch['x']), _clamp_coord(ch['y'])
        elif isinstance(ch.get('centers'), list) and ch['centers'] and isinstance(ch['centers'][0], dict):
            x = _clamp_coord(ch['centers'][0].get('x', 0.5))
            y = _clamp_coord(ch['centers'][0].get('y', 0.5))
        elif isinstance(ch.get('center'), dict) and 'x' in ch['center'] and 'y' in ch['center']:
            x = _clamp_coord(ch['center'].get('x', 0.5))
            y = _clamp_coord(ch['center'].get('y', 0.5))
        else:
            extra_hint = ' '.join(
                str(v) for v in (
                    f'Panel {ch["panel"]}' if ch.get('panel') else '',
                    ch.get('anchor') or ch.get('nai_anchor') or '',
                    label,
                    prompt,
                ) if v
            )
            x, y = _infer_coords(extra_hint, idx, total, layout=layout)
        characters.append({'label': label, 'prompt': prompt, 'uc': ch_uc, 'x': x, 'y': y})
    use_coords = bool(data.get('use_coords', bool(characters)))
    sampler = str(data.get('sampler') or 'k_euler_ancestral').strip() or 'k_euler_ancestral'
    source_name = str(data.get('source') or 'NovelAI Diffusion V5').strip() or 'NovelAI Diffusion V5'
    return {
        'base_prompt': base,
        'uc': uc,
        'width': width,
        'height': height,
        'steps': steps,
        'scale': scale,
        'sampler': sampler,
        'source': source_name,
        'use_coords': use_coords,
        'characters': characters,
    }


def _strip_trailing_commas(text):
    return re.sub(r',\s*([}\]])', r'\1', str(text or '').strip())


def _iter_recipe_json_candidates(text):
    """Yield parsed JSON dicts from fenced blocks (preferring nai-json) and bare JSON objects."""
    src = str(text or '')
    if not src.strip():
        return
    patterns = [
        r'```nai-json\s*\n(.*?)```',
        r'```rk-storyboard-card\s*\n(.*?)```',
        r'```json\s*\n(.*?)```',
        r'```\s*\n(.*?)```',
    ]
    for pat in patterns:
        for match in re.finditer(pat, src, re.S | re.I):
            raw = _strip_trailing_commas(match.group(1))
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    yield obj
            except ValueError:
                continue

    # Bare JSON fallback (crucial when users click 'Copy' on a code block or drop a .json file!)
    cleaned = _strip_trailing_commas(src)
    decoder = json.JSONDecoder()
    pos = 0
    n = len(cleaned)
    while pos < n:
        brace = cleaned.find('{', pos)
        if brace < 0:
            break
        try:
            obj, end = decoder.raw_decode(cleaned, brace)
            if isinstance(obj, dict):
                yield obj
            pos = max(end, brace + 1)
        except ValueError:
            pos = brace + 1


def _coerce_recipe_obj(obj, layout=None):
    """Extract a normalized NAI recipe from a raw JSON dict (supports nai-json, rk_storyboard_card_v1, and v4_prompt)."""
    if not isinstance(obj, dict):
        return None
    # Unwrap unified rk_storyboard_card_v1: {"schema": "rk_storyboard_card_v1", "layout": {...}, "nai": {...}}
    for wrapper_key in ('nai', 'recipe', 'nai_json', 'nai_card'):
        if isinstance(obj.get(wrapper_key), dict):
            nested = _coerce_recipe_obj(obj[wrapper_key], layout=layout)
            if nested is not None:
                return nested
    # Skip pure rk_comic_layout_v1 objects that contain no prompt/character recipe fields
    recipe_keys = ('base_prompt', 'prompt', 'base_caption', 'characters', 'character_prompts', 'char_prompts', 'v4_prompt')
    if not any(k in obj for k in recipe_keys):
        return None
    if 'v4_prompt' in obj and isinstance(obj['v4_prompt'], dict):
        cap = obj['v4_prompt'].get('caption') or {}
        neg_cap = (obj.get('v4_negative_prompt') or {}).get('caption') or {}
        neg_chars = neg_cap.get('char_captions') or []
        chars = []
        for i, c in enumerate(cap.get('char_captions') or []):
            if not isinstance(c, dict):
                continue
            n_uc = neg_chars[i].get('char_caption', '') if i < len(neg_chars) and isinstance(neg_chars[i], dict) else ''
            chars.append({
                'label': f'Character {i + 1}',
                'prompt': c.get('char_caption', ''),
                'uc': n_uc,
                'centers': c.get('centers', []),
            })
        obj = {
            'base_prompt': obj.get('prompt') or cap.get('base_caption', ''),
            'uc': obj.get('uc') or neg_cap.get('base_caption', ''),
            'width': obj.get('width', 832),
            'height': obj.get('height', 1216),
            'steps': obj.get('steps', 28),
            'scale': obj.get('scale', 5.5),
            'use_coords': obj['v4_prompt'].get('use_coords', True),
            'characters': chars,
        }
    recipe = normalize_recipe(obj, layout=layout)
    if recipe['base_prompt'] or recipe['characters']:
        return recipe
    return None


def _parse_json_recipe(text, layout=None):
    for obj in _iter_recipe_json_candidates(text):
        recipe = _coerce_recipe_obj(obj, layout=layout)
        if recipe is not None:
            return recipe
    return None


def _parse_markdown_recipe(text, layout=None):
    """Fallback parser for standard Markdown replies containing Base Prompt / Character N / UC code blocks."""
    src = str(text or '')
    matches = list(re.finditer(r'```([^\n]*)\n(.*?)```', src, re.S))
    if not matches:
        return None
    base = ''
    uc = ''
    chars = []
    for idx, m in enumerate(matches):
        lang = (m.group(1) or '').strip().lower()
        body = m.group(2).strip()
        if not body or lang in ('json', 'nai-json', 'rk-comic-layout', 'rk_comic_layout', 'comic-layout'):
            continue
        prev_start = matches[idx - 1].end() if idx > 0 else 0
        header_window = src[max(prev_start, m.start() - 260):m.start()]
        header_lines = [ln.strip() for ln in header_window.splitlines() if ln.strip()]
        header = ' '.join(header_lines[-3:]) if header_lines else ''
        hlow = header.lower()

        if any(k in hlow for k in ('undesired', 'negative', '负面', '全局负面', ' uc')):
            if any(k in hlow for k in ('character', '角色')) and chars and '全局' not in hlow:
                chars[-1]['uc'] = body
            elif not uc:
                uc = body
        elif any(k in hlow for k in ('character', '角色框', '角色 ')):
            label = header_lines[-1].strip('#* ：:') if header_lines else f'Character {len(chars) + 1}'
            chars.append({'label': label[:60], 'prompt': body, 'uc': '', '_hint': header + ' ' + body})
        elif any(k in hlow for k in ('base prompt', '主提示词', 'base')):
            if not base:
                base = body
        elif not base and not chars:
            base = body

    if not base and not chars:
        return None

    total = len(chars)
    for i, ch in enumerate(chars):
        x, y = _infer_coords(ch.pop('_hint', ''), i, total, layout=layout)
        ch['x'], ch['y'] = x, y

    default_w = int((layout or {}).get('canvas', {}).get('width', 832)) if isinstance(layout, dict) else 832
    default_h = int((layout or {}).get('canvas', {}).get('height', 1216)) if isinstance(layout, dict) else 1216
    width, height = default_w, default_h
    dim_m = re.search(r'(\d{3,4})\s*[×xX*]\s*(\d{3,4})', src)
    if dim_m:
        width, height = _clamp_dim(dim_m.group(1), default_w), _clamp_dim(dim_m.group(2), default_h)
    steps = 28
    steps_m = re.search(r'steps?\s*[:：]\s*(\d{1,2})', src, re.I)
    if steps_m:
        steps = max(1, min(50, int(steps_m.group(1))))
    scale = 5.5
    scale_m = re.search(r'(?:prompt\s*guidance|cfg|scale)\s*[:：]\s*(\d+(?:\.\d+)?)', src, re.I)
    if scale_m:
        scale = round(max(1.0, min(15.0, float(scale_m.group(1)))), 2)

    return normalize_recipe({
        'base_prompt': base,
        'uc': uc or DEFAULT_UC,
        'width': width,
        'height': height,
        'steps': steps,
        'scale': scale,
        'use_coords': bool(chars),
        'characters': chars,
    }, layout=layout)


def parse_nai_recipe(text, layout=None):
    """Extract a NovelAI V4/V5 multi-character prompt recipe from an AI response."""
    return _parse_json_recipe(text, layout=layout) or _parse_markdown_recipe(text, layout=layout)


def build_nai_metadata(recipe, seed=None):
    """Build NovelAI-compatible PNG text chunks (Title, Description, Software, Source, Comment)."""
    rec = normalize_recipe(recipe)
    if not rec['base_prompt'] and not rec['characters']:
        raise ValueError('Base Prompt 与 Character Prompts 不能同时为空。')
    seed_val = random.randint(1, 2**32 - 1) if seed is None else int(seed)
    pos_chars = []
    neg_chars = []
    for ch in rec['characters']:
        centers = [{'x': ch['x'], 'y': ch['y']}]
        pos_chars.append({'char_caption': ch['prompt'], 'centers': centers})
        neg_chars.append({'char_caption': ch['uc'], 'centers': centers})
    comment = {
        'prompt': rec['base_prompt'],
        'steps': rec['steps'],
        'height': rec['height'],
        'width': rec['width'],
        'scale': rec['scale'],
        'uncond_scale': 0.0,
        'cfg_rescale': 0.0,
        'seed': seed_val,
        'n_samples': 1,
        'hide_debug_overlay': False,
        'noise_schedule': 'karras',
        'legacy_v3_extend': False,
        'reference_information_extracted_multiple': [],
        'reference_strength_multiple': [],
        'v4_prompt': {
            'caption': {
                'base_caption': rec['base_prompt'],
                'char_captions': pos_chars,
            },
            'use_coords': bool(rec['use_coords'] and pos_chars),
            'use_order': True,
        },
        'v4_negative_prompt': {
            'caption': {
                'base_caption': rec['uc'],
                'char_captions': neg_chars,
            },
            'use_coords': False,
            'use_order': False,
        },
        'sampler': rec['sampler'],
        'controlnet_strength': 1.0,
        'controlnet_model': None,
        'dynamic_thresholding': False,
        'dynamic_thresholding_percentile': 0.999,
        'dynamic_thresholding_mimic_scale': 10.0,
        'sm': False,
        'sm_dyn': False,
        'skip_cfg_above_sigma': None,
        'lora_unet_weights': None,
        'lora_clip_weights': None,
        'deliberate_euler_ancestral_bug': False,
        'prefer_brownian': True,
        'cfg_sched_eligibility': 'enable_for_post_summer_samplers',
        'explike_fine_detail': False,
        'minimize_sigma_inf': False,
        'uncond_per_vibe': True,
        'wonky_vibe_correlation': True,
        'stream': 'msgpack',
        'version': 1,
        'uc': rec['uc'],
        'request_type': 'PromptGenerateRequest',
        'signed_hash': '',
    }
    return {
        'Title': 'AI generated image',
        'Description': rec['base_prompt'],
        'Software': 'NovelAI',
        'Source': rec['source'],
        'Comment': json.dumps(comment, ensure_ascii=True, separators=(',', ':')),
    }


def _load_font(size):
    windir = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    for candidate in ('msyhbd.ttc', 'msyh.ttc', 'consola.ttf', 'arial.ttf'):
        path = windir / candidate
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                pass
    return ImageFont.load_default()


def render_blueprint_image(recipe, layout=None):
    """Render a clean coordinate-blueprint PNG matching the target canvas aspect & size (plus optional comic panel outlines)."""
    rec = normalize_recipe(recipe, layout=layout)
    w, h = rec['width'], rec['height']
    img = Image.new('RGB', (w, h), (18, 20, 24))
    draw = ImageDraw.Draw(img)

    # 5x5 NovelAI coordinate grid overlay
    for i in range(1, 5):
        gx = int(w * i / 5)
        gy = int(h * i / 5)
        draw.line([(gx, 0), (gx, h)], fill=(38, 43, 52), width=1)
        draw.line([(0, gy), (w, gy)], fill=(38, 43, 52), width=1)
    draw.line([(w // 2, 0), (w // 2, h)], fill=(54, 62, 74), width=2)
    draw.line([(0, h // 2), (w, h // 2)], fill=(54, 62, 74), width=2)
    draw.rectangle([(4, 4), (w - 5, h - 5)], outline=(48, 56, 68), width=2)

    title_font = _load_font(max(16, int(min(w, h) * 0.026)))
    body_font = _load_font(max(13, int(min(w, h) * 0.018)))
    dot_font = _load_font(max(14, int(min(w, h) * 0.02)))

    # Optional comic panel grid overlay when an active standardized layout is supplied
    if isinstance(layout, dict) and layout.get('panels'):
        for panel in layout['panels']:
            r = panel.get('rect') or {}
            x0 = int(round(float(r.get('x', 0.0)) * w))
            y0 = int(round(float(r.get('y', 0.0)) * h))
            x1 = min(w - 2, int(round((float(r.get('x', 0.0)) + float(r.get('w', 0.0))) * w)))
            y1 = min(h - 2, int(round((float(r.get('y', 0.0)) + float(r.get('h', 0.0))) * h)))
            draw.rectangle([(x0, y0), (x1, y1)], fill=(26, 30, 38), outline=(72, 92, 112), width=2)
            p_idx = panel.get('index', '')
            if p_idx:
                draw.text((x0 + 10, max(58, y0 + 8)), f'P{p_idx}', fill=(116, 138, 162), font=body_font)

    # Header bar
    draw.rectangle([(0, 0), (w, 54)], fill=(24, 27, 33))
    header = (
        f'NovelAI V5 Metadata Card  ·  {w}×{h}  ·  '
        f'{len(rec["characters"])} Characters  ·  Steps {rec["steps"]} / CFG {rec["scale"]}'
    )
    draw.text((18, 15), header, fill=(235, 240, 245), font=title_font)

    # Plot character coordinate markers at exact normalized (x, y)
    radius = max(20, int(min(w, h) * 0.028))
    for idx, ch in enumerate(rec['characters']):
        cx = int(round(ch['x'] * w))
        cy = int(round(ch['y'] * h))
        color = MARKER_COLORS[idx % len(MARKER_COLORS)]
        draw.ellipse([(cx - radius, cy - radius), (cx + radius, cy + radius)], fill=color, outline=(255, 255, 255), width=2)
        tag = f'C{idx + 1}'
        draw.text((cx - radius // 2, cy - radius // 2 + 2), tag, fill=(10, 12, 16), font=dot_font)
        coord_txt = f'({ch["x"]:.2f}, {ch["y"]:.2f})'
        tx = min(w - 130, max(12, cx - 38))
        ty = min(h - 90, cy + radius + 6)
        draw.text((tx, ty), coord_txt, fill=(205, 214, 224), font=body_font)

    # Compact footer preview of Base Prompt
    footer_h = 74
    draw.rectangle([(0, h - footer_h), (w, h)], fill=(24, 27, 33))
    snippet = rec['base_prompt'].replace('\n', ' ')
    if len(snippet) > 95:
        snippet = snippet[:95] + '…'
    draw.text((18, h - footer_h + 12), 'Drag this PNG onto NovelAI (Import Metadata)', fill=(30, 215, 96), font=body_font)
    draw.text((18, h - footer_h + 38), snippet or '(No Base Prompt)', fill=(185, 194, 204), font=body_font)
    return img


def _nai_png_chunks(metadata):
    """Encode NovelAI metadata as tEXt when pure ASCII (maximum web compatibility) or iTXt for Unicode."""
    meta_core.validate_config(metadata)
    for key, value in metadata.items():
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
        key_bytes = key.encode('latin-1')
        if value.isascii():
            yield b'tEXt', key_bytes + b'\0' + value.encode('latin-1')
        else:
            yield b'iTXt', key_bytes + b'\0\0\0\0\0' + value.encode('utf-8')


def write_nai_png(recipe, destination=None, seed=None, layout=None):
    """Generate a NovelAI-compatible PNG with embedded multi-character metadata and verify round-trip."""
    rec = normalize_recipe(recipe, layout=layout)
    metadata = build_nai_metadata(rec, seed=seed)
    img = render_blueprint_image(rec, layout=layout)

    buf = io.BytesIO()
    img.save(buf, format='PNG', compress_level=6)
    parts = meta_core.chunks(buf.getvalue())

    out_bytes = bytearray(meta_core.SIGNATURE)
    for kind, payload in parts:
        if kind == b'IEND':
            for ck, cp in _nai_png_chunks(metadata):
                out_bytes.extend(meta_core.pack_chunk(ck, cp))
        out_bytes.extend(meta_core.pack_chunk(kind, payload))

    if destination is None:
        folder = nai_cards_dir()
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime('%Y%m%d_%H%M%S')
        destination = folder / f'nai_v5_{stamp}_{uuid.uuid4().hex[:6]}.png'
    else:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)

    temp = destination.with_name(f'.{destination.name}.{uuid.uuid4().hex}.tmp')
    try:
        temp.write_bytes(bytes(out_bytes))
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)

    # Self-verify with RK's NovelAI inspector so we guarantee clean importability.
    verified = inspect_image(destination)
    if not verified.get('records'):
        raise RuntimeError('生成的 NAI 元数据 PNG 验证失败。')
    first = verified['records'][0]
    if first['prompt'] != rec['base_prompt'] or len(first['characters']) != len(rec['characters']):
        raise RuntimeError('生成的 NAI 元数据字段核对不一致。')
    return {
        'path': str(destination),
        'recipe': rec,
        'metadata': metadata,
        'verified': True,
    }


def parse_external_storyboard_reply(text, templates=None, fallback_canvas=None, active_layout=None):
    """Parse an external flagship LLM reply into standardized comic layout + NovelAI V5 storyboard card recipe."""
    from rk_comic_layout import extract_layout_from_text

    parsed_layout = extract_layout_from_text(text, templates=templates, fallback_canvas=fallback_canvas)
    effective_layout = parsed_layout if parsed_layout is not None else active_layout
    parsed_recipe = parse_nai_recipe(text, layout=effective_layout)

    parts = []
    if parsed_layout is not None:
        parts.append(f'分格布局：{parsed_layout["name"]}（{parsed_layout["panel_count"]} 格）')
    if parsed_recipe is not None:
        parts.append(
            f'NAI 配方：{parsed_recipe["width"]}×{parsed_recipe["height"]} · '
            f'{len(parsed_recipe["characters"])} 个角色槽'
        )
    summary = '  |  '.join(parts) if parts else '未检测到可解析的 rk-comic-layout 或 nai-json / 提示词代码块'
    return {
        'layout': parsed_layout,
        'recipe': parsed_recipe,
        'effective_layout': effective_layout,
        'summary': summary,
    }


def parse_external_storyboard_file(file_path, templates=None, fallback_canvas=None, active_layout=None):
    """Read a .json / .md / .txt storyboard card file and parse its layout and NAI recipe."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f'未找到分镜卡文件：{path}')
    raw = path.read_text(encoding='utf-8-sig')
    parsed = parse_external_storyboard_reply(
        raw,
        templates=templates,
        fallback_canvas=fallback_canvas,
        active_layout=active_layout,
    )
    parsed['source_path'] = str(path)
    parsed['raw_text'] = raw
    return parsed


