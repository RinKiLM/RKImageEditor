from pathlib import Path
import sys,os,json,threading
from _workspace import APP as base, OUT
from rk_minimax import minimax_graph,reference_prompt
o=dict(width=256,height=256,frames=22,conditioning='first_frame',prompt='Gentle motion.',primary_description='Main character.',reference_images=[dict(path='face.png',description='Face only.',enabled=True),dict(path='skip.png',description='Skip.',enabled=False),dict(path='back.png',description='Back of costume.',enabled=True)],reference_video=dict(path='action.mp4',enabled=True,description='Head motion.'),reference_audio=dict(path='voice.wav',enabled=True,description='Speech pace.'))
g=minimax_graph(o);p=reference_prompt(o)
assert '<Picture 2>: Face only.' in p and '<Picture 3>: Back of costume.' in p and 'Skip.' not in p
assert g['6']['inputs']['ref_images.ref_image_2']==['ref_image_2',0] and g['6']['inputs']['ref_videos.ref_video_0']==['ref_video_frames',0]
assert g['6']['inputs']['ref_audios.ref_audio_0']==['ref_audio_load',0]
assert g['first_anchor']['inputs']['frame_idx']==0 and g['14']['inputs']['conditioning']==['first_anchor',0] and g['113']['inputs']['conditioning']==['first_anchor',0]
none=minimax_graph({**o,'reference_images':[],'reference_video':{},'reference_audio':{}});assert none['6']['class_type']=='MiniMaxH3ImageToVideo'
info=json.loads((Path(__file__).parent / 'fixtures/minimax-node-types.json').read_text('utf-8'));assert set(n['class_type'] for n in g.values())<=set(info)
os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from rk_studio import StudioWindow,configure_app
class Window(StudioWindow):
 def save_settings(self):pass
 def save_history(self):pass
app=QApplication([]);configure_app(app);w=Window(False);w.resize(1480,960);w.show();w.navigate('video');v=w.video;v.mode.setCurrentIndex(v.mode.findData('minimax'));r=v.minimax.references
v.set_source(str(base/'assets/logo.png'));r.primary.setText('Primary character.');r.add_image(dict(path=str(base/'assets/logo.png'),description='Face details.',enabled=True));r.update_labels();assert r.images[-1].caption.text().startswith('<Picture')
r.images[-1].enabled.setChecked(False);assert '未启用' in r.images[-1].caption.text();r.images[-1].enabled.setChecked(True)
r.video.path.setText('local.mp4');r.video.enabled.setChecked(True);r.audio.path.setText('local.wav');r.audio.enabled.setChecked(True)
saved=v.settings()['minimax'];assert saved['reference_video']['enabled'] and saved['reference_audio']['enabled'] and saved['reference_images'][-1]['description']=='Face details.'
v.view.setCurrentIndex(v.minimax.reference_tab);QTest.qWait(200);out=OUT;w.grab().save(str(out/'参考素材工作区.png'))
from rk_minimax_references import FoldSection
section=v.minimax.findChildren(FoldSection)[1];section.toggle();QTest.qWait(250);assert section.expanded and section.body.isVisible();section.toggle();QTest.qWait(250);assert not section.body.isVisible()
v.view.setCurrentIndex(0);w.resize(1100,740);QTest.qWait(250);w.grab().save(str(out/'参数收纳最小窗口.png'));assert w.width()==1100
v.mode.setCurrentIndex(v.mode.findData('Grok（xAI）'));assert not v.view.isTabVisible(v.minimax.reference_tab)
v.mode.setCurrentIndex(v.mode.findData('minimax'));assert v.view.isTabVisible(v.minimax.reference_tab)
w.close();print('MINIMAX_OK: reference-numbering/disabled-refs/video/audio/combined-anchor/settings/tabs/animation/minimum-size',flush=True)
