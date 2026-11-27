"""Create a short silent GIF preview and probe the actual generated video via PyAV."""
import sys,json
from pathlib import Path
import av

def main(source,output):
    frames=[]
    with av.open(source) as container:
        stream=container.streams.video[0];fps=float(stream.average_rate or 24);duration=float(container.duration or 0)/av.time_base
        step=max(1,round(fps/10))
        for index,frame in enumerate(container.decode(stream)):
            if index>=max(1,round(fps*5)):break
            if index%step:continue
            im=frame.to_image();im.thumbnail((480,480));frames.append(im)
        if not frames:raise ValueError('没有可解码视频帧。')
        frames[0].save(output,save_all=True,append_images=frames[1:],duration=max(10,round(1000*step/fps)),loop=0)
        record={'width':stream.width,'height':stream.height,'fps':fps,'duration':duration,'preview':output}
    Path(output).with_suffix('.json').write_text(json.dumps(record),'utf-8')

if __name__=='__main__':main(sys.argv[1],sys.argv[2])
