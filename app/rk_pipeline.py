"""GUI-independent operation plans shared by the studio and future modules."""
from pathlib import Path
import shutil
import time
from PIL import Image
import nai_metadata_tool as core
from nai_upscale import UpscaleClient
from rk_media import output_path
from rk_batch import make_plan as model_plan,run as run_models


def plan_batch(files,folder,naming,models=(),source_root=None):
    rows=core.make_plan(files,folder,source_root=source_root,**naming)
    return model_plan(rows,models,folder) if models else rows


def execute_batch(plan,options,config,metadata_enabled,force,stop,emit):
    def public(source): return config if metadata_enabled else core.read_png(source)[2]
    completed=set()
    if plan and 'model_path' in plan[0]:
        def notify(kind,data):
            if kind=='row' and data[2]=='done':completed.add(data[0])
            emit({'type':kind,'data':data,'total':len(plan)})
        stats=run_models(plan,options,public,force,stop,notify)
    else:
        success=failed=0
        for index,row in enumerate(plan):
            if stop.is_set(): break
            try:
                if metadata_enabled: core.process(row['source'],row['target'],config,force)
                else:
                    row['target'].parent.mkdir(parents=True,exist_ok=True)
                    with row['source'].open('rb') as source,row['target'].open('xb') as target:
                        shutil.copyfileobj(source,target)
                success+=1;completed.add(index)
                emit({'type':'row','data':(index,'已完成','done',''),'total':len(plan)})
            except Exception as exc:
                failed+=1
                emit({'type':'row','data':(index,'失败','error',str(exc)),'total':len(plan)})
        stats=success,failed,len(plan)-success-failed
    entries=[]
    for index,row in enumerate(plan):
        if index in completed:
            with Image.open(row['target']) as im: size=list(im.size)
            entries.append({'path':str(row['target']),'label':row.get('model_label','批处理结果'),'size':size})
    return {'entries':entries,'stats':stats,'source':str(plan[0]['source']) if plan else '', 'kind':'batch'}


def execute_upscale(source,folder,models,options,config,force,stop,emit):
    entries,errors=[],[]
    for index,model in enumerate(models):
        if stop.is_set(): break
        emit({'type':'status','text':f'加载 {model["label"]} · {index+1}/{len(models)}'})
        start=time.monotonic()
        try:
            with UpscaleClient(model=model['path'],**options) as client:
                def progress(event):
                    text=event.get('message') or f'{model["label"]} · 分块 {event["tile"]}/{event["tiles"]}'
                    emit({'type':'status','text':text})
                    if 'tile' in event:
                        emit({'type':'progress','value':round(100*(index+event['tile']/event['tiles'])/len(models))})
                target=output_path(folder,Path(model['path']).stem)
                result=client.run(source,target,config,force,progress,stop=stop)
                entries.append({'label':model['label'],'path':str(target),'size':result['size'],
                                'seconds':round(time.monotonic()-start,2)})
        except Exception as exc:
            if stop.is_set():
                break
            errors.append(model['label']+'：'+str(exc))
    return {'entries':entries,'errors':errors,'source':str(source),'kind':'upscale'}
