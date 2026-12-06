"""Offline regression tests for the standalone Comic Studio (Book/Page/Cast, Danbooru dict, importer, translator, and Qt UI)."""
import http.server
import json
import os
import socketserver
import threading
from pathlib import Path

from _workspace import OUT

import rk_comic_book as comic_book
import rk_danbooru_dict as danbooru
import rk_prompts

# 1. Static Danbooru dictionary: stats, bilingual retrieval, search, normalization, audit
stats = danbooru.vocab_stats()
assert stats['zh_entries'] >= 50 and stats['synonym_count'] >= 20
cands = danbooru.retrieve_candidates('温泉更衣间，仅裹着大浴巾护胸、脸红汗滴，从背后抱住露肩', limit=20)
cand_tags = {c['tag'] for c in cands}
assert 'towel' in cand_tags and 'blush' in cand_tags and 'onsen' in cand_tags
assert any(t in cand_tags for t in ('hug from behind', 'covering breasts', 'off shoulder'))

zh_hits = danbooru.search_tags('浴巾', limit=15)
assert any(h['tag'] == 'towel' for h in zh_hits)
en_hits = danbooru.search_tags('swimsuit', limit=15)
assert any('swimsuit' in h['tag'] for h in en_hits)

norm = danbooru.normalize_tags_text(
    'black hair, amber eyes, hugging from behind, bath towel, hot spring, --ar 3:2, 1.2::off shoulder ::',
    exclude_tags=['black hair', 'amber eyes'],
)
assert 'black hair' not in norm and 'amber eyes' not in norm and '--ar' not in norm
assert 'hug from behind' in norm and 'towel' in norm and 'onsen' in norm and '1.2::off shoulder ::' in norm

aud = danbooru.audit_tags_text('towel, blush, sweatdrop, completely_custom_phrase_xyz')
assert aud['total'] == 4 and len(aud['matched']) >= 3 and aud['hit_rate'] >= 75.0

# 2. Book / Cast (multi-outfit) / Scenes / Page persistence & inheritance (100% original OC fixtures)
book = comic_book.new_book(
    '原创校园短漫测试册',
    series_tag='original',
    default_provider='DeepSeek',
)
aoi = comic_book.normalize_cast_member({
    'name': '林小葵',
    'base_tags': '1girl, black hair, amber eyes, long hair',
    'persona': '温柔细心、说话轻柔（常用「…ね」「…よ」）',
    'outfits': [
        {'name': '日常私服', 'zh': '白衬衫与浅灰开衫', 'tags': 'white blouse, grey cardigan'},
        {'name': '夏日泳装', 'zh': '白色荷叶边比基尼、微湿', 'tags': 'white bikini, frilled bikini, wet'},
    ],
})
book['cast'].append(aoi)
book['scenes'].append(comic_book.normalize_scene_preset({
    'name': '露天温泉池畔',
    'zh': '夜色露天温泉池畔，石灯笼暖光与薄雾',
    'tags': 'onsen, outdoors, night, stone lantern, steam, warm lighting',
}))
book = comic_book.save_book(book)

p1 = comic_book.new_page(book, title='第 1 页', template_id='4_manga_rhythm_1_2_1')
p1['panel_states'][-1]['scene_zh'] = '夜色露天温泉池畔'
p1['panel_states'][-1]['scene_tags'] = 'onsen, night, steam, warm lighting'
p1['panel_states'][-1]['actors'].append(comic_book.normalize_actor_slot({
    'slot_id': 1,
    'char_id': aoi['id'],
    'outfit_id': aoi['outfits'][1]['id'],
    'outfit_tags': aoi['outfits'][1]['tags'],
    'action_tags': 'upper body, looking back, blush, light smile',
    'bubble_type': 'none',
    'x': 0.5,
    'y': 0.80,
}, rect=p1['layout']['panels'][-1]['rect']))
p1 = comic_book.save_page(book['id'], p1)
book['page_ids'].append(p1['id'])
book = comic_book.save_book(book)

assert any(b['id'] == book['id'] for b in comic_book.list_books())
loaded_book = comic_book.load_book(book['id'])
assert len(loaded_book['cast'][0]['outfits']) == 2

# Inherit Page 2 from Page 1's last panel
p2 = comic_book.new_page(loaded_book, title='第 2 页', inherit_from=p1)
assert p2['panel_states'][0]['scene_zh'] == '夜色露天温泉池畔'
assert len(p2['panel_states'][0]['actors']) == 1
assert p2['panel_states'][0]['actors'][0]['outfit_id'] == aoi['outfits'][1]['id']

# 3. External flagship Skill card import (auto-extract OC cast, style, panel states)
ext_card = {
    'schema': 'rk_storyboard_card_v1',
    'title': '外部导入 P1 测试',
    'mode': 'comic',
    'layout': {
        'schema': 'rk_comic_layout_v1',
        'template_id': '2_horizontal_equal',
        'name': '左右二格',
        'canvas': {'width': 832, 'height': 1216, 'reading_order': 'rtl', 'bleed': True, 'margin_px': 0, 'gutter_px': 14},
        'panels': [
            {'index': 1, 'id': 'panel_1', 'rect': {'x': 0.51, 'y': 0.0, 'w': 0.49, 'h': 1.0}, 'position_zh': '右格', 'position_en': 'right panel', 'nai_anchor': 'D3', 'role': '苏晴吐槽'},
            {'index': 2, 'id': 'panel_2', 'rect': {'x': 0.0, 'y': 0.0, 'w': 0.49, 'h': 1.0}, 'position_zh': '左格', 'position_en': 'left panel', 'nai_anchor': 'B3', 'role': '小葵微笑'},
        ],
    },
    'nai': {
        'base_prompt': (
            'full color, color manga page, cel shading, full-bleed comic page, edge-to-edge panels, '
            'no outer white margin, thin white gutters between panels only, right-to-left reading order, '
            'vertical Japanese text, original, 2 panels, '
            'Panel 1 (right): sunlit school classroom, 1girl; Panel 2 (left): sunlit window, 1girl, no text'
        ),
        'uc': comic_book.DEFAULT_COLOR_UC,
        'width': 832,
        'height': 1216,
        'steps': 28,
        'scale': 5.5,
        'characters': [
            {
                'label': 'Panel 1 right (苏晴)',
                'prompt': 'Panel 1 right, 1girl, brown hair, green eyes, wavy hair, pink sweater, wide-eyed, sweatdrop, White speech bubble: "ちょっと待ってよ！"',
                'uc': '',
                'x': 0.75,
                'y': 0.50,
            },
            {
                'label': 'Panel 2 left (林小葵)',
                'prompt': 'Panel 2 left, 1girl, black hair, amber eyes, long hair, white blouse, grey cardigan, light smile, Rectangular narration box: "実はわたし…"',
                'uc': '',
                'x': 0.25,
                'y': 0.50,
            },
        ],
    },
}
ext_path = OUT / 'ext_skill_fixture.json'
ext_path.write_text(json.dumps(ext_card, ensure_ascii=False, indent=2), encoding='utf-8')
extracted = comic_book.inspect_external_card(ext_path)
assert extracted['series_tag'] == 'original'
assert len(extracted['extracted_characters']) == 2
book, imported_page = comic_book.apply_external_import_to_book(loaded_book, extracted)
assert len(book['cast']) == 2  # 林小葵 reused, 苏晴 newly added
assert imported_page['panel_states'][0]['actors'][0]['dialogue_ja'] == 'ちょっと待ってよ！'
assert imported_page['panel_states'][1]['actors'][0]['bubble_type'] == 'narration'

# 4. Deterministic compile & export verified NovelAI PNG
exported = comic_book.export_page_card(book, imported_page)
assert exported['verified'] is True
assert Path(exported['png_path']).is_file() and Path(exported['json_path']).is_file()
inspected = rk_prompts.inspect_image(exported['png_path'])
assert inspected['has_prompt'] and 'original' in inspected['records'][0]['prompt']

# 5. Per-panel AI translation with local HTTP mock verifying enable_thinking=False + cloud refusal fallback
captured_payloads = []


class MockLLMHandler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(length).decode('utf-8'))
        captured_payloads.append(body)
        resp = {
            'choices': [{
                'finish_reason': 'stop',
                'message': {
                    'content': json.dumps({
                        'scene_tags': 'onsen, outdoors, night, steam, warm lighting, 1girl',
                        'actors': [{
                            'slot_id': 1,
                            'outfit_tags': 'black hair, white bikini, frilled bikini, bath towel',
                            'action_tags': 'upper body, looking back, blush, soft smile, --ar 3:2',
                            'dialogue_ja': 'ふふ…温かいね',
                        }],
                    }, ensure_ascii=False)
                },
            }]
        }
        data = json.dumps(resp).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args):
        pass


with socketserver.TCPServer(('127.0.0.1', 0), MockLLMHandler) as httpd:
    port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()
    try:
        book['local_url'] = f'http://127.0.0.1:{port}/v1'
        book['local_model'] = 'qwen3.5-9b-uncensored-hauhaucs-aggressive'
        tr = comic_book.translate_panel(book, p1, 3, provider=comic_book.LOCAL_PROVIDER_KEY)
        assert tr['is_local'] is True
        assert captured_payloads and captured_payloads[0]['chat_template_kwargs']['enable_thinking'] is False
        assert captured_payloads[0]['reasoning_effort'] == 'none'
        actor_out = tr['panel_state']['actors'][0]
        # Base tag excluded, synonyms normalized, MJ flag stripped
        assert 'black hair' not in actor_out['outfit_tags']
        assert 'towel' in actor_out['outfit_tags']
        assert 'light smile' in actor_out['action_tags'] and '--ar' not in actor_out['action_tags']
    finally:
        httpd.shutdown()


def refusing_caller(cfg, messages, stop=None):
    raise comic_book.ContentRefusalError('mock safety refusal')


page_res = comic_book.translate_page_panels(book, p1, llm_caller=refusing_caller)
assert len(page_res['refused_indices']) >= 1 and page_res['translated_indices'] == []

# 6. Qt offscreen UI smoke test for ComicPage
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from rk_studio import StudioWindow, configure_app

app = QApplication.instance() or QApplication([])
configure_app(app)


class OfflineWindow(StudioWindow):
    def save_settings(self):
        pass

    def save_history(self):
        pass


win = OfflineWindow(False)
win.show()
assert 'comic' in win.features
win.navigate('comic')
QTest.qWait(150)
win.comic.add_actor_to_selected_panel()
QTest.qWait(80)
win.comic.accept_result({'kind': 'comic_panel_refused', 'panel_index': 0, 'message': '测试安全拦截'})
assert win.comic.refusal_banner.isVisible()
win.grab().save(str(OUT / 'comic_book_test_preview.png'))
win.close()
print('Comic Studio offline tests passed!')
