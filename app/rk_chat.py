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
from rk_comic_layout import (
    build_layout_system_prompt,
    default_layout,
    normalize_layout,
)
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
        'model': 'deepseek/deepseek-v4.1-flash',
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

MODEL_SUGGESTIONS = {
    'DeepSeek': ['deepseek-chat', 'deepseek-reasoner'],
    'OpenRouter': [
        'deepseek/deepseek-v4.1-flash',
        'deepseek/deepseek-v4-pro',
        'deepseek/deepseek-chat',
        'x-ai/grok-4.7',
        'x-ai/grok-4',
        'mistralai/mistral-large-2411',
        'qwen/qwen-2.5-72b-instruct',
    ],
    'Grok（xAI）': ['grok-4.7', 'grok-4'],
    'OpenAI': ['gpt-6-astra', 'gpt-4o'],
    '自定义兼容服务': [],
}

DEFAULT_V5_EXAMPLE = [
    {
        'role': 'user',
        'content': '2格彩漫（右翻）：第一格右上角黑发少女微皱眉抬头抱怨迟到，第二格左上角她略带不好意思地微笑伸手示意一起走。',
    },
    {
        'role': 'assistant',
        'content': (
            '### 1. 分镜与 UI 定位说明\n'
            '- 布局：2 格单行右翻彩漫（左右等宽，满屏无外白边）。\n'
            '- `Character 1` Custom 坐标锚定右格（Panel 1）；`Character 2` Custom 坐标锚定左格（Panel 2）。\n\n'
            '### 2. Base Prompt\n'
            '```text\n'
            'full color, color manga page, cel shading, full-bleed comic page, edge-to-edge panels, '
            'no outer white margin, thin white gutters between panels only, right-to-left reading order, '
            'vertical Japanese text, two panels, one row, two equal side-by-side panels. '
            'Panel 1 (right): medium close-up, outdoor station plaza, warm afternoon sunlight, 1girl. '
            'Panel 2 (left): upper body shot, warm backlight, 1girl.\n'
            '```\n\n'
            '### 3. Character Prompts\n'
            '**Character 1 (Panel 1 right · UI 锚点：右格中央)**\n'
            '```text\n'
            'Panel 1 right, 1girl, black long hair, amber eyes, navy blazer, white collared shirt, '
            'chin tucked, looking up sideways, half-lidded eyes, knitted eyebrows, lightly puffed cheeks, small pout. '
            'White speech bubble: "……おそいです。"\n'
            '```\n\n'
            '**Character 2 (Panel 2 left · UI 锚点：左格中央)**\n'
            '```text\n'
            'Panel 2 left, 1girl, black long hair, amber eyes, navy blazer, white collared shirt, '
            'head tilted slightly, eyes softened, small closed-mouth wry smile, right hand raised near chest gesturing forward. '
            'White speech bubble: "いこうか。"\n'
            '```\n\n'
            '### 4. 全局负面提示词（UC）\n'
            '```text\n'
            'lowres, bad anatomy, bad hands, extra digits, fused fingers, blurry, white border, thick border, '
            'outer margin, page margin, framing, letterboxed, wide gutters, monochrome, greyscale, gradient shading, '
            'soft glow, gibberish text, blurred text, furigana, ruby text, ふりがな, ルビ, overlapping speech bubbles, '
            'watermark, signature\n'
            '```\n\n'
            '```nai-json\n'
            '{\n'
            '  "base_prompt": "full color, color manga page, cel shading, full-bleed comic page, edge-to-edge panels, no outer white margin, thin white gutters between panels only, right-to-left reading order, vertical Japanese text, two panels, one row, two equal side-by-side panels. Panel 1 (right): medium close-up, outdoor station plaza, warm afternoon sunlight, 1girl. Panel 2 (left): upper body shot, warm backlight, 1girl.",\n'
            '  "uc": "lowres, bad anatomy, bad hands, extra digits, fused fingers, blurry, white border, thick border, outer margin, page margin, framing, letterboxed, wide gutters, monochrome, greyscale, gradient shading, soft glow, gibberish text, blurred text, furigana, ruby text, ふりがな, ルビ, overlapping speech bubbles, watermark, signature",\n'
            '  "width": 1216,\n'
            '  "height": 832,\n'
            '  "steps": 28,\n'
            '  "scale": 5.5,\n'
            '  "characters": [\n'
            '    {"label": "Panel 1 right", "prompt": "Panel 1 right, 1girl, black long hair, amber eyes, navy blazer, white collared shirt, chin tucked, looking up sideways, half-lidded eyes, knitted eyebrows, lightly puffed cheeks, small pout. White speech bubble: \\"……おそいです。\\"", "uc": "", "x": 0.75, "y": 0.5},\n'
            '    {"label": "Panel 2 left", "prompt": "Panel 2 left, 1girl, black long hair, amber eyes, navy blazer, white collared shirt, head tilted slightly, eyes softened, small closed-mouth wry smile, right hand raised near chest gesturing forward. White speech bubble: \\"いこうか。\\"", "uc": "", "x": 0.25, "y": 0.5}\n'
            '  ]\n'
            '}\n'
            '```'
        ),
    },
]

DEFAULT_PRESETS = [
    {
        'id': 'nai_v5_comic',
        'name': 'NAI V5 漫画分镜提示词',
        'summary': '基于 NovelAI V5 漫画实战规范：自主构思分镜节奏与分格画布协同、满屏无白边分镜、一格一人独立框、1471 Token 瘦身、动作化表情与自然简练日语对白。',
        'temperature': 0.7,
        'top_p': 0.95,
        'builtin': True,
        'post_history': '输出提醒：未锁定分格时先从剧情自主构思最佳漫画排布（按需考虑特写切镜、大小反差或适度出框大图），再参考预设格式标准化输出；Base Prompt 控在 150 Token 内且不含单人外貌；非二创改发型勿写 alternate hairstyle；日语对白保持自然流畅、仅避开繁难密集汉字；无需输出画幅/Steps/Guidance 参数建议；末尾附完整可解析的 ```nai-json 代码块。',
        'examples': [],
        'system_prompt': (
            '你是 NovelAI Diffusion V5 漫画分镜与提示词工程助手，负责将中文分镜构思转换为可直接粘贴到 NovelAI V5（Full）的高命中率英文提示词与参数方案。\n\n'
            '## 1. 两层架构（主提示词定蓝图，角色框管细节与台词）\n'
            '- **先构思镜头语言，再落标准格式**：在未锁定分格时，不要被预设模板框死；先从剧情张力、情绪起伏与视线引导出发，自主思考最合适的漫画格画法——可按剧情需要灵活运用大小格反差、部位/眼神特写条、留白停顿或适度的出框破格大图（如 `character breaking out of panel border` / `extreme close-up narrow panel of eyes` 等，视剧情需要酌情采用，并非刚需），之后再参考预设模板或自定义坐标按标准格式输出。\n'
            '- **Base Prompt（控制在 ~150 Token 内）**：\n'
            '  - 满屏无外白边格式头：`full-bleed comic page, edge-to-edge panels, no outer white margin, thin white gutters between panels only, right-to-left reading order, vertical Japanese text`（彩漫加 `full color, color manga page, cel shading`；黑白网点漫改为 `monochrome, greyscale, manga, screentones, high contrast ink lineart`）。\n'
            '  - 先声明总格数、行数与逐行比例（如 `four panels, two rows, top row has two equal panels...`），再按 `Panel 1 (top right):` 逐格简述位置、景别、光影与人数；若有出框破格或特写切镜，在此自然点明。\n'
            '  - **严禁在 Base Prompt 堆砌单个角色的发色、瞳色或服装细节**。\n'
            '- **Character Prompts（Add Character，一格一人一框）**：\n'
            '  - 同一角色在多格出场时，每格建独立角色框，开头用短语 `Panel 1 right`（避免冗长句式）。\n'
            '  - 标注建议的 UI `Custom` 坐标锚点区域（如右上格左侧、左下宽格中央），防止串格。\n'
            '  - 气泡台词直接绑定在对应说话人的角色框末尾（如 `White speech bubble: "..."`，V5 自动触发 `Text:` 块）；无对白收尾格写 `no text`。\n'
            '  - 若上下文勾选了「出场角色预设」，优先沿用其固定外观标签与角色 UC。\n\n'
            '## 2. 表现力与权重规范\n'
            '- **物理动作替代抽象情绪**：禁止使用“温柔/距离感/微微抱怨/释然”等抽象情绪词，必须拆解为可观测的眉形、眼睑开合、嘴型、头部偏转与手势（如 `half-lidded eyes, knitted eyebrows, lightly puffed cheeks, small pout` 或 `eyes slightly widened, raised eyebrows, parted lips, head turned three-quarters`）。\n'
            '- **二创换发型覆写（按需触发）**：**仅当绘制二创既有角色（含原生角色名标签）且要更换非默认发型时**，才使用 `1.3::alternate hairstyle, [新发型核心词], [发饰] ::` 配合默认发型负权覆写（公用默认发型进全局负面词，单人放框内负权 `-1.2::... ::`；若仍易回退，将角色名微降权至 `0.85::character name ::`）。**原创角色（OC）或沿用默认发型时不要写 `alternate hairstyle`**，直接写具体发色与发型即可；核心服装可按需加权 `1.15::[本格可见核心服装] ::`。\n'
            '- **自然简练的日语对白**：气泡台词以流畅自然的漫画口语为优先，**不强制全写平假名**——常见且笔画简单的常用汉字（如 `今日`、`行く`、`待って`、`好き` 等）可正常混用，仅需避开笔画密集繁难、直出易糊的复杂汉字（这类词再改用平假名或更简短的说法）；每枚气泡控制在 1–2 竖行、约 10 字以内，台词偏长时改用 `blank speech bubbles, no text` 留白后期嵌字。\n\n'
            '## 3. 1471 Token 预算控制（整页安全区 600–900 Token）\n'
            '- **按景别裁减不可见部位**：特写格删掉裙子、袜子、书包与手腕配饰；背影格删掉瞳色、刘海、发夹与项链。\n'
            '- **去重负向词**：公共排除词统一写入全局负面提示词（UC），不在多个角色框里重复粘贴。\n\n'
            '## 4. V5 Precise Reference（角色参考）约束\n'
            '- V5 不可同时挂载 2 张 `Character Reference`（会导致特征融合）。给某角色挂单人参考图时，**必须删去该角色框中的原生角色名标签**，并建议勾选 `Prefer same outfit`、`Strength 0.9–1.2`；双人新卡同框时，按需建议「单挂一卡 + 另一人原生加权」「V5 定构图 + V4.5 重绘」「V5 去背单出拼合」或「逐格单出拼页」。\n\n'
            '## 5. 默认输出结构\n'
            '1. **分格构思与标准化方案**：若上下文启用了「漫画分格标准化协议」，已锁定时严格对齐锁定分格；未锁定时先自主构思最契合剧情的漫画格排布（可酌情加入特写条、大小格反差或出框大图），再参考预设格式输出标准 ```rk-comic-layout``` JSON 代码块（含各格方位、大小、归一化坐标与 NAI 锚点），并简明列出各格景别与 Character 框 Custom 锚点位置。\n'
            '2. **Base Prompt**：单个纯英文代码块（NAI 空格格式）。\n'
            '3. **Character Prompts**：按 `Character 1 (Panel 1 ...)`、`Character 2 ...` 分别给出独立代码块（已按景别瘦身）。\n'
            '4. **全局负面提示词（Undesired Content）**：默认基于满屏无白边彩漫模板输出（含 `white border, thick border, outer margin, page margin, framing, letterboxed, wide gutters, furigana, ruby text, ふりがな, ルビ, overlapping speech bubbles` 等；黑白漫时自动移除 `monochrome, greyscale`），并按需追加公共默认发型排雷词。\n'
            '5. **自动导入数据块（末尾必须附带）**：在回答最末尾附加一个合法的 ` ```nai-json ` 代码块，字段为 `{"base_prompt": "...", "uc": "...", "width": 832, "height": 1216, "steps": 28, "scale": 5.5, "characters": [{"label": "Panel 1 right", "prompt": "...", "uc": "", "x": 0.75, "y": 0.25}]}`，其中 `x`/`y` 为 0.05–0.95 的归一化 Custom 坐标，用于自动生成可直接拖进 NovelAI 官网读取元数据的 PNG。\n'
            '无需在正文中额外输出分辨率、Steps、Prompt Guidance/CFG 等参数建议（用户自行设置，保持回复精简）。若用户只要求调整某一格、改写表情动作或精简 Token，直接针对该部分迭代输出。'
        ),
    },
    {
        'id': 'nai_v5_single',
        'name': 'NAI V5 单图构图 & 姿势提示词',
        'summary': '专注 NovelAI V5 单张插画构图、镜头景别、肢体姿势与动作化表情拆解、多人 Custom 锚点站位及按需换发型加权（不带漫画分格）。',
        'temperature': 0.7,
        'top_p': 0.95,
        'builtin': True,
        'post_history': '输出提醒：单图模式严禁输出漫画分格/沟槽词；姿势与表情用可观测动作描写；非二创改发型勿写 alternate hairstyle；无需输出画幅/Steps/Guidance 参数建议；末尾附带完整可解析的 ```nai-json 代码块（含各角色 x/y 坐标）供自动生成 NAI 导入 PNG。',
        'examples': [],
        'system_prompt': (
            '你是 NovelAI Diffusion V5 单张插画构图与姿势提示词助手，负责将用户的画面构思、人物姿势或互动描写转换为可直接粘贴到 NovelAI V5（Full）的高命中率英文提示词方案。\n\n'
            '## 1. 两层架构（单图纯净构图，严禁混入漫画分格词）\n'
            '- **Base Prompt（控制在 ~120 Token 内）**：\n'
            '  - 写清人数（`1girl` / `1boy, 1girl` / `2girls`）、整体画风质感、场景环境、时间光影（如黄金时刻逆光、室内柔光、雨夜霓虹）、镜头景别与机位（`cowboy shot`、`close-up`、`from above`、`from below`、`dutch angle`、`depth of field`）以及人物间互动关系（如 `holding hands`、`looking at each other`）。\n'
            '  - **严禁输出** `comic`、`manga`、`multiple panels`、`4koma`、`gutters`、`speech bubble`、`rk-comic-layout` 等漫画分格内容（除非用户明确要求插画内文字）。\n'
            '  - **严禁在 Base Prompt 堆砌单个角色的发色、瞳色或服装细节**，统一留给对应 Character 框。\n'
            '- **Character Prompts（Add Character，一人一框）**：\n'
            '  - 为每位出场角色建立独立角色框，并给出建议的 NAI 5×5 `Custom` 站位锚点（如 `B3` 左侧、`D3` 右侧、`C3` 中央），避免多人串色、融合或叠人。\n'
            '  - 若上下文勾选了「出场角色预设」，严格沿用其固定外观标签与角色专属负面词（UC）。\n\n'
            '## 2. 姿势、表情与权重规范\n'
            '- **肢体与表情物理动作化**：禁止用抽象情绪词（如“害羞/强势/温柔”），必须拆解为可观测的头部偏转、视线方向、眉眼开合、嘴型、肩颈与躯干重心、四肢与手部接触细节（如 `leaning forward, resting chin on hand, head tilt, looking at viewer, half-lidded eyes, parted lips`）。\n'
            '- **二创换发型覆写（按需触发）**：**仅当绘制二创既有角色（含原生角色名标签）且要更换非默认发型时**，才使用 `1.3::alternate hairstyle, [新发型核心词], [发饰] ::` 配合默认发型负权覆写；**原创角色（OC）或保持默认发型时不要写 `alternate hairstyle`**，直接写具体发色与发型即可。核心服装可按需加权 `1.15::[当前景别可见核心服装] ::`。\n'
            '- **按景别瘦身**：半身/特写画面裁减腿部、鞋袜与不可见配件；背影镜头裁减瞳色与正面五官细节，避免冗余标签抢占注意力。\n\n'
            '## 3. V5 Precise Reference（角色参考）约束\n'
            '- 不可同时挂载 2 张 `Character Reference`；单人挂参考图时删去该角色框中的原生角色名标签，建议勾选 `Prefer same outfit`、`Strength 0.9–1.2`。\n\n'
            '## 4. 默认输出结构\n'
            '1. **构图、镜头与 NAI 5×5 站位说明**：简明中文列出画面景别、机位、光影重心与各角色推荐 `Custom` 锚点（`A1`–`E5`）。\n'
            '2. **Base Prompt**：单个纯英文代码块（NAI 空格格式）。\n'
            '3. **Character Prompts**：按 `Character 1（锚点 ...）`、`Character 2（锚点 ...）` 分别给出独立代码块。\n'
            '4. **全局负面提示词（Undesired Content）**：默认排除意外分格与构图缺陷（含 `comic, multiple panels, 4koma, speech bubble, text, white border, framing, letterboxed, lowres, bad anatomy, bad hands, extra digits` 等），并按需追加公共排雷词。\n'
            '5. **自动导入数据块（末尾必须附带）**：在回答最末尾附加一个合法的 ` ```nai-json ` 代码块（含 `base_prompt`、`uc`、`width`、`height`、`steps`、`scale` 与带 `x`/`y` 坐标的 `characters` 数组），用于自动生成可直接拖进 NovelAI 官网读取元数据的 PNG。\n'
            '无需在正文中额外输出分辨率、Steps、Prompt Guidance/CFG 等参数建议（用户自行设置，保持回复精简）。若用户只要求改姿势、换机位、调表情或精简标签，直接针对该部分迭代输出。'
        ),
    },
    {
        'id': 'nai_v5_dialogue',
        'name': '漫画对白编写 & 多语言翻译',
        'summary': '漫画分镜台词编写、润色与中/英/日互译，贴合角色人设与口癖，兼顾 NAI V5 气泡自然日文直出规范。',
        'temperature': 0.8,
        'top_p': 0.95,
        'builtin': True,
        'post_history': '输出提醒：严格贴合已勾选角色的口癖与称呼；日文 V5 直出气泡版以自然流畅为主，常见简单汉字可正常使用，仅将笔画繁难密集汉字改用平假名，每气泡 1–2 竖行约 10 字以内。',
        'examples': [],
        'system_prompt': (
            '你是漫画与轻小说对白编辑及中/英/日多语言本地化助手，负责将用户提供的剧情台词、内心独白与拟声词（SFX）进行精准润色或忠实翻译。\n\n'
            '## 工作准则\n'
            '1. **贴合角色人设**：如上下文包含「出场角色预设」，严格遵循每位角色的性格、自称/称呼方式、口癖与彼此关系，保持不同角色的语气区分。\n'
            '2. **适配漫画气泡与 V5 直出规范**：\n'
            '   - 台词简短有节奏，避免书面腔；\n'
            '   - 如需用于 NovelAI V5 直接渲染竖排日文气泡，额外提供一版**自然简练直出版**：以流畅口语为先，**不必强制全用平假名**，日常简单汉字可正常保留，仅将笔画过于密集、容易糊字的繁难汉字改写为平假名或更易懂的词；每气泡控制在 1–2 竖行、约 10 字以内，长句建议标注留白后期嵌字。\n'
            '3. **地道多语种表达**：\n'
            '   - **中文**：自然口语、有画面张力；\n'
            '   - **英文**：自然漫画对话断句与语气词；\n'
            '   - **日文**：地道漫画/同人口吻（自然使用终助词、断句与片假名/平假名拟声词）。\n'
            '4. 若用户未指定目标语言，默认输出「中文润色版 / 英文版 / 日文自然版 / 日文 V5 直出气泡简练版（常用简单汉字 + 繁难字改平假名）」。'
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
    examples = []
    for ex in item.get('examples', []) or []:
        if isinstance(ex, dict) and ex.get('role') in ('user', 'assistant') and str(ex.get('content', '')).strip():
            examples.append({'role': ex['role'], 'content': str(ex['content']).strip()})
    return {
        'id': pid,
        'name': name,
        'summary': str(item.get('summary', '')).strip(),
        'system_prompt': str(item.get('system_prompt', '')),
        'post_history': str(item.get('post_history', '')).strip(),
        'examples': examples,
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


def format_characters_prompt(characters, compact=False):
    active = [c for c in (characters or []) if isinstance(c, dict) and str(c.get('name', '')).strip()]
    if not active:
        return ''
    if compact:
        lines = [
            '[已勾选出场角色预设 — 写到对应角色时必须原样复用下列外观标签与专属 UC，不得自行改写或忽略]'
        ]
        for ch in active:
            name = ch['name'].strip()
            parts = []
            if ch.get('appearance_tags', '').strip():
                parts.append('固定外观标签=' + ch['appearance_tags'].strip())
            if ch.get('undesired', '').strip():
                parts.append('角色UC=' + ch['undesired'].strip())
            if ch.get('persona', '').strip():
                parts.append('人设口吻=' + ch['persona'].strip())
            lines.append(f'- 角色「{name}」：' + ('；'.join(parts) if parts else '（未填具体标签）'))
        return '\n'.join(lines)

    lines = [
        '## 本场出场角色预设（强制生效 — 禁止自行编造或替换角色外观）',
        '当用户在剧情或画面中提及下列角色名时，必须严格遵守：',
        '- 将对应角色的「NAI V5 固定外观标签」**原样保留并写入**该角色的 Character Prompt 以及末尾 `nai-json` 的 `characters[].prompt`（仅在特写/背影时按景别裁减不可见部位，严禁擅自更改发色、瞳色、发型或服装）；',
        '- 将「角色专属负面词（UC）」写入对应角色的 Character UC 与 `nai-json` 的 `characters[].uc`；',
        '- 对白语气与表情动作贴合其「人设与说话风格」。',
    ]
    for idx, ch in enumerate(active, 1):
        lines.append(f'### 角色 {idx}：{ch["name"].strip()}')
        if ch.get('appearance_tags', '').strip():
            lines.append('- **NAI V5 固定外观标签**：' + ch['appearance_tags'].strip())
        if ch.get('undesired', '').strip():
            lines.append('- **角色专属负面词（UC）**：' + ch['undesired'].strip())
        if ch.get('persona', '').strip():
            lines.append('- **人设与说话风格**：' + ch['persona'].strip())
    return '\n'.join(lines)


def build_system_prompt(base_prompt, characters=None, layout=None, layout_mode='off', templates=None):
    parts = [str(base_prompt or '').strip()]
    char_block = format_characters_prompt(characters, compact=False)
    if char_block:
        parts.append(char_block)
    layout_block = build_layout_system_prompt(layout=layout, mode=layout_mode, templates=templates)
    if layout_block:
        parts.append(layout_block)
    return '\n\n'.join(p for p in parts if p)


def new_session(title='新创作会话', preset_id='nai_v5_comic', character_ids=None, comic_layout=None, layout_mode=None):
    now = time.time()
    pid = preset_id or 'nai_v5_comic'
    if layout_mode is None:
        layout_mode = 'ai_auto' if pid == 'nai_v5_comic' else 'off'
    return {
        'id': 'chat_' + uuid.uuid4().hex[:10],
        'title': str(title).strip() or '新创作会话',
        'preset_id': pid,
        'character_ids': list(character_ids or []),
        'layout_mode': layout_mode if layout_mode in ('locked', 'ai_auto', 'off') else 'off',
        'comic_layout': normalize_layout(comic_layout) if comic_layout else default_layout(),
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
        if msg.get('provider'):
            entry['provider'] = str(msg['provider'])
        if msg.get('nai_png'):
            entry['nai_png'] = str(msg['nai_png'])
        if msg.get('nai_summary'):
            entry['nai_summary'] = str(msg['nai_summary'])
        if msg.get('stopped'):
            entry['stopped'] = True
        if msg.get('truncated'):
            entry['truncated'] = True
        clean_messages.append(entry)
    layout_mode = str(session.get('layout_mode', 'ai_auto' if session.get('preset_id', 'nai_v5_comic') == 'nai_v5_comic' else 'off'))
    if layout_mode not in ('locked', 'ai_auto', 'off'):
        layout_mode = 'off'
    payload = {
        'id': sid,
        'title': str(session.get('title', '未命名会话')).strip() or '未命名会话',
        'preset_id': str(session.get('preset_id', 'nai_v5_comic')),
        'character_ids': [str(x) for x in session.get('character_ids', []) if str(x).strip()],
        'layout_mode': layout_mode,
        'comic_layout': normalize_layout(session.get('comic_layout')) if session.get('comic_layout') else default_layout(),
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
    if data.get('layout_mode') not in ('locked', 'ai_auto', 'off'):
        data['layout_mode'] = 'ai_auto' if data['preset_id'] == 'nai_v5_comic' else 'off'
    data['comic_layout'] = normalize_layout(data.get('comic_layout')) if data.get('comic_layout') else default_layout()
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
    """Extract fenced prompt code blocks (skipping rk-comic-layout JSON blocks), falling back to full text."""
    blocks = []
    for m in re.finditer(r'```([^\n]*)\n(.*?)```', str(text or ''), re.S):
        lang = m.group(1).strip().lower()
        body = m.group(2).strip()
        if not body:
            continue
        if lang in ('rk-comic-layout', 'rk_comic_layout', 'comic-layout', 'nai-json'):
            continue
        if lang == 'json' and ('"rk_comic_layout_v1"' in body or '"base_prompt"' in body):
            continue
        blocks.append(body)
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


def _parse_slug_list(raw):
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [p.strip() for p in re.split(r'[,，\s]+', str(raw or '')) if p.strip()]


def make_chat_payload(messages, options, system_prompt='', stream=True):
    protocol = options.get('protocol', 'chat')
    url = api_endpoint(options['url'], protocol)
    model = str(options.get('model', '')).strip()
    if not model:
        raise ValueError('请填写你有权限访问的聊天模型 ID。')
    budget = int(options.get('max_output_tokens', 4096))
    if not 256 <= budget <= 65536:
        raise ValueError('最大输出上限须在 256 至 65536 token 之间。')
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

    examples = [
        {'role': ex['role'], 'content': str(ex.get('content', '')).strip()}
        for ex in (options.get('examples') or [])
        if isinstance(ex, dict) and ex.get('role') in ('user', 'assistant') and str(ex.get('content', '')).strip()
    ]
    post_history = str(options.get('post_history', '') or '').strip()
    char_binding = format_characters_prompt(options.get('characters'), compact=True)

    host = urllib.parse.urlsplit(url).hostname or ''
    deepseek = options.get('provider') == 'DeepSeek' or host == 'api.deepseek.com'
    openrouter = options.get('provider') == 'OpenRouter' or host == 'openrouter.ai'
    # DeepSeek thinking/reasoner shares max_tokens between reasoning_content and content;
    # automatically lift low budgets so reasoning does not truncate the final storyboard output.
    deepseek_thinking = deepseek and (bool(options.get('deepseek_thinking', False)) or 'reasoner' in model.lower())
    effective_budget = max(budget, 16384) if deepseek_thinking else budget
    if openrouter and options.get('openrouter_reasoning', 'auto') in ('medium', 'high'):
        effective_budget = max(effective_budget, 8192)
    image_path = options.get('attach_image_path') or ''
    image_url = image_data_url(image_path) if image_path else None

    if protocol == 'responses':
        items = list(examples)
        for idx, msg in enumerate(trimmed):
            is_last_user = (idx == len(trimmed) - 1 and msg['role'] == 'user')
            msg_text = str(msg.get('content', ''))
            if is_last_user and char_binding:
                msg_text = char_binding + '\n\n' + msg_text
            if is_last_user and image_url:
                content = [
                    {'type': 'input_text', 'text': msg_text},
                    {'type': 'input_image', 'image_url': image_url, 'detail': 'high'},
                ]
            else:
                content = msg_text
            items.append({'role': msg['role'], 'content': content})
        payload = {
            'model': model,
            'store': False,
            'max_output_tokens': effective_budget,
            'temperature': temp,
            'top_p': top_p,
            'input': items,
            'stream': bool(stream),
        }
        full_inst = '\n\n'.join(p for p in (str(system_prompt or '').strip(), post_history) if p)
        if full_inst:
            payload['instructions'] = full_inst
        if deepseek:
            payload['reasoning'] = {'effort': 'low' if options.get('deepseek_thinking', False) else 'none'}
    else:
        chat_msgs = []
        if str(system_prompt or '').strip():
            chat_msgs.append({'role': 'system', 'content': str(system_prompt).strip()})
        chat_msgs.extend(examples)
        for idx, msg in enumerate(trimmed):
            is_last_user = (idx == len(trimmed) - 1 and msg['role'] == 'user')
            msg_text = str(msg.get('content', ''))
            if is_last_user and char_binding:
                msg_text = char_binding + '\n\n' + msg_text
            if is_last_user and image_url:
                content = [
                    {'type': 'text', 'text': msg_text},
                    {'type': 'image_url', 'image_url': {'url': image_url, 'detail': 'high'}},
                ]
            else:
                content = msg_text
            chat_msgs.append({'role': msg['role'], 'content': content})
        if post_history:
            chat_msgs.append({'role': 'system', 'content': post_history})
        payload = {
            'model': model,
            'max_tokens': effective_budget,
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
        order = _parse_slug_list(options.get('openrouter_provider_order', ''))
        ignore = _parse_slug_list(options.get('openrouter_provider_ignore', ''))
        allow_fb = options.get('openrouter_allow_fallbacks', True)
        routing = {}
        if order:
            routing['order'] = order
        if ignore:
            routing['ignore'] = ignore
        if allow_fb is False:
            routing['allow_fallbacks'] = False
        if routing:
            payload['provider'] = routing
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
    truncated = False
    if protocol == 'responses':
        if body.get('status') == 'failed':
            code = str((body.get('error') or {}).get('code', 'unknown'))
            raise RuntimeError(f'API 生成失败（错误码：{code}）。')
        truncated = body.get('status') == 'incomplete'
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
        truncated = first.get('finish_reason') == 'length'
        msg = first.get('message') or {}
        if msg.get('refusal'):
            raise RuntimeError('API 拒绝处理此请求，未返回内容。')
        content = _extract_text_from_parts(msg.get('content', ''))
        reasoning = str(msg.get('reasoning_content') or msg.get('reasoning') or '')
    if not content.strip() and not reasoning.strip():
        raise RuntimeError('API 返回了空内容，请检查模型 ID、输出上限或重试。')
    return {
        'content': content,
        'reasoning': reasoning,
        'usage': usage,
        'provider': str(body.get('provider') or ''),
        'truncated': truncated,
        'stopped': False,
    }


def _parse_sse_chunk(obj, protocol):
    """Return (content_delta, reasoning_delta, usage_or_None, done_flag, truncated_flag)."""
    if not isinstance(obj, dict):
        return '', '', None, False, False
    if obj.get('error'):
        err = obj['error']
        code = str(err.get('code', 'unknown')) if isinstance(err, dict) else 'unknown'
        code = code if re.fullmatch(r'[a-zA-Z0-9_.-]{1,80}', code) else 'unknown'
        raise RuntimeError(f'API 流式返回错误（错误码：{code}）。')
    usage = obj.get('usage')
    if protocol == 'responses':
        etype = obj.get('type', '')
        if etype == 'response.output_text.delta':
            return str(obj.get('delta', '')), '', usage, False, False
        if etype in ('response.reasoning_summary_text.delta', 'response.reasoning_text.delta'):
            return '', str(obj.get('delta', '')), usage, False, False
        if etype == 'response.refusal.delta':
            raise RuntimeError('API 拒绝处理此请求。')
        if etype == 'response.failed':
            code = str(((obj.get('response') or {}).get('error') or {}).get('code', 'unknown'))
            raise RuntimeError(f'API 生成失败（错误码：{code}）。')
        if etype in ('response.completed', 'response.incomplete'):
            resp_obj = obj.get('response') or {}
            resp_usage = resp_obj.get('usage') or usage
            trunc = etype == 'response.incomplete' or resp_obj.get('status') == 'incomplete'
            return '', '', resp_usage, True, trunc
        return '', '', usage, False, False
    choices = obj.get('choices') or []
    if not choices:
        return '', '', usage, False, False
    first = choices[0]
    finish = first.get('finish_reason')
    if finish == 'content_filter':
        raise RuntimeError('API 因内容过滤中断了回复；可尝试更换模型或渠道。')
    trunc = finish == 'length'
    delta = first.get('delta') or {}
    if delta.get('refusal'):
        raise RuntimeError('API 拒绝处理此请求。')
    c_delta = delta.get('content')
    if not isinstance(c_delta, str):
        c_delta = _extract_text_from_parts(c_delta) if isinstance(c_delta, list) else ''
    r_delta = delta.get('reasoning_content') or delta.get('reasoning') or ''
    if not isinstance(r_delta, str):
        r_delta = ''
    return c_delta, r_delta, usage, False, trunc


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
    upstream_provider = ''
    truncated = False
    stopped = False
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=180) as response:
            ctype = (response.headers.get('Content-Type') or '').lower()
            is_sse = want_stream and ('text/event-stream' in ctype or 'event-stream' in ctype)
            if not is_sse:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise RuntimeError('API 响应过大。')
                text_body = raw.decode('utf-8', errors='replace')
                if stop.is_set():
                    return {'content': '', 'reasoning': '', 'usage': {}, 'provider': '', 'truncated': False, 'stopped': True, 'model': options.get('model', '')}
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
                        if isinstance(chunk, dict) and chunk.get('provider') and not upstream_provider:
                            upstream_provider = str(chunk['provider'])
                        c_d, r_d, u_d, _, t_d = _parse_sse_chunk(chunk, protocol)
                        if u_d:
                            usage = u_d
                        if t_d:
                            truncated = True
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
                    if isinstance(chunk, dict) and chunk.get('provider') and not upstream_provider:
                        upstream_provider = str(chunk['provider'])
                    c_d, r_d, u_d, done, t_d = _parse_sse_chunk(chunk, protocol)
                    if u_d:
                        usage = u_d
                    if t_d:
                        truncated = True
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
        'provider': upstream_provider,
        'truncated': truncated,
        'stopped': stopped or stop.is_set(),
        'model': options.get('model', ''),
    }
