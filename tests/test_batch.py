from pathlib import Path
import sys,tempfile,threading
from PIL import Image
import _workspace
import nai_metadata_tool as core
from rk_pipeline import plan_batch,execute_batch
from rk_batch import run as run_models
with tempfile.TemporaryDirectory() as temp:
 root=Path(temp)/'input';out=root/'outputs'
 for name in ['root.png','A/001.png','B/001.png','B/deep/002.png']:
  p=root/name;p.parent.mkdir(parents=True,exist_ok=True);Image.new('RGB',(8,8),'red').save(p)
 out.mkdir();Image.new('RGB',(8,8),'blue').save(out/'previous.png')
 files=core.gather([root],True,exclude_dirs=[out]);assert len(files)==4
 naming=dict(sort='name',rename=False)
 plan=plan_batch(files,out,naming,source_root=root)
 assert {str(r['target'].relative_to(out)).replace('\\','/') for r in plan}=={'root.png','A/001.png','B/001.png','B/deep/002.png'}
 assert all('_2' not in r['target'].name for r in plan)
 result=execute_batch(plan,{}, {},False,False,threading.Event(),lambda e:None);assert result['stats']==(4,0,0)
 for r in plan:assert r['source'].read_bytes()==r['target'].read_bytes()
 again=plan_batch(files,out,naming,source_root=root);assert all(r['target'].stem.endswith('_2') for r in again)
 renamed=plan_batch(files,Path(temp)/'renamed',dict(sort='name',rename=True,prefix='img_',start=1,digits=3),source_root=root)
 assert [r['number'] for r in renamed]==[1,2,3,4] and len({r['target'].name for r in renamed})==4
 assert renamed[0]['target'].parent.name=='A'
 meta=plan_batch(files,Path(temp)/'metadata',naming,source_root=root)
 result=execute_batch(meta,{}, {'Description':'public'},True,False,threading.Event(),lambda e:None);assert result['stats']==(4,0,0)
 models=[dict(path='modelA.pth',label='A'),dict(path='modelB.pth',label='B')]
 multi=plan_batch(files,Path(temp)/'multi',naming,models,source_root=root);assert len(multi)==8
 assert {str(r['target'].relative_to(Path(temp)/'multi')).replace('\\','/') for r in multi}=={m+'/'+p for m in ('modelA','modelB') for p in ['root.png','A/001.png','B/001.png','B/deep/002.png']}
 class Client:
  def __init__(self,**options):pass
  def run(self,source,target,*args):
   target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(source.read_bytes());return {'size':[8,8]}
  def close(self):pass
 assert run_models(multi,{}, {},False,threading.Event(),lambda *a:None,Client)==(8,0,0)
 manual=plan_batch(files,Path(temp)/'manual',naming);assert all(r['target'].parent==Path(temp)/'manual' for r in manual)
 assert len(core.gather([root],False,exclude_dirs=[out]))==1
print('BATCH_TREE_OK nested/copy/metadata/model-paths/collision/numbering/manual-selection/output-exclusion',flush=True)
