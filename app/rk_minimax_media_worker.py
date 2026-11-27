"""Prepare bounded local reference clips in the external Comfy Python environment."""
import sys,json,wave
from pathlib import Path
import av,numpy as np

def prepare(config):
    source=Path(config['source']);target=Path(config['target']);start=float(config.get('start',0));duration=float(config['duration'])
    if start<0 or duration<=0:raise ValueError('参考片段起点需非负，时长需大于0。')
    if config['kind']=='video':
        with av.open(str(source)) as c:
            stream=c.streams.video[0]
            if start:c.seek(int(start/stream.time_base),stream=stream,backward=True)
            output=av.open(str(target),'w');enc=None;count=0;next_time=start
            try:
                for frame in c.decode(stream):
                    t=float(frame.time) if frame.time is not None else count/24
                    if t<start-1e-5:continue
                    if t>=start+duration:break
                    if enc is None:
                        ratio=min(1,float(config.get('max_edge',768))/max(frame.width,frame.height));w=max(2,round(frame.width*ratio/2)*2);h=max(2,round(frame.height*ratio/2)*2)
                        enc=output.add_stream('libx264',rate=24);enc.width=w;enc.height=h;enc.pix_fmt='yuv420p';enc.options={'crf':'20','preset':'fast'}
                    while next_time<=t+1e-5 and next_time<start+duration:
                        f=frame.reformat(width=w,height=h,format='yuv420p');f.pts=count;f.time_base=__import__('fractions').Fraction(1,24)
                        for packet in enc.encode(f):output.mux(packet)
                        count+=1;next_time=start+count/24
                if enc:
                    for packet in enc.encode():output.mux(packet)
            finally:output.close()
            if count<5:raise ValueError('所选视频片段少于5帧，请调整起点或长度。')
            return {'frames':count,'fps':24,'width':w,'height':h,'duration':count/24,'audio':False}
    with av.open(str(source)) as c,wave.open(str(target),'wb') as out:
        stream=c.streams.audio[0];out.setnchannels(2);out.setsampwidth(2);out.setframerate(32000)
        resampler=av.AudioResampler(format='fltp',layout='stereo',rate=32000);count=0;position=0
        # Decode incrementally. Only the selected interval is written to disk.
        for f in c.decode(stream):
            t=float(f.time) if f.time is not None else position
            position=t+f.samples/f.sample_rate
            if t>=start+duration:break
            if position<=start:continue
            for part in resampler.resample(f):
                a=part.to_ndarray();pt=float(part.time) if part.time is not None else t
                lo=max(0,round((start-pt)*32000));hi=min(a.shape[1],round((start+duration-pt)*32000))
                if hi>lo:
                    pcm=(np.clip(a[:,lo:hi],-1,1).T*32767).astype('<i2');out.writeframes(pcm.tobytes());count+=hi-lo
        if not count:raise ValueError('所选音频片段为空，请检查起点和长度。')
        return {'sample_rate':32000,'channels':2,'duration':count/32000}

if __name__=='__main__':
    conf=json.loads(Path(sys.argv[1]).read_text('utf-8'));result=prepare(conf);Path(sys.argv[2]).write_text(json.dumps(result),'utf-8')
