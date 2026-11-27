"""Asynchronous Grok/OpenRouter video jobs with resumable polling and scoped credentials."""
import json,re,threading,time,urllib.request,urllib.parse,urllib.error,uuid
from pathlib import Path
from rk_paths import BASE
from rk_prompts import image_data_url,NoRedirect

VIDEO_APIS={
 'Grok（xAI）':{'url':'https://api.x.ai/v1','model':'grok-imagine-video-1.5','env':'XAI_API_KEY'},
 'OpenRouter':{'url':'https://openrouter.ai/api/v1','model':'bytedance/seedance-2.5','env':'OPENROUTER_API_KEY'}}

def base_url(value):
    parsed=urllib.parse.urlsplit(value.strip())
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:raise ValueError('请填写不含密钥、查询参数的API基础地址。')
    if parsed.scheme!='https' and parsed.hostname not in ('127.0.0.1','localhost','::1'):raise ValueError('远程视频API需使用HTTPS。')
    return value.strip().rstrip('/')

def same_origin(a,b):
    x,y=urllib.parse.urlsplit(a),urllib.parse.urlsplit(b)
    return (x.scheme,x.hostname,x.port)==(y.scheme,y.hostname,y.port)

def video_payload(source,options):
    provider=options['provider'];duration=int(options.get('duration',5));resolution=options.get('resolution','720p')
    model=options.get('model','').strip();prompt=options.get('prompt','').strip()
    if not model or not prompt:raise ValueError('请填写视频模型ID和动作提示词。')
    if duration<1:raise ValueError('视频时长至少1秒。')
    payload={'model':model,'prompt':prompt,'duration':duration,'resolution':resolution}
    if provider=='Grok（xAI）':
        if model in ('grok-imagine-video','grok-imagine-video-1.5','grok-imagine-video-1.5-lite') and duration>15:raise ValueError('此Grok视频模型单次时长最多15秒。')
        payload['image']={'url':image_data_url(source)}
    elif provider=='OpenRouter':
        image=options.get('frame_url','').strip();p=urllib.parse.urlsplit(image)
        if p.scheme!='https' or not p.hostname or p.username or p.password:raise ValueError('OpenRouter首帧需填写可公开访问的HTTPS图片直链；不会自动上传到图床。')
        if model=='bytedance/seedance-2.5' and (not 4<=duration<=30 or resolution not in ('480p','720p')):raise ValueError('Seedance 2.5当前支持4–30秒与480p/720p。')
        payload.update(frame_images=[{'type':'image_url','image_url':{'url':image},'frame_type':'first_frame'}],aspect_ratio=options.get('aspect_ratio','16:9'),generate_audio=bool(options.get('audio',False)))
        seed=options.get('seed')
        if seed is not None:payload['seed']=int(seed)
    else:raise ValueError('未知的视频API服务。')
    return payload

def job_file():return BASE/'runtime/video/jobs.json'
def load_jobs():
    try:
        data=json.loads(job_file().read_text('utf-8'));return data if isinstance(data,list) else []
    except (OSError,ValueError):return []
def save_job(record):
    rows=load_jobs();rows=[r for r in rows if r.get('local_id')!=record['local_id']]+[dict(record)]
    path=job_file();path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_name('jobs_'+uuid.uuid4().hex+'.tmp')
    temp.write_text(json.dumps(rows[-50:],ensure_ascii=False,indent=2),'utf-8');temp.replace(path)


class VideoAPI:
    def __init__(self,provider,url,key):
        if provider not in VIDEO_APIS:raise ValueError('未知视频API服务。')
        self.provider=provider;self.url=base_url(url);self.key=key.strip()
        if not self.key:raise ValueError('请填写该视频服务的API Key。')
    def request(self,url,payload=None):
        if not same_origin(url,self.url):raise ValueError('服务返回了其他域名的查询地址，未转发密钥。')
        headers={'Authorization':'Bearer '+self.key}
        if payload is not None:headers['Content-Type']='application/json'
        request=urllib.request.Request(url,None if payload is None else json.dumps(payload).encode('utf-8'),headers)
        try:
            with urllib.request.build_opener(NoRedirect()).open(request,timeout=90) as response:
                raw=response.read(4*1024*1024+1)
                if len(raw)>4*1024*1024:raise RuntimeError('视频API响应过大。')
                result=json.loads(raw)
        except urllib.error.HTTPError as exc:raise RuntimeError(f'视频API请求失败（HTTP {exc.code}），请检查Key、模型权限、参数和余额。') from None
        except (urllib.error.URLError,TimeoutError):raise RuntimeError('视频API连接失败或超时；已提交的任务请用“继续查询”，不要重复生成。') from None
        if not isinstance(result,dict) or result.get('error'):raise RuntimeError('视频服务返回错误或无效响应。请检查模型权限与参数。')
        return result
    def submit(self,source,folder,options,stop=None):
        stop=stop or threading.Event();payload=video_payload(source,options)
        if stop.is_set():raise RuntimeError('已停止，未提交视频任务。')
        route='/videos/generations' if self.provider=='Grok（xAI）' else '/videos'
        result=self.request(self.url+route,payload)
        identifier=result.get('request_id') if self.provider=='Grok（xAI）' else result.get('id')
        if not isinstance(identifier,str) or not identifier:raise RuntimeError('视频服务未返回任务ID；请检查平台记录后再生成，避免重复计费。')
        poll=self.url+'/videos/'+urllib.parse.quote(identifier,safe='')
        if result.get('polling_url'):poll=urllib.parse.urljoin(self.url+'/',result['polling_url'])
        if not same_origin(poll,self.url):raise RuntimeError('查询地址与服务不一致；任务已提交，请到服务平台查询。')
        record={'local_id':uuid.uuid4().hex,'provider':self.provider,'base_url':self.url,'model':options['model'],'id':identifier,'polling_url':poll,'folder':str(folder),'created':time.time(),'status':'pending'}
        save_job(record);return record
    def finish(self,record,stop=None,progress=lambda s:None):
        stop=stop or threading.Event()
        if record.get('provider')!=self.provider or not same_origin(record['polling_url'],self.url):raise ValueError('任务记录与当前服务不一致。')
        deadline=time.monotonic()+3600;result=None
        while time.monotonic()<deadline:
            if stop.is_set():
                record['status']='waiting';save_job(record);raise RuntimeError('已停止等待，任务可能继续生成和计费。可选择此任务“继续查询”，不会重新提交。')
            result=self.request(record['polling_url']);state=result.get('status','')
            if state in ('done','completed'):break
            if state in ('failed','cancelled','canceled','expired'):
                record['status']=state;save_job(record);raise RuntimeError('视频生成'+state+'；可在服务平台查看具体原因。')
            if state not in ('pending','in_progress','processing','queued','running'):
                raise RuntimeError('视频服务返回未知状态；请使用“继续查询”，避免重复提交。')
            progress('云端正在生成：'+state+' · 任务已记录，可停止等待后继续查询。');stop.wait(5)
        else:
            record['status']='waiting';save_job(record);raise RuntimeError('等待云端视频超时，任务ID已保存，可稍后继续查询。')
        if self.provider=='Grok（xAI）':
            video=result.get('video') or {};download=video.get('url','') if isinstance(video,dict) else ''
        else:
            urls=result.get('unsigned_urls') or result.get('urls') or []
            download=urls[0] if urls else self.url+'/videos/'+urllib.parse.quote(record['id'],safe='')+'/content?index=0'
        if not isinstance(download,str) or not download:raise RuntimeError('任务完成但没有视频地址；请继续查询或查看平台任务。')
        download=urllib.parse.urljoin(self.url+'/',download);path=self.download(download,record['folder'],stop)
        record.update(status='completed',path=str(path));save_job(record)
        return {'path':str(path),'label':self.provider+'视频','provider':self.provider,'model':record['model'],'job_id':record['id']}
    def download(self,url,folder,stop):
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);target=folder/('RK_Video_'+uuid.uuid4().hex[:12]+'.mp4');partial=target.with_suffix('.mp4.part')
        client=self
        class Redirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,request,fp,code,msg,headers,newurl):
                parsed=urllib.parse.urlsplit(newurl)
                if parsed.scheme!='https' and not same_origin(newurl,client.url):raise RuntimeError('下载重定向地址不是HTTPS。')
                if parsed.username or parsed.password or parsed.scheme not in ('http','https'):raise RuntimeError('无效的下载重定向。')
                auth={'Authorization':'Bearer '+client.key} if same_origin(newurl,client.url) else {}
                return urllib.request.Request(newurl,headers=auth)
        try:
            parsed=urllib.parse.urlsplit(url)
            if parsed.scheme!='https' and not same_origin(url,self.url):raise ValueError('下载地址不是HTTPS。')
            if parsed.scheme not in ('http','https') or parsed.username or parsed.password:raise ValueError('无效视频下载地址。')
            headers={'Authorization':'Bearer '+self.key} if same_origin(url,self.url) else {}
            response=urllib.request.build_opener(Redirect()).open(urllib.request.Request(url,headers=headers),timeout=120)
            with response,partial.open('xb') as f:
                first=True;size=0
                while block:=response.read(1024*1024):
                    if stop.is_set():raise RuntimeError('已停止下载；可继续查询同一任务取回。')
                    if first:
                        if b'ftyp' not in block[:64]:raise RuntimeError('返回内容不是MP4视频，未保存。')
                        first=False
                    size+=len(block)
                    if size>2*1024**3:raise RuntimeError('返回视频超过2GB，已停止下载。')
                    f.write(block)
                if first:raise RuntimeError('视频下载为空。')
            partial.replace(target);return target
        except urllib.error.HTTPError as exc:raise RuntimeError('视频下载失败（HTTP '+str(exc.code)+'），可继续查询同一任务重试取回。') from None
        finally:partial.unlink(missing_ok=True)
