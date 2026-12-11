"""Destaques e demonstrações locais; nunca manipulam a revisão do usuário."""
import math
from PySide6 import QtCore,QtGui,QtWidgets as W
from PySide6.QtCore import Qt


class Spotlight(W.QWidget):
    def __init__(self,parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.target=QtCore.QRectF();self.number=1

    def point_to(self,rect,number):
        self.setGeometry(self.parentWidget().rect())
        self.target=QtCore.QRectF(rect);self.number=number
        self.show();self.raise_();self.update()

    def paintEvent(self,event):
        p=QtGui.QPainter(self);p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        target=self.target.adjusted(-4,-4,4,4)
        # Escurece o restante da janela para que controles pequenos sejam encontrados imediatamente.
        area=QtGui.QPainterPath();area.addRect(QtCore.QRectF(self.rect()))
        hole=QtGui.QPainterPath();hole.addRoundedRect(target,5,5)
        p.fillPath(area.subtracted(hole),QtGui.QColor(10,20,35,115))
        p.setBrush(Qt.BrushStyle.NoBrush);p.setPen(QtGui.QPen(QtGui.QColor('#fbbf24'),4))
        p.drawRoundedRect(target,5,5)
        # A seta termina na borda do alvo, sem cobrir o texto do botão.
        if target.top()<110:
            end=QtCore.QPointF(target.center().x(),target.bottom()+7)
            start=end+QtCore.QPointF(65,88)
        elif target.bottom()>self.height()-90:
            end=QtCore.QPointF(target.center().x(),target.top()-7)
            start=end+QtCore.QPointF(-65,-88)
        elif target.center().x()<self.width()/2:
            end=QtCore.QPointF(target.right()+7,target.top()+min(50,target.height()/2))
            start=end+QtCore.QPointF(105,55)
        else:
            end=QtCore.QPointF(target.left()-7,target.top()+min(50,target.height()/2))
            start=end+QtCore.QPointF(-105,55)
        start.setX(max(30,min(self.width()-30,start.x())))
        start.setY(max(30,min(self.height()-30,start.y())))
        angle=math.atan2(end.y()-start.y(),end.x()-start.x())
        p.setPen(QtGui.QPen(QtGui.QColor('#fbbf24'),6,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        p.drawLine(start,end)
        for direction in (-.5,.5):
            wing=end-QtCore.QPointF(math.cos(angle+direction)*22,math.sin(angle+direction)*22)
            p.drawLine(end,wing)
        p.setPen(QtGui.QPen(QtGui.QColor('#ffffff'),2));p.setBrush(QtGui.QColor('#2563eb'))
        p.drawEllipse(start,20,20)
        font=p.font();font.setPointSize(12);font.setBold(True);p.setFont(font)
        p.drawText(QtCore.QRectF(start.x()-20,start.y()-20,40,40),Qt.AlignmentFlag.AlignCenter,str(self.number))


class Demo(W.QWidget):
    """Esquema animado, independente dos arquivos e controles reais."""
    def __init__(self,parent=None):
        super().__init__(parent)
        self.index=0;self.phase=0;self.paused=False
        self.setFixedHeight(155)
        self.timer=QtCore.QTimer(self);self.timer.setInterval(80);self.timer.timeout.connect(self.tick)
        self.timer.start()

    def tick(self):self.phase=(self.phase+1)%50;self.update()
    def set_step(self,index):self.index=index;self.phase=0;self.update()
    def pause(self,on):
        self.paused=on
        self.timer.stop() if on else self.timer.start()

    def paintEvent(self,event):
        p=QtGui.QPainter(self);p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(),QtGui.QColor('#f1f5f9'))
        w=self.width();progress=min(1,self.phase/28);clicked=self.phase>28
        font=p.font();font.setPointSize(10);p.setFont(font)
        def box(x,y,width,height,label='',active=False):
            r=QtCore.QRectF(x,y,width,height)
            p.setPen(QtGui.QPen(QtGui.QColor('#2563eb' if active else '#cbd5e1'),2 if active else 1))
            p.setBrush(QtGui.QColor('#dbeafe' if active else '#ffffff'));p.drawRoundedRect(r,5,5)
            p.setPen(QtGui.QColor('#17202b'));p.drawText(r.adjusted(5,0,-5,0),Qt.AlignmentFlag.AlignCenter,label)
        def text(x,y,label):p.setPen(QtGui.QColor('#17202b'));p.drawText(x,y,label)
        def cursor(x,y):
            points=[QtCore.QPointF(x,y),QtCore.QPointF(x+1,y+19),QtCore.QPointF(x+6,y+14),QtCore.QPointF(x+12,y+22),QtCore.QPointF(x+17,y+19),QtCore.QPointF(x+11,y+12),QtCore.QPointF(x+19,y+11)]
            p.setPen(QtGui.QPen(QtGui.QColor('#ffffff'),2));p.setBrush(QtGui.QColor('#17202b'));p.drawPolygon(QtGui.QPolygonF(points))
        if self.index==0:
            box(14,18,135,36,'Abrir arquivos',clicked);box(175,15,w-190,105,'Contrato.pdf\nCertificado.png',clicked)
            cursor(50+progress*80,100-progress*65)
        elif self.index==1:
            box(14,15,145,36,'Contrato.pdf',True)
            box(14,60,68,77,'Pág. 1');box(91,60,68,77,'Pág. 2',clicked)
            box(185,15,w-200,122,'Página 2' if clicked else 'Página 1',True)
            cursor(35+progress*90,130-progress*35)
        elif self.index==2:
            box(14,15,180,36,'−    100%    +',clicked);box(215,15,w-230,120,'Texto ampliado' if clicked else 'Página original',True)
            cursor(80+progress*80,120-progress*80)
        elif self.index==3:
            box(14,12,w-28,33,'Nome para conferir',True)
            box(14,54,w-28,35,'Maria Oliveira' if clicked else 'Maria OIiveira')
            box(w-205,101,190,34,'Marcar como conferido',clicked)
            cursor(60+progress*(w-200),125-progress*10)
        elif self.index==4:
            box(14,12,w-28,130)
            p.setPen(QtGui.QPen(QtGui.QColor('#2563eb'),2))
            path=QtGui.QPainterPath();path.moveTo(70,93);path.cubicTo(105,15,100,140,135,60);path.cubicTo(160,20,140,112,200,75);path.cubicTo(235,28,210,128,275,82);p.drawPath(path)
            right=205+90*progress;bottom=95+30*progress
            r=QtCore.QRectF(50,35,right-50,bottom-35)
            p.setBrush(Qt.BrushStyle.NoBrush);p.drawRect(r)
            for x,y in ((50,35),(right,35),(50,bottom),(right,bottom)):
                p.fillRect(QtCore.QRectF(x-4,y-4,8,8),QtGui.QColor('#2563eb'))
            cursor(right,bottom)
            text(w-135,45,'Arraste o canto')
        elif self.index==5:
            box(14,15,135,35,'Desfazer',clicked);box(165,15,135,35,'Refazer')
            box(14,72,w-28,60,'Texto restaurado' if clicked else 'Texto alterado',True)
            cursor(90,110-progress*70)
        elif self.index==6:
            box(14,15,160,35,'Salvar revisão',clicked);box(14,70,w-28,65,'Minha revisão.ocrrev' if clicked else 'Textos + imagens + correções',True)
            cursor(85,105-progress*65)
        elif self.index==7:
            box(14,15,(w-42)/2,54,'Texto editável',not clicked)
            box(w/2+7,15,(w-42)/2,54,'Preservar aparência',clicked)
            text(22,112,'Imagem do original, sem edições' if clicked else 'Texto e recortes corrigidos')
            cursor(w/2+30,130-progress*90)
        elif self.index==8:
            box(14,15,w-28,35,'Arquivo 2/3 · Página 1/2')
            p.fillRect(QtCore.QRectF(14,65,w-180,14),QtGui.QColor('#cbd5e1'))
            p.fillRect(QtCore.QRectF(14,65,(w-180)*.55,14),QtGui.QColor('#2563eb'))
            box(w-150,55,135,35,'Cancelar',clicked)
            text(18,125,'Aguarda a etapa atual; mantém os concluídos.')
            cursor(w-110,130-progress*55)
        else:
            box(14,15,135,35,'Aparência',clicked)
            for i,color in enumerate(('#2563eb','#7c3aed','#059669')):
                p.setBrush(QtGui.QColor(color));p.setPen(Qt.PenStyle.NoPen);p.drawEllipse(QtCore.QPointF(215+i*65,34),15,15)
            box(14,75,w-28,55,'Tema escuro' if clicked else 'Tema claro',True)
            cursor(75,120-progress*80)
