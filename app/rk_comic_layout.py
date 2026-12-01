"""Comic panel layout engine: templates, geometry editing, reading order, AI prompt injection, and PNG export. No GUI imports."""
import copy
import json
import math
import re
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import rk_paths

SCHEMA_VERSION = 'rk_comic_layout_v1'
MIN_PANEL_SIZE = 0.05

CANVAS_PRESETS = [
    {'id': 'nai_portrait', 'label': 'NAI 竖版标准 (832×1216)', 'width': 832, 'height': 1216},
    {'id': 'nai_portrait_hd', 'label': 'NAI 竖版高清 (1024×1536)', 'width': 1024, 'height': 1536},
    {'id': 'manga_b5', 'label': '日漫 B5 竖页 (960×1360)', 'width': 960, 'height': 1360},
    {'id': 'square', 'label': '正方形单页 (1024×1024)', 'width': 1024, 'height': 1024},
    {'id': 'nai_landscape', 'label': 'NAI 横版跨页 (1216×832)', 'width': 1216, 'height': 832},
    {'id': 'four_koma', 'label': '四格纵排条漫 (640×1600)', 'width': 640, 'height': 1600},
]

LAYOUT_MODES = [
    ('locked', '锁定当前分格（人工定稿注入）'),
    ('ai_auto', 'AI 自主选格（按剧情选模板/生成）'),
    ('off', '关闭分格注入（纯自由对话）'),
]

TEMPLATE_CATEGORIES = ['全部', '空白/1格', '2格', '3格', '4格', '5格', '6格', '自定义']


def _r4(value):
    return round(float(value), 4)


def _clamp(value, lo, hi):
    return max(lo, min(hi, float(value)))


def _write_json_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return copy.deepcopy(default)


def templates_path():
    return rk_paths.BASE / 'runtime/chat/panel_templates.json'


def _build_rows_panels(rows_spec, width=832, height=1216, gutter_px=14, margin_px=0, reading_order='rtl'):
    """Build normalized panel rects from row specifications: [(row_weight, [(col_weight, role), ...]), ...]."""
    gx = gutter_px / float(max(width, 1))
    gy = gutter_px / float(max(height, 1))
    mx = margin_px / float(max(width, 1))
    my = margin_px / float(max(height, 1))

    total_h = max(0.1, 1.0 - 2.0 * my - gy * max(0, len(rows_spec) - 1))
    sum_rw = sum(rw for rw, _ in rows_spec) or 1.0
    panels = []
    cur_y = my
    for row_weight, cols in rows_spec:
        rh = total_h * (row_weight / sum_rw)
        total_w = max(0.1, 1.0 - 2.0 * mx - gx * max(0, len(cols) - 1))
        sum_cw = sum(cw for cw, _ in cols) or 1.0
        cur_x = mx
        row_items = []
        for col_weight, role in cols:
            cw = total_w * (col_weight / sum_cw)
            row_items.append({
                'rect': {'x': _r4(cur_x), 'y': _r4(cur_y), 'w': _r4(cw), 'h': _r4(rh)},
                'role': role,
            })
            cur_x += cw + gx
        if reading_order == 'rtl':
            row_items.reverse()
        panels.extend(row_items)
        cur_y += rh + gy
    return panels


def _build_cols_panels(cols_spec, width=832, height=1216, gutter_px=14, margin_px=0, reading_order='rtl'):
    """Build normalized panel rects from column specifications: [(col_weight, [(row_weight, role), ...]), ...]."""
    gx = gutter_px / float(max(width, 1))
    gy = gutter_px / float(max(height, 1))
    mx = margin_px / float(max(width, 1))
    my = margin_px / float(max(height, 1))

    total_w = max(0.1, 1.0 - 2.0 * mx - gx * max(0, len(cols_spec) - 1))
    sum_cw = sum(cw for cw, _ in cols_spec) or 1.0
    columns = []
    cur_x = mx
    for col_weight, rows in cols_spec:
        cw = total_w * (col_weight / sum_cw)
        total_h = max(0.1, 1.0 - 2.0 * my - gy * max(0, len(rows) - 1))
        sum_rw = sum(rw for rw, _ in rows) or 1.0
        cur_y = my
        col_items = []
        for row_weight, role in rows:
            rh = total_h * (row_weight / sum_rw)
            col_items.append({
                'rect': {'x': _r4(cur_x), 'y': _r4(cur_y), 'w': _r4(cw), 'h': _r4(rh)},
                'role': role,
            })
            cur_y += rh + gy
        columns.append(col_items)
        cur_x += cw + gx
    if reading_order == 'rtl':
        columns.reverse()
    panels = []
    for col_items in columns:
        panels.extend(col_items)
    return panels


def _make_builtin_templates():
    defs = [
        {
            'id': 'blank_canvas',
            'name': '空白画布（自由绘制）',
            'category': '空白/1格',
            'best_for': '从零开始手动绘制自定义分格，或等待 AI 按剧情生成全新布局。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': [],
        },
        {
            'id': '1_full_splash',
            'name': '单格大跨页（可刀切起点）',
            'category': '空白/1格',
            'best_for': '视觉冲击单页、关键登场大特写，或作为刀切分割的满屏底格。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': [{'rect': {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 1.0}, 'role': '全页视觉主格'}],
        },
        {
            'id': '2_vertical_equal',
            'name': '上下均分两格',
            'category': '2格',
            'best_for': '前后状态对比、因果转折、一问一答双镜头。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([(1, [(1, '上格：铺垫/提问')]), (1, [(1, '下格：回应/反转')])]),
        },
        {
            'id': '2_vertical_35_65',
            'name': '上引下大两格（35/65）',
            'category': '2格',
            'best_for': '上格简短切入铺垫，下格留出大幅空间给情绪爆发或全身动作定格。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([(35, [(1, '上格：切入/铺垫')]), (65, [(1, '下格：重点爆发大格')])]),
        },
        {
            'id': '2_horizontal_equal',
            'name': '左右对立两格',
            'category': '2格',
            'best_for': '双人对峙、视线交错、同一瞬间的双视角分屏。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([(1, [(1, '左侧角色视角'), (1, '右侧角色视角')])]),
        },
        {
            'id': '3_rows_equal',
            'name': '三行宽幅（电影感）',
            'category': '3格',
            'best_for': '电影宽银幕叙事、氛围铺陈、时间流逝与情绪缓步递进。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([
                (1, [(1, '建立环境/开场')]),
                (1, [(1, '动作/情绪推进')]),
                (1, [(1, '余韵/定格收尾')]),
            ]),
        },
        {
            'id': '3_top_wide_bottom_2',
            'name': '三格：上通栏 + 下两格',
            'category': '3格',
            'best_for': '顶部宽格建立场景，底部拆两格展示双人互动或细节反应。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([
                (44, [(1, '建立场景/全景')]),
                (56, [(1, '后续反应/特写'), (1, '主动发话/动作')]),
            ]),
        },
        {
            'id': '3_top_2_bottom_wide',
            'name': '三格：上两格 + 下通栏',
            'category': '3格',
            'best_for': '上方两格完成对话交锋，下方大通栏给出关键情绪或决定性画面。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([
                (46, [(1, '对方反应/承接'), (1, '开场发话/触发')]),
                (54, [(1, '收尾定格宽格')]),
            ]),
        },
        {
            'id': '3_tall_right_2_left',
            'name': '三格：右大竖格 + 左二连（日漫经典）',
            'category': '3格',
            'best_for': '日漫高频构图：右侧通高竖格展现角色立绘/登场，左侧两格跟进特写与对白。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_cols_panels([
                (48, [(48, '左上：表情/细节特写'), (52, '左下：情绪/对话收束')]),
                (52, [(1, '右侧通高：主角色登场/全景')]),
            ]),
        },
        {
            'id': '4_grid_2x2',
            'name': '四格标准（2×2 均分）',
            'category': '4格',
            'best_for': '四步等权叙事、轻喜剧节奏、双人交替对话。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([
                (1, [(1, '承：回应/发展'), (1, '起：开场触发')]),
                (1, [(1, '合：收尾落点'), (1, '转：变化/特写')]),
            ]),
        },
        {
            'id': '4_manga_rhythm_1_2_1',
            'name': '四格节奏（1上 + 2中 + 1下）',
            'category': '4格',
            'best_for': '最经典的日漫单页节奏：上宽定景 → 中段双人交锋 → 下宽情绪/事件定格。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([
                (28, [(1, '开场定景/切入')]),
                (36, [(52, '中左：反应/特写'), (48, '中右：发言/动作')]),
                (36, [(1, '收尾大格/情绪落点')]),
            ]),
        },
        {
            'id': '4_koma_strip',
            'name': '纵排四格（4-Koma）',
            'category': '4格',
            'best_for': '标准日式四格漫画，严格起—承—转—合纵向排列。',
            'canvas': {'width': 640, 'height': 1600, 'reading_order': 'rtl', 'bleed': False, 'margin_px': 24, 'gutter_px': 16},
            'panels': _build_rows_panels(
                [
                    (1, [(1, '起：设定情境')]),
                    (1, [(1, '承：顺势展开')]),
                    (1, [(1, '转：意外转折')]),
                    (1, [(1, '合：吐槽/笑点收尾')]),
                ],
                width=640,
                height=1600,
                gutter_px=16,
                margin_px=24,
            ),
        },
        {
            'id': '5_manga_2_1_2',
            'name': '五格经典（2 + 1通栏 + 2）',
            'category': '5格',
            'best_for': '信息量适中的日漫剧情页：中间宽格制造停顿感，上下各两格推进对话。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([
                (32, [(46, '上左：回应'), (54, '上右：开场')]),
                (34, [(1, '中段通栏：转折/氛围')]),
                (34, [(56, '下左：落点收尾'), (44, '下右：特写反应')]),
            ]),
        },
        {
            'id': '5_manga_1_2_2',
            'name': '五格递进（1 + 2 + 2）',
            'category': '5格',
            'best_for': '开场宽幅建立环境，随后两行双格连续交互推进剧情。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([
                (30, [(1, '顶部通栏：场景建立')]),
                (35, [(48, '中左：对话/动作'), (52, '中右：发起互动')]),
                (35, [(55, '下左：收尾镜头'), (45, '下右：细节反应')]),
            ]),
        },
        {
            'id': '6_grid_2x3',
            'name': '六格标准（2×3 网格）',
            'category': '6格',
            'best_for': '紧凑多镜头分切、密集对话交锋或连续动作分解。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([
                (1, [(1, '第2格'), (1, '第1格')]),
                (1, [(1, '第4格'), (1, '第3格')]),
                (1, [(1, '第6格'), (1, '第5格')]),
            ]),
        },
        {
            'id': '6_manga_1_2_3',
            'name': '六格加速（1 + 2 + 3）',
            'category': '6格',
            'best_for': '上宽下密逐步加快节奏，适合连续微表情反应或快速剪辑收尾。',
            'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
            'panels': _build_rows_panels([
                (30, [(1, '开场大格')]),
                (34, [(50, '中左格'), (50, '中右格')]),
                (36, [(1, '底左快切'), (1, '底中快切'), (1, '底右快切')]),
            ]),
        },
    ]
    out = []
    for item in defs:
        item = dict(item)
        item['builtin'] = True
        out.append(normalize_template(item))
    return out


def compute_nai_anchor(cx, cy):
    """Map normalized center (0..1, 0..1) to NovelAI 5x5 coordinate grid A1..E5."""
    col = min(4, max(0, int(float(cx) * 5.0)))
    row = min(4, max(0, int(float(cy) * 5.0)))
    return f"{'ABCDE'[col]}{row + 1}"


def describe_panel_position(rect):
    """Return deterministic (position_zh, position_en, size_class) for a normalized panel rect."""
    x = float(rect['x'])
    y = float(rect['y'])
    w = float(rect['w'])
    h = float(rect['h'])
    cx = x + w * 0.5
    cy = y + h * 0.5
    area = w * h

    if w >= 0.85 and h >= 0.85:
        pos_zh, pos_en = '全页跨格', 'full-page splash panel'
        size_class = 'splash'
    elif w >= 0.82:
        if cy < 0.34:
            pos_zh, pos_en = '顶部通栏', 'top wide panel'
        elif cy > 0.66:
            pos_zh, pos_en = '底部通栏', 'bottom wide panel'
        else:
            pos_zh, pos_en = '中部通栏', 'middle wide panel'
        size_class = 'wide'
    elif h >= 0.82:
        if cx < 0.38:
            pos_zh, pos_en = '左侧通高竖格', 'left tall vertical panel'
        elif cx > 0.62:
            pos_zh, pos_en = '右侧通高竖格', 'right tall vertical panel'
        else:
            pos_zh, pos_en = '中央通高竖格', 'center tall vertical panel'
        size_class = 'tall'
    else:
        if cy < 0.34:
            v_zh, v_en = '上', 'top'
        elif cy > 0.66:
            v_zh, v_en = '下', 'bottom'
        else:
            v_zh, v_en = '中', 'middle'

        if cx < 0.36:
            h_zh, h_en = '左', 'left'
        elif cx > 0.64:
            h_zh, h_en = '右', 'right'
        else:
            h_zh, h_en = '中', 'center'

        if v_zh == '中' and h_zh == '中':
            pos_zh, pos_en = '中央格', 'center panel'
        elif h_zh == '中':
            pos_zh = f'{"顶部" if v_zh == "上" else "底部"}中央格'
            pos_en = f'{v_en} center panel'
        else:
            pos_zh = f'{h_zh}{v_zh}格' if v_zh in ('上', '下') else f'中{h_zh}格'
            pos_en = f'{v_en} {h_en} panel'

        ratio = w / max(h, 1e-4)
        if area >= 0.38:
            size_class = 'large'
        elif ratio >= 1.45:
            size_class = 'wide'
        elif ratio <= 0.68:
            size_class = 'tall'
        elif area <= 0.12:
            size_class = 'small'
        else:
            size_class = 'medium'
    return pos_zh, pos_en, size_class


def _xy_cut_sort(indexed_panels, reading_order='rtl', depth=0):
    """Sort panels using recursive XY-cut so both row-major and tall-column manga pages follow true reading order."""
    if len(indexed_panels) <= 1 or depth > 16:
        return list(indexed_panels)

    # 1. Try clean horizontal cut (top-to-bottom bands)
    y_edges = sorted({p['rect']['y'] for p in indexed_panels} | {p['rect']['y'] + p['rect']['h'] for p in indexed_panels})
    for split_y in y_edges[1:-1]:
        above = [p for p in indexed_panels if (p['rect']['y'] + p['rect']['h']) <= split_y + 0.008]
        below = [p for p in indexed_panels if p['rect']['y'] >= split_y - 0.008]
        if above and below and len(above) + len(below) == len(indexed_panels):
            return _xy_cut_sort(above, reading_order, depth + 1) + _xy_cut_sort(below, reading_order, depth + 1)

    # 2. Try clean vertical cut (right-to-left for RTL, left-to-right for LTR)
    x_edges = sorted({p['rect']['x'] for p in indexed_panels} | {p['rect']['x'] + p['rect']['w'] for p in indexed_panels})
    for split_x in x_edges[1:-1]:
        left = [p for p in indexed_panels if (p['rect']['x'] + p['rect']['w']) <= split_x + 0.008]
        right = [p for p in indexed_panels if p['rect']['x'] >= split_x - 0.008]
        if left and right and len(left) + len(right) == len(indexed_panels):
            first, second = (right, left) if reading_order == 'rtl' else (left, right)
            return _xy_cut_sort(first, reading_order, depth + 1) + _xy_cut_sort(second, reading_order, depth + 1)

    # 3. Fallback for overlapping or pinwheel panels
    return sorted(
        indexed_panels,
        key=lambda p: (
            round(p['rect']['y'] * 6.0),
            -(p['rect']['x'] + p['rect']['w'] * 0.5) if reading_order == 'rtl' else (p['rect']['x'] + p['rect']['w'] * 0.5),
        ),
    )


def sort_panels_reading_order(panels, reading_order='rtl'):
    return _xy_cut_sort(list(panels), reading_order=reading_order)


def _normalize_canvas(raw_canvas, fallback=None):
    base = dict(fallback or {})
    src = raw_canvas if isinstance(raw_canvas, dict) else {}
    try:
        width = int(round(float(src.get('width', base.get('width', 832)))))
    except (TypeError, ValueError):
        width = 832
    try:
        height = int(round(float(src.get('height', base.get('height', 1216)))))
    except (TypeError, ValueError):
        height = 1216
    width = max(256, min(4096, width))
    height = max(256, min(4096, height))

    reading_order = str(src.get('reading_order', base.get('reading_order', 'rtl'))).strip().lower()
    if reading_order not in ('rtl', 'ltr'):
        reading_order = 'rtl'

    bleed = bool(src.get('bleed', base.get('bleed', True)))
    try:
        gutter_px = int(round(float(src.get('gutter_px', base.get('gutter_px', 14)))))
    except (TypeError, ValueError):
        gutter_px = 14
    gutter_px = max(0, min(80, gutter_px))

    try:
        margin_px = int(round(float(src.get('margin_px', base.get('margin_px', 0 if bleed else 24)))))
    except (TypeError, ValueError):
        margin_px = 0 if bleed else 24
    margin_px = 0 if bleed else max(0, min(160, margin_px))

    return {
        'width': width,
        'height': height,
        'reading_order': reading_order,
        'bleed': bleed,
        'margin_px': margin_px,
        'gutter_px': gutter_px,
    }


def _normalize_rect(raw_rect):
    if isinstance(raw_rect, (list, tuple)) and len(raw_rect) == 4:
        x, y, w, h = raw_rect
    elif isinstance(raw_rect, dict):
        x = raw_rect.get('x', 0.0)
        y = raw_rect.get('y', 0.0)
        w = raw_rect.get('w', raw_rect.get('width', 0.5))
        h = raw_rect.get('h', raw_rect.get('height', 0.5))
    else:
        raise ValueError('分格矩形格式无效。')
    x = float(x)
    y = float(y)
    w = float(w)
    h = float(h)
    # Handle percentage inputs (e.g. 0..100) gracefully if an LLM outputs percentages.
    if max(abs(x), abs(y), abs(w), abs(h)) > 1.5 and max(abs(x), abs(y), abs(w), abs(h)) <= 100.5:
        x, y, w, h = x / 100.0, y / 100.0, w / 100.0, h / 100.0
    x = _clamp(x, 0.0, 1.0 - MIN_PANEL_SIZE)
    y = _clamp(y, 0.0, 1.0 - MIN_PANEL_SIZE)
    w = _clamp(w, MIN_PANEL_SIZE, 1.0 - x)
    h = _clamp(h, MIN_PANEL_SIZE, 1.0 - y)
    return {'x': _r4(x), 'y': _r4(y), 'w': _r4(w), 'h': _r4(h)}


def _enrich_panel(raw_panel, index, canvas):
    rect_src = raw_panel.get('rect') if isinstance(raw_panel, dict) and 'rect' in raw_panel else raw_panel
    rect = _normalize_rect(rect_src)
    w_px = max(1, int(round(rect['w'] * canvas['width'])))
    h_px = max(1, int(round(rect['h'] * canvas['height'])))
    x_px = max(0, min(canvas['width'] - 1, int(round(rect['x'] * canvas['width']))))
    y_px = max(0, min(canvas['height'] - 1, int(round(rect['y'] * canvas['height']))))
    cx = _r4(rect['x'] + rect['w'] * 0.5)
    cy = _r4(rect['y'] + rect['h'] * 0.5)
    pos_zh, pos_en, size_class = describe_panel_position(rect)
    role = str(raw_panel.get('role', raw_panel.get('note', '')) if isinstance(raw_panel, dict) else '').strip()
    return {
        'index': int(index),
        'id': f'panel_{int(index)}',
        'rect': rect,
        'bbox_px': {'x': x_px, 'y': y_px, 'w': w_px, 'h': h_px},
        'center': {'x': cx, 'y': cy},
        'nai_anchor': compute_nai_anchor(cx, cy),
        'position_zh': pos_zh,
        'position_en': pos_en,
        'size_class': size_class,
        'aspect_ratio': round(w_px / float(max(h_px, 1)), 2),
        'area_ratio': round(rect['w'] * rect['h'], 3),
        'role': role,
    }


def _detect_layout_warnings(panels):
    warnings = []
    if not panels:
        warnings.append('当前画布为空，请从模板选择、手动绘制分格，或让 AI 按剧情规划。')
        return warnings
    for i in range(len(panels)):
        a = panels[i]['rect']
        if a['w'] < 0.10 or a['h'] < 0.08:
            warnings.append(f'第 {i + 1} 格尺寸偏小（{int(a["w"] * 100)}%×{int(a["h"] * 100)}%），可能不利于细节绘制。')
        for j in range(i + 1, len(panels)):
            b = panels[j]['rect']
            ix = max(0.0, min(a['x'] + a['w'], b['x'] + b['w']) - max(a['x'], b['x']))
            iy = max(0.0, min(a['y'] + a['h'], b['y'] + b['h']) - max(a['y'], b['y']))
            inter = ix * iy
            min_area = min(a['w'] * a['h'], b['w'] * b['h'])
            if min_area > 0 and (inter / min_area) > 0.12:
                warnings.append(f'第 {i + 1} 格与第 {j + 1} 格存在明显重叠，请确认是否为刻意画中画。')
    return warnings


def build_nai_layout_prompt(layout):
    """Deterministically compile a standardized layout into a NovelAI V5 Base Prompt spatial blueprint."""
    canvas = layout['canvas']
    panels = layout.get('panels', [])
    if canvas.get('bleed', True):
        head = (
            'full-bleed comic page, edge-to-edge panels, no outer white margin, '
            'thin white gutters between panels only'
        )
    else:
        head = 'comic page, clean outer white margin, structured black panel borders, consistent white gutters'
    order = 'right-to-left reading order' if canvas.get('reading_order', 'rtl') == 'rtl' else 'left-to-right reading order'
    if not panels:
        return f'{head}, {order}'

    # Group panels into approximate horizontal rows for clearer spatial narration.
    rows = []
    for p in sorted(panels, key=lambda item: (item['rect']['y'], item['rect']['x'])):
        placed = False
        for row in rows:
            ref = row[0]['rect']
            overlap = min(ref['y'] + ref['h'], p['rect']['y'] + p['rect']['h']) - max(ref['y'], p['rect']['y'])
            if overlap > 0.45 * min(ref['h'], p['rect']['h']):
                row.append(p)
                placed = True
                break
        if not placed:
            rows.append([p])

    row_desc = '; '.join(
        f'row {idx}: {len(row)} {"panel" if len(row) == 1 else "panels"}'
        for idx, row in enumerate(rows, 1)
    )
    panel_parts = []
    for p in panels:
        w_pct = int(round(p['rect']['w'] * 100))
        h_pct = int(round(p['rect']['h'] * 100))
        panel_parts.append(f'Panel {p["index"]} ({p["position_en"]}, {w_pct}%x{h_pct}%, anchor {p["nai_anchor"]})')
    return (
        f'{head}, {order}, {len(panels)} {"panel" if len(panels) == 1 else "panels"}, '
        f'{len(rows)} {"row" if len(rows) == 1 else "rows"} ({row_desc}), '
        + ', '.join(panel_parts)
    )


def normalize_template(raw):
    if not isinstance(raw, dict):
        raise ValueError('分格模板必须是 JSON 对象。')
    name = str(raw.get('name', '')).strip()
    if not name:
        raise ValueError('分格模板名称不能为空。')
    tid = str(raw.get('id', '')).strip() or ('tpl_' + uuid.uuid4().hex[:8])
    tid = re.sub(r'[^a-zA-Z0-9_-]', '_', tid)
    canvas = _normalize_canvas(raw.get('canvas'))
    raw_panels = raw.get('panels', [])
    if not isinstance(raw_panels, list):
        raw_panels = []
    panels = []
    for idx, p in enumerate(raw_panels, 1):
        try:
            panels.append(_enrich_panel(p, idx, canvas))
        except (TypeError, ValueError):
            continue
    category = str(raw.get('category', '')).strip()
    if not category:
        count = len(panels)
        if not raw.get('builtin', False):
            category = '自定义'
        elif count <= 1:
            category = '空白/1格'
        elif count <= 6:
            category = f'{count}格'
        else:
            category = '自定义'
    return {
        'id': tid,
        'name': name,
        'category': category,
        'best_for': str(raw.get('best_for', '')).strip(),
        'builtin': bool(raw.get('builtin', False)),
        'canvas': canvas,
        'panels': panels,
    }


BUILTIN_TEMPLATES = _make_builtin_templates()


def default_templates():
    return copy.deepcopy(BUILTIN_TEMPLATES)


def load_custom_templates():
    raw = _read_json(templates_path(), [])
    if not isinstance(raw, list):
        return []
    result = []
    seen = {t['id'] for t in BUILTIN_TEMPLATES}
    for item in raw:
        try:
            tpl = normalize_template({**item, 'builtin': False})
        except (TypeError, ValueError):
            continue
        if tpl['id'] in seen:
            tpl['id'] = tpl['id'] + '_' + uuid.uuid4().hex[:4]
        seen.add(tpl['id'])
        result.append(tpl)
    return result


def save_custom_templates(custom_templates):
    cleaned = [normalize_template({**item, 'builtin': False}) for item in custom_templates]
    _write_json_atomic(templates_path(), cleaned)
    return cleaned


def load_all_templates():
    return default_templates() + load_custom_templates()


def find_template(template_id, templates=None):
    pool = templates if templates is not None else load_all_templates()
    target = str(template_id or '').strip()
    for tpl in pool:
        if tpl['id'] == target:
            return copy.deepcopy(tpl)
    return None


def layout_from_template(template_id='4_manga_rhythm_1_2_1', templates=None, canvas_override=None):
    tpl = find_template(template_id, templates=templates) or default_templates()[0]
    canvas = _normalize_canvas(canvas_override or tpl.get('canvas'), fallback=tpl.get('canvas'))
    return normalize_layout(
        {
            'schema': SCHEMA_VERSION,
            'template_id': tpl['id'],
            'name': tpl['name'],
            'canvas': canvas,
            'panels': copy.deepcopy(tpl.get('panels', [])),
        },
        templates=templates,
    )


def default_layout():
    return layout_from_template('4_manga_rhythm_1_2_1', templates=BUILTIN_TEMPLATES)


def normalize_layout(raw, templates=None, fallback_canvas=None, auto_order=False):
    """Validate and enrich any layout dict into the standardized rk_comic_layout_v1 schema."""
    if not isinstance(raw, dict):
        return default_layout()
    template_id = str(raw.get('template_id', 'custom')).strip() or 'custom'
    tpl = find_template(template_id, templates=templates) if template_id != 'custom' else None
    canvas_base = fallback_canvas or (tpl['canvas'] if tpl else None)
    canvas = _normalize_canvas(raw.get('canvas'), fallback=canvas_base)

    raw_panels = raw.get('panels')
    hydrated_from_template = False

    # If AI picked a preset template_id and omitted rects (or only passed roles), hydrate exact template geometry!
    if tpl is not None and template_id != 'blank_canvas':
        if not isinstance(raw_panels, list) or not raw_panels:
            raw_panels = copy.deepcopy(tpl['panels'])
            hydrated_from_template = True
        elif all(
            isinstance(p, dict)
            and 'rect' not in p
            and not {'x', 'y', 'w', 'h'}.issubset(p.keys())
            for p in raw_panels
        ):
            role_by_idx = {}
            for pos, p in enumerate(raw_panels, 1):
                try:
                    pidx = int(p.get('index', pos))
                except (TypeError, ValueError):
                    pidx = pos
                role_by_idx[pidx] = str(p.get('role', p.get('note', ''))).strip()
            hydrated = []
            for pos, tp in enumerate(tpl['panels'], 1):
                entry = copy.deepcopy(tp)
                if pos in role_by_idx and role_by_idx[pos]:
                    entry['role'] = role_by_idx[pos]
                hydrated.append(entry)
            raw_panels = hydrated
            hydrated_from_template = True

    if not isinstance(raw_panels, list):
        raw_panels = []

    parsed = []
    for p in raw_panels:
        if not isinstance(p, dict):
            continue
        try:
            rect_src = p['rect'] if 'rect' in p else p
            rect = _normalize_rect(rect_src)
        except (TypeError, ValueError, KeyError):
            continue
        parsed.append({
            'rect': rect,
            'role': str(p.get('role', p.get('note', ''))).strip(),
            '_orig_index': p.get('index'),
        })

    if auto_order and len(parsed) > 1:
        parsed = sort_panels_reading_order(parsed, reading_order=canvas['reading_order'])

    panels = [_enrich_panel(item, idx, canvas) for idx, item in enumerate(parsed, 1)]
    name = str(raw.get('name', '')).strip() or (tpl['name'] if tpl else '自定义分格')
    layout = {
        'schema': SCHEMA_VERSION,
        'template_id': template_id,
        'name': name,
        'canvas': canvas,
        'panels': panels,
        'panel_count': len(panels),
        'nai_layout_prompt': '',
        'warnings': _detect_layout_warnings(panels),
    }
    layout['nai_layout_prompt'] = build_nai_layout_prompt(layout)
    if hydrated_from_template:
        layout['hydrated_from_template'] = True
    return layout


def standardized_export_dict(layout):
    """Return the clean canonical rk_comic_layout_v1 JSON object for export, display, and downstream steps."""
    norm = normalize_layout(layout)
    return {
        'schema': SCHEMA_VERSION,
        'template_id': norm['template_id'],
        'name': norm['name'],
        'canvas': norm['canvas'],
        'panel_count': norm['panel_count'],
        'nai_layout_prompt': norm['nai_layout_prompt'],
        'panels': norm['panels'],
    }


# ---- Pure-Python Geometry Editing Operations ----

def add_panel(layout, rect, role=''):
    norm = normalize_layout(layout)
    panels = copy.deepcopy(norm['panels'])
    panels.append({'rect': _normalize_rect(rect), 'role': str(role or '').strip()})
    return normalize_layout({**norm, 'template_id': 'custom', 'name': norm['name'], 'panels': panels})


def update_panel_rect(layout, panel_index, rect):
    norm = normalize_layout(layout)
    panels = copy.deepcopy(norm['panels'])
    if not 0 <= panel_index < len(panels):
        return norm
    panels[panel_index]['rect'] = _normalize_rect(rect)
    return normalize_layout({**norm, 'template_id': 'custom', 'panels': panels})


def update_panel_role(layout, panel_index, role):
    norm = normalize_layout(layout)
    panels = copy.deepcopy(norm['panels'])
    if not 0 <= panel_index < len(panels):
        return norm
    panels[panel_index]['role'] = str(role or '').strip()
    return normalize_layout({**norm, 'panels': panels})


def delete_panels(layout, indices):
    norm = normalize_layout(layout)
    remove = set(int(i) for i in indices)
    panels = [copy.deepcopy(p) for idx, p in enumerate(norm['panels']) if idx not in remove]
    return normalize_layout({**norm, 'template_id': 'custom', 'panels': panels})


def split_panel(layout, panel_index, orientation='h', ratio=0.5):
    """Knife-cut one panel horizontally ('h') or vertically ('v') with the canvas gutter spacing."""
    norm = normalize_layout(layout)
    panels = copy.deepcopy(norm['panels'])
    if not 0 <= panel_index < len(panels):
        return norm
    target = panels[panel_index]
    r = target['rect']
    canvas = norm['canvas']
    ratio = _clamp(ratio, 0.15, 0.85)
    if orientation == 'h':
        gy = canvas['gutter_px'] / float(max(canvas['height'], 1))
        gy = min(gy, max(0.0, r['h'] - 2.0 * MIN_PANEL_SIZE))
        avail = r['h'] - gy
        if avail < 2.0 * MIN_PANEL_SIZE:
            return norm
        h1 = _clamp(avail * ratio, MIN_PANEL_SIZE, avail - MIN_PANEL_SIZE)
        h2 = avail - h1
        first = {'rect': {'x': r['x'], 'y': r['y'], 'w': r['w'], 'h': h1}, 'role': target.get('role', '')}
        second = {'rect': {'x': r['x'], 'y': r['y'] + h1 + gy, 'w': r['w'], 'h': h2}, 'role': ''}
        replacement = [first, second]
    else:
        gx = canvas['gutter_px'] / float(max(canvas['width'], 1))
        gx = min(gx, max(0.0, r['w'] - 2.0 * MIN_PANEL_SIZE))
        avail = r['w'] - gx
        if avail < 2.0 * MIN_PANEL_SIZE:
            return norm
        w1 = _clamp(avail * ratio, MIN_PANEL_SIZE, avail - MIN_PANEL_SIZE)
        w2 = avail - w1
        left_p = {'rect': {'x': r['x'], 'y': r['y'], 'w': w1, 'h': r['h']}, 'role': ''}
        right_p = {'rect': {'x': r['x'] + w1 + gx, 'y': r['y'], 'w': w2, 'h': r['h']}, 'role': target.get('role', '')}
        replacement = [right_p, left_p] if canvas['reading_order'] == 'rtl' else [left_p, right_p]
        if canvas['reading_order'] == 'ltr':
            left_p['role'], right_p['role'] = target.get('role', ''), ''
    panels[panel_index:panel_index + 1] = replacement
    return normalize_layout({**norm, 'template_id': 'custom', 'panels': panels})


def merge_panels(layout, indices):
    """Merge 2+ selected panels into their bounding union rectangle."""
    norm = normalize_layout(layout)
    valid = sorted({int(i) for i in indices if 0 <= int(i) < len(norm['panels'])})
    if len(valid) < 2:
        return norm
    selected = [norm['panels'][i] for i in valid]
    min_x = min(p['rect']['x'] for p in selected)
    min_y = min(p['rect']['y'] for p in selected)
    max_x = max(p['rect']['x'] + p['rect']['w'] for p in selected)
    max_y = max(p['rect']['y'] + p['rect']['h'] for p in selected)
    roles = [p['role'] for p in selected if p.get('role')]
    merged = {
        'rect': {'x': min_x, 'y': min_y, 'w': max_x - min_x, 'h': max_y - min_y},
        'role': ' / '.join(roles),
    }
    first_idx = valid[0]
    remove = set(valid)
    new_panels = []
    for idx, p in enumerate(norm['panels']):
        if idx == first_idx:
            new_panels.append(merged)
        elif idx not in remove:
            new_panels.append(copy.deepcopy(p))
    return normalize_layout({**norm, 'template_id': 'custom', 'panels': new_panels})


def reorder_panel(layout, panel_index, delta):
    norm = normalize_layout(layout)
    panels = copy.deepcopy(norm['panels'])
    target = panel_index + int(delta)
    if not (0 <= panel_index < len(panels) and 0 <= target < len(panels)):
        return norm
    panels[panel_index], panels[target] = panels[target], panels[panel_index]
    return normalize_layout({**norm, 'panels': panels})


def auto_order_layout(layout):
    norm = normalize_layout(layout)
    return normalize_layout(norm, auto_order=True)


def clear_layout_panels(layout):
    norm = normalize_layout(layout)
    return normalize_layout({**norm, 'template_id': 'blank_canvas', 'name': '空白画布（自由绘制）', 'panels': []})


def reflow_layout_canvas(layout, canvas_updates, templates=None):
    """Update canvas settings (size, reading order, bleed, margin, gutter). If built from a template, keep geometry clean."""
    norm = normalize_layout(layout, templates=templates)
    new_canvas = _normalize_canvas({**norm['canvas'], **dict(canvas_updates or {})}, fallback=norm['canvas'])
    tid = norm.get('template_id', 'custom')
    tpl = find_template(tid, templates=templates) if tid != 'custom' else None
    reading_changed = new_canvas['reading_order'] != norm['canvas']['reading_order']
    if tpl is not None and tid == 'blank_canvas':
        return normalize_layout({**norm, 'canvas': new_canvas}, templates=templates)
    updated = normalize_layout({**norm, 'canvas': new_canvas}, templates=templates, auto_order=reading_changed)
    return updated


# ---- AI Prompt Injection & Standardized Output Extraction ----

def format_template_catalog_for_prompt(templates=None):
    """Compact, standardized catalog of all preset + custom templates injected into AI system prompt."""
    pool = templates if templates is not None else load_all_templates()
    lines = [
        '### 参考分格模板清单（作为构图基准与坐标范本，不必拘泥于此）',
    ]
    for tpl in pool:
        if tpl['id'] == 'blank_canvas':
            continue
        coords = '; '.join(
            f'#{p["index"]}[{p["position_zh"]} x={p["rect"]["x"]:.2f},y={p["rect"]["y"]:.2f},w={p["rect"]["w"]:.2f},h={p["rect"]["h"]:.2f}]'
            for p in tpl['panels']
        )
        tag = '内置' if tpl.get('builtin') else '用户自定义'
        best = f' | 适用：{tpl["best_for"]}' if tpl.get('best_for') else ''
        lines.append(f'- `{tpl["id"]}`（{tpl["name"]}，{len(tpl["panels"])}格，{tag}）{best}')
        lines.append(f'  坐标：{coords}')
    return '\n'.join(lines)


def format_layout_table(layout):
    norm = normalize_layout(layout)
    canvas = norm['canvas']
    order_zh = '从右到左（日漫 RTL）' if canvas['reading_order'] == 'rtl' else '从左到右（LTR）'
    bleed_zh = '满屏无外白边（full-bleed）' if canvas['bleed'] else f'带外边距 {canvas["margin_px"]}px'
    lines = [
        f'- **模板/名称**：`{norm["template_id"]}` · {norm["name"]}',
        f'- **画布规格**：`{canvas["width"]}×{canvas["height"]}` px · 阅读顺序：{order_zh} · {bleed_zh} · 沟槽：{canvas["gutter_px"]}px',
        f'- **确定性 NAI 布局头**：`{norm["nai_layout_prompt"]}`',
        '- **标准化分格明细**：',
    ]
    for p in norm['panels']:
        r = p['rect']
        px = p['bbox_px']
        role = f' · 定位：{p["role"]}' if p['role'] else ''
        lines.append(
            f'  - Panel {p["index"]}（{p["id"]}）：{p["position_zh"]} / `{p["position_en"]}` · '
            f'归一化 `({r["x"]:.3f}, {r["y"]:.3f}, {r["w"]:.3f}, {r["h"]:.3f})` · '
            f'像素 `{px["x"]},{px["y"]} {px["w"]}×{px["h"]}` · '
            f'中心 `({p["center"]["x"]:.3f}, {p["center"]["y"]:.3f})` · '
            f'NAI 锚点 `{p["nai_anchor"]}` · 占比 `{int(round(p["area_ratio"] * 100))}%`{role}'
        )
    return '\n'.join(lines)


def build_layout_system_prompt(layout=None, mode='off', templates=None):
    """Build the standardized comic panel layout instruction section to inject into LLM system prompts."""
    if mode not in ('locked', 'ai_auto'):
        return ''
    norm = normalize_layout(layout, templates=templates)
    schema_example = json.dumps(
        {
            'schema': SCHEMA_VERSION,
            'template_id': norm['template_id'] if mode == 'locked' else '4_manga_rhythm_1_2_1',
            'name': norm['name'] if mode == 'locked' else '四格节奏（1上 + 2中 + 1下）',
            'canvas': norm['canvas'],
            'panels': [
                {
                    'index': 1,
                    'id': 'panel_1',
                    'rect': {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 0.28},
                    'position_zh': '顶部通栏',
                    'position_en': 'top wide panel',
                    'nai_anchor': 'C1',
                    'role': '建立场景',
                }
            ],
        },
        ensure_ascii=False,
        indent=2,
    )

    if mode == 'locked':
        if not norm['panels']:
            return (
                '## 漫画分格标准化模式：已锁定（但当前画布为空）\n'
                '当前画布暂无分格，请提醒用户在画布中添加分格，或直接输出一个 `rk-comic-layout` 建议方案供用户一键应用。'
            )
        canonical = json.dumps(standardized_export_dict(norm), ensure_ascii=False, indent=2)
        return (
            '## 漫画分格标准化协议（模式：用户已锁定分格 — 严禁修改格数与几何坐标）\n'
            '用户已在分格画布编辑器中敲定本页漫画格布局。你的所有回复必须严格对齐下列标准化分格坐标、顺序与 NAI 锚点，'
            '禁止擅自增删格数、交换方位或重算布局：\n\n'
            + format_layout_table(norm)
            + '\n\n### 固定输出要求（单元格标准化）\n'
            '1. 涉及本页分格方位、大小、景别或角色定位时，必须附带一个标准 ```rk-comic-layout``` JSON 代码块，'
            '保留上述每个格子的 `index`、`id`、`rect`、`position_zh`、`position_en`、`nai_anchor`，并可在每格的 `role` 字段填写本格镜头职责。\n'
            '2. 撰写 NovelAI V5 Base Prompt 与 Character Prompts 时，严格复现上述每格的英文方位与 `nai_anchor` 锚点。\n\n'
            '当前锁定的标准分格 JSON 参考：\n```rk-comic-layout\n'
            + canonical
            + '\n```'
        )

    # mode == 'ai_auto'
    catalog = format_template_catalog_for_prompt(templates=templates)
    canvas = norm['canvas']
    return (
        '## 漫画分格标准化协议（模式：AI 先自主构思分镜，再参考预设标准化落地）\n'
        '请根据用户提供的剧情与镜头节奏，按以下两步完成**漫画分格布局构思与标准化**：\n'
        '1. **先自主思考最适合本页剧情的漫画格画法（不要被模板写死）**：\n'
        '   - 优先从剧情张力、情绪起伏、视线流动和演出节奏出发，自由构思格数、大小对比与景别分配；\n'
        '   - 可视剧情需要酌情运用**出框破格大图（角色或动作探出格框）、部位/微表情细长特写条（眼神、手部、脚步、嘴唇等）、跨格留白停顿或非对称大格冲击**等漫画表现手法（均非刚需，按演出效果自然选用，切忌硬塞）。\n'
        '2. **再参考下方的预设分格模板清单，按统一格式落地坐标**：\n'
        '   - 若某套参考模板恰好契合你的构思，直接填入对应 `template_id` 即可；\n'
        '   - 若你的构思需要更贴合剧情的比例、细长特写条、大小格反差或破格大图，**鼓励将 `template_id` 设为 `"custom"`**，参照模板的坐标写法自由输出归一化 `rect: {x, y, w, h}`（范围 `0.0–1.0`），并在对应格的 `role` 中注明镜头/特写/破格意图（允许在必要时用小幅画中画/出框构图，并在提示词中说明）。\n'
        f'3. 默认目标画布为 `{canvas["width"]}×{canvas["height"]}`、阅读顺序 `{canvas["reading_order"]}`、'
        f'{"满屏无外白边" if canvas["bleed"] else "带外边距"}、沟槽 `{canvas["gutter_px"]}px`（仅在四格条漫或跨页等特殊需求时调整画布）。\n'
        '4. **必须在回复中输出一个合法的 ```rk-comic-layout``` 代码块**（纯 JSON，无注释、无尾逗号），'
        '严格包含 `schema: "rk_comic_layout_v1"`、`template_id`、`name`、`canvas` 与按阅读顺序编号的 `panels` 数组'
        '（每格包含 `index`、`id`、`rect: {x, y, w, h}`、`position_zh`、`position_en`、`nai_anchor`、`role`）。\n\n'
        + catalog
        + '\n\n标准输出格式示例：\n```rk-comic-layout\n'
        + schema_example
        + '\n```'
    )


def build_layout_planning_user_prompt(story_text, layout=None, mode='ai_auto', preferred_count=0):
    """Build a focused prompt when the user triggers one-click AI layout planning from the Layout Studio."""
    story = str(story_text or '').strip()
    norm = normalize_layout(layout)
    count_hint = f'期望格数：可优先考虑约 {int(preferred_count)} 格（若演出需要可微调）。\n' if int(preferred_count or 0) > 0 else ''
    if mode == 'locked' and norm['panels']:
        return (
            '请严格基于当前已锁定的漫画分格布局，为以下剧情分配每一格的镜头职责（`role`），'
            '并按固定格式输出完整的 ```rk-comic-layout``` JSON（包含每格方位、大小、中心锚点与镜头职责），'
            '同时用简明中文列出各格分配理由：\n\n'
            f'剧情描述：\n{story}'
        )
    return (
        '请先根据以下剧情自主构思最合适的漫画分格节奏与演出手法（可按剧情需要酌情考虑大小格反差、部位特写条或适度出框大图，非刚需），'
        '再参考预设分格模板的格式（契合则选模板，更适合自由排版则用 `custom` 自定义坐标）完成单元格标准化这一步：\n'
        + count_hint
        + '1. 用 2–4 句简明中文说明你的分格演出思路与视觉重点；\n'
        '2. 必须输出完整的 ```rk-comic-layout``` 标准 JSON 代码块，包含 `template_id`、`canvas` 以及每一格的'
        ' `index`、`id`、`rect (x,y,w,h)`、`position_zh`、`position_en`、`nai_anchor` 和本格镜头职责 `role`。\n\n'
        f'剧情描述：\n{story}'
    )


def _strip_json_comments(text):
    # Remove trailing commas before } or ] that smaller models occasionally emit.
    return re.sub(r',\s*([}\]])', r'\1', text.strip())


def _iter_json_objects(raw_text):
    """Yield parsed JSON dict objects from fenced code blocks and/or bare JSON payloads."""
    text = str(raw_text or '')
    if not text.strip():
        return
    blocks = []
    for match in re.finditer(r'```([a-zA-Z0-9_-]*)\s*\n(.*?)```', text, re.S):
        lang = match.group(1).strip().lower()
        body = match.group(2).strip()
        if not body:
            continue
        priority = 2 if lang in ('rk-comic-layout', 'rk_comic_layout', 'comic-layout', 'rk-storyboard-card') else (1 if lang in ('json', '') else 0)
        blocks.append((priority, body))
    blocks.sort(key=lambda item: item[0], reverse=True)
    for _, body in blocks:
        try:
            obj = json.loads(_strip_json_comments(body))
            if isinstance(obj, dict):
                yield obj
        except ValueError:
            pass

    # Also scan bare/un-fenced JSON objects (e.g. copied via UI 'Copy' button or loaded from a .json file).
    cleaned = _strip_json_comments(text)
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


def extract_layout_from_text(text, templates=None, fallback_canvas=None):
    """Parse and normalize a standardized rk_comic_layout_v1 or rk_storyboard_card_v1 JSON block.

    Returns normalized layout dict, or None if no valid layout JSON block is present.
    """
    raw_text = str(text or '')
    if not raw_text.strip():
        return None
    for obj in _iter_json_objects(raw_text):
        # Support unified rk_storyboard_card_v1 wrapper: {"schema": "rk_storyboard_card_v1", "layout": {...}, "nai": {...}}
        target = obj
        if isinstance(obj.get('layout'), dict):
            target = obj['layout']
        is_layout = (
            target.get('schema') == SCHEMA_VERSION
            or isinstance(target.get('panels'), list)
            or (isinstance(target.get('template_id'), str) and find_template(target.get('template_id'), templates=templates) is not None)
        )
        if not is_layout:
            continue
        normalized = normalize_layout(target, templates=templates, fallback_canvas=fallback_canvas)
        if normalized['panels'] or normalized['template_id'] == 'blank_canvas':
            return normalized
    return None


# ---- Blueprint PNG Export ----

def render_layout_image(layout, show_labels=True, show_anchors=False, dark_theme=False):
    """Render an exact-resolution PIL Image blueprint of the comic panel layout."""
    norm = normalize_layout(layout)
    canvas = norm['canvas']
    w, h = canvas['width'], canvas['height']
    bg = (22, 24, 28) if dark_theme else (255, 255, 255)
    fill = (38, 42, 49) if dark_theme else (246, 246, 243)
    border = (210, 215, 224) if dark_theme else (18, 18, 18)
    accent = (30, 215, 96)
    muted = (150, 158, 170) if dark_theme else (110, 114, 122)

    img = Image.new('RGB', (w, h), bg)
    draw = ImageDraw.Draw(img)
    border_w = max(2, int(round(min(w, h) * 0.0045)))

    if show_anchors:
        for i in range(1, 5):
            gx = int(round(w * i / 5.0))
            gy = int(round(h * i / 5.0))
            grid_col = (56, 62, 70) if dark_theme else (218, 222, 228)
            draw.line([(gx, 0), (gx, h)], fill=grid_col, width=1)
            draw.line([(0, gy), (w, gy)], fill=grid_col, width=1)

    font = ImageFont.load_default()
    for p in norm['panels']:
        bx = p['bbox_px']
        x0, y0 = bx['x'], bx['y']
        x1 = min(w - 1, bx['x'] + bx['w'] - 1)
        y1 = min(h - 1, bx['y'] + bx['h'] - 1)
        draw.rectangle([x0, y0, x1, y1], fill=fill, outline=border, width=border_w)
        if show_labels:
            badge_r = max(14, int(round(min(w, h) * 0.022)))
            rtl = canvas['reading_order'] == 'rtl'
            cx_b = (x1 - badge_r - 10) if rtl else (x0 + badge_r + 10)
            cy_b = y0 + badge_r + 10
            draw.ellipse([cx_b - badge_r, cy_b - badge_r, cx_b + badge_r, cy_b + badge_r], fill=accent)
            num_text = str(p['index'])
            draw.text((cx_b - 4 * len(num_text), cy_b - 6), num_text, fill=(0, 0, 0), font=font)
            info = f'#{p["index"]} {p["position_en"]} ({p["nai_anchor"]})'
            draw.text((x0 + 10, y1 - 20), info, fill=muted, font=font)
        if show_anchors:
            pcx = int(round(p['center']['x'] * w))
            pcy = int(round(p['center']['y'] * h))
            draw.ellipse([pcx - 5, pcy - 5, pcx + 5, pcy + 5], fill=accent)
    return img


def export_layout_png(layout, output_path, show_labels=True, show_anchors=False, dark_theme=False):
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img = render_layout_image(layout, show_labels=show_labels, show_anchors=show_anchors, dark_theme=dark_theme)
    img.save(path, format='PNG')
    return path


# ---- External Flagship LLM Bridge (Gemini / ChatGPT / Claude) ----

HANDBOOK_FILENAME = 'NAI_V5_旗舰模型分镜手册.md'

_FALLBACK_HANDBOOK = (
    '# NovelAI V5 漫画分镜与单图构图手册（旗舰模型精简版）\n\n'
    '- 二创同人请先联网核实角色标准 Danbooru 标签、默认外观与口癖；仅二创换发型时使用 `alternate hairstyle`，OC 或默认发型禁止添加。\n'
    '- 漫画模式：未锁定分格时先自主构思演出节奏（按需使用大小格反差、特写条或适度出框破格，非刚需），再按 `rk-comic-layout` 输出分格 JSON。\n'
    '- 两层架构：Base Prompt 控在 ~150 Token 内定蓝图，Character Prompts 一格一人按景别瘦身并标明 0.05–0.95 Custom 坐标；日语对白自然流畅、仅避繁难密集汉字；无需输出画幅/Steps/CFG 参数建议。\n'
    '- 末尾必须附带完整可解析的 ` ```nai-json ` 代码块（含 `base_prompt`, `uc`, `width`, `height`, `steps`, `scale`, `characters`）供 RK 图像编辑器一键生成可拖入 NovelAI 官网的分镜卡 PNG。'
)


def flagship_handbook_path():
    candidates = [
        rk_paths.BASE / HANDBOOK_FILENAME,
        rk_paths.BASE.parent / 'docs' / HANDBOOK_FILENAME,
        Path(__file__).resolve().parents[1] / 'docs' / HANDBOOK_FILENAME,
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def load_flagship_handbook():
    path = flagship_handbook_path()
    if path is not None:
        try:
            text = path.read_text(encoding='utf-8-sig').strip()
            if text:
                return text
        except OSError:
            pass
    return _FALLBACK_HANDBOOK


def build_external_ai_packet(
    layout=None,
    lock_layout=True,
    characters=None,
    single_mode=False,
    story_text='',
    include_handbook=False,
    templates=None,
):
    """Build a crisp prompt packet ready to paste into Gemini / ChatGPT / Claude web apps."""
    sections = []
    if include_handbook:
        sections.append(load_flagship_handbook())
        sections.append('---')

    norm = normalize_layout(layout, templates=templates) if layout else default_layout()
    active_chars = [c for c in (characters or []) if isinstance(c, dict) and str(c.get('name', '')).strip()]

    if single_mode:
        sections.append(
            '【模式：NovelAI V5 单图构图 & 姿势提示词（不要漫画分格）】\n'
            '请按单图模式创作：严禁输出漫画分格/沟槽词及 `rk-comic-layout`；'
            '如涉及二创角色请先联网核实标准标签与默认外观（非二创改发型勿写 `alternate hairstyle`）；'
            '无需输出分辨率/Steps/CFG 建议；末尾务必附带完整可解析的 ```nai-json 代码块（含角色 x/y 坐标）供 RK 图像编辑器一键生成导入 PNG。'
        )
    elif lock_layout and norm['panels']:
        compact_layout = {
            'schema': SCHEMA_VERSION,
            'template_id': norm['template_id'],
            'name': norm['name'],
            'canvas': norm['canvas'],
            'panels': [
                {
                    'index': p['index'],
                    'id': p['id'],
                    'rect': p['rect'],
                    'position_zh': p['position_zh'],
                    'position_en': p['position_en'],
                    'nai_anchor': p['nai_anchor'],
                    'center': p['center'],
                    'role': p.get('role', ''),
                }
                for p in norm['panels']
            ],
        }
        sections.append(
            '【模式：NovelAI V5 漫画分镜 · 已锁定 RK 分格布局】\n'
            '请严格基于以下已锁定的分格布局进行同人/原创漫画分镜创作（禁止增删或改动格数与几何方位），'
            '如涉及二创角色请先联网核实官方外观、Danbooru 标签与口癖；无需输出分辨率/Steps/CFG 建议；'
            '回复请包含更新了各格 `role` 的 ```rk-comic-layout``` 代码块，并在末尾附带完整可解析的 ```nai-json``` 代码块供 RK 一键生成分镜卡 PNG：\n\n'
            + format_layout_table(norm)
            + '\n\n```rk-comic-layout\n'
            + json.dumps(compact_layout, ensure_ascii=False, indent=2)
            + '\n```'
        )
    else:
        canvas = norm['canvas']
        bleed_txt = '满屏无外白边' if canvas['bleed'] else f'外边距 {canvas["margin_px"]}px'
        sections.append(
            '【模式：NovelAI V5 漫画分镜 · AI 自主构思分格】\n'
            f'目标画布参考：`{canvas["width"]}×{canvas["height"]}`、阅读顺序 `{canvas["reading_order"]}`、{bleed_txt}。\n'
            '请先根据剧情张力自主构思最合适的漫画格画法（可按需酌情加入特写条、大小格反差或适度出框大图，非刚需），'
            '如涉及二创角色请先联网核实标准标签、默认外观与口癖；无需输出分辨率/Steps/CFG 建议；'
            '回复请输出标准 ```rk-comic-layout``` 分格 JSON（可参考预设模板 ID 或设为 `"custom"` 自定义坐标），'
            '并在末尾附带完整可解析的 ```nai-json``` 代码块供 RK 一键生成分镜卡 PNG。'
        )

    if active_chars:
        clines = ['【附带 RK 人物预设（提及对应角色时请原样沿用固定外观标签与专属 UC）】']
        for ch in active_chars:
            parts = []
            if ch.get('appearance_tags', '').strip():
                parts.append('外观=' + ch['appearance_tags'].strip())
            if ch.get('undesired', '').strip():
                parts.append('UC=' + ch['undesired'].strip())
            if ch.get('persona', '').strip():
                parts.append('人设=' + ch['persona'].strip())
            clines.append(f'- {ch["name"].strip()}：' + '；'.join(parts))
        sections.append('\n'.join(clines))

    story = str(story_text or '').strip()
    if story:
        sections.append('【本页剧情 / 画面需求】\n' + story)
    else:
        sections.append('【本页剧情 / 画面需求】\n（在这里写你的同人作品名、出场角色与剧情想法…）')

    return '\n\n'.join(sections)

