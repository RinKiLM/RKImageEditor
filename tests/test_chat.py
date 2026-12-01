"""Offline regression tests for the NovelAI V5 Creative Assistant (backend + Qt UI)."""
import http.server
import json
import os
import socketserver
import threading
import time
from pathlib import Path
from unittest.mock import patch

from _workspace import OUT
from PIL import Image, PngImagePlugin

import nai_metadata_tool as meta_core
from rk_nai_card import parse_nai_recipe, write_nai_png
from rk_prompts import inspect_image
from rk_chat import (
    DEFAULT_V5_EXAMPLE,
    build_system_prompt,
    check_tags_vocab,
    default_presets,
    delete_session,
    extract_image_context,
    list_sessions,
    load_characters,
    load_presets,
    load_session,
    make_chat_payload,
    new_session,
    save_characters,
    save_presets,
    save_session,
    session_to_markdown,
    stream_chat,
    to_danbooru_format,
    to_nai_format,
)

# 1. Built-in NovelAI V5 presets & character prompt injection
presets = load_presets()
assert len(presets) == 4 and presets[0]['id'] == 'nai_v5_comic' and presets[1]['id'] == 'nai_v5_single'
assert 'NovelAI Diffusion V5' in presets[0]['system_prompt']
assert 'full-bleed comic page' in presets[0]['system_prompt']
assert '1471 Token' in presets[0]['system_prompt']
assert 'alternate hairstyle' in presets[0]['system_prompt']
assert '原创角色（OC）' in presets[0]['system_prompt'] and '不强制全写平假名' in presets[0]['system_prompt']
assert '出框破格大图' in presets[0]['system_prompt']
assert '**参数建议**' not in presets[0]['system_prompt'] and '无需在正文中额外输出分辨率' in presets[0]['system_prompt']
assert 'furigana' in presets[0]['system_prompt']
assert '严禁输出' in presets[1]['system_prompt'] and 'Custom' in presets[1]['system_prompt']
assert '原创角色（OC）' in presets[1]['system_prompt']
assert '**参数建议**' not in presets[1]['system_prompt'] and '无需在正文中额外输出分辨率' in presets[1]['system_prompt']
assert '平假名' in presets[2]['system_prompt'] and '不必强制全用平假名' in presets[2]['system_prompt']

custom_presets = save_presets(presets + [{
    'id': 'custom_manga_4koma',
    'name': '4格漫画专用',
    'summary': '测试自定义预设',
    'system_prompt': '输出 4koma 布局。',
    'temperature': 0.65,
    'top_p': 0.9,
}])
assert any(p['id'] == 'custom_manga_4koma' for p in load_presets())

chars = save_characters([
    {
        'id': 'char_alice',
        'name': '白羽',
        'appearance_tags': '1girl, silver long hair, red eyes, black ribbon',
        'undesired': 'short hair, blue eyes',
        'persona': '冷静毒舌，自称“我”，习惯称对方为“喂”。',
    },
    {
        'id': 'char_ren',
        'name': '莲',
        'appearance_tags': '1boy, messy dark hair, amber eyes',
        'undesired': '',
        'persona': '随和爱吐槽。',
    },
])
assert len(load_characters()) == 2
merged_sys = build_system_prompt(presets[0]['system_prompt'], chars)
assert 'silver long hair' in merged_sys and '角色专属负面词（UC）' in merged_sys and '冷静毒舌' in merged_sys

# 2. Image NAI metadata extraction & vocabulary check
fixture_png = OUT / 'nai_v5_fixture.png'
pnginfo = PngImagePlugin.PngInfo()
pnginfo.add_text('Software', 'NovelAI')
pnginfo.add_itxt('Comment', json.dumps({
    'prompt': '2girls, comic, multiple panels, classroom, sunset lighting',
    'uc': 'lowres, bad anatomy',
    'v4_prompt': {
        'caption': {
            'base_caption': '2girls, comic, multiple panels, classroom, sunset lighting',
            'char_captions': [
                {'char_caption': '1girl, silver long hair, red eyes', 'centers': [{'x': 0.3, 'y': 0.5}]},
            ],
        }
    },
    'v4_negative_prompt': {
        'caption': {
            'base_caption': 'lowres, bad anatomy',
            'char_captions': [{'char_caption': 'blue eyes', 'centers': []}],
        }
    },
}))
Image.new('RGB', (96, 80), (110, 130, 200)).save(fixture_png, pnginfo=pnginfo)
ctx_text = extract_image_context(fixture_png, include_metadata=True)
assert '原图 Base Prompt' in ctx_text and 'multiple panels' in ctx_text
assert '原图 Character 1：1girl, silver long hair, red eyes' in ctx_text

sample_reply = (
    '分镜说明：俯拍双人互动。\n\n'
    '```text\n1girl, long_hair, blue_eyes, custom_v5_panel_layout, Text: "Hello!"\n```'
)
assert to_nai_format(sample_reply) == '1girl, long hair, blue eyes, custom v5 panel layout, Text: "Hello!"'
assert 'long_hair' in to_danbooru_format(sample_reply)
vocab_res = check_tags_vocab(sample_reply)
assert '1girl' in vocab_res['matched'] and 'long_hair' in vocab_res['matched']
assert 'custom_v5_panel_layout' in vocab_res['unmatched']

# 2b. NovelAI V5 recipe parsing (both nai-json and Markdown fallback) & PNG metadata generation
json_recipe = parse_nai_recipe(DEFAULT_V5_EXAMPLE[1]['content'])
assert json_recipe is not None and len(json_recipe['characters']) == 2
assert json_recipe['width'] == 1216 and json_recipe['height'] == 832
assert json_recipe['characters'][0]['x'] == 0.75 and 'おそいです' in json_recipe['characters'][0]['prompt']

md_only = (
    '推荐尺寸 832×1216，Steps: 28，Prompt Guidance: 5.5。\n'
    '### Base Prompt\n```text\nfull-bleed comic page, 2girls, two panels\n```\n'
    '### Character 1 (Panel 1 top right)\n```text\nPanel 1 right, 1girl, silver hair\n```\n'
    '### Character 1 UC\n```text\nshort hair\n```\n'
    '### Character 2 (Panel 2 bottom left)\n```text\nPanel 2 left, 1girl, dark hair\n```\n'
    '### 全局负面提示词（UC）\n```text\nlowres, white border, furigana\n```'
)
md_recipe = parse_nai_recipe(md_only)
assert md_recipe is not None and len(md_recipe['characters']) == 2
assert md_recipe['characters'][0]['x'] == 0.75 and md_recipe['characters'][0]['y'] == 0.25
assert md_recipe['characters'][0]['uc'] == 'short hair'
assert md_recipe['characters'][1]['x'] == 0.25 and md_recipe['characters'][1]['y'] == 0.75

nai_png_out = OUT / 'generated_nai_v5_card.png'
built = write_nai_png(json_recipe, destination=nai_png_out, seed=424242)
assert Path(built['path']).is_file()
meta_check = meta_core.inspect(nai_png_out)
assert meta_check['size'] == [1216, 832]
assert meta_check['png_text']['Software'] == 'NovelAI'
comment_obj = json.loads(meta_check['png_text']['Comment'])
assert comment_obj['v4_prompt']['use_coords'] is True
assert len(comment_obj['v4_prompt']['caption']['char_captions']) == 2
assert comment_obj['v4_prompt']['caption']['char_captions'][0]['centers'] == [{'x': 0.75, 'y': 0.5}]
assert 'おそいです' in comment_obj['v4_prompt']['caption']['char_captions'][0]['char_caption']
inspected = inspect_image(nai_png_out)
assert inspected['has_prompt'] and len(inspected['records'][0]['characters']) == 2

# 3. Local mock HTTP server for SSE chat/completions, SSE responses, non-SSE JSON, redirect, and cancel
received_requests = []


class MockHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0'))
        body = json.loads(self.rfile.read(length).decode('utf-8'))
        received_requests.append((self.path, dict(self.headers), body))

        if self.path.startswith('/redirect'):
            self.send_response(302)
            self.send_header('Location', 'http://127.0.0.1/other')
            self.end_headers()
            return

        if body.get('model') == 'slow-cancel-model':
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.end_headers()
            for idx in range(10):
                chunk = {'choices': [{'delta': {'content': f'chunk{idx} '}}]}
                try:
                    self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode('utf-8'))
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.06)
            return

        if self.path.endswith('/responses'):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.end_headers()
            events = [
                {'type': 'response.output_text.delta', 'delta': 'Responses '},
                {'type': 'response.output_text.delta', 'delta': 'V5 OK'},
                {'type': 'response.completed', 'response': {'usage': {'output_tokens': 12}}},
            ]
            for ev in events:
                self.wfile.write(('data: ' + json.dumps(ev) + '\n\n').encode('utf-8'))
                self.wfile.flush()
            return

        if body.get('stream'):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.end_headers()
            chunks = [
                {'provider': 'DeepInfra', 'choices': [{'delta': {'reasoning_content': '规划分镜节奏…'}}]},
                {'provider': 'DeepInfra', 'choices': [{'delta': {'content': '```text\n1girl, '}}]},
                {'provider': 'DeepInfra', 'choices': [{'delta': {'content': 'comic, multiple_panels\n```'}}]},
                {'provider': 'DeepInfra', 'choices': [{'delta': {}, 'finish_reason': 'stop'}], 'usage': {'completion_tokens': 24}},
            ]
            for ch in chunks:
                self.wfile.write(('data: ' + json.dumps(ch) + '\n\n').encode('utf-8'))
                self.wfile.flush()
            self.wfile.write(b'data: [DONE]\n\n')
            self.wfile.flush()
            return

        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        resp = {
            'choices': [{'message': {'content': 'Non-stream reply OK'}, 'finish_reason': 'stop'}],
            'usage': {'completion_tokens': 7},
        }
        self.wfile.write(json.dumps(resp).encode('utf-8'))


class ReusableTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


server = ReusableTCPServer(('127.0.0.1', 0), MockHandler)
port = server.server_address[1]
srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
srv_thread.start()
base_url = f'http://127.0.0.1:{port}/v1'

try:
    # 3a. Streaming chat/completions + attached image
    deltas = []
    res = stream_chat(
        [{'role': 'user', 'content': '帮我设计一个两格校园漫画'}],
        {
            'provider': '自定义兼容服务',
            'url': base_url,
            'model': 'deepseek-chat',
            'protocol': 'chat',
            'stream': True,
            'attach_image_path': str(fixture_png),
        },
        key='secret-chat-key-1234',
        system_prompt=merged_sys,
        on_delta=lambda c, r: deltas.append((c, r)),
    )
    assert '1girl, comic, multiple_panels' in res['content']
    assert '规划分镜节奏' in res['reasoning']
    assert res['provider'] == 'DeepInfra'
    assert res['usage']['completion_tokens'] == 24 and not res['stopped']
    assert len(deltas) >= 3
    # Verify attached image was encoded as JPEG data URL (EXIF/PNG text stripped)
    last_user_content = received_requests[-1][2]['messages'][-1]['content']
    assert isinstance(last_user_content, list) and last_user_content[1]['image_url']['url'].startswith('data:image/jpeg;base64,')

    # 3a-2. OpenRouter provider routing + modular prompt assembly (examples + post_history + character binding)
    _, routed_payload = make_chat_payload(
        [{'role': 'user', 'content': '测试分镜：白羽站在雨中'}],
        {
            'provider': 'OpenRouter',
            'url': 'https://openrouter.ai/api/v1',
            'model': 'deepseek/deepseek-v4.1-flash',
            'protocol': 'chat',
            'openrouter_reasoning': 'none',
            'openrouter_provider_order': 'deepinfra, fireworks',
            'openrouter_provider_ignore': 'novita',
            'openrouter_allow_fallbacks': False,
            'examples': DEFAULT_V5_EXAMPLE,
            'post_history': '尾注测试提醒',
            'characters': chars[:1],
        },
        system_prompt='系统规则',
        stream=True,
    )
    assert routed_payload['provider'] == {'order': ['deepinfra', 'fireworks'], 'ignore': ['novita'], 'allow_fallbacks': False}
    assert routed_payload['reasoning'] == {'effort': 'none'}
    assert routed_payload['messages'][0] == {'role': 'system', 'content': '系统规则'}
    assert routed_payload['messages'][1]['role'] == 'user' and routed_payload['messages'][2]['role'] == 'assistant'
    assert '已勾选出场角色预设' in routed_payload['messages'][3]['content']
    assert 'silver long hair' in routed_payload['messages'][3]['content']
    assert 'short hair, blue eyes' in routed_payload['messages'][3]['content']
    assert routed_payload['messages'][-1] == {'role': 'system', 'content': '尾注测试提醒'}

    # 3a-3. DeepSeek thinking automatically lifts low max_output_tokens budget (>= 16384) to prevent truncation
    _, ds_think_payload = make_chat_payload(
        [{'role': 'user', 'content': '复杂六格分镜'}],
        {
            'provider': 'DeepSeek',
            'url': 'https://api.deepseek.com',
            'model': 'deepseek-chat',
            'protocol': 'chat',
            'max_output_tokens': 4096,
            'deepseek_thinking': True,
        },
        system_prompt='系统规则',
        stream=True,
    )
    assert ds_think_payload['max_tokens'] >= 16384
    assert ds_think_payload['thinking'] == {'type': 'enabled'}

    # 3b. Streaming responses protocol
    res_resp = stream_chat(
        [{'role': 'user', 'content': 'hello'}],
        {'provider': '自定义兼容服务', 'url': base_url, 'model': 'grok-4.7', 'protocol': 'responses', 'stream': True},
        key='',
        system_prompt='sys',
    )
    assert res_resp['content'] == 'Responses V5 OK' and res_resp['usage']['output_tokens'] == 12

    # 3c. Non-streaming JSON fallback
    res_plain = stream_chat(
        [{'role': 'user', 'content': 'hello'}],
        {'provider': '自定义兼容服务', 'url': base_url, 'model': 'deepseek-chat', 'protocol': 'chat', 'stream': False},
        key='',
    )
    assert res_plain['content'] == 'Non-stream reply OK'

    # 3d. Immediate mid-stream cancellation keeps partial text
    stop_ev = threading.Event()
    got = []

    def on_cancel_delta(c, _r):
        got.append(c)
        if len(got) >= 2:
            stop_ev.set()

    res_cancel = stream_chat(
        [{'role': 'user', 'content': 'cancel test'}],
        {'provider': '自定义兼容服务', 'url': base_url, 'model': 'slow-cancel-model', 'protocol': 'chat', 'stream': True},
        key='',
        stop=stop_ev,
        on_delta=on_cancel_delta,
    )
    assert res_cancel['stopped'] and 'chunk0' in res_cancel['content'] and 'chunk9' not in res_cancel['content']

    # 3e. Security: block remote HTTP and block redirect
    try:
        stream_chat([{'role': 'user', 'content': 'hi'}], {'url': 'http://example.com/v1', 'model': 'm', 'protocol': 'chat'}, key='k')
        raise AssertionError('remote HTTP should be rejected')
    except ValueError:
        pass
    try:
        stream_chat([{'role': 'user', 'content': 'hi'}], {'url': f'http://127.0.0.1:{port}/redirect', 'model': 'm', 'protocol': 'chat'}, key='k')
        raise AssertionError('redirect should be rejected')
    except RuntimeError:
        pass

    # 4. Session persistence & Markdown export
    sess = save_session(new_session(title='校园篇第1话', preset_id='nai_v5_comic', character_ids=['char_alice']))
    sess['messages'].append({'role': 'user', 'content': '第一格特写'})
    sess['messages'].append({'role': 'assistant', 'content': res['content'], 'reasoning': res['reasoning'], 'model': 'deepseek-chat'})
    save_session(sess)
    assert any(s['id'] == sess['id'] for s in list_sessions())
    reloaded = load_session(sess['id'])
    assert len(reloaded['messages']) == 2
    md = session_to_markdown(reloaded)
    assert '# 校园篇第1话' in md and '思考过程' in md and 'secret-chat-key-1234' not in md
    delete_session(sess['id'])

    # 5. Offscreen Qt UI & independent concurrent worker check
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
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

    # Check image context bridge & character toggle
    w.set_image(str(fixture_png))
    assert fixture_png.name in chat.context_status.text()
    assert chat.char_list.count() == 2
    chat.char_list.item(0).setCheckState(Qt.CheckState.Checked)
    assert '白羽' in chat.context_status.text()
    chat.insert_image_metadata()
    assert '原图 Base Prompt' in chat.composer.toPlainText()

    # Configure mock local endpoint & simulate an active global GPU task (w.busy = True)
    chat.provider.setCurrentText('自定义兼容服务')
    chat.endpoint.setText(base_url)
    chat.model.setText('deepseek-chat')
    chat.key.setText('ui-fixture-secret')
    chat.remember.setChecked(False)
    assert 'ui-fixture-secret' not in json.dumps(chat.settings())

    w.busy = True  # Independent chat worker MUST still run while main task lock is busy!
    chat.send_btn.click()
    for _ in range(200):
        QTest.qWait(25)
        if chat.worker is None:
            break
    w.busy = False
    assert chat.worker is None
    assert len(chat.session['messages']) == 2
    assert '1girl, comic, multiple_panels' in chat.session['messages'][1]['content']
    assert chat.session['messages'][1]['provider'] == 'DeepInfra'
    assert Path(chat.session['messages'][1].get('nai_png', '')).is_file()
    assert 'ui-fixture-secret' not in json.dumps(chat.session)
    # Verify checked character preset was injected into the outgoing API payload (without polluting saved user text)
    last_ui_req = received_requests[-1][2]
    assert 'silver long hair' in last_ui_req['messages'][0]['content']
    assert '已勾选出场角色预设' in last_ui_req['messages'][-2]['content']
    assert '已勾选出场角色预设' not in chat.session['messages'][0]['content']

    # Verify collapsible reasoning card: collapsed by default after completion, clickable to expand/collapse
    QTest.qWait(50)
    asst_card = chat.chat_layout.itemAt(1).widget()
    assert not asst_card.reason_frame.isHidden()
    assert asst_card.reason_body.isHidden()
    asst_card.reason_toggle.click()
    assert not asst_card.reason_body.isHidden()
    asst_card.reason_toggle.click()
    assert asst_card.reason_body.isHidden()

    # Test Continue generation appends seamlessly to the assistant message
    chat._continue_message(1)
    for _ in range(200):
        QTest.qWait(25)
        if chat.worker is None:
            break
    assert chat.worker is None and len(chat.session['messages']) == 2
    assert chat.session['messages'][1]['content'].count('multiple_panels') == 2
    assert Path(chat.session['messages'][1].get('nai_png', '')).is_file()

    QTest.qWait(200)
    w.grab().save(str(OUT / 'chat_full_preview.png'))
    w.resize(1100, 740)
    QTest.qWait(150)
    assert w.width() == 1100 and w.height() == 740
    w.grab().save(str(OUT / 'chat_minimum_preview.png'))

    assert w.close()
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    app.shutdown()
finally:
    server.shutdown()
    server.server_close()

print(
    'CHAT_OK: v5-presets/characters/metadata-bridge/vocab/sse-chat/sse-responses/non-sse/cancel/security/concurrent-ui/min-size',
    flush=True,
)
