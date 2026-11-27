"""MiniMax H3 two-pass adapter; uses the user's external bundle without copying weights."""
import json,subprocess,time,threading,urllib.error,urllib.request,urllib.parse,uuid,tempfile
from pathlib import Path
from rk_wan import WanBridge,save_clean_frame
from rk_process import popen
from rk_paths import BASE

DEFAULT_BUNDLE=''

def required_files():
    return ['models/diffusion_models/DasiwaMinimaxH3_dasiwaHybridV2_int8.safetensors','models/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors','models/vae/minimax_h3_video_vae_fp16.safetensors','models/vae/minimax_h3_audio_vae_fp32.safetensors','models/loras/TaoMate-H3-3step.safetensors','models/latent_upscale_models/minimax_h3_latent_upscaler_3d_fp16.safetensors','custom_nodes/ComfyUI-PlagueKind-Nodes/__init__.py','custom_nodes/Comfyui_Minimax_h3_latent_Upscaler/__init__.py']

def reference_prompt(options):
    descriptions=[]
    if options.get('primary_description','').strip():descriptions.append('<Picture 1>: '+options['primary_description'].strip())
    for i,ref in enumerate([r for r in options.get('reference_images',[]) if r.get('enabled',True) and r.get('path')],2):
        descriptions.append(f'<Picture {i}>: '+(ref.get('description','').strip() or 'Additional reference of the same subject.'))
    for key,tag in [('reference_video','<Video 1>'),('reference_audio','<Audio 1>')]:
        ref=options.get(key,{})
        if ref.get('enabled') and ref.get('path'):descriptions.append(tag+': '+(ref.get('description','').strip() or ('Motion reference.' if key.endswith('video') else 'Audio reference.')))
    prompt=options.get('prompt','')
    return ('Reference roles:\n'+'\n'.join(descriptions)+'\n\nVideo instructions:\n'+prompt) if descriptions else prompt

def minimax_graph(options,image='{{image}}'):
    """Preserve active sampling branches of the downloaded two-pass graph."""
    width=int(options.get('width',608));height=int(options.get('height',352));frames=int(options.get('frames',124))
    first=int(options.get('first_steps',8));second=int(options.get('second_steps',4));scale=float(options.get('scale',2))
    if width%32 or height%32:raise ValueError('MiniMax一采宽高需为32的倍数。')
    if frames<5 or (frames-5)%17:raise ValueError('MiniMax帧数需为17n+5，例如90、124、362，固定24fps。')
    if first<1 or second<1:raise ValueError('一采和二采步数至少为1。')
    def n(kind,**inputs):return {'class_type':kind,'inputs':inputs}
    graph={
     '24':n('LoadImage',image=image),
     '20':n('UNETLoader',unet_name='DasiwaMinimaxH3_dasiwaHybridV2_int8.safetensors',weight_dtype='default'),
     '18':n('CLIPLoader',clip_name='qwen3vl_32b_minimax_h3_int8_convrot.safetensors',type='minimax',device='default'),
     '26':n('VAELoader',vae_name='minimax_h3_video_vae_fp16.safetensors'),
     '19':n('VAELoader',vae_name='minimax_h3_audio_vae_fp32.safetensors'),
     '125':n('ModelAttentionBackend',model=['20',0],attention=options.get('attention','comfy kitchen attention')),
     '21':n('LoraLoaderModelOnly',model=['125',0],lora_name='TaoMate-H3-3step.safetensors',strength_model=1.0),
     '156':n('MiniMaxH3SigmaShift',model=['21',0],shift_video=12.0,shift_audio=3.0),
     '6':n('MiniMaxH3ReferenceToVideo',clip=['18',0],vae=['26',0],audio_vae=['19',0],prompt=reference_prompt(options),width=width,height=height,length=frames,ref_image_size=options.get('ref_image_size','match'),**{'ref_images.ref_image_0':['24',0]}),
     '11':n('RandomNoise',noise_seed=int(options.get('seed',42))),
     '10':n('KSamplerSelect',sampler_name='res_multistep'),
     '14':n('BasicGuider',model=['156',0],conditioning=['6',0]),
     '119':n('BasicScheduler',model=['156',0],scheduler='simple',steps=first+second,denoise=1.0),
     '117':n('SplitSigmas',sigmas=['119',0],step=first),
     '7':n('SamplerCustomAdvanced',noise=['11',0],guider=['14',0],sampler=['10',0],sigmas=['117',0],latent_image=['6',1]),
     '90':n('LTXVSeparateAVLatent',av_latent=['7',1]),
     '118':n('MinimaxH3LatentUpscaler3D',latent=['90',0],model_name='minimax_h3_latent_upscaler_3d_fp16.safetensors',mode='scale by multiplier',align=32,enable_temporal_chunking=True,force_unload=True,device='cuda',precision='fp16',**{'mode.scale':scale}),
     '106':n('LTXVConcatAVLatent',video_latent=['118',0],audio_latent=['90',1]),
     '98':n('MMH3TemporalSplitParams',chunk_length=153,temporal_overlap=17,anchor_strength=.99),
     '110':n('ConditioningZeroOut',conditioning=['6',0]),
     '113':n('MMH3UltimateUpscale',model=['156',0],conditioning=['6',0],latent=['106',0],noise=['11',0],sampler=['10',0],sigmas=['117',1],cfg=float(options.get('cfg',1)),negative=['110',0],temporal_split_param=['98',0]),
     '107':n('VAEDecode',samples=['113',0],vae=['26',0]),
     '83':n('VAEDecodeAudio',samples=['113',0],vae=['19',0]),
     'video_final':n('CreateVideo',images=['107',0],fps=24.0),
     'save_final':n('SaveVideo',video=['video_final',0],filename_prefix='RK/H3_final_'+uuid.uuid4().hex,format='mp4',**{'format.codec':'h264'})}
    refs=[r for r in options.get('reference_images',[]) if r.get('enabled',True) and r.get('path')]
    if len(refs)>8:raise ValueError('当前MiniMax节点最多接收9张参考图（含主图），请取消勾选多余附图。')
    for i,ref in enumerate(refs,1):
        key='ref_image_'+str(i);graph[key]=n('LoadImage',image=ref.get('uploaded',f'{{{{reference_image_{i+1}}}}}'));graph['6']['inputs']['ref_images.ref_image_'+str(i)]=[key,0]
    for kind in ('video','audio'):
        ref=options.get('reference_'+kind,{})
        if ref.get('enabled') and ref.get('path'):
            if kind=='video':
                graph['ref_video_load']=n('LoadVideo',file=ref.get('uploaded','{{reference_video}}'));graph['ref_video_frames']=n('GetVideoComponents',video=['ref_video_load',0]);graph['6']['inputs']['ref_videos.ref_video_0']=['ref_video_frames',0]
            else:
                graph['ref_audio_load']=n('LoadAudio',audio=ref.get('uploaded','{{reference_audio}}'));graph['6']['inputs']['ref_audios.ref_audio_0']=['ref_audio_load',0]
    has_extra=bool(refs or any(options.get('reference_'+k,{}).get('enabled') and options.get('reference_'+k,{}).get('path') for k in ('video','audio')))
    if options.get('conditioning','reference')=='first_frame':
        if has_extra:
            graph['first_anchor']=n('MiniMaxH3AddGuide',positive=['6',0],latent=['6',1],vae=['26',0],image=['24',0],frame_idx=0)
            for key,field in [('14','conditioning'),('113','conditioning'),('110','conditioning')]:graph[key]['inputs'][field]=['first_anchor',0]
        else:graph['6']=n('MiniMaxH3ImageToVideo',clip=['18',0],vae=['26',0],prompt=reference_prompt(options),width=width,height=height,length=frames,first_frame=['24',0])
    if options.get('audio',True):graph['video_final']['inputs']['audio']=['83',0]
    if options.get('save_first',True):
        graph['decode_first']=n('VAEDecode',samples=['7',1],vae=['26',0]);graph['audio_first']=n('VAEDecodeAudio',samples=['7',1],vae=['19',0]);graph['video_first']=n('CreateVideo',images=['decode_first',0],fps=24.0)
        if options.get('audio',True):graph['video_first']['inputs']['audio']=['audio_first',0]
        graph['save_first']=n('SaveVideo',video=['video_first',0],filename_prefix='RK/H3_first_'+uuid.uuid4().hex,format='mp4',**{'format.codec':'h264'})
    return graph

class MiniMaxBridge(WanBridge):
    def __init__(self,url='http://127.0.0.1:8192',bundle=DEFAULT_BUNDLE):
        super().__init__(url);self.bundle=Path(bundle);self.runtime=BASE/'runtime/minimax_h3';self.last_record=None
    def request(self,path,payload=None,timeout=30):
        result=super().request(path,payload,timeout)
        if path.startswith('/history/') and result:self.last_record=next(iter(result.values()))
        return result
    def ensure(self,python,comfy,auto_start,progress,stop):
        self.python=python
        try:self.request('/system_stats',timeout=2);return
        except (OSError,urllib.error.URLError):
            if not auto_start:raise RuntimeError('MiniMax本机服务未启动。请启用自动启动或连接已启动的服务。')
        comfy=Path(comfy)
        if not (self.bundle/'models').is_dir() or not (self.bundle/'custom_nodes').is_dir():raise ValueError('请选择包含models和custom_nodes的MiniMax工作流目录。')
        self.runtime.mkdir(parents=True,exist_ok=True)
        for name in ('input','output','user','temp','custom_nodes'):(self.runtime/name).mkdir(exist_ok=True)
        config={'bundle':{'base_path':str(self.bundle),'custom_nodes':'custom_nodes',**{k:'models/'+k for k in ('diffusion_models','text_encoders','vae','vae_approx','loras','latent_upscale_models')}},'existing':{'base_path':str(comfy),'custom_nodes':'custom_nodes'}}
        paths=self.runtime/'extra_paths.yaml';paths.write_text(json.dumps(config,ensure_ascii=False,indent=2),'utf-8')
        if self.process is None or self.process.poll() is not None:
            if self.log:self.log.close()
            self.log=(self.runtime/'service.log').open('ab')
            args=[python,'-X','utf8',str(comfy/'main.py'),'--base-directory',str(self.runtime),'--extra-model-paths-config',str(paths),'--listen','127.0.0.1','--port',str(self.port),'--disable-all-custom-nodes','--whitelist-custom-nodes','ComfyUI-PlagueKind-Nodes','Comfyui_Minimax_h3_latent_Upscaler','--disable-auto-launch','--offline','--disable-metadata','--reserve-vram','1.5','--preview-method','none']
            self.process=popen(args,cwd=comfy,stdout=self.log,stderr=self.log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        progress('正在启动MiniMax H3独立服务…');deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            if stop.is_set():raise RuntimeError('已停止启动MiniMax服务。')
            if self.process.poll() is not None:raise RuntimeError('MiniMax服务启动失败，请查看runtime/minimax_h3/service.log。')
            try:self.request('/system_stats',timeout=2);return
            except (OSError,urllib.error.URLError):stop.wait(1)
        raise RuntimeError('MiniMax服务启动超时，请查看runtime/minimax_h3/service.log。')
    def upload_media(self,path):
        path=Path(path);boundary='RK'+uuid.uuid4().hex;filename=uuid.uuid4().hex+path.suffix.lower()
        body=(f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()+path.read_bytes()+f'\r\n--{boundary}--\r\n'.encode())
        req=urllib.request.Request(self.url+'/upload/image',data=body,headers={'Content-Type':'multipart/form-data; boundary='+boundary})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=90) as response:result=json.load(response)
        return '/'.join(x for x in [result.get('subfolder'),result['name']] if x)
    def generate(self,source,folder,options,stop=None,progress=lambda s:None):
        stop=stop or threading.Event();self.last_record=None;self.runtime.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='references-',dir=self.runtime) as tmp:
            prepared={**options};prepared['reference_images']=[dict(r) for r in options.get('reference_images',[])];prepared['reference_video']=dict(options.get('reference_video',{}));prepared['reference_audio']=dict(options.get('reference_audio',{}))
            for i,ref in enumerate([r for r in prepared['reference_images'] if r.get('enabled',True) and r.get('path')],2):
                if stop.is_set():raise RuntimeError('已停止准备参考图。')
                progress(f'正在准备参考图 <Picture {i}>…');clean=Path(tmp)/f'ref_{i}.png';save_clean_frame(ref['path'],clean);ref['uploaded']=self.upload(clean)
            from rk_minimax_media import prepare_reference
            for kind in ('video','audio'):
                ref=prepared['reference_'+kind]
                if ref.get('enabled') and ref.get('path'):
                    progress('正在处理参考'+('视频' if kind=='video' else '音频')+'片段…')
                    path,meta=prepare_reference(self.python,ref['path'],tmp,kind,float(ref.get('start',0)),min(float(ref.get('duration',5)),int(options.get('frames',124))/24),min(768,max(int(options['width']),int(options['height']))),stop)
                    ref['uploaded']=self.upload_media(path);ref['prepared']=meta
            if options.get('conditioning')=='first_frame':
                clean=Path(tmp)/'primary.png';save_clean_frame(source,clean,(int(options['width']),int(options['height'])));source=clean
            return self._generate_prepared(source,folder,prepared,stop,progress)
    def _generate_prepared(self,source,folder,options,stop=None,progress=lambda s:None):
        report=lambda s:progress(s.replace('Wan','MiniMax H3'))
        entry=super().generate(source,folder,{**options,'output_node':'save_final'},stop,report,minimax_graph(options))
        entry.update(label='MiniMax H3二采视频',provider='MiniMax H3本地',model=f'DasiwaHybridV2 · {options.get("first_steps",8)}+{options.get("second_steps",4)}二采',parameters={k:options[k] for k in ('width','height','frames','first_steps','second_steps','scale','seed','cfg','conditioning') if k in options})
        entry['references']={'primary_description':options.get('primary_description',''),'images':[{k:r.get(k) for k in ('path','description')} for r in options.get('reference_images',[]) if r.get('enabled',True) and r.get('path')],**{kind:{k:options.get('reference_'+kind,{}).get(k) for k in ('path','description','start','duration','prepared')} for kind in ('video','audio') if options.get('reference_'+kind,{}).get('enabled')}}
        target=Path(entry['path']).with_name(Path(entry['path']).name.replace('RK_Wan_','RK_H3_'));Path(entry['path']).replace(target);entry['path']=str(target)
        if options.get('save_first',True):
            try:
                outputs=(self.last_record or {}).get('outputs',{})
                if 'save_first' not in outputs:
                    raise RuntimeError('历史记录中未找到一采输出节点。')
                node=outputs['save_first'];item=next(i for k in ('images','videos','gifs') for i in node.get(k,[]) if Path(i.get('filename','')).suffix.lower()=='.mp4')
                url=self.url+'/view?'+urllib.parse.urlencode({k:item[k] for k in ('filename','subfolder','type') if k in item});first=target.with_name(target.stem+'_一采.mp4');partial=first.with_suffix('.mp4.part')
                try:
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url,timeout=120) as response,partial.open('xb') as f:
                        while block:=response.read(1024*1024):
                            if stop and stop.is_set():raise RuntimeError('一采视频下载已停止。')
                            f.write(block)
                    partial.replace(first)
                finally:partial.unlink(missing_ok=True)
                entry['first_stage']={'path':str(first),'label':'MiniMax H3一采视频','provider':'MiniMax H3本地 · 一采','model':entry['model'],'width':int(options['width']),'height':int(options['height']),'duration':int(options['frames'])/24,'fps':24}
            except Exception as exc:entry['first_stage_error']='二采已保存，一采取回失败：'+str(exc)
        return entry
