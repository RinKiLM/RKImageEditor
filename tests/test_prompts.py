from pathlib import Path
import sys,os,json,threading,copy
from unittest.mock import patch
from _workspace import OUT
from PIL import Image
from rk_prompt_compare import compare_tags,canonical_tags,run_comparison
from rk_prompts import inferred_result
base=inferred_result({'tags':['1girl','long_hair','blue_eyes']},'WD')
a=inferred_result({'tags':['1girl','LONG  HAIR','red_dress','smile'],'caption':'Model A text.','caption_zh':'模型A描述'},'A')
b=inferred_result({'tags':['1girl','blue eyes','red_dress','hat'],'caption':'Model B text.'},'B')
models=[{'id':'a','label':'A','status':'ok','result':a},{'id':'b','label':'B','status':'ok','result':b},{'id':'c','label':'C','status':'error','error':'fixture error'}]
analysis=compare_tags(base,models,{'1girl','long_hair','blue_eyes','red_dress','smile','hat'})
assert analysis['common']==['1girl'] and analysis['successful_api_count']==2
assert all(r['tags'][0]=='1girl' for r in analysis['rows'])
assert analysis['rows'][1]['wd_matches']==['long_hair'] and analysis['rows'][1]['extra']==['red_dress','smile']
assert 'blue_eyes' in analysis['rows'][1]['missing_wd'] and analysis['rows'][2]['extra']==['red_dress','hat']
assert canonical_tags(['Blue   Hair','blue_hair','character_\\(series\\)'],set())==['blue_hair','character_(series)']
text_only={'id':'text','label':'Text-only','status':'ok','result':inferred_result({'caption':'Caption only.'},'T')}
assert compare_tags(base,models+[text_only])['common']==['1girl']
assert compare_tags(base,[models[2]])['common']==[]
jobs=[{'id':x,'label':x,'key':'fixture-secret-'+x,'options':{'provider':'Grok（xAI）','model':x,'url':'https://api.x.ai/v1','protocol':'responses'}} for x in ['a','b','c']]
calls=[]
def fake_api(source,opt,key,candidates,stop):
 calls.append((opt['model'],candidates,opt['send_image']))
 if opt['model']=='c':raise RuntimeError('failure '+key)
 return copy.deepcopy(a if opt['model']=='a' else b)
with patch('rk_prompt_compare.run_local',return_value=base),patch('rk_prompt_compare.run_api',side_effect=fake_api):
 report=run_comparison('fixture.png','python',jobs,send_image=False)
assert len(calls)==3 and all(c[1]=='1girl, long_hair, blue_eyes' and not c[2] for c in calls)
assert report['models'][2]['status']=='error' and 'fixture-secret' not in json.dumps(report)
stop=threading.Event();calls=[]
def cancel_api(*args):
 calls.append(1);stop.set();raise RuntimeError('cancel')
with patch('rk_prompt_compare.run_local',return_value=base),patch('rk_prompt_compare.run_api',side_effect=cancel_api):
 stopped=run_comparison('fixture.png','python',jobs,stop=stop)
assert len(calls)==1 and stopped['stopped'] and [m['status'] for m in stopped['models']]==['stopped','not_run','not_run']
with patch('rk_prompt_compare.run_local') as local:
 try:run_comparison('fixture.png','python',[{**jobs[0],'key':''}]);raise AssertionError('missing key accepted')
 except ValueError:pass
 local.assert_not_called()
os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt, QCoreApplication, QEvent
from rk_studio import StudioWindow,configure_app
class Window(StudioWindow):
 def save_settings(self):pass
 def save_history(self):pass
 def notice(self,text,error=False):
  if error:raise AssertionError(text)
  self.task_text.setText(text)
 def on_error(self,text):raise AssertionError(text)
app=QApplication([]);configure_app(app);w=Window(False);w.show();w.navigate('prompts');p=w.prompts
fixture = OUT / "source.png"
Image.new("RGB", (48, 48), "blue").save(fixture)
p.image=str(fixture);p.canvas.set_image(p.image)
p.method.setCurrentIndex(3);assert p.options.currentIndex()==3
p.accept_result({'source':p.image,'report':report});assert p.tabs.currentWidget() is p.compare_view
v=p.compare_view;assert v.model.count()==3 and 'Model A text.' in v.caption.toPlainText()
v.model.setCurrentIndex(1);assert v.caption.toPlainText()=='Model B text.'
v.model.setCurrentIndex(2);assert '[密钥已隐藏]' in v.caption.toPlainText()
document=v.tags.document();cursor=document.find('long_hair');assert cursor.charFormat().foreground().color().name()=='#9acbff'
cursor=document.find('red_dress');assert cursor.charFormat().foreground().color().name()=='#ffd280'
del cursor, document
# Adding a second model from the same service creates a separate selectable snapshot.
p.provider.setCurrentText('Grok（xAI）');p.model.setText('grok-fixture-a');p.key.setText('fixture-ui-secret');p.remember.setChecked(False)
count=p.compare_setup.targets.count();p.compare_setup.add_current();assert p.compare_setup.targets.count()==count+1
p.model.setText('grok-fixture-b');p.compare_setup.add_current();assert p.compare_setup.targets.count()==count+2
p.compare_setup.add_current();assert p.compare_setup.targets.count()==count+2
for i in range(p.compare_setup.targets.count()):p.compare_setup.targets.item(i).setCheckState(Qt.CheckState.Checked if i>=count else Qt.CheckState.Unchecked)
selected=p.compare_setup.jobs();assert len(selected)==2 and all(j['key']=='fixture-ui-secret' for j in selected)
assert {j['options']['model'] for j in selected}=={'grok-fixture-a','grok-fixture-b'}
assert 'fixture-ui-secret' not in json.dumps(p.settings())
# Exercise the real task/button path with a mocked network; run_local and API isolation are covered above.
with patch('rk_prompt_page.run_comparison',return_value=report):
 p.action.click()
 for _ in range(200):
  QTest.qWait(20)
  if w.thread is None:break
 assert w.thread is None and p.compare_view.report['analysis']['common']==['1girl']
out=OUT
with patch('rk_prompt_compare_widgets.QFileDialog.getSaveFileName',return_value=(str(out/'comparison.json'),'JSON (*.json)')):v.export()
assert 'fixture-ui-secret' not in (out/'comparison.json').read_text('utf-8')
QTest.qWait(350);w.grab().save(str(out/'comparison_preview.png'))
v.tabs.setCurrentIndex(1);v.model.setCurrentIndex(1);w.grab().save(str(out/'caption_preview.png'))
w.resize(1100,740);QTest.qWait(150);assert w.width()==1100 and w.height()==740;w.grab().save(str(out/'minimum_preview.png'))
p.set_image(p.image)
for _ in range(200):
 QTest.qWait(20)
 if w.thread is None:break
assert w.thread is None and v.report is None and not v.tags.toPlainText()
# This script drives Qt without app.exec(). Drain deferred worker/widget deletions
# while the event dispatcher and Python wrappers are both still alive.
assert w.close()
w.deleteLater()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
app.processEvents()
app.shutdown()
print('PROMPT_COMPARE_OK: canonical/order/colors/failures/cancel/preflight/no-secrets/multiple-models/switch/export/task/UI-clear/minimum-size', flush=True)
