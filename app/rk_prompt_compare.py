"""WD-grounded prompt comparison; sequential, cancellable API calls with isolated failures."""
import threading
import unicodedata
import re
from collections import Counter
from rk_prompts import normalize_tags,tag_vocabulary,run_local,run_api,api_endpoint


def canonical_tags(values,vocabulary=None):
    vocabulary=tag_vocabulary() if vocabulary is None else vocabulary
    names={name.casefold():name for name in vocabulary}
    result=[]
    for tag in normalize_tags(values):
        tag=unicodedata.normalize('NFKC',tag).replace('\\(','(').replace('\\)',')')
        tag=re.sub(r'[_\s]+','_',tag.strip()).casefold()
        tag=names.get(tag,tag)
        if tag and tag not in result:result.append(tag)
    return result


def compare_tags(baseline,models,vocabulary=None):
    vocabulary=tag_vocabulary() if vocabulary is None else vocabulary
    wd=canonical_tags(baseline.get('tags',[]),vocabulary);wdset=set(wd);order={t:i for i,t in enumerate(wd)}
    successful=[m for m in models if m['status']=='ok']
    tagged=[(m,canonical_tags(m['result'].get('tags',[]),vocabulary)) for m in successful]
    tagged=[(m,tags) for m,tags in tagged if tags]
    common=wdset.intersection(*(set(tags) for _,tags in tagged)) if tagged else set()
    shared=[tag for tag in wd if tag in common]
    support=Counter(tag for _,tags in tagged for tag in tags)
    def row(key,title,tags,is_wd=False):
        matched=[t for t in tags if t in wdset and t not in common]
        matched.sort(key=lambda t:(-support[t],order[t]))
        extras=[t for t in tags if t not in wdset];extras.sort(key=lambda t:(-support[t],t))
        prefix=[t for t in shared if t in tags]
        ordered=prefix+matched+extras
        return {'id':key,'label':title,'is_wd':is_wd,'tags':ordered,'common':prefix,'wd_matches':matched,
            'extra':extras,'unmatched_vocabulary':[t for t in extras if t not in vocabulary],
            'missing_wd':[t for t in wd if t not in tags] if not is_wd else []}
    rows=[row('wd','WD · Danbooru 基准',wd,True)]
    for model in successful:rows.append(row(model['id'],model['label'],canonical_tags(model['result'].get('tags',[]),vocabulary)))
    return {'common':shared,'rows':rows,'tag_model_count':len(tagged),'successful_api_count':len(successful),
        'rule':'共有=WD与所有成功返回标签的API模型交集；失败和只返回自然语言的模型不参与标签交集。仅统一大小写、空格/下划线和括号转义，不猜测同义词。'}


def validate_jobs(jobs):
    if not jobs:raise ValueError('请至少勾选一个API模型；WD基准会自动运行。')
    for job in jobs:
        options=job['options'];url=api_endpoint(options['url'],options['protocol'])
        if not options.get('model','').strip():raise ValueError(job['label']+'：请先设置模型ID。')
        from urllib.parse import urlsplit
        if not job.get('key','').strip() and urlsplit(url).hostname not in ('localhost','127.0.0.1','::1'):
            raise ValueError(job['label']+'：缺少该服务的API Key，请在API页配置后再运行。')


def run_comparison(source,python,jobs,threshold=.35,character_threshold=.85,instruction='',send_image=True,
                   stop=None,emit=lambda event:None):
    stop=stop or threading.Event();validate_jobs(jobs)
    emit({'type':'status','text':'正在生成本张图片的WD基准；随后依次调用勾选的API模型…'})
    baseline=run_local(source,python,threshold,character_threshold,stop,lambda text:emit({'type':'status','text':text}))
    models=[];total=len(jobs)
    emit({'type':'progress','value':round(100/(total+1))})
    for index,job in enumerate(jobs):
        options=job['options'];item={k:job[k] for k in ('id','label')}
        item.update(provider=options['provider'],model=options['model'])
        if stop.is_set():item['status']='not_run';models.append(item);continue
        emit({'type':'status','text':f'反推对比 {index+1}/{total}：{job["label"]}'})
        try:
            opts={**options,'send_image':send_image}
            if instruction.strip():opts['instruction']=instruction
            result=run_api(source,opts,job['key'],', '.join(baseline.get('tags',[])),stop)
            item.update(status='ok',result=result)
        except Exception as exc:
            if stop.is_set():item['status']='stopped'
            else:
                error=str(exc)
                for entry in jobs:
                    if entry.get('key'):error=error.replace(entry['key'],'[密钥已隐藏]')
                item.update(status='error',error=error)
        models.append(item);emit({'type':'progress','value':round(100*(index+2)/(total+1))})
    report={'kind':'prompt_comparison','baseline':baseline,'models':models,'stopped':stop.is_set(),
        'threshold':threshold,'character_threshold':character_threshold,'send_image':send_image,
        'analysis':compare_tags(baseline,models)}
    # Export/report objects contain no credentials or request configuration.
    secrets=[j['key'] for j in jobs if j.get('key') and len(j['key'])>=8]
    def redact(value):
        if isinstance(value,str):
            for secret in secrets:value=value.replace(secret,'[密钥已隐藏]')
            return value
        if isinstance(value,list):return [redact(v) for v in value]
        if isinstance(value,dict):return {k:redact(v) for k,v in value.items()}
        return value
    return redact(report)
