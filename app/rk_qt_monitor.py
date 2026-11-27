from PySide6.QtCore import Qt,QTimer
from PySide6.QtGui import QPainter,QColor,QPen
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QWidget
from rk_qt_widgets import label,MotionButton,STYLE
from rk_monitor import metric


class Spark(QWidget):
    def __init__(self,telemetry):super().__init__();self.telemetry=telemetry;self.setMinimumHeight(72)
    def paintEvent(self,event):
        _,history=self.telemetry.snapshot();p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for col,color in [(0,'#1ed760'),(1,'#7c9aff')]:
            p.setPen(QPen(QColor(color),2));last=None
            for index,row in enumerate(history):
                value=row[col]
                if value is not None:
                    from PySide6.QtCore import QPointF
                    point=QPointF(index*(self.width()-4)/59,4+(100-value)*(self.height()-8)/100)
                    if last is not None:p.drawLine(last,point)
                    last=point


class MonitorDialog(QDialog):
    def __init__(self,parent,telemetry):
        super().__init__(parent,Qt.WindowType.Tool|Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint)
        self.telemetry=telemetry;self.pinned=True;self.collapsed=False;self.drag=None
        self.setStyleSheet(STYLE+'QDialog{background:#141414;border:1px solid #2b2b2b;border-radius:12px}')
        self.resize(360,320)
        self.setWindowTitle('RK · 性能悬浮窗')
        layout=QVBoxLayout(self);layout.setContentsMargins(16,14,16,14);layout.setSpacing(12)
        head=QHBoxLayout();head.addWidget(label('性能监控','Section'));head.addStretch()
        pin=MotionButton('置顶',variant='ghost');pin.setMaximumWidth(64);pin.clicked.connect(self.pin);head.addWidget(pin)
        collapse=MotionButton('−',variant='ghost');collapse.setMaximumWidth(36);collapse.clicked.connect(self.collapse);head.addWidget(collapse)
        close=MotionButton('×',variant='ghost');close.setMaximumWidth(36);close.clicked.connect(self.close);head.addWidget(close);layout.addLayout(head)
        self.body=QWidget();body_layout=QVBoxLayout(self.body);body_layout.setContentsMargins(0,0,0,0);body_layout.setSpacing(10);layout.addWidget(self.body)
        self.cpu=label('','Mono');self.ram=label('','Mono');self.gpu=label('','Mono');self.vram=label('','Mono');self.detail=label('','Muted')
        for widget in [self.cpu,self.ram,self.gpu,self.vram,self.detail]:body_layout.addWidget(widget)
        self.spark=Spark(telemetry);body_layout.addWidget(self.spark)
        body_layout.addWidget(label('绿色 CPU · 蓝色 GPU · 拖动空白处移动','Muted'))
        self.timer=QTimer(self);self.timer.timeout.connect(self.refresh);self.timer.start(1000);self.refresh()

    def collapse(self):
        self.collapsed=not self.collapsed;self.body.setVisible(not self.collapsed);self.setFixedHeight(72 if self.collapsed else 335)

    def refresh(self):
        data,_=self.telemetry.snapshot();cpu=data.get('cpu',{})
        self.cpu.setText('CPU   '+metric(cpu.get('usage'),'%')+'   '+metric(cpu.get('frequency'),' MHz'))
        self.ram.setText('内存   '+metric(cpu.get('memory_percent'),'%'))
        if data.get('gpus'):
            gpu=data['gpus'][0];self.gpu.setText('GPU   '+metric(gpu.get('usage'),'%')+'  ·  '+gpu['name'].replace('NVIDIA GeForce ',''))
            used,total=gpu.get('memory_used'),gpu.get('memory_total')
            self.vram.setText('显存   '+('—' if used is None or not total else f'{used/1024:.1f} / {total/1024:.1f} GB'))
            self.detail.setText(metric(gpu.get('temperature'),'°C')+'   ·   '+metric(gpu.get('power'),' W',1))
        else:self.gpu.setText(data.get('gpu_error','GPU暂无数据'));self.vram.setText('显存 —')
        self.spark.update()
    def pin(self):
        self.pinned=not self.pinned;self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint,self.pinned);self.show()
    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:self.drag=event.globalPosition().toPoint()-self.frameGeometry().topLeft()
    def mouseMoveEvent(self,event):
        if self.drag is not None and event.buttons()&Qt.MouseButton.LeftButton:self.move(event.globalPosition().toPoint()-self.drag)
    def mouseReleaseEvent(self,event):self.drag=None
