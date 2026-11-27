"""Batch image/model task planning and sequential GPU execution."""
import hashlib
from itertools import groupby
from pathlib import Path
from nai_upscale import UpscaleClient


def make_plan(base,models,folder):
    folder=Path(folder)
    used=set()
    names=[Path(m['path']).stem for m in models]
    result=[]
    for model_index,model in enumerate(models):
        name=''.join(c if c.isalnum() or c in '-_' else '_' for c in names[model_index])[:100] or 'model'
        if names.count(names[model_index])>1:
            name+='_'+hashlib.sha256(str(Path(model['path']).resolve()).encode()).hexdigest()[:6]
        destination=folder/name if len(models)>1 else folder
        for row in base:
            target=destination/row['target'].relative_to(folder)
            count=2
            while target.exists() or str(target).casefold() in used:
                target=target.parent/f'{row["target"].stem}_{count}.png'
                count+=1
            used.add(str(target).casefold())
            result.append(dict(row,target=target,model_path=model['path'],model_label=model['label'],
                               model_index=model_index,display_target=str(target.relative_to(folder))))
    return result


def run(plan,options,config,force,stop,emit,client_type=UpscaleClient):
    success=failed=0
    for _,group in groupby(enumerate(plan),key=lambda item:item[1]['model_index']):
        jobs=list(group)
        if stop.is_set(): break
        model=jobs[0][1]
        emit('status',f'加载批量模型：{model["model_label"]}…')
        client=None
        try:
            client=client_type(model=model['model_path'],**options)
        except Exception as exc:
            for index,row in jobs:
                failed+=1
                emit('row',(index,'模型失败','error',str(exc)))
            continue
        try:
            for index,row in jobs:
                if stop.is_set(): break
                try:
                    def progress(event,current=index):
                        message=event.get('message') or f'{row["model_label"]} · 任务 {current+1}/{len(plan)} · 分块 {event["tile"]}/{event["tiles"]}'
                        emit('status',message)
                    public=config(row['source']) if callable(config) else config
                    if isinstance(client,UpscaleClient):
                        result=client.run(row['source'],row['target'],public,force,progress,stop=stop)
                    else:
                        result=client.run(row['source'],row['target'],public,force,progress)
                    success+=1
                    emit('row',(index,f'{result["size"][0]}×{result["size"][1]}','done',''))
                except Exception as exc:
                    if stop.is_set():
                        emit('row',(index,'已停止','stopped',''))
                        break
                    failed+=1
                    emit('row',(index,'失败','error',str(exc)))
        finally:
            client.close()
    return success,failed,len(plan)-success-failed
