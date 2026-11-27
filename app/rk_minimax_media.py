"""Local reference preparation with cancellable external media decoding."""
import json,subprocess,time,uuid
from pathlib import Path
from rk_paths import BASE
from rk_process import popen

def prepare_reference(python,source,folder,kind,start,duration,max_edge,stop):
    folder=Path(folder);token=uuid.uuid4().hex;target=folder/(token+('.mp4' if kind=='video' else '.wav'));config=folder/(token+'.json');result=folder/(token+'_result.json');log=folder/(token+'.log')
    config.write_text(json.dumps(dict(source=str(source),target=str(target),kind=kind,start=start,duration=duration,max_edge=max_edge),ensure_ascii=False),'utf-8')
    with log.open('wb') as f:
        proc=popen([python,'-X','utf8',str(BASE/'rk_minimax_media_worker.py'),str(config),str(result)],stdout=f,stderr=f,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        deadline=time.monotonic()+180
        while proc.poll() is None:
            if stop.wait(.1) or time.monotonic()>deadline:proc.kill();proc.wait();raise RuntimeError('参考素材处理已停止或超时。')
    if proc.returncode:raise RuntimeError('参考素材处理失败：'+log.read_text('utf-8',errors='replace')[-900:])
    return target,json.loads(result.read_text('utf-8'))
