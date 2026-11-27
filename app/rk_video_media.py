"""Keep video decoding outside the frozen GUI runtime."""
import json,subprocess,time
from pathlib import Path
from rk_paths import BASE
from rk_process import popen

def make_preview(entry,python,stop):
    path=Path(entry['path']);preview=path.with_name(path.stem+'_preview.gif');log=BASE/'runtime/video/preview.log';log.parent.mkdir(parents=True,exist_ok=True)
    try:
        with log.open('wb') as f:
            proc=popen([python,'-X','utf8',str(BASE/'rk_video_media_worker.py'),str(path),str(preview)],stdout=f,stderr=f,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            deadline=time.monotonic()+120
            while proc.poll() is None:
                if stop.wait(.1) or time.monotonic()>deadline:proc.kill();proc.wait();raise RuntimeError('预览已停止或超时。')
        if proc.returncode:raise RuntimeError('视频预览失败；可用系统播放器打开原视频。')
        data=json.loads(preview.with_suffix('.json').read_text('utf-8'));preview.with_suffix('.json').unlink(missing_ok=True);entry.update(data)
    except (OSError,ValueError,RuntimeError) as exc:entry['preview_error']=str(exc)
    return entry

def history():
    path=BASE/'runtime/video/history.json'
    try:return json.loads(path.read_text('utf-8'))
    except (OSError,ValueError):return []

def add_history(entry):
    import uuid
    data=[e for e in history() if e.get('path')!=entry['path']]+[entry]
    path=BASE/'runtime/video/history.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name('history_'+uuid.uuid4().hex+'.tmp')
    temp.write_text(json.dumps(data[-40:],ensure_ascii=False,indent=2),'utf-8')
    temp.replace(path)
