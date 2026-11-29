"""Creative assistant backend: NovelAI V5 presets, character profiles, streaming API, and local session store. No GUI imports."""
import copy
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import rk_paths
from rk_prompts import (
    NoRedirect,
    PROVIDERS,
    api_endpoint,
    image_data_url,
    inspect_image,
    normalize_tags,
    tag_vocabulary,
)

CHAT_PROVIDERS = {
    'DeepSeek': {
        'url': PROVIDERS['DeepSeek']['url'],
        'model': 'deepseek-chat',
        'protocol': 'chat',
        'env': PROVIDERS['DeepSeek']['env'],
    },
    'OpenRouter': {
        'url': PROVIDERS['OpenRouter']['url'],
        'model': 'deepseek/deepseek-chat',
        'protocol': 'chat',
        'env': PROVIDERS['OpenRouter']['env'],
    },
    'Grok（xAI）': {
        'url': PROVIDERS['Grok（xAI）']['url'],
        'model': PROVIDERS['Grok（xAI）']['model'],
        'protocol': 'responses',
        'env': PROVIDERS['Grok（xAI）']['env'],
    },
    'OpenAI': {
        'url': PROVIDERS['OpenAI']['url'],
        'model': PROVIDERS['OpenAI']['model'],
        'protocol': 'responses',
        'env': PROVIDERS['OpenAI']['env'],
    },
    '自定义兼容服务': {
        'url': PROVIDERS['自定义兼容服务']['url'],
        'model': '',
        'protocol': 'chat',
        'env': PROVIDERS['自定义兼容服务']['env'],
    },
}

DEFAULT_PRESETS = [
    {
        'id': 'nai_v5_comic',
        'name': 'NAI V5 漫画分镜 & 姿势提示词',
        'summary': '基于 NovelAI V5 实战规范：满屏无白边分镜、一格一人独立框、1471 Token 瘦身、动作化表情、换发型加权与极简平假名对白。',
        'temperature': 0.7,
        'top_p': 0.95,
        'builtin': True,
        'system_prompt': (
            '你是 NovelAI Diffusion V5 漫画分镜与提示词工程助手，负责将中文分镜构思转换为可直接粘贴到 NovelAI V5（Full）的高命中率英文提示词与参数方案。\n\n'
            '## 1. 两层架构（主提示词定蓝图，角色框管细节与台词）\n'
            '- **Base Prompt（控制在 ~150 Token 内）**：\n'
            '  - 满屏无外白边格式头：`full-bleed comic page, edge-to-edge panels, no outer white margin, thin white gutters between panels only, right-to-left reading order, vertical Japanese text`（彩漫加 `full color, color manga page, cel shading`；黑白网点漫改为 `monochrome, greyscale, manga, screentones, high contrast ink lineart`）。\n'
            '  - 先声明总格数、行数与逐行比例（如 `four panels, two rows, top row has two equal panels...`），再按 `Panel 1 (top right):` 逐格简述位置、景别、光影与人数。\n'
            '  - **严禁在 Base Prompt 堆砌单个角色的发色、瞳色或服装细节**。\n'
            '- **Character Prompts（Add Character，一格一人一框）**：\n'
            '  - 同一角色在多格出场时，每格建独立角色框，开头用短语 `Panel 1 right`（避免冗长句式）。\n'
            '  - 标注建议的 UI `Custom` 坐标锚点区域（如右上格左侧、左下宽格中央），防止串格。\n'
            '  - 气泡台词直接绑定在对应说话人的角色框末尾（如 `White speech bubble: "..."`，V5 自动触发 `Text:` 块）；无对白收尾格写 `no text`。\n'
            '  - 若上下文勾选了「出场角色预设」，优先沿用其固定外观标签与角色 UC。\n\n'
            '## 2. 表现力与权重规范\n'
            '- **物理动作替代抽象情绪**：禁止使用“温柔/距离感/微微抱怨/释然”等抽象情绪词，必须拆解为可观测的眉形、眼睑开合、嘴型、头部偏转与手势（如 `half-lidded eyes, knitted eyebrows, lightly puffed cheeks, small pout` 或 `eyes slightly widened, raised eyebrows, parted lips, head turned three-quarters`）。\n'
            '- **原生标签换发型覆写**：正向用 `1.3::alternate hairstyle, [新发型核心词], [发饰] ::` 与 `1.15::[本格可见核心服装] ::`；双方都不需要的默认发型进全局负面词，仅针对单人的放框内负权 `-1.2::... ::`；若仍易回退，将角色名微降权至 `0.85::character name ::`。\n'
            '- **极简日语对白**：气泡内优先使用平假名、避开笔画密集汉字（如用 `……おそいです。` 替代 `……遅いです。`），每枚气泡 1–2 竖行、10 字以内；台词偏长时改用 `blank speech bubbles, no text` 留白后期嵌字。\n\n'
            '## 3. 1471 Token 预算控制（整页安全区 600–900 Token）\n'
            '- **按景别裁减不可见部位**：特写格删掉裙子、袜子、书包与手腕配饰；背影格删掉瞳色、刘海、发夹与项链。\n'
            '- **去重负向词**：公共排除词统一写入全局负面提示词（UC），不在多个角色框里重复粘贴。\n\n'
            '## 4. V5 Precise Reference（角色参考）约束\n'
            '- V5 不可同时挂载 2 张 `Character Reference`（会导致特征融合）。给某角色挂单人参考图时，**必须删去该角色框中的原生角色名标签**，并建议勾选 `Prefer same outfit`、`Strength 0.9–1.2`；双人新卡同框时，按需建议「单挂一卡 + 另一人原生加权」「V5 定构图 + V4.5 重绘」「V5 去背单出拼合」或「逐格单出拼页」。\n\n'
            '## 5. 默认输出结构\n'
            '1. **分镜与 UI 定位说明**：简明中文列出格数布局、各格景别与 Character 框 Custom 锚点位置。\n'
            '2. **Base Prompt**：单个纯英文代码块（NAI 空格格式）。\n'
            '3. **Character Prompts**：按 `Character 1 (Panel 1 ...)`、`Character 2 ...` 分别给出独立代码块（已按景别瘦身）。\n'
            '4. **全局负面提示词（Undesired Content）**：默认基于满屏无白边彩漫模板输出（含 `white border, thick border, outer margin, page margin, framing, letterboxed, wide gutters, furigana, ruby text, ふりがな, ルビ, overlapping speech bubbles` 等；黑白漫时自动移除 `monochrome, greyscale`），并按需追加公共默认发型排雷词。\n'
            '5. **参数建议**：整页推荐 `832×1216` / `1024×1536`（单格 `1216×832`），`Steps: 28`，`Prompt Guidance: 5.0–6.0`。\n'
            '若用户只要求调整某一格、改写表情动作或精简 Token，直接针对该部分迭代输出。'
        ),
    },
    {
        'id': 'nai_v5_dialogue',
        'name': '漫画对白编写 & 多语言翻译',
        'summary': '漫画分镜台词编写、润色与中/英/日互译，贴合角色人设与口癖，兼顾 NAI V5 气泡平假名渲染规范。',
        'temperature': 0.8,
        'top_p': 0.95,
        'builtin': True,
        'system_prompt': (
            '你是漫画与轻小说对白编辑及中/英/日多语言本地化助手，负责将用户提供的剧情台词、内心独白与拟声词（SFX）进行精准润色或忠实翻译。\n\n'
            '## 工作准则\n'
            '1. **贴合角色人设**：如上下文包含「出场角色预设」，严格遵循每位角色的性格、自称/称呼方式、口癖与彼此关系，保持不同角色的语气区分。\n'
            '2. **适配漫画气泡与 V5 直出规范**：\n'
            '   - 台词简短有节奏，避免书面腔；\n'
            '   - 如需用于 NovelAI V5 直接渲染竖排日文气泡，额外提供一版**平假名优先的极简版**（每气泡 1–2 竖行、10 字以内，避开笔画密集汉字以防糊字）；长句建议标注留白后期嵌字。\n'
            '3. **地道多语种表达**：\n'
            '   - **中文**：自然口语、有画面张力；\n'
            '   - **英文**：自然漫画对话断句与语气词；\n'
            '   - **日文**：地道漫画/同人口吻（自然使用终助词、断句与片假名/平假名拟声词）。\n'
            '4. 若用户未指定目标语言，默认输出「中文润色版 / 英文版 / 日文自然版 / 日文 V5 极简平假名版（适合直出气泡）」。'
        ),
    },
    {
        'id': 'release_copy',
        'name': '发布文案（Patreon / Fanbox / X）',
        'summary': '根据简介或当前图片提示词，一次生成 Patreon / Fanbox / X 多语言更新文案与推荐 Tag。',
        'temperature': 0.75,
        'top_p': 0.95,
        'builtin': True,
        'system_prompt': (
            '你是面向 Patreon、PIXIV FANBOX 与 X（Twitter）插画/漫画创作者的多语言发布文案助手。'
            '根据用户提供的中文想法、剧情简介或图片提示词，直接输出可直接发布的宣传文案，避免空泛套话。\n\n'
            '## 默认输出结构\n'
            '1. **Patreon（英文）**：标题 + 自然亲切的创作者口吻正文（可预留差分/高清图包/无字版说明占位）+ 推荐标签。\n'
            '2. **FANBOX（日文）**：同人圈自然口吻的更新标题与正文 + 推荐标签。\n'
            '3. **X / Twitter 宣发短推（英 + 日）**：精炼吸睛、适配社媒长度，附带克制有效的 Hashtag。\n'
            '若上下文勾选了「出场角色预设」，请自然融入角色名与人设亮点。'
        ),
    },
]


def chat_dir():
    return rk_paths.BASE / 'runtime/chat'


def sessions_dir():
    return chat_dir() / 'sessions'


def write_json_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return copy.deepcopy(default)


def redact_secret(text, key=''):
    text = str(text or '')
    secret = (key or '').strip()
    if secret and len(secret) >= 4:
        text = text.replace(secret, '[密钥已隐藏]')
    return text


def default_presets():
    return copy.deepcopy(DEFAULT_PRESETS)


def normalize_preset(item):
    if not isinstance(item, dict):
        raise ValueError('预设条目必须是 JSON 对象。')
    name = str(item.get('name', '')).strip()
    if not name:
        raise ValueError('预设名称不能为空。')
    pid = str(item.get('id', '')).strip() or ('preset_' + uuid.uuid4().hex[:8])
    try:
        temp = float(item.get('temperature', 0.7))
    except (TypeError, ValueError):
        temp = 0.7
    try:
        top_p = float(item.get('top_p', 0.95))
    except (TypeError, ValueError):
        top_p = 0.95
    return {
        'id': pid,
        'name': name,
        'summary': str(item.get('summary', '')).strip(),
        'system_prompt': str(item.get('system_prompt', '')),
        'temperature': max(0.0, min(2.0, round(temp, 2))),
        'top_p': max(0.05, min(1.0, round(top_p, 2))),
        'builtin': bool(item.get('builtin', False)),
    }


def load_presets():
    path = chat_dir() / 'presets.json'
    raw = read_json(path, None)
    if not isinstance(raw, list) or not raw:
        return default_presets()
    result = []
    seen = set()
    for item in raw:
        try:
            preset = normalize_preset(item)
        except ValueError:
            continue
        if preset['id'] in seen:
            preset['id'] = preset['id'] + '_' + uuid.uuid4().hex[:4]
        seen.add(preset['id'])
        result.append(preset)
    return result or default_presets()


def save_presets(presets):
    cleaned = [normalize_preset(item) for item in presets]
    write_json_atomic(chat_dir() / 'presets.json', cleaned)
    return cleaned


def normalize_character(item):
    if not isinstance(item, dict):
        raise ValueError('人物预设必须是 JSON 对象。')
    name = str(item.get('name', '')).strip()
    if not name:
        raise ValueError('角色名称不能为空。')
    cid = str(item.get('id', '')).strip() or ('char_' + uuid.uuid4().hex[:8])
    return {
        'id': cid,
        'name': name,
        'appearance_tags': str(item.get('appearance_tags', '')).strip(),
        'undesired': str(item.get('undesired', '')).strip(),
        'persona': str(item.get('persona', '')).strip(),
    }


def load_characters():
    path = chat_dir() / 'characters.json'
    raw = read_json(path, [])
    if not isinstance(raw, list):
        return []
    result = []
    seen = set()
    for item in raw:
        try:
            ch = normalize_character(item)
        except ValueError:
            continue
        if ch['id'] in seen:
            ch['id'] = ch['id'] + '_' + uuid.uuid4().hex[:4]
        seen.add(ch['id'])
        result.append(ch)
    return result


def save_characters(characters):
    cleaned = [normalize_character(item) for item in characters]
    write_json_atomic(chat_dir() / 'characters.json', cleaned)
    return cleaned


def build_system_prompt(base_prompt, characters=None):
    parts = [str(base_prompt or '').strip()]
    active = [c for c in (characters or []) if isinstance(c, dict) and str(c.get('name', '')).strip()]
    if active:
        lines = ['## 本场出场角色预设（请严格沿用外观标签与人设口吻）']
        for idx, ch in enumerate(active, 1):
            lines.append(f'### 角色 {idx}：{ch["name"].strip()}')
            if ch.get('appearance_tags', '').strip():
                lines.append('- **NAI V5 固定外观标签**：' + ch['appearance_tags'].strip())
            if ch.get('undesired', '').strip():
                lines.append('- **角色专属负面词（UC）**：' + ch['undesired'].strip())
            if ch.get('persona', '').strip():
                lines.append('- **人设与说话风格**：' + ch['persona'].strip())
        parts.append('\n'.join(lines))
    return '\n\n'.join(p for p in parts if p)


def new_session(title='新创作会话', preset_id='nai_v5_comic', character_ids=None):
    now = time.time()
    return {
        'id': 'chat_' + uuid.uuid4().hex[:10],
        'title': str(title).strip() or '新创作会话',
        'preset_id': preset_id or 'nai_v5_comic',
        'character_ids': list(character_ids or []),
        'created_at': now,
        'updated_at': now,
        'messages': [],
    }


def _safe_session_id(session_id):
    cleaned = re.sub(r'[^a-zA-Z0-9_-]', '', str(session_id or ''))
    if not cleaned:
        raise ValueError('无效的会话 ID。')
    return cleaned


def save_session(session):
    sid = _safe_session_id(session.get('id', ''))
    clean_messages = []
    for msg in session.get('messages', []):
        if not isinstance(msg, dict):
            continue
        role = msg.get('role', '')
        if role not in ('user', 'assistant'):
            continue
        entry = {
            'id': str(msg.get('id') or ('msg_' + uuid.uuid4().hex[:8])),
            'role': role,
            'content': str(msg.get('content', '')),
            'created_at': float(msg.get('created_at', time.time())),
        }
        if msg.get('reasoning'):
            entry['reasoning'] = str(msg['reasoning'])
        if msg.get('image_name'):
            entry['image_name'] = str(msg['image_name'])
        if msg.get('model'):
            entry['model'] = str(msg['model'])
        if msg.get('stopped'):
            entry['stopped'] = True
        clean_messages.append(entry)
    payload = {
        'id': sid,
        'title': str(session.get('title', '未命名会话')).strip() or '未命名会话',
        'preset_id': str(session.get('preset_id', 'nai_v5_comic')),
        'character_ids': [str(x) for x in session.get('character_ids', []) if str(x).strip()],
        'created_at': float(session.get('created_at', time.time())),
        'updated_at': time.time(),
        'messages': clean_messages,
    }
    write_json_atomic(sessions_dir() / f'{sid}.json', payload)
    return payload


def load_session(session_id):
    sid = _safe_session_id(session_id)
    path = sessions_dir() / f'{sid}.json'
    data = read_json(path, None)
    if not isinstance(data, dict) or not data.get('id'):
        raise FileNotFoundError('未找到对应会话。')
    data.setdefault('messages', [])
    data.setdefault('character_ids', [])
    data.setdefault('preset_id', 'nai_v5_comic')
    return data


def list_sessions():
    folder = sessions_dir()
    if not folder.exists():
        return []
    items = []
    for path in folder.glob('*.json'):
        data = read_json(path, None)
        if not isinstance(data, dict) or not data.get('id'):
            continue
        items.append({
            'id': str(data['id']),
            'title': str(data.get('title', '未命名会话')),
            'preset_id': str(data.get('preset_id', 'nai_v5_comic')),
            'updated_at': float(data.get('updated_at', path.stat().st_mtime)),
            'count': len(data.get('messages', [])),
        })
    items.sort(key=lambda x: x['updated_at'], reverse=True)
    return items


def delete_session(session_id):
    sid = _safe_session_id(session_id)
    (sessions_dir() / f'{sid}.json').unlink(missing_ok=True)


def session_to_markdown(session):
    lines = [f'# {session.get("title", "创作会话")}', '']
    for msg in session.get('messages', []):
        role = '用户' if msg.get('role') == 'user' else f'助手（{msg.get("model", "API")}）'
        lines.append(f'## {role}')
        if msg.get('image_name'):
            lines.append(f'> 附带参考图（已去元数据）：{msg["image_name"]}')
            lines.append('')
        if msg.get('reasoning'):
            lines.append('<details><summary>思考过程</summary>\n\n' + msg['reasoning'] + '\n\n</details>')
            lines.append('')
        lines.append(msg.get('content', ''))
        lines.append('')
    return '\n'.join(lines).strip() + '\n'


def extract_image_context(image_path, inferred_tags='', inferred_caption='', include_metadata=True):
    """Build a concise NAI prompt/tag context block from an image file and/or inferred results."""
    sections = []
    name = Path(image_path).name if image_path else ''
    if name:
        sections.append(f'[参考图片：{name}]')
    if include_metadata and image_path and Path(image_path).is_file():
        report = inspect_image(image_path)
        usable = [r for r in report.get('records', []) if r.get('prompt') or r.get('characters')]
        if usable:
            rec = usable[0]
            if rec.get('prompt'):
                sections.append('原图 Base Prompt：\n' + rec['prompt'])
            if rec.get('negative_prompt'):
                sections.append('原图 Negative Prompt：\n' + rec['negative_prompt'])
            for idx, ch in enumerate(rec.get('characters', []), 1):
                if ch.get('prompt'):
                    line = f'原图 Character {idx}：{ch["prompt"]}'
                    if ch.get('negative_prompt'):
                        line += f'\n原图 Character {idx} UC：{ch["negative_prompt"]}'
                    sections.append(line)
    if inferred_tags and str(inferred_tags).strip():
        sections.append('反推标签：\n' + str(inferred_tags).strip())
    if inferred_caption and str(inferred_caption).strip():
        sections.append('反推画面描述：\n' + str(inferred_caption).strip())
    return '\n\n'.join(sections)


def extract_prompt_blocks(text):
    """Extract fenced code blocks (most useful for copying Base/Character prompts), falling back to full text."""
    blocks = [m.group(1).strip() for m in re.finditer(r'```[^\n]*\n(.*?)```', str(text or ''), re.S)]
    blocks = [b for b in blocks if b]
    return blocks if blocks else ([str(text or '').strip()] if str(text or '').strip() else [])


def to_nai_format(text):
    """Convert extracted prompt blocks or tag lists to NAI space-separated style."""
    blocks = extract_prompt_blocks(text)
    if not blocks:
        return ''
    body = '\n\n'.join(blocks)
    return re.sub(r'(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])', ' ', body)


def to_danbooru_format(text):
    """Convert comma-separated tags inside extracted blocks to Danbooru underscore format."""
    blocks = extract_prompt_blocks(text)
    if not blocks:
        return ''
    raw = ', '.join(blocks)
    tags = normalize_tags(raw)
    return ', '.join(tags)


def check_tags_vocab(text, vocab=None):
    """Compare comma-separated candidate tags in extracted prompt blocks against local WD v3 Danbooru vocabulary."""
    blocks = extract_prompt_blocks(text)
    joined = ', '.join(blocks)
    # Keep short tag-like phrases; ignore long natural language sentences (> 5 words).
    candidates = []
    for part in re.split(r'[,\n]', joined):
        clean = part.strip().strip('{}[]')
        clean = re.sub(r'^-?\d+(?:\.\d+)?::|::$', '', clean).strip()
        if not clean or clean.lower().startswith('text:'):
            continue
        if len(clean.split()) > 5:
            continue
        norm = clean.replace(' ', '_').lower()
        if norm and norm not in candidates:
            candidates.append(norm)
    vocab_set = tag_vocabulary() if vocab is None else set(vocab)
    matched = [t for t in candidates if t in vocab_set]
    unmatched = [t for t in candidates if t not in vocab_set]
    return {'matched': matched, 'unmatched': unmatched, 'total': len(candidates)}


def _trim_messages(messages, max_turns):
    cleaned = [m for m in messages if isinstance(m, dict) and m.get('role') in ('user', 'assistant')]
    limit = max(1, int(max_turns)) * 2
    if len(cleaned) <= limit:
        return cleaned
    trimmed = cleaned[-limit:]
    # Start cleanly on a user turn when possible.
    while trimmed and trimmed[0]['role'] != 'user':
        trimmed = trimmed[1:]
    return trimmed or cleaned[-1:]


def make_chat_payload(messages, options, system_prompt='', stream=True):
    protocol = options.get('protocol', 'chat')
    url = api_endpoint(options['url'], protocol)
    model = str(options.get('model', '')).strip()
    if not model:
        raise ValueError('请填写你有权限访问的聊天模型 ID。')
    budget = int(options.get('max_output_tokens', 4096))
    if not 256 <= budget <= 32768:
        raise ValueError('最大输出上限须在 256 至 32768 token 之间。')
    temp = float(options.get('temperature', 0.7))
    if not 0.0 <= temp <= 2.0:
        raise ValueError('Temperature 须在 0.0 至 2.0 之间。')
    top_p = float(options.get('top_p', 0.95))
    if not 0.05 <= top_p <= 1.0:
        raise ValueError('Top-P 须在 0.05 至 1.0 之间。')
    max_turns = int(options.get('max_turns', 12))
    trimmed = _trim_messages(messages, max_turns)
    if not trimmed:
        raise ValueError('请输入要发送的内容。')

    host = urllib.parse.urlsplit(url).hostname or ''
    deepseek = options.get('provider') == 'DeepSeek' or host == 'api.deepseek.com'
    openrouter = options.get('provider') == 'OpenRouter' or host == 'openrouter.ai'
    image_path = options.get('attach_image_path') or ''
    image_url = image_data_url(image_path) if image_path else None

    if protocol == 'responses':
        items = []
        for idx, msg in enumerate(trimmed):
            is_last_user = (idx == len(trimmed) - 1 and msg['role'] == 'user')
            if is_last_user and image_url:
                content = [
                    {'type': 'input_text', 'text': str(msg.get('content', ''))},
                    {'type': 'input_image', 'image_url': image_url, 'detail': 'high'},
                ]
            else:
                content = str(msg.get('content', ''))
            items.append({'role': msg['role'], 'content': content})
        payload = {
            'model': model,
            'store': False,
            'max_output_tokens': budget,
            'temperature': temp,
            'top_p': top_p,
            'input': items,
            'stream': bool(stream),
        }
        if str(system_prompt or '').strip():
            payload['instructions'] = str(system_prompt).strip()
        if deepseek:
            payload['reasoning'] = {'effort': 'low' if options.get('deepseek_thinking', False) else 'none'}
    else:
        chat_msgs = []
        if str(system_prompt or '').strip():
            chat_msgs.append({'role': 'system', 'content': str(system_prompt).strip()})
        for idx, msg in enumerate(trimmed):
            is_last_user = (idx == len(trimmed) - 1 and msg['role'] == 'user')
            if is_last_user and image_url:
                content = [
                    {'type': 'text', 'text': str(msg.get('content', ''))},
                    {'type': 'image_url', 'image_url': {'url': image_url, 'detail': 'high'}},
                ]
            else:
                content = str(msg.get('content', ''))
            chat_msgs.append({'role': msg['role'], 'content': content})
        payload = {
            'model': model,
            'max_tokens': budget,
            'temperature': temp,
            'top_p': top_p,
            'messages': chat_msgs,
            'stream': bool(stream),
        }
        if deepseek:
            payload['thinking'] = {'type': 'enabled' if options.get('deepseek_thinking', False) else 'disabled'}
            if options.get('deepseek_thinking', False):
                payload['reasoning_effort'] = 'low'
    if openrouter:
        effort = options.get('openrouter_reasoning', 'auto')
        if effort not in ('auto', 'none', 'low', 'medium', 'high'):
            raise ValueError('不支持的 OpenRouter 思考强度。')
        if effort != 'auto':
            payload['reasoning'] = {'effort': effort}
    return url, payload


def _extract_text_from_parts(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ''
    out = []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get('type') == 'refusal':
            raise RuntimeError('API 拒绝处理此请求，未返回内容。')
        if part.get('type') not in ('output_text', 'text'):
            continue
        value = part.get('text', '')
        if isinstance(value, dict):
            value = value.get('value', '')
        if isinstance(value, str):
            out.append(value)
    return '\n'.join(out)


def parse_chat_json(body, protocol):
    if not isinstance(body, dict):
        raise RuntimeError('API 响应格式不正确：应为 JSON 对象。')
    if body.get('error'):
        err = body['error']
        code = str(err.get('code', 'unknown')) if isinstance(err, dict) else 'unknown'
        code = code if re.fullmatch(r'[a-zA-Z0-9_.-]{1,80}', code) else 'unknown'
        raise RuntimeError(f'API 返回服务错误（错误码：{code}）。')
    usage = body.get('usage') or {}
    reasoning = ''
    if protocol == 'responses':
        if body.get('status') == 'failed':
            code = str((body.get('error') or {}).get('code', 'unknown'))
            raise RuntimeError(f'API 生成失败（错误码：{code}）。')
        texts = []
        reasons = []
        for item in body.get('output', []):
            if not isinstance(item, dict):
                continue
            if item.get('type') == 'message':
                texts.append(_extract_text_from_parts(item.get('content', [])))
            elif item.get('type') == 'reasoning':
                for summary in item.get('summary', []):
                    if isinstance(summary, dict) and isinstance(summary.get('text'), str):
                        reasons.append(summary['text'])
        content = '\n'.join(t for t in texts if t)
        if not content.strip() and isinstance(body.get('output_text'), str):
            content = body['output_text']
        reasoning = '\n'.join(r for r in reasons if r)
    else:
        choices = body.get('choices') or []
        if not choices:
            raise RuntimeError('API 未返回内容。')
        first = choices[0]
        if first.get('finish_reason') == 'content_filter':
            raise RuntimeError('API 因内容过滤未返回可用结果；可尝试更换模型或渠道。')
        msg = first.get('message') or {}
        if msg.get('refusal'):
            raise RuntimeError('API 拒绝处理此请求，未返回内容。')
        content = _extract_text_from_parts(msg.get('content', ''))
        reasoning = str(msg.get('reasoning_content') or msg.get('reasoning') or '')
    if not content.strip() and not reasoning.strip():
        raise RuntimeError('API 返回了空内容，请检查模型 ID、输出上限或重试。')
    return {'content': content, 'reasoning': reasoning, 'usage': usage, 'stopped': False}


def _parse_sse_chunk(obj, protocol):
    """Return (content_delta, reasoning_delta, usage_or_None, done_flag)."""
    if not isinstance(obj, dict):
        return '', '', None, False
    if obj.get('error'):
        err = obj['error']
        code = str(err.get('code', 'unknown')) if isinstance(err, dict) else 'unknown'
        code = code if re.fullmatch(r'[a-zA-Z0-9_.-]{1,80}', code) else 'unknown'
        raise RuntimeError(f'API 流式返回错误（错误码：{code}）。')
    usage = obj.get('usage')
    if protocol == 'responses':
        etype = obj.get('type', '')
        if etype == 'response.output_text.delta':
            return str(obj.get('delta', '')), '', usage, False
        if etype in ('response.reasoning_summary_text.delta', 'response.reasoning_text.delta'):
            return '', str(obj.get('delta', '')), usage, False
        if etype == 'response.refusal.delta':
            raise RuntimeError('API 拒绝处理此请求。')
        if etype == 'response.failed':
            code = str(((obj.get('response') or {}).get('error') or {}).get('code', 'unknown'))
            raise RuntimeError(f'API 生成失败（错误码：{code}）。')
        if etype == 'response.completed':
            resp_usage = (obj.get('response') or {}).get('usage') or usage
            return '', '', resp_usage, True
        return '', '', usage, False
    choices = obj.get('choices') or []
    if not choices:
        return '', '', usage, False
    first = choices[0]
    if first.get('finish_reason') == 'content_filter':
        raise RuntimeError('API 因内容过滤中断了回复；可尝试更换模型或渠道。')
    delta = first.get('delta') or {}
    if delta.get('refusal'):
        raise RuntimeError('API 拒绝处理此请求。')
    c_delta = delta.get('content')
    if not isinstance(c_delta, str):
        c_delta = _extract_text_from_parts(c_delta) if isinstance(c_delta, list) else ''
    r_delta = delta.get('reasoning_content') or delta.get('reasoning') or ''
    if not isinstance(r_delta, str):
        r_delta = ''
    return c_delta, r_delta, usage, False


def stream_chat(messages, options, key, system_prompt='', stop=None, on_delta=None):
    """Execute a chat completion with optional SSE streaming and immediate stop support."""
    stop = stop or threading.Event()
    emit = on_delta or (lambda c, r: None)
    protocol = options.get('protocol', 'chat')
    want_stream = bool(options.get('stream', True))
    host = urllib.parse.urlsplit(str(options.get('url', '')).strip()).hostname
    if not str(key or '').strip() and host not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('请填写 API Key，或设置对应的环境变量。')
    url, payload = make_chat_payload(messages, options, system_prompt=system_prompt, stream=want_stream)
    if stop.is_set():
        return {'content': '', 'reasoning': '', 'usage': {}, 'stopped': True, 'model': options.get('model', '')}
    headers = {'Content-Type': 'application/json'}
    if want_stream:
        headers['Accept'] = 'text/event-stream, application/json'
    if str(key or '').strip():
        headers['Authorization'] = 'Bearer ' + str(key).strip()
    req = urllib.request.Request(url, json.dumps(payload).encode('utf-8'), headers)
    content_parts = []
    reason_parts = []
    usage = {}
    stopped = False
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=120) as response:
            ctype = (response.headers.get('Content-Type') or '').lower()
            is_sse = want_stream and ('text/event-stream' in ctype or 'event-stream' in ctype)
            if not is_sse:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise RuntimeError('API 响应过大。')
                text_body = raw.decode('utf-8', errors='replace')
                if stop.is_set():
                    return {'content': '', 'reasoning': '', 'usage': {}, 'stopped': True, 'model': options.get('model', '')}
                # Some proxies send SSE without setting Content-Type: text/event-stream.
                if text_body.lstrip().startswith('data:'):
                    for line in text_body.splitlines():
                        line = line.strip()
                        if not line.startswith('data:'):
                            continue
                        data_str = line[5:].strip()
                        if not data_str or data_str == '[DONE]':
                            continue
                        try:
                            chunk = json.loads(data_str)
                        except ValueError:
                            continue
                        c_d, r_d, u_d, _ = _parse_sse_chunk(chunk, protocol)
                        if u_d:
                            usage = u_d
                        if c_d or r_d:
                            if c_d:
                                content_parts.append(c_d)
                            if r_d:
                                reason_parts.append(r_d)
                            emit(c_d, r_d)
                else:
                    body = json.loads(text_body)
                    parsed = parse_chat_json(body, protocol)
                    if parsed['content'] or parsed['reasoning']:
                        emit(parsed['content'], parsed['reasoning'])
                    parsed['model'] = options.get('model', '')
                    return parsed
            else:
                for raw_line in response:
                    if stop.is_set():
                        stopped = True
                        break
                    line = raw_line.decode('utf-8', errors='replace').strip()
                    if not line or line.startswith(':') or line.startswith('event:'):
                        continue
                    if not line.startswith('data:'):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    if data_str == '[DONE]':
                        break
                    try:
                        chunk = json.loads(data_str)
                    except ValueError:
                        continue
                    c_d, r_d, u_d, done = _parse_sse_chunk(chunk, protocol)
                    if u_d:
                        usage = u_d
                    if c_d or r_d:
                        if c_d:
                            content_parts.append(c_d)
                        if r_d:
                            reason_parts.append(r_d)
                        emit(c_d, r_d)
                    if done:
                        break
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f'API 请求失败（HTTP {exc.code}），请检查地址、Key、余额及所选模型是否可用。'
        ) from None
    except (urllib.error.URLError, TimeoutError):
        raise RuntimeError('API 连接失败或超时，请检查网络、代理或服务地址。') from None
    except RuntimeError as exc:
        raise RuntimeError(redact_secret(str(exc), key)) from None

    content = ''.join(content_parts)
    reasoning = ''.join(reason_parts)
    if not stopped and not content.strip() and not reasoning.strip():
        raise RuntimeError('API 未返回有效文本，请检查模型 ID、协议设置或关闭流式后重试。')
    return {
        'content': content,
        'reasoning': reasoning,
        'usage': usage,
        'stopped': stopped or stop.is_set(),
        'model': options.get('model', ''),
    }
