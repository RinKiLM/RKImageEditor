"""Isolated ONNX CPU inference, compatible with the WD v3 model input contract."""
import csv,json,sys
from pathlib import Path
import numpy as np
from PIL import Image,ImageOps
import onnxruntime as ort

def main(config):
    opts=ort.SessionOptions();opts.intra_op_num_threads=4
    session=ort.InferenceSession(config['model'],sess_options=opts,providers=['CPUExecutionProvider'])
    inp=session.get_inputs()[0];side=int(inp.shape[1])
    with Image.open(config['source']) as original:
        im=ImageOps.exif_transpose(original).convert('RGBA');ratio=side/max(im.size)
        im=im.resize((max(1,round(im.width*ratio)),max(1,round(im.height*ratio))),Image.Resampling.LANCZOS)
        # WD expects a square RGB image composited onto white, fed in BGR order, 0..255.
        bg=Image.new('RGB',(side,side),'white');bg.paste(im,((side-im.width)//2,(side-im.height)//2),im.getchannel('A'))
    array=np.asarray(bg,dtype=np.float32)[:,:,::-1].copy()[None]
    scores=session.run(None,{inp.name:array})[0][0]
    with open(config['csv'],encoding='utf-8',newline='') as f:rows=list(csv.DictReader(f))
    if len(rows)!=len(scores):raise ValueError('模型与标签表不匹配。')
    selected=[];ratings=[]
    for row,score in zip(rows,scores):
        category=int(row['category']);score=float(score)
        if category==9:ratings.append({'tag':row['name'],'score':score});continue
        if score>=(config['character_threshold'] if category==4 else config['threshold']):selected.append({'tag':row['name'],'score':score,'category':category})
    selected.sort(key=lambda x:x['score'],reverse=True)
    result={'tags':[x['tag'] for x in selected],'scores':selected,'ratings':ratings,'caption':'',
        'notes':['本地标签分类结果；置信度并非事实概率。自然语言描述可通过视觉 API 或 ComfyUI 描述工作流补充。'],
        'threshold':config['threshold'],'character_threshold':config['character_threshold'],'provider':session.get_providers()}
    Path(config['output']).write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8')

if __name__=='__main__':main(json.loads(Path(sys.argv[1]).read_text('utf-8')))
