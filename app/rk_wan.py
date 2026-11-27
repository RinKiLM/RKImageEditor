"""Local Wan graphs built from the bundled ComfyUI native templates. No downloads."""
import json,subprocess,tempfile,threading,time,urllib.request,urllib.error,urllib.parse,uuid
from pathlib import Path
from PIL import Image,ImageOps
import numpy as np
from rk_qwen import ComfyBridge
from rk_process import popen
from rk_paths import BASE


def scan_models(comfy):
    root=Path(comfy)/'models';result={k:[] for k in ('unet','clip','vae','lora')}
    folders={'unet':['diffusion_models','unet'],'clip':['text_encoders','clip'],'vae':['vae'],'lora':['loras']}
    for key,names in folders.items():
        for name in names:
            folder=root/name
            if not folder.is_dir():continue
            for path in folder.rglob('*'):
                if path.is_file() and path.suffix.lower() in ('.safetensors','.gguf','.pth','.pt'):
                    file=path.name.lower()
                    if 'wan' in file or key=='clip' and ('umt5' in file or 't5xxl' in file):
                        value=path.relative_to(folder).as_posix()
                        if value not in result[key]:result[key].append(value)
    return result


def native_graph(options,image='{{image}}'):
    kind=options.get('profile','5b');width=int(options.get('width',512));height=int(options.get('height',512));frames=int(options.get('frames',49))
    steps=int(options.get('steps',20));seed=int(options.get('seed',42));cfg=float(options.get('cfg',5));fps=float(options.get('fps',24))
    alignment=32 if kind=='5b' else 16
    if width%alignment or height%alignment or (frames-1)%4:raise ValueError(f'此模型本地尺寸需为{alignment}的倍数，帧数需为4n+1，例如49、81。')
    if min(width,height)<32 or frames<1 or steps<1 or fps<=0 or not 0<=seed<2**64:raise ValueError('请检查本地尺寸、帧数、步数、帧率和种子。')
    def n(kind,**inputs):return {'class_type':kind,'inputs':inputs}
    graph={
      '1':n('LoadImage',image=image),
      '2':n('UNETLoader',unet_name=options.get('unet','wan2.2_ti2v_5B_fp16.safetensors'),weight_dtype='default'),
      '3':n('CLIPLoader',clip_name=options.get('clip','umt5_xxl_fp8_e4m3fn_scaled.safetensors'),type='wan',device='default'),
      '4':n('VAELoader',vae_name=options.get('vae','wan2.2_vae.safetensors')),
      '5':n('CLIPTextEncode',clip=['3',0],text=options.get('prompt','')),
      '6':n('CLIPTextEncode',clip=['3',0],text=options.get('negative','')),
      '8':n('ModelSamplingSD3',model=['2',0],shift=8.0 if kind=='5b' else 5.0),
      '11':n('VAEDecode',samples=['9',0],vae=['4',0]),
      '12':n('CreateVideo',images=['11',0],fps=fps),
      '13':n('SaveVideo',video=['12',0],filename_prefix='RK/video_'+uuid.uuid4().hex,format='mp4',**{'format.codec':'h264'})}
    if kind=='5b':
        graph['7']=n('Wan22ImageToVideoLatent',vae=['4',0],width=width,height=height,length=frames,batch_size=1,start_image=['1',0])
        graph['9']=n('KSampler',model=['8',0],seed=seed,steps=steps,cfg=cfg,sampler_name='uni_pc',scheduler='simple',positive=['5',0],negative=['6',0],latent_image=['7',0],denoise=1.0)
    elif kind in ('14b','14b_light'):
        graph['14']=n('UNETLoader',unet_name=options.get('unet_low','wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors'),weight_dtype='default')
        graph['15']=n('ModelSamplingSD3',model=['14',0],shift=5.0)
        if kind=='14b_light':
            graph['16']=n('LoraLoaderModelOnly',model=['2',0],lora_name=options.get('lora_high','wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors'),strength_model=1.0)
            graph['17']=n('LoraLoaderModelOnly',model=['14',0],lora_name=options.get('lora_low','wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors'),strength_model=1.0)
            graph['8']['inputs']['model']=['16',0];graph['15']['inputs']['model']=['17',0]
        graph['7']=n('WanImageToVideo',positive=['5',0],negative=['6',0],vae=['4',0],width=width,height=height,length=frames,batch_size=1,start_image=['1',0])
        half=max(1,steps//2)
        common=dict(steps=steps,cfg=cfg,sampler_name='euler',scheduler='simple',positive=['7',0],negative=['7',1],noise_seed=seed)
        graph['9']=n('KSamplerAdvanced',**common,model=['8',0],add_noise='enable',start_at_step=0,end_at_step=half,return_with_leftover_noise='enable',latent_image=['7',2])
        graph['10']=n('KSamplerAdvanced',**common,model=['15',0],add_noise='disable',start_at_step=half,end_at_step=steps,return_with_leftover_noise='disable',latent_image=['9',0])
        graph['11']['inputs']['samples']=['10',0]
    else:raise ValueError('未知Wan原生工作流类型。')
    return graph


def bind_graph(graph,options,image):
    if not isinstance(graph,dict) or not graph or 'nodes' in graph:raise ValueError('请导入ComfyUI导出的API格式JSON，而非界面工作流。')
    if '{{image}}' not in json.dumps(graph):raise ValueError('自定义工作流的LoadImage图片值需设置为 {{image}}。')
    values={f'{{{{{k}}}}}':options[k] for k in ('prompt','negative','width','height','frames','fps','steps','cfg','seed') if k in options}
    values['{{image}}']=image;values['{{filename_prefix}}']='RK/video_'+uuid.uuid4().hex
    def replace(value):
        if isinstance(value,str):return values.get(value,value)
        if isinstance(value,list):return [replace(v) for v in value]
        if isinstance(value,dict):return {k:replace(v) for k,v in value.items()}
        return value
    return replace(graph)


def save_clean_frame(source,target,size=None):
    with Image.open(source) as original:
        im=ImageOps.exif_transpose(original).convert('RGBA');background=Image.new('RGB',im.size,'white');background.paste(im,mask=im.getchannel('A'))
        if size:background=ImageOps.pad(background,size,method=Image.Resampling.LANCZOS,color='black',centering=(.5,.5))
        pixels=np.array(background);pixels&=254;Image.fromarray(pixels).save(target,'PNG')


class WanBridge(ComfyBridge):
    def __init__(self,url='http://127.0.0.1:8191'):
        super().__init__(url);self.runtime=BASE/'runtime/wan'
    def ensure(self,python,comfy,auto_start,progress,stop):
        try:self.request('/system_stats',timeout=2);return
        except (OSError,urllib.error.URLError):
            if not auto_start:raise RuntimeError('本机Wan服务未启动。请启动整合包，或勾选自动启动。')
        comfy=Path(comfy)
        if not (comfy/'main.py').is_file() or not Path(python).is_file():raise ValueError('请检查设置页的ComfyUI目录与Python环境。')
        self.runtime.mkdir(parents=True,exist_ok=True)
        for name in ('input','output','user','temp'):(self.runtime/name).mkdir(exist_ok=True)
        if self.process is None or self.process.poll() is not None:
            if self.log:self.log.close()
            self.log=(self.runtime/'service.log').open('ab')
            args=[python,'-X','utf8',str(comfy/'main.py'),'--listen','127.0.0.1','--port',str(self.port),'--disable-all-custom-nodes','--disable-auto-launch','--offline','--disable-metadata','--reserve-vram','1.5','--preview-method','none']
            for name in ('input','output','user','temp'):args.extend([f'--{name}-directory',str(self.runtime/name)])
            self.process=popen(args,cwd=comfy,stdout=self.log,stderr=self.log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        progress('正在启动本机Wan服务…');deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            if stop.is_set():raise RuntimeError('已停止启动本机服务。')
            if self.process.poll() is not None:raise RuntimeError('Wan服务启动失败，请查看 runtime/wan/service.log。')
            try:self.request('/system_stats',timeout=2);return
            except (OSError,urllib.error.URLError):stop.wait(1)
        raise RuntimeError('Wan服务启动超时，请查看服务日志。')
    def generate(self,source,folder,options,stop=None,progress=lambda s:None,graph=None):
        stop=stop or threading.Event();folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
        prepared=bind_graph(graph,options,'pending.png') if graph is not None else native_graph(options,'pending.png')
        info=self.request('/object_info')
        missing={n.get('class_type','') for n in prepared.values()}-set(info)
        if missing:raise ValueError('服务缺少节点：'+', '.join(sorted(missing))+'。含第三方节点的工作流请连接已安装节点的整合包主服务。')
        # Check native loader combo lists before uploading or starting GPU work.
        for node in prepared.values():
            if node['class_type'] not in ('UNETLoader','CLIPLoader','VAELoader','LoraLoaderModelOnly'):continue
            inputs=info[node['class_type']].get('input',{}).get('required',{})
            for key in ('unet_name','clip_name','vae_name','lora_name'):
                if key in node['inputs'] and key in inputs and isinstance(inputs[key][0],list) and node['inputs'][key] not in inputs[key][0]:
                    raise ValueError('本地缺少模型：'+str(node['inputs'][key])+'。请选择已下载的权重或检查模型目录。')
        temp_root=BASE/'runtime/video';temp_root.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='frame-',dir=temp_root) as tmp:
            cleaned=Path(tmp)/'input.png';save_clean_frame(source,cleaned,(int(options['width']),int(options['height'])) if graph is None else None);image=self.upload(cleaned)
        prepared=bind_graph(graph,options,image) if graph is not None else native_graph(options,image)
        if stop.is_set():raise RuntimeError('已停止，未提交本地任务。')
        try:pid=self.request('/prompt',{'prompt':prepared,'client_id':uuid.uuid4().hex})['prompt_id']
        except urllib.error.HTTPError as exc:raise RuntimeError('本地工作流校验失败，请检查模型与参数（HTTP '+str(exc.code)+'）。') from None
        progress('Wan正在生成；首次加载模型可能较慢…');deadline=time.monotonic()+7200
        while True:
            if stop.is_set() or time.monotonic()>deadline:self.cancel(pid);raise RuntimeError('本地图生视频已停止或超时。')
            history=self.request('/history/'+pid)
            if pid in history:break
            stop.wait(1)
        record=history[pid]
        if record.get('status',{}).get('status_str')!='success':
            errors=[m[1].get('exception_message','') for m in record.get('status',{}).get('messages',[]) if m[0]=='execution_error']
            raise RuntimeError('Wan生成失败：'+('; '.join(errors)[:1600] or '请查看本机服务日志。'))
        ordered=sorted(record.get('outputs',{}).items(),key=lambda pair:pair[0]!=options.get('output_node'))
        outputs=[item for _,node in ordered for key in ('images','videos','gifs') for item in node.get(key,[]) if isinstance(item,dict) and Path(item.get('filename','')).suffix.lower() in ('.mp4','.webm','.mkv','.mov')]
        if not outputs:raise RuntimeError('工作流未保存视频；请使用SaveVideo或视频输出节点。')
        item=outputs[0];target=folder/('RK_Wan_'+uuid.uuid4().hex[:12]+Path(item['filename']).suffix.lower());partial=target.with_suffix(target.suffix+'.part')
        req=urllib.request.Request(self.url+'/view?'+urllib.parse.urlencode({k:item[k] for k in ('filename','subfolder','type') if k in item}))
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=120) as response,partial.open('xb') as f:
                while block:=response.read(1024*1024):
                    if stop.is_set():raise RuntimeError('已停止下载本地视频。')
                    f.write(block)
            partial.replace(target)
        finally:partial.unlink(missing_ok=True)
        if self.process is not None:self.request('/free',{'unload_models':True,'free_memory':True})
        return {'path':str(target),'label':'Wan本地视频','provider':'Wan本地','model':options.get('profile','自定义工作流')}
