"""GPU-free Qt image viewing with smoothly synchronized normalized crops."""
from PySide6.QtCore import QObject,Signal,Property,QPropertyAnimation,QEasingCurve,Qt,QRectF
from PySide6.QtGui import QPainter,QColor,QImageReader
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QGridLayout,QWidget,QComboBox,QLabel,QMenu
from rk_qt_widgets import Motion,MotionButton,label,STYLE


class ViewController(QObject):
    changed=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self._zoom=1.0;self.center=(0.5,0.5);self.target=1.0
        self.anchor=self.center;self.fraction=(0.5,0.5)
        self.animation=QPropertyAnimation(self,b'zoom',self)
        self.animation.setDuration(150);self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def get_zoom(self): return self._zoom
    def set_zoom(self,value):
        self._zoom=max(1,min(64,float(value)))
        self.set_center(self.anchor[0]+(0.5-self.fraction[0])/self._zoom,
                        self.anchor[1]+(0.5-self.fraction[1])/self._zoom)
    zoom=Property(float,get_zoom,set_zoom)

    def set_center(self,x,y):
        half=0.5/self._zoom
        self.center=(max(half,min(1-half,x)),max(half,min(1-half,y)));self.changed.emit()

    def bounds(self):
        half=0.5/self._zoom;x,y=self.center
        return x-half,y-half,x+half,y+half

    def scale_to(self,target,anchor=None,fraction=(0.5,0.5)):
        self.animation.stop();self.target=max(1,min(64,target));self.anchor=anchor or self.center;self.fraction=fraction
        if Motion.enabled:
            self.animation.setStartValue(self._zoom);self.animation.setEndValue(self.target);self.animation.start()
        else: self.set_zoom(self.target)

    def reset(self): self.animation.stop();self.anchor=(0.5,0.5);self.fraction=(0.5,0.5);self.target=1;self.set_zoom(1)


class ComparePane(QWidget):
    def __init__(self,entry,controller,parent=None):
        super().__init__(parent);self.entry=entry;self.controller=controller;self.drag=None;self.target_rect=QRectF()
        reader=QImageReader(entry['path']);reader.setAutoTransform(True);self.image=reader.read()
        self.setMinimumSize(180,170);self.setCursor(Qt.CursorShape.OpenHandCursor)
        controller.changed.connect(self.update)

    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r=QRectF(self.rect()).adjusted(0.5,0.5,-0.5,-0.5);p.setPen(QColor('#222222'));p.setBrush(QColor('#161616'));p.drawRoundedRect(r,10,10)
        p.setPen(QColor('#ffffff'));p.drawText(r.adjusted(14,8,-14,-r.height()+32),Qt.AlignmentFlag.AlignVCenter,self.entry['label'])
        area=r.adjusted(10,38,-10,-32)
        if self.image.isNull(): p.drawText(area,Qt.AlignmentFlag.AlignCenter,'图片不可用');return
        size=self.image.size().scaled(area.size().toSize(),Qt.AspectRatioMode.KeepAspectRatio)
        target=QRectF(0,0,size.width(),size.height());target.moveCenter(area.center());self.target_rect=target
        p.save();p.setClipRect(target)
        for yy in range(int(target.top()),int(target.bottom())+16,16):
            for xx in range(int(target.left()),int(target.right())+16,16):
                p.fillRect(xx,yy,16,16,QColor('#2d2d2d' if (xx//16+yy//16)%2 else '#212121'))
        l,t,r,b=self.controller.bounds()
        source=QRectF(l*self.image.width(),t*self.image.height(),(r-l)*self.image.width(),(b-t)*self.image.height())
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform);p.drawImage(target,self.image,source);p.restore()
        p.setPen(QColor('#8f8f8f'));p.drawText(QRectF(14,self.height()-26,self.width()-28,20),Qt.AlignmentFlag.AlignVCenter,
                f'{self.image.width()} × {self.image.height()}  ·  {self.entry.get("seconds","—")} s')

    def wheelEvent(self,event):
        step=event.angleDelta().y()/120
        if not step: return
        fx=fy=0.5;anchor=None
        if self.target_rect.contains(event.position()):
            fx=(event.position().x()-self.target_rect.left())/max(1,self.target_rect.width())
            fy=(event.position().y()-self.target_rect.top())/max(1,self.target_rect.height())
            l,t,r,b=self.controller.bounds();anchor=(l+fx*(r-l),t+fy*(b-t))
        self.controller.scale_to(self.controller.target*1.25**max(-4,min(4,step)),anchor,(fx,fy));event.accept()

    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:
            self.controller.animation.stop();self.controller.target=self.controller.get_zoom()
            self.drag=(event.position(),self.controller.center,self.controller.get_zoom());self.setCursor(Qt.CursorShape.ClosedHandCursor)
    def mouseMoveEvent(self,event):
        if self.drag:
            point,center,zoom=self.drag;delta=event.position()-point
            self.controller.set_center(center[0]-delta.x()/max(1,self.target_rect.width())/zoom,
                                       center[1]-delta.y()/max(1,self.target_rect.height())/zoom)
    def mouseReleaseEvent(self,event): self.drag=None;self.setCursor(Qt.CursorShape.OpenHandCursor)
    def mouseDoubleClickEvent(self,event): self.controller.reset()


class CompareDialog(QDialog):
    def __init__(self,parent,entries):
        super().__init__(parent);self.setWindowTitle('RK · 同步细节对比');self.resize(1380,860);self.setMinimumSize(850,560)
        self.setStyleSheet(STYLE);self.controller=ViewController(self);self.entries=entries;self.visible=[True]*len(entries)
        layout=QVBoxLayout(self);layout.setContentsMargins(18,18,18,18);layout.setSpacing(12)
        row=QHBoxLayout();row.addWidget(label('同步细节对比','Section'));row.addStretch()
        self.zoom_label=label('1.00×','Muted');row.addWidget(self.zoom_label)
        zoom=QComboBox();zoom.addItems(['适应','2×','4×','8×','16×','32×','64×']);row.addWidget(zoom)
        zoom.activated.connect(lambda i:self.controller.scale_to([1,2,4,8,16,32,64][i]))
        columns=QComboBox();columns.addItems(['1列','2列','3列','4列']);columns.setCurrentIndex(min(2,len(entries)-1));self.columns=columns;row.addWidget(columns)
        columns.activated.connect(self.arrange)
        show=MotionButton('显示图片');menu=QMenu(show)
        for i,entry in enumerate(entries):
            action=menu.addAction(entry['label']);action.setCheckable(True);action.setChecked(True)
            action.toggled.connect(lambda value,index=i:self.toggle(index,value))
        show.clicked.connect(lambda:menu.exec(show.mapToGlobal(show.rect().bottomLeft())));row.addWidget(show)
        reset=MotionButton('复位');reset.clicked.connect(self.controller.reset);row.addWidget(reset);layout.addLayout(row)
        layout.addWidget(label('滚轮缩放 · 拖动同步平移 · 双击复位。所有视图始终查看相同的画面区域。','Muted'))
        body=QWidget();self.grid=QGridLayout(body);self.grid.setContentsMargins(0,0,0,0);self.grid.setSpacing(10);layout.addWidget(body,1)
        self.panes=[ComparePane(e,self.controller) for e in entries]
        self.controller.changed.connect(lambda:self.zoom_label.setText(f'{self.controller.get_zoom():.2f}×'))
        self.arrange()

    def toggle(self,index,value): self.visible[index]=value;self.arrange()
    def arrange(self,*_):
        for i in range(max(4,len(self.panes))):self.grid.setRowStretch(i,0);self.grid.setColumnStretch(i,0)
        for pane in self.panes:self.grid.removeWidget(pane);pane.hide()
        selected=[i for i,value in enumerate(self.visible) if value]
        if not selected: return
        columns=min(self.columns.currentIndex()+1,len(selected))
        for i,index in enumerate(selected):
            self.grid.addWidget(self.panes[index],i//columns,i%columns);self.grid.setRowStretch(i//columns,1);self.grid.setColumnStretch(i%columns,1);self.panes[index].show()
