"""Offline regression tests for the Comic Panel Layout Editor (backend geometry, AI injection/parsing, and Qt UI)."""
import http.server
import json
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

from _workspace import OUT, ROOT
from PIL import Image

from rk_chat import build_system_prompt, to_nai_format
from rk_comic_layout import (
    SCHEMA_VERSION,
    add_panel,
    auto_order_layout,
    build_external_ai_packet,
    build_layout_system_prompt,
    clear_layout_panels,
    default_templates,
    delete_panels,
    export_layout_png,
    extract_layout_from_text,
    flagship_handbook_path,
    layout_from_template,
    load_all_templates,
    load_flagship_handbook,
    merge_panels,
    normalize_layout,
    reorder_panel,
    save_custom_templates,
    split_panel,
    standardized_export_dict,
)

# 1. Built-in templates & deterministic RTL XY-cut reading order
builtins = default_templates()
assert len(builtins) >= 16
assert builtins[0]['id'] == 'blank_canvas' and len(builtins[0]['panels']) == 0

rtl_3 = layout_from_template('3_tall_right_2_left', templates=builtins)
assert rtl_3['panel_count'] == 3
assert rtl_3['panels'][0]['position_zh'] == '右侧通高竖格'
assert rtl_3['panels'][0]['rect']['x'] > 0.45
# Verify auto_order preserves true Japanese RTL order: tall right (#1) -> top-left (#2) -> bottom-left (#3)
shuffled = {**rtl_3, 'panels': [rtl_3['panels'][2], rtl_3['panels'][1], rtl_3['panels'][0]]}
reordered = auto_order_layout(shuffled)
assert reordered['panels'][0]['rect']['x'] > 0.45
assert reordered['panels'][1]['rect']['y'] < reordered['panels'][2]['rect']['y']

# 2. Blank canvas -> manual draw -> knife split -> merge -> reorder -> delete -> overlap warning
blank = clear_layout_panels(rtl_3)
assert blank['panel_count'] == 0 and blank['warnings']

step1 = add_panel(blank, {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 1.0}, role='全页起点')
assert step1['panel_count'] == 1
assert step1['panels'][0]['position_zh'] == '全页跨格'
assert step1['panels'][0]['nai_anchor'] == 'C3'
assert step1['panels'][0]['bbox_px'] == {'x': 0, 'y': 0, 'w': 832, 'h': 1216}

step2 = split_panel(step1, 0, orientation='h', ratio=0.4)
assert step2['panel_count'] == 2
assert step2['panels'][0]['rect']['y'] == 0.0
assert step2['panels'][1]['rect']['y'] > step2['panels'][0]['rect']['h']

step3 = split_panel(step2, 1, orientation='v', ratio=0.5)
assert step3['panel_count'] == 3
# In RTL mode, right half comes before left half
assert step3['panels'][1]['rect']['x'] > step3['panels'][2]['rect']['x']

merged = merge_panels(step3, [1, 2])
assert merged['panel_count'] == 2
assert abs(merged['panels'][1]['rect']['w'] - 1.0) < 0.01

swapped = reorder_panel(merged, 0, 1)
assert swapped['panels'][0]['rect']['y'] > swapped['panels'][1]['rect']['y']

deleted = delete_panels(swapped, [0])
assert deleted['panel_count'] == 1

overlapped = add_panel(deleted, {'x': 0.1, 'y': 0.0, 'w': 0.6, 'h': 0.5})
assert any('重叠' in w for w in overlapped['warnings'])

# 3. Custom template persistence & AI system prompt injection
save_custom_templates([{
    'id': 'user_hero_cutin',
    'name': '自定义切入三格',
    'best_for': '角色突然闯入镜头',
    'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'gutter_px': 14},
    'panels': [
        {'rect': {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 0.3}, 'role': '全景'},
        {'rect': {'x': 0.0, 'y': 0.32, 'w': 1.0, 'h': 0.25}, 'role': '眼神条'},
        {'rect': {'x': 0.0, 'y': 0.59, 'w': 1.0, 'h': 0.41}, 'role': '大特写'},
    ],
}])
all_tpls = load_all_templates()
assert any(t['id'] == 'user_hero_cutin' for t in all_tpls)

sys_auto = build_system_prompt('BASE_SYS', layout=step3, layout_mode='ai_auto', templates=all_tpls)
assert '4_manga_rhythm_1_2_1' in sys_auto
assert 'user_hero_cutin' in sys_auto
assert 'rk-comic-layout' in sys_auto
assert '出框破格大图' in sys_auto and '不要被模板写死' in sys_auto

sys_locked = build_system_prompt('BASE_SYS', layout=step3, layout_mode='locked', templates=all_tpls)
assert '用户已锁定分格' in sys_locked
assert step3['panels'][0]['nai_anchor'] in sys_locked
assert 'BASE_SYS' in sys_locked

sys_off = build_system_prompt('BASE_SYS', layout=step3, layout_mode='off', templates=all_tpls)
assert sys_off == 'BASE_SYS'

# 4. Standardized AI reply parsing (template hydration + custom rects + NAI prompt extraction skips layout JSON)
ai_shorthand_reply = (
    '我为这段剧情选择了经典的「上通栏+下两格」模板。\n\n'
    '```rk-comic-layout\n'
    '{\n'
    '  "schema": "rk_comic_layout_v1",\n'
    '  "template_id": "3_top_wide_bottom_2",\n'
    '  "panels": [\n'
    '    {"index": 1, "role": "雨夜教室全景"},\n'
    '    {"index": 2, "role": "女主转身发问"},\n'
    '    {"index": 3, "role": "男主低头递伞"}\n'
    '  ]\n'
    '}\n'
    '```\n\n'
    '```text\nfull-bleed comic page, 2people, rainy_classroom\n```'
)
parsed_tpl = extract_layout_from_text(ai_shorthand_reply, templates=all_tpls)
assert parsed_tpl is not None
assert parsed_tpl['template_id'] == '3_top_wide_bottom_2'
assert parsed_tpl['panel_count'] == 3
assert parsed_tpl['panels'][0]['role'] == '雨夜教室全景'
assert parsed_tpl['panels'][0]['rect']['w'] >= 0.98
# Ensure NAI prompt copy cleanly ignores rk-comic-layout JSON block
assert to_nai_format(ai_shorthand_reply) == 'full-bleed comic page, 2people, rainy classroom'

# Custom percentage-style coordinates from an LLM
ai_custom_reply = (
    '```json\n'
    '{"schema": "rk_comic_layout_v1", "template_id": "custom", "panels": ['
    '{"index": 1, "rect": {"x": 0, "y": 0, "w": 100, "h": 45}, "role": "上格"},'
    '{"index": 2, "rect": {"x": 0, "y": 48, "w": 100, "h": 52}, "role": "下格"}'
    ']}\n'
    '```'
)
parsed_custom = extract_layout_from_text(ai_custom_reply, templates=all_tpls)
assert parsed_custom is not None and parsed_custom['panel_count'] == 2
assert abs(parsed_custom['panels'][0]['rect']['h'] - 0.45) < 0.001

# 5. PNG blueprint export & synergy with NovelAI V5 importable PNG card (rk_nai_card)
png_path = OUT / 'comic_layout_blueprint.png'
export_layout_png(parsed_tpl, png_path, show_labels=True, show_anchors=True)
with Image.open(png_path) as im:
    assert im.size == (832, 1216)

from rk_nai_card import parse_external_storyboard_reply, parse_nai_recipe, write_nai_png

combined_reply = (
    ai_shorthand_reply
    + '\n\n```nai-json\n'
    + json.dumps({
        'base_prompt': 'full-bleed comic page, 3 panels, rainy classroom',
        'uc': 'lowres, white border',
        'width': 832,
        'height': 1216,
        'steps': 28,
        'scale': 5.5,
        'characters': [
            {'label': 'Panel 2', 'prompt': 'Panel 2 right, 1girl, silver hair'},
            {'label': 'Panel 3', 'prompt': 'Panel 3 left, 1boy, holding umbrella'},
        ],
    }, ensure_ascii=False)
    + '\n```'
)
# Both parsers cleanly coexist on the same reply and inherit exact panel centers from active layout!
parsed_both_layout = extract_layout_from_text(combined_reply, templates=all_tpls)
parsed_both_nai = parse_nai_recipe(combined_reply, layout=parsed_both_layout)
assert parsed_both_layout is not None and parsed_both_layout['panel_count'] == 3
assert parsed_both_nai is not None and len(parsed_both_nai['characters']) == 2
assert abs(parsed_both_nai['characters'][0]['x'] - parsed_both_layout['panels'][1]['center']['x']) <= 0.02
assert abs(parsed_both_nai['characters'][1]['x'] - parsed_both_layout['panels'][2]['center']['x']) <= 0.02
nai_card_out = OUT / 'comic_with_nai_metadata.png'
written_card = write_nai_png(parsed_both_nai, destination=nai_card_out, seed=123456, layout=parsed_both_layout)
assert written_card['verified'] and Path(written_card['path']).is_file()

# 5b. External flagship LLM handbook + export packet + unified storyboard card parser
hb_path = flagship_handbook_path()
assert hb_path is not None and hb_path.is_file()
hb_text = load_flagship_handbook()
assert 'alternate hairstyle' in hb_text and 'rk-comic-layout' in hb_text and 'nai-json' in hb_text

pkt_locked = build_external_ai_packet(
    layout=parsed_both_layout,
    lock_layout=True,
    characters=[{'name': '白羽', 'appearance_tags': '1girl, silver hair', 'undesired': 'short hair', 'persona': '冷静'}],
    story_text='雨夜教室重逢',
    include_handbook=True,
    templates=all_tpls,
)
assert 'NovelAI V5 漫画分镜与单图构图手册' in pkt_locked
assert '已锁定 RK 分格布局' in pkt_locked and 'rk-comic-layout' in pkt_locked and '白羽' in pkt_locked and '雨夜教室重逢' in pkt_locked

pkt_single = build_external_ai_packet(layout=parsed_both_layout, single_mode=True, story_text='天台夕阳回眸')
assert '单图构图' in pkt_single and 'rk-comic-layout' in pkt_single and '严禁输出漫画分格' in pkt_single

ext_parsed = parse_external_storyboard_reply(combined_reply, templates=all_tpls)
assert ext_parsed['layout'] is not None and ext_parsed['recipe'] is not None
assert '3 格' in ext_parsed['summary'] and '2 个角色槽' in ext_parsed['summary']

# 5c. Bare JSON (copied without code fences), trailing commas, aliases, unified rk_storyboard_card_v1 & CLI
from rk_prompts import inspect_image
from rk_nai_card import STORYBOARD_CARD_SCHEMA, parse_external_storyboard_file

bare_nai_json = '''{
  "base_caption": "full color, color manga page, sunset rooftop",
  "undesired": "lowres, white border",
  "width": 832,
  "height": 1216,
  "steps": 28,
  "cfg": 5.5,
  "character_prompts": [
    {
      "label": "Panel 1 right",
      "positive": "Panel 1 right, 1girl, silver hair, smiling",
      "uc": "",
      "anchor": "D2",
    },
  ],
}'''
bare_ext = parse_external_storyboard_reply(bare_nai_json, templates=all_tpls)
assert bare_ext['recipe'] is not None
assert bare_ext['recipe']['base_prompt'].startswith('full color, color manga page')
assert bare_ext['recipe']['uc'] == 'lowres, white border'
assert len(bare_ext['recipe']['characters']) == 1
assert abs(bare_ext['recipe']['characters'][0]['x'] - 0.7) <= 0.01
assert abs(bare_ext['recipe']['characters'][0]['y'] - 0.3) <= 0.01

unified_card_obj = {
    'schema': STORYBOARD_CARD_SCHEMA,
    'title': '雨夜教室重逢',
    'mode': 'comic',
    'layout': standardized_export_dict(parsed_both_layout),
    'nai': {
        'base_prompt': 'full color, color manga page, cel shading, full-bleed comic page, 3 panels',
        'uc': 'lowres, white border, monochrome',
        'width': 832,
        'height': 1216,
        'steps': 28,
        'scale': 5.5,
        'characters': [
            {'label': 'Panel 2', 'prompt': 'Panel 2, 1girl, silver hair, holding umbrella', 'uc': '', 'panel': 2},
            {'label': 'Panel 3', 'prompt': 'Panel 3, 1boy, dark hair, turning head', 'uc': '', 'panel': 3},
        ],
    },
}
unified_json_path = OUT / 'unified_storyboard_card.json'
unified_json_path.write_text(json.dumps(unified_card_obj, ensure_ascii=False, indent=2), encoding='utf-8')
parsed_file = parse_external_storyboard_file(unified_json_path, templates=all_tpls)
assert parsed_file['layout'] is not None and parsed_file['layout']['panel_count'] == 3
assert parsed_file['recipe'] is not None and len(parsed_file['recipe']['characters']) == 2
assert abs(parsed_file['recipe']['characters'][0]['x'] - parsed_file['layout']['panels'][1]['center']['x']) <= 0.02

# Single-image unified card (mode='single', layout=None)
single_card_obj = {
    'schema': STORYBOARD_CARD_SCHEMA,
    'title': '天台回眸单图',
    'mode': 'single',
    'layout': None,
    'nai': {
        'base_prompt': '1girl, rooftop sunset, golden hour, cowboy shot, looking back',
        'uc': 'comic, manga, multiple panels, speech bubble',
        'width': 832,
        'height': 1216,
        'steps': 28,
        'scale': 5.5,
        'characters': [
            {'label': '白羽', 'prompt': '1girl, silver hair, windblown hair', 'uc': '', 'x': 0.5, 'y': 0.45},
        ],
    },
}
parsed_single_unified = parse_external_storyboard_reply(json.dumps(single_card_obj, ensure_ascii=False), templates=all_tpls)
assert parsed_single_unified['layout'] is None
assert parsed_single_unified['recipe'] is not None and len(parsed_single_unified['recipe']['characters']) == 1

# CLI validator & PNG builder (tools/make_nai_card.py)
cli_script = ROOT / 'tools' / 'make_nai_card.py'
assert cli_script.is_file()
cli_out_png = OUT / 'cli_generated_card.png'
proc_ok = subprocess.run(
    [sys.executable, '-X', 'utf8', str(cli_script), str(unified_json_path), '-o', str(cli_out_png), '--seed', '424242'],
    capture_output=True,
    text=True,
    encoding='utf-8',
    check=False,
)
assert proc_ok.returncode == 0, f'CLI failed: {proc_ok.stdout}\n{proc_ok.stderr}'
cli_report = json.loads(proc_ok.stdout)
assert cli_report['ok'] is True and cli_report['verified'] is True
assert cli_report['panel_count'] == 3 and cli_report['character_count'] == 2
assert cli_out_png.is_file()
cli_inspected = inspect_image(cli_out_png)
assert cli_inspected.get('records') and len(cli_inspected['records'][0]['characters']) == 2

bad_json_path = OUT / 'invalid_storyboard.json'
bad_json_path.write_text('{"hello": "world"}', encoding='utf-8')
proc_bad = subprocess.run(
    [sys.executable, '-X', 'utf8', str(cli_script), str(bad_json_path)],
    capture_output=True,
    text=True,
    encoding='utf-8',
    check=False,
)
assert proc_bad.returncode == 1
bad_report = json.loads(proc_bad.stdout)
assert bad_report['ok'] is False and bad_report.get('error')

# Verify Antigravity project skill exists with valid YAML frontmatter
skill_md = ROOT / '.agents' / 'skills' / 'nai-storyboard-card' / 'SKILL.md'
assert skill_md.is_file()
skill_text = skill_md.read_text(encoding='utf-8')
assert skill_text.startswith('---\nname: nai-storyboard-card\n')
assert 'rk_storyboard_card_v1' in skill_text and 'tools/make_nai_card.py' in skill_text

# 6. Full Qt Offscreen UI + Mock AI Auto-Plan & Locked Injection Loop
received = []


class MockLayoutHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0'))
        body = json.loads(self.rfile.read(length).decode('utf-8'))
        received.append(body)
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        reply = ai_shorthand_reply
        resp = {
            'choices': [{'message': {'content': reply}, 'finish_reason': 'stop'}],
            'usage': {'completion_tokens': 88},
        }
        self.wfile.write(json.dumps(resp).encode('utf-8'))


class ReusableTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


server = ReusableTCPServer(('127.0.0.1', 0), MockLayoutHandler)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
base_url = f'http://127.0.0.1:{port}/v1'

try:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from rk_studio import StudioWindow, configure_app

    class TestWindow(StudioWindow):
        def save_settings(self):
            pass

        def save_history(self):
            pass

        def notice(self, text, error=False):
            if error:
                raise AssertionError(text)
            self.task_text.setText(text)

        def on_error(self, text):
            raise AssertionError(text)

    app = QApplication([])
    configure_app(app)
    w = TestWindow(False)
    w.show()
    w.navigate('chat')
    chat = w.chat
    studio = chat.layout_studio

    # Open Layout Studio tab & test template selection + clear + split + undo
    chat.open_layout_studio()
    assert chat.workspace_tabs.currentWidget() is studio
    studio.apply_template('1_full_splash')
    assert studio.layout_data()['panel_count'] == 1
    studio._quick_split('h')
    assert studio.layout_data()['panel_count'] == 2
    studio.canvas_undo()
    assert studio.layout_data()['panel_count'] == 1

    # Configure mock local endpoint & trigger one-click AI Story-to-Layout planning
    chat.provider.setCurrentText('自定义兼容服务')
    chat.endpoint.setText(base_url)
    chat.model.setText('deepseek-chat')
    chat.stream_check.setChecked(False)
    chat.key.setText('')

    studio.story_input.setText('雨夜教室门口两人重逢，先定景再双人对话交锋。')
    studio._trigger_ai_plan()
    for _ in range(200):
        QTest.qWait(25)
        if chat.worker is None:
            break
    assert chat.worker is None
    assert len(received) == 1
    # Verify template catalog was pre-injected into system prompt
    sys_sent_1 = received[0]['messages'][0]['content']
    assert '3_top_wide_bottom_2' in sys_sent_1 and 'user_hero_cutin' in sys_sent_1
    # Verify AI standardized JSON was automatically parsed and applied to the interactive canvas!
    assert studio.layout_data()['template_id'] == '3_top_wide_bottom_2'
    assert studio.layout_data()['panel_count'] == 3
    assert studio.layout_data()['panels'][0]['role'] == '雨夜教室全景'

    QTest.qWait(150)
    w.grab().save(str(OUT / 'comic_layout_studio_full.png'))

    # Also capture minimum window size (1100x740) in Layout Studio
    w.resize(1100, 740)
    QTest.qWait(150)
    assert w.width() == 1100 and w.height() == 740
    w.grab().save(str(OUT / 'comic_layout_studio_min.png'))

    # Lock layout & switch to Chat tab, then send a message and verify locked coordinates are injected
    w.resize(1480, 960)
    studio.btn_lock_go.click()
    QTest.qWait(100)
    assert chat.workspace_tabs.currentIndex() == 0
    assert chat.current_layout_mode() == 'locked'
    w.grab().save(str(OUT / 'chat_with_layout_bar.png'))

    chat.composer.setPlainText('按照锁定分格写出详细 NAI V5 提示词')
    chat.send_btn.click()
    for _ in range(200):
        QTest.qWait(25)
        if chat.worker is None:
            break
    assert len(received) == 2
    sys_sent_2 = received[1]['messages'][0]['content']
    assert '用户已锁定分格' in sys_sent_2
    assert '雨夜教室全景' in sys_sent_2
    assert SCHEMA_VERSION in sys_sent_2

    # Switch to standalone single-image pose preset -> comic strip auto-hides, layout_mode becomes 'off', no comic layout injected
    single_idx = chat.mode_box.findData('nai_v5_single')
    assert single_idx >= 0
    chat.mode_box.setCurrentIndex(single_idx)
    QTest.qWait(80)
    assert chat.current_layout_mode() == 'off'
    assert not chat.layout_strip_widget.isVisible()

    chat.composer.setPlainText('夕阳天台双人并肩单图构图与姿势')
    chat.send_btn.click()
    for _ in range(200):
        QTest.qWait(25)
        if chat.worker is None:
            break
    assert len(received) == 3
    sys_sent_3 = received[2]['messages'][0]['content']
    assert '单张插画构图与姿势提示词助手' in sys_sent_3
    assert SCHEMA_VERSION not in sys_sent_3 and '用户已锁定分格' not in sys_sent_3

    # Switch back to comic storyboard preset -> restores previous 'locked' mode and shows strip again
    chat.mode_box.setCurrentIndex(chat.mode_box.findData('nai_v5_comic'))
    QTest.qWait(80)
    assert chat.current_layout_mode() == 'locked'
    assert chat.layout_strip_widget.isVisible()

    # Test one-click External Flagship AI storyboard card import (updates canvas + creates draggable NAI PNG + session card)
    ext_res = chat.import_external_storyboard(combined_reply, apply_layout=True, create_png=True, save_to_session=True)
    assert ext_res is not None
    assert ext_res['layout']['panel_count'] == 3
    assert ext_res['card'] is not None and Path(ext_res['card']['path']).is_file()
    assert chat.session['messages'][-1]['model'] == '外部旗舰 AI 导入'
    assert Path(chat.session['messages'][-1]['nai_png']).is_file()

    # Test drag-and-drop / file import of unified rk_storyboard_card_v1 JSON directly onto ChatPage
    assert chat.acceptDrops()
    file_res = chat.import_external_storyboard_file(str(unified_json_path))
    assert file_res is not None
    assert file_res['layout']['panel_count'] == 3
    assert file_res['card'] is not None and Path(file_res['card']['path']).is_file()
    assert unified_json_path.name in chat.session['messages'][-1]['model']
    assert Path(chat.session['messages'][-1]['nai_png']).is_file()
    QTest.qWait(120)
    w.grab().save(str(OUT / 'external_storyboard_card_preview.png'))

    assert w.close()
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    app.shutdown()
finally:
    server.shutdown()
    server.server_close()

print(
    'COMIC_LAYOUT_OK: templates/xy-cut-rtl/draw-split-merge-undo/custom-templates/prompt-injection/json-hydration/png-export/ai-plan-ui/locked-chat-loop',
    flush=True,
)
