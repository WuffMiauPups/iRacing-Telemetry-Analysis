"""Lightweight renderers for the session catalogue and lap trend."""
from datetime import datetime
from PySide6.QtCore import Qt, QRect, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QFont
from PySide6.QtWidgets import (QStyledItemDelegate, QStyle, QFrame, QHBoxLayout,
                               QVBoxLayout, QWidget, QSizePolicy, QToolTip)
from gui.style import text, LIME, MUTED


def timestamp(raw):
    for form in ("%Y-%m-%d %H-%M-%S","%Y-%m-%d %H-%M"):
        try:
            return datetime.strptime(raw,form).strftime("%d.%m.%y    %H:%M")
        except ValueError:
            pass
    return raw


class SessionRow(QStyledItemDelegate):
    def paint(self,p,option,index):
        info = index.data(Qt.UserRole)
        if not info:
            return super().paint(p,option,index)
        selected = option.state & QStyle.State_Selected
        hover = option.state & QStyle.State_MouseOver
        p.save()
        r = option.rect
        p.fillRect(r,QColor("#233128" if selected else "#202934" if hover else "#141a22"))
        p.fillRect(r.left(),r.bottom(),r.width(),1,QColor("#28313b"))
        if selected:
            p.fillRect(r.left(),r.top(),3,r.height(),QColor(LIME))
        for right,top,content in [(False,True,info[0]),(True,True,info[1]),
                                  (False,False,info[2]),(True,False,info[3])]:
            font = QFont("Segoe UI")
            font.setPixelSize(14 if top else 12)
            font.setWeight(QFont.DemiBold if top else QFont.Normal)
            p.setFont(font)
            p.setPen(QColor((LIME if selected else "#f0f4fa") if top else MUTED))
            rect = QRect(r.right()-122 if right else r.left()+14,
                         r.top()+(7 if top else 30),110 if right else max(0,r.width()-139),21)
            p.drawText(rect,Qt.AlignVCenter | (Qt.AlignRight if right else Qt.AlignLeft),
                       p.fontMetrics().elidedText(content,Qt.ElideRight,rect.width()))
        p.restore()


class Trend(QWidget):
    """Time is plotted upwards for faster laps. Invalid laps leave gaps."""
    def __init__(self, choose, clock):
        super().__init__()
        self.choose = choose
        self.clock = clock
        self.points = []
        self.setMouseTracking(True)
        self.setMinimumSize(88,32)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)

    def set_laps(self,laps):
        self.points = [(i,l) for i,l in enumerate(laps) if not l["reason"]]
        self.count = len(laps)
        self.update()

    def x(self,i):
        return 6+(self.width()-12)*(i/max(1,self.count-1) if self.count>1 else .5)

    def paintEvent(self,event):
        if not self.points:
            return
        vals = [l["time"] for _,l in self.points]
        low,high = min(vals),max(vals)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            last = None
            for i,l in self.points:
                y = 6+(self.height()-12)*((l["time"]-low)/(high-low) if high>low else .5)
                point = QPointF(self.x(i),y)
                if last is not None and last[0]+1==i:
                    p.setPen(QPen(QColor("#74cec6"),1.7))
                    p.drawLine(last[1],point)
                last = i,point
                p.setPen(Qt.NoPen)
                best = l["time"]==low
                p.setBrush(QColor(LIME if best else "#74cec6"))
                radius = 4 if best else 2.4
                p.drawEllipse(point,radius,radius)

    def nearest(self,event):
        return min(self.points,key=lambda row:abs(self.x(row[0])-event.position().x()))

    def mouseMoveEvent(self,event):
        if self.points:
            _,lap = self.nearest(event)
            QToolTip.showText(event.globalPosition().toPoint(),f"R{lap['lap']}    {self.clock(lap['time'])}",self)

    def mousePressEvent(self,event):
        if self.points and event.button()==Qt.LeftButton:
            self.choose(self.nearest(event)[0],0)


class LapOverview(QFrame):
    def __init__(self,choose,clock):
        super().__init__(objectName="card")
        self.clock = clock
        self.setFixedHeight(82)
        row = QHBoxLayout(self)
        row.setContentsMargins(16,10,16,10)
        self.labels = []
        for i,name in enumerate(("BESTZEIT","MEDIAN","MAD  /  s","GEWERTET","RUNDENVERLAUF")):
            box = QVBoxLayout()
            box.setSpacing(2)
            cap = text(name,"kicker")
            if i==2:
                cap.setToolTip("Median der absoluten Abweichungen von der Medianzeit")
            box.addWidget(cap)
            if i==4:
                self.trend = Trend(choose,clock)
                box.addWidget(self.trend)
            else:
                value = text("—","metric")
                value.setStyleSheet("font-size:21px;font-weight:650;color:"+(LIME if i==0 else "#edf3fb"))
                self.labels.append(value)
                box.addWidget(value)
            row.addLayout(box,3 if i==4 else 2)

    def show_laps(self,laps,stats,skip):
        for label,value in zip(self.labels,(self.clock(stats.get("best")),self.clock(stats.get("time")),
                f"{stats['mad']:.3f}".replace(".",",") if stats else "—",f"{stats.get('n',0)} / {len(laps)}")):
            label.setText(value)
        self.trend.set_laps([dict(l,reason="skip") if n<skip else l for n,l in enumerate(laps)])



def search_box(tree):
    from PySide6.QtWidgets import QLineEdit
    from gui.style import icon
    field = QLineEdit()
    field.setPlaceholderText("Strecke, Datum oder Session")
    field.setClearButtonEnabled(True)
    field.addAction(icon("search"),QLineEdit.LeadingPosition)
    field.textChanged.connect(lambda: filter_tree(tree,field.text()))
    return field


def filter_tree(tree,query):
    model = tree.model()
    words = query.casefold().split()
    for i in range(model.rowCount()):
        track = model.index(i,0)
        matches = 0
        for j in range(model.rowCount(track)):
            name = " ".join([track.data(),model.index(j,0,track).data(),model.index(j,1,track).data()])
            keep = all(w in name.casefold() for w in words)
            tree.setRowHidden(j,track,not keep)
            matches += keep
        tree.setRowHidden(i,track.parent(),not matches)
        if matches and words:
            tree.expand(track)


def configure_tree(tree,field):
    from PySide6.QtWidgets import QHeaderView
    header = tree.header()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(0,QHeaderView.Stretch)
    header.setSectionResizeMode(1,QHeaderView.Fixed)
    header.setSectionResizeMode(2,QHeaderView.Fixed)
    tree.setColumnWidth(1,128)
    tree.setColumnWidth(2,62)
    tree.setIndentation(14)
    tree.setAlternatingRowColors(True)
    tree.setUniformRowHeights(True)
    for i in range(tree.model().rowCount()):
        track = tree.model().index(i,0)
        tree.setFirstColumnSpanned(i,track.parent(),True)
        item = tree.model().itemFromIndex(track)
        item.setForeground(QColor("#c1cee0"))
        item.setToolTip(item.text())
        font = item.font()
        font.setBold(True)
        item.setFont(font)
    tree.expandAll()
    filter_tree(tree,field.text())
