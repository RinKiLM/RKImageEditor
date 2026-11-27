"""System telemetry sampled off the Tk thread, and a draggable floating window."""
from collections import deque
import csv
import ctypes
import io
import os
import shutil
import subprocess
import threading
import time


def number(value):
    try: return float(value.strip())
    except (ValueError,AttributeError): return None


def gpu_sample():
    executable=shutil.which('nvidia-smi')
    if not executable: return [],'未找到NVIDIA监控接口'
    fields='index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw'
    try:
        result=subprocess.run([executable,'--query-gpu='+fields,'--format=csv,noheader,nounits'],
            capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=3,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode: return [],'GPU监控暂不可用'
        rows=[]
        for row in csv.reader(io.StringIO(result.stdout),skipinitialspace=True):
            if len(row)<7: continue
            rows.append({'index':row[0],'name':row[1],'usage':number(row[2]),'memory_used':number(row[3]),
                         'memory_total':number(row[4]),'temperature':number(row[5]),'power':number(row[6])})
        return rows,'' if rows else '暂无GPU数据'
    except (OSError,subprocess.TimeoutExpired): return [],'GPU采样超时或不可用'


class NativeCpu:
    def __init__(self): self.previous=None

    def sample(self):
        if os.name!='nt': return {'usage':None,'memory_percent':None,'memory_used':None,'memory_total':None,'frequency':None}
        from ctypes import wintypes
        idle,kernel,user=wintypes.FILETIME(),wintypes.FILETIME(),wintypes.FILETIME()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle),ctypes.byref(kernel),ctypes.byref(user)):
            raise OSError('CPU统计不可用')
        values=[(v.dwHighDateTime<<32)|v.dwLowDateTime for v in (idle,kernel,user)]
        usage=None
        if self.previous:
            delta=[a-b for a,b in zip(values,self.previous)]
            total=delta[1]+delta[2]
            if total>0: usage=max(0,min(100,100*(total-delta[0])/total))
        self.previous=values
        class Memory(ctypes.Structure):
            _fields_=[('length',wintypes.DWORD),('load',wintypes.DWORD)]+[(name,ctypes.c_ulonglong) for name in
                ['total_phys','avail_phys','total_page','avail_page','total_virtual','avail_virtual','avail_extended']]
        memory=Memory();memory.length=ctypes.sizeof(Memory)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)): raise OSError('内存统计不可用')
        return {'usage':usage,'memory_percent':memory.load,'memory_used':memory.total_phys-memory.avail_phys,
                'memory_total':memory.total_phys,'frequency':None}


class Telemetry:
    def __init__(self,interval=1):
        self.interval=interval
        self.stop=threading.Event()
        self.lock=threading.Lock()
        self.latest={'cpu':{},'gpus':[],'gpu_error':'等待采样','updated':None}
        self.history=deque(maxlen=60)
        self.native=NativeCpu()
        try:
            import psutil
            self.psutil=psutil
            psutil.cpu_percent(interval=None)
        except ImportError: self.psutil=None
        self.thread=threading.Thread(target=self.loop,daemon=True,name='RK-telemetry')
        self.thread.start()

    def sample(self):
        if self.psutil:
            memory=self.psutil.virtual_memory()
            try: frequency=self.psutil.cpu_freq()
            except (OSError,NotImplementedError): frequency=None
            cpu={'usage':self.psutil.cpu_percent(interval=None),'memory_percent':memory.percent,
                 'memory_used':memory.used,'memory_total':memory.total,'frequency':frequency.current if frequency else None}
        else: cpu=self.native.sample()
        gpus,error=gpu_sample()
        data={'cpu':cpu,'gpus':gpus,'gpu_error':error,'updated':time.time()}
        with self.lock:
            self.latest=data
            self.history.append((cpu.get('usage'),gpus[0].get('usage') if gpus else None))
        return data

    def loop(self):
        while not self.stop.is_set():
            try: self.sample()
            except Exception as exc:
                with self.lock: self.latest=dict(self.latest,sample_error=str(exc))
            self.stop.wait(self.interval)

    def snapshot(self):
        with self.lock: return dict(self.latest),list(self.history)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=0.2)


def metric(value,suffix='',digits=0):
    return '—' if value is None else f'{value:.{digits}f}{suffix}'


class MonitorWindow:
    WIDTH=380
    def __init__(self,parent,telemetry,geometry=None):
        global tk
        import tkinter as tk
        self.telemetry=telemetry
        self.window=tk.Toplevel(parent)
        self.window.title('RK · 性能悬浮窗')
        self.window.overrideredirect(True)
        self.window.attributes('-topmost',True)
        self.window.configure(bg='#17233b')
        self.window.geometry(geometry or f'380x340+{max(0,parent.winfo_screenwidth()-410)}+80')
        self.topmost=True
        self.collapsed=False
        self.last_geometry=None
        self.after_id=None
        self.drag_start=None
        self.canvas=tk.Canvas(self.window,bg='#17233b',highlightthickness=0)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<ButtonPress-1>',self.press)
        self.canvas.bind('<B1-Motion>',self.drag)
        self.canvas.bind('<ButtonRelease-1>',lambda _:setattr(self,'drag_start',None))
        self.window.bind('<Escape>',lambda _:self.close())
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        self.update()

    def press(self,event):
        if event.y>42: return
        if event.x>self.WIDTH-36: return self.close()
        if event.x>self.WIDTH-72:
            self.collapsed=not self.collapsed
            self.update(False)
            return
        if event.x>self.WIDTH-132:
            self.topmost=not self.topmost
            self.window.attributes('-topmost',self.topmost)
            self.update(False)
            return
        self.drag_start=(event.x_root,event.y_root,self.window.winfo_x(),self.window.winfo_y())

    def drag(self,event):
        if self.drag_start:
            x,y,left,top=self.drag_start
            self.window.geometry(f'+{left+event.x_root-x}+{top+event.y_root-y}')

    def text(self,x,y,text,size=10,color='#f3f5ff',anchor='w'):
        self.canvas.create_text(x,y,text=text,anchor=anchor,fill=color,font=('Microsoft YaHei UI',size))

    def bar(self,y,label,value,color):
        self.text(18,y,label)
        self.text(self.WIDTH-18,y,metric(value,'%'),anchor='e')
        self.canvas.create_rectangle(18,y+13,self.WIDTH-18,y+19,fill='#2b3b59',outline='')
        if value is not None:
            self.canvas.create_rectangle(18,y+13,18+(self.WIDTH-36)*max(0,min(100,value))/100,y+19,fill=color,outline='')

    def update(self,schedule=True):
        if not self.window.winfo_exists(): return
        data,history=self.telemetry.snapshot()
        gpus=data.get('gpus',[])
        height=42 if self.collapsed else 260+max(1,len(gpus))*82
        self.window.geometry(f'{self.WIDTH}x{height}')
        self.canvas.delete('all')
        self.canvas.create_rectangle(0,0,self.WIDTH,42,fill='#22324d',outline='')
        self.text(16,22,'RK  性能仪表盘',11)
        self.text(self.WIDTH-105,22,'置顶' if self.topmost else '普通',9,color='#b6c2ee')
        self.text(self.WIDTH-54,22,'+' if self.collapsed else '−',13)
        self.text(self.WIDTH-18,22,'×',15)
        if not self.collapsed:
            cpu=data.get('cpu',{})
            self.bar(65,'CPU',cpu.get('usage'),'#8995ff')
            self.text(18,104,'频率 '+metric(cpu.get('frequency'),' MHz'),9,color='#aab8d3')
            used,total=cpu.get('memory_used'),cpu.get('memory_total')
            self.bar(132,'内存',cpu.get('memory_percent'),'#62d4b6')
            memory='—' if used is None or total is None else f'{used/2**30:.1f} / {total/2**30:.1f} GB'
            self.text(18,168,memory,9,color='#aab8d3')
            for index,gpu in enumerate(gpus):
                y=199+82*index
                self.bar(y,'GPU '+gpu['index']+' · '+gpu['name'].replace('NVIDIA GeForce ','')[:27],gpu.get('usage'),'#efb970')
                used,total=gpu.get('memory_used'),gpu.get('memory_total')
                vram='—' if used is None or not total else f'{used/1024:.1f}/{total/1024:.1f} GB'
                self.text(18,y+36,'显存 '+vram+'   '+metric(gpu.get('temperature'),'°C')+'   '+metric(gpu.get('power'),' W',1),9,color='#aab8d3')
            if not gpus: self.text(18,209,data.get('gpu_error','GPU数据不可用'),9,color='#efb970')
            base=250+82*(max(1,len(gpus))-1)
            self.text(18,base,'最近60次采样 · CPU / GPU',8,color='#aab8d3')
            for col,color in [(0,'#8995ff'),(1,'#efb970')]:
                points=[]
                for index,item in enumerate(history):
                    value=item[col]
                    if value is not None: points.extend([18+index*(self.WIDTH-36)/59,base+62-value*0.43])
                if len(points)>=4: self.canvas.create_line(*points,fill=color,width=2)
            self.text(18,height-14,'拖动标题移动 · 每秒刷新 · Esc关闭',8,color='#91a2c5')
        if schedule: self.after_id=self.window.after(1000,self.update)

    def close(self):
        if self.window.winfo_exists():
            self.last_geometry=self.window.geometry()
            if self.after_id: self.window.after_cancel(self.after_id)
            self.window.destroy()
