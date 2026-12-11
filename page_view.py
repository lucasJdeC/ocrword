from PySide6 import QtCore, QtGui, QtWidgets as W
from PySide6.QtCore import Qt


class PageView(W.QScrollArea):
    cropChanged=QtCore.Signal(object)
    clicked=QtCore.Signal(float,float)
    zoomChanged=QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.pix=None;self.page_w=595.;self.page_h=842.;self.extent=None
        self.alerts=[];self.selected=None;self.zoom=None;self._k=1.
        self.crop=None;self.drag=None;self._path=None
        self.label=W.QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.label.installEventFilter(self)
        self.setWidget(self.label)
        self.setWidgetResizable(False)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setBackgroundRole(QtGui.QPalette.ColorRole.Dark)
        self.pix=None;self.page_w=595.;self.page_h=842.;self.extent=None
        self.alerts=[];self.selected=None;self.zoom=None;self._k=1.
        self.crop=None;self.drag=None;self._path=None

    def show_page(self,image_path,page_w,alerts,selected,page_h=None,extent=None):
        if image_path!=self._path:
            self._path=image_path
            self.pix=QtGui.QPixmap(image_path) if image_path else None
            self.crop=None
        self.page_w=page_w;self.page_h=page_h or page_w*(self.pix.height()/self.pix.width() if self.pix and self.pix.width() else 1.414)
        self.extent=extent or (self.page_w,self.page_h)
        self.alerts,self.selected=alerts,selected
        self.render()

    def set_marks(self,alerts,selected):
        self.alerts,self.selected=alerts,selected
        self.render()

    def begin_crop(self,bounds):
        self.crop=tuple(bounds);self.drag=None
        self.label.setCursor(Qt.CursorShape.CrossCursor)
        self.render()

    def end_crop(self):
        self.crop=None;self.drag=None
        self.label.unsetCursor();self.render()

    def render(self):
        if not self.pix or self.pix.isNull():
            self.label.clear();self.label.setText('Abra um documento para começar.');self.label.adjustSize()
            return
        # 100% corresponde a 96 dpi, independente da resolução da imagem original.
        width=max(80,int(min(self.viewport().width()-24,(self.viewport().height()-24)*self.page_w/self.page_h))) if self.zoom is None else int(self.page_w*96/72*self.zoom)
        self._k=width/self.page_w
        canvas=QtGui.QPixmap(width,max(1,int(self.page_h*self._k)))
        canvas.fill(Qt.GlobalColor.white)
        painter=QtGui.QPainter(canvas)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(QtCore.QRectF(0,0,self.extent[0]*self._k,self.extent[1]*self._k),self.pix,QtCore.QRectF(self.pix.rect()))
        if self.crop is None:
            for bounds in self.alerts:
                x0,y0,x1,y1=[v*self._k for v in bounds]
                painter.fillRect(QtCore.QRectF(x0,y0,x1-x0,y1-y0),QtGui.QColor(255,215,0,60))
        bounds=self.crop or self.selected
        if bounds:
            x0,y0,x1,y1=[v*self._k for v in bounds]
            painter.setPen(QtGui.QPen(QtGui.QColor('#2563eb'),2))
            painter.drawRect(QtCore.QRectF(x0,y0,x1-x0,y1-y0))
            if self.crop is not None:
                painter.setBrush(Qt.GlobalColor.white)
                for x,y in ((x0,y0),(x1,y0),(x0,y1),(x1,y1)):
                    painter.drawRect(QtCore.QRectF(x-4,y-4,8,8))
        painter.end();self.label.setPixmap(canvas);self.label.resize(canvas.size())
        self.zoomChanged.emit('Ajustado' if self.zoom is None else f'{round(self.zoom*100)}%')

    def eventFilter(self,obj,event):
        if obj is self.label and self.pix and not self.pix.isNull():
            kind=event.type()
            if kind in (QtCore.QEvent.Type.MouseButtonPress,QtCore.QEvent.Type.MouseMove,QtCore.QEvent.Type.MouseButtonRelease):
                pos=event.position()
                x=max(0,min(self.extent[0],pos.x()/self._k));y=max(0,min(self.extent[1],pos.y()/self._k))
                if kind==QtCore.QEvent.Type.MouseButtonPress and event.button()==Qt.MouseButton.LeftButton:
                    if self.crop is None:
                        self.clicked.emit(x,y);return True
                    x0,y0,x1,y1=self.crop
                    corners=[(x0,y0),(x1,y0),(x0,y1),(x1,y1)]
                    hit=next((i for i,(cx,cy) in enumerate(corners) if abs(cx-x)*self._k<12 and abs(cy-y)*self._k<12),None)
                    mode=hit if hit is not None else ('move' if x0<=x<=x1 and y0<=y<=y1 else 'new')
                    self.drag=(mode,x,y,self.crop)
                    return True
                if self.drag and kind==QtCore.QEvent.Type.MouseMove:
                    mode,sx,sy,initial=self.drag;x0,y0,x1,y1=initial
                    if mode=='move':
                        dx=max(-x0,min(self.extent[0]-x1,x-sx));dy=max(-y0,min(self.extent[1]-y1,y-sy))
                        box=(x0+dx,y0+dy,x1+dx,y1+dy)
                    elif mode=='new':
                        box=(min(sx,x),min(sy,y),max(sx,x),max(sy,y))
                    else:
                        if mode in (0,2):x0=x
                        else:x1=x
                        if mode in (0,1):y0=y
                        else:y1=y
                        box=(min(x0,x1),min(y0,y1),max(x0,x1),max(y0,y1))
                    self.crop=box;self.cropChanged.emit(box);self.render();return True
                if kind==QtCore.QEvent.Type.MouseButtonRelease and self.drag:
                    self.drag=None;return True
        return super().eventFilter(obj,event)

    def reveal(self):
        if self.selected:
            x0,y0,x1,y1=self.selected
            self.ensureVisible(int((x0+x1)*self._k/2),int((y0+y1)*self._k/2),60,100)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.zoom is None:self.render()

    def change_zoom(self,factor):
        current=self.zoom or self._k*72/96
        self.zoom=max(.2,min(3.,current*factor));self.render()

    def wheelEvent(self,event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and self.pix:
            self.change_zoom(1.15 if event.angleDelta().y()>0 else 1/1.15);event.accept()
        else:super().wheelEvent(event)
