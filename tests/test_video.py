from pathlib import Path
import sys,os,json,threading,copy,urllib.request
from unittest.mock import patch
from _workspace import APP as base, OUT
from rk_wan import native_graph,bind_graph,save_clean_frame
from rk_video_api import VideoAPI,video_payload,same_origin,load_jobs
out=OUT;source=out/'synthetic_frame.png'
from PIL import Image
if not source.exists():Image.new('RGB',(256,256),'blue').save(source)
for profile in ['5b','14b','14b_light']:
 graph=native_graph({'profile':profile,'width':256,'height':256,'frames':9,'steps':4},'frame.png')
 assert graph['1']['inputs']['image']=='frame.png' and graph['13']['inputs']['format.codec']=='h264'
 assert any(n['class_type']=='CreateVideo' for n in graph.values())
 if profile=='5b':assert graph['7']['class_type']=='Wan22ImageToVideoLatent'
 else:assert graph['10']['inputs']['start_at_step']==2
 if profile=='14b_light':assert graph['16']['class_type']=='LoraLoaderModelOnly'
bound=bind_graph({'1':{'class_type':'LoadImage','inputs':{'image':'{{image}}'}},'2':{'class_type':'Test','inputs':{'seed':'{{seed}}','text':'{{prompt}}'}}},{'seed':42,'prompt':'move'},'fresh.png')
assert bound['1']['inputs']['image']=='fresh.png' and bound['2']['inputs']['seed']==42
assert native_graph({'profile':'14b','width':1280,'height':720,'frames':9,'steps':4})['7']['inputs']['height']==720
framed=out/'padded.png';save_clean_frame(source,framed,(512,288));assert Image.open(framed).size==(512,288)
grok={'provider':'Grok（xAI）','model':'grok-imagine-video-1.5','prompt':'a circle moves','duration':5,'resolution':'720p'}
p=video_payload(source,grok);assert p['image']['url'].startswith('data:image/jpeg;base64,') and 'frame_images' not in p
router={'provider':'OpenRouter','model':'bytedance/seedance-2.5','prompt':'move','duration':5,'resolution':'720p','frame_url':'https://example.com/first.png','seed':42}
p=video_payload(source,router);assert p['frame_images'][0]['frame_type']=='first_frame' and p['model']=='bytedance/seedance-2.5'
try:video_payload(source,{**router,'frame_url':''});raise AssertionError('missing first frame accepted')
except ValueError:pass
assert same_origin('https://api.x.ai/v1','https://api.x.ai/v1/videos/job') and not same_origin('https://api.x.ai/v1','https://cdn.example.com/v.mp4')
mp4=b'\x00\x00\x00\x18ftypisom'+b'\0'*128
class Response:
 def __init__(self,data):self.data=data;self.offset=0
 def __enter__(self):return self
 def __exit__(self,*a):pass
 def read(self,n=-1):
  if n<0:n=len(self.data)
  b=self.data[self.offset:self.offset+n];self.offset+=len(b);return b
class Opener:
 def __init__(self,api):self.api=api
 def open(self,req,timeout=0):
  captured.append((req.full_url,req.get_header('Authorization'),json.loads(req.data) if req.data else None))
  if req.data:
   return Response(json.dumps({'request_id':'grok-job'} if self.api=='Grok（xAI）' else {'id':'router-job','polling_url':'/api/v1/videos/router-job','status':'pending'}).encode())
  if 'cdn.example.com' in req.full_url or '/content?' in req.full_url:return Response(mp4)
  return Response(json.dumps({'status':'done','video':{'url':'https://cdn.example.com/grok.mp4'}} if self.api=='Grok（xAI）' else {'status':'completed','unsigned_urls':['https://openrouter.ai/api/v1/videos/router-job/content?index=0']}).encode())
for name,options,url in [('Grok（xAI）',grok,'https://api.x.ai/v1'),('OpenRouter',router,'https://openrouter.ai/api/v1')]:
 captured=[];client=VideoAPI(name,url,'fixture-secret');jobpath=out/('jobs_'+('grok' if name=='Grok（xAI）' else 'router')+'.json');jobpath.unlink(missing_ok=True)
 with patch('rk_video_api.job_file',return_value=jobpath),patch('urllib.request.build_opener',return_value=Opener(name)):
  record=client.submit(source,out,options);entry=client.finish(record)
  assert Path(entry['path']).exists() and load_jobs()[0]['status']=='completed'
  assert len([r for r in captured if r[2]])==1
  if name=='Grok（xAI）':assert captured[-1][1] is None
  else:assert captured[-1][1]=='Bearer fixture-secret'
  assert 'fixture-secret' not in jobpath.read_text('utf-8')
  stop=threading.Event();stop.set();record['status']='pending'
  try:client.finish(record,stop);raise AssertionError('stop ignored')
  except RuntimeError:assert load_jobs()[0]['status']=='waiting'
  before=len(captured);client.finish(record);assert not any(r[2] for r in captured[before:])  # Resume must never submit again.
  try:client.request('https://untrusted.example.com/status');raise AssertionError('key forwarding accepted')
  except ValueError:pass
# Inspect redirect credential scoping without making a request.
captured_handlers=[]
class Factory:
 def __call__(self,*handlers):captured_handlers.extend(handlers);return Opener('Grok（xAI）')
client=VideoAPI('Grok（xAI）','https://api.x.ai/v1','fixture-secret');captured=[]
with patch('urllib.request.build_opener',side_effect=Factory()):client.download('https://cdn.example.com/a.mp4',out,threading.Event())
redirect=captured_handlers[-1]
request=urllib.request.Request('https://api.x.ai/v1/videos/a/content',headers={'Authorization':'Bearer fixture-secret'})
assert redirect.redirect_request(request,None,302,'',{},'https://cdn.example.com/signed.mp4').get_header('Authorization') is None
assert redirect.redirect_request(request,None,302,'',{},'https://api.x.ai/v1/content2').get_header('Authorization')=='Bearer fixture-secret'
os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from rk_studio import StudioWindow,configure_app
class Window(StudioWindow):
 def save_settings(self):pass
 def save_history(self):pass
 def notice(self,text,error=False):
  if error:raise AssertionError(text)
  self.task_text.setText(text)
 def on_error(self,text):raise AssertionError(text)
app=QApplication([]);configure_app(app)
with patch('rk_video_page.history',return_value=[]),patch('rk_video_page.load_jobs',return_value=[]):w=Window(False)
w.show();w.navigate('video');v=w.video;v.set_source(str(source));v.output.setText(str(out));assert v.width_px.value()==v.height_px.value()
v.profile.setCurrentIndex(v.profile.findData('14b_light'));assert v.steps.value()==4 and v.cfg.value()==1
v.profile.setCurrentIndex(v.profile.findData('5b'));assert v.steps.value()==20 and v.fps.value()==24
v.mode.setCurrentIndex(v.mode.findData('Grok（xAI）'));assert v.api_model.text()=='grok-imagine-video-1.5'
v.key.setText('grok-ui-fixture-key');v.remember.setChecked(False);v.duration.setValue(7)
v.mode.setCurrentIndex(v.mode.findData('OpenRouter'));assert v.api_model.text()=='bytedance/seedance-2.5'
v.key.setText('router-ui-fixture-key');v.remember.setChecked(False);v.mode.setCurrentIndex(v.mode.findData('Grok（xAI）'));assert v.duration.value()==7 and v.key.text()=='grok-ui-fixture-key'
saved=json.dumps(v.settings());assert 'grok-ui-fixture-key' not in saved and 'router-ui-fixture-key' not in saved
v.mode.setCurrentIndex(0);QTest.qWait(350);w.grab().save(str(out/'video_local_preview.png'))
gif=out/'preview.gif';Image.new('RGB',(64,64),'blue').save(gif,save_all=True,append_images=[Image.new('RGB',(64,64),'red')],duration=150,loop=0)
v.show_entry({'preview':str(gif),'path':str(out/'fixture.mp4'),'width':64,'height':64,'frames':2,'fps':7});QTest.qWait(200);assert v.preview.animation and v.preview.animation.isValid();w.grab().save(str(out/'video_player_preview.png'))
v.mode.setCurrentIndex(v.mode.findData('OpenRouter'));w.grab().save(str(out/'video_api_preview.png'))
w.resize(1100,740);QTest.qWait(150);assert w.width()==1100 and w.height()==740;w.grab().save(str(out/'video_minimum_preview.png'))
w.close();print('VIDEO_OK: graphs/bindings/clean-frame/API-schemas/submit-poll-download/resume-no-resubmit/cancel/secret-scope/redirect/no-secrets/UI/profiles/movie/minimum-size',flush=True)
