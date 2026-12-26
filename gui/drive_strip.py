"""Second-screen readouts driven by the existing snapshot signal."""
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QProgressBar

from gui.style import dec, reading, text
from telemetry.theme import GAIN, LOSS


class DriveStrip(QFrame):
    def __init__(self):
        super().__init__(objectName="card")
        line = QHBoxLayout(self)
        line.setContentsMargins(20,12,20,12)
        self.values = {}
        for key,title in (("position","Position"),("lap","Runde"),("speed","km/h"),
                          ("gear","Gang"),("fuel","Tank in l")):
            box,self.values[key] = reading(title,38)
            line.addLayout(box,1)
        self.pedals = {}
        gauges = QGridLayout()
        gauges.setHorizontalSpacing(12)
        gauges.setVerticalSpacing(8)
        gauges.setColumnStretch(1,1)
        gauges.setRowStretch(0,1)
        gauges.setRowStretch(3,1)
        for row,(key,name,color) in enumerate((("throttle","Gas",GAIN),("brake","Bremse",LOSS)),1):
            gauges.addWidget(text(name,"kicker"),row,0)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setRange(0,100)
            bar.setFixedHeight(12)
            bar.setStyleSheet("QProgressBar::chunk {background:"+color+"}")
            gauges.addWidget(bar,row,1)
            pct = text("—","muted")
            pct.setMinimumWidth(42)
            gauges.addWidget(pct,row,2)
            self.pedals[key] = (bar,pct)
        line.addLayout(gauges,3)

    def update_snapshot(self, snapshot):
        data = snapshot.get("drive",{}) if snapshot.get("on_track") else {}
        for k,w in self.values.items():
            value = data.get(k)
            if value is None or (k=="position" and value<=0):
                result = "—"
            elif k=="gear":
                result = {-1:"R",0:"N"}.get(value,str(value))
            elif k=="speed":
                result = f"{value*3.6:.0f}"
            elif k=="fuel":
                result = dec(value,".1f")
            else:
                result = str(value)
            w.setText(result)
        for k,(bar,pct) in self.pedals.items():
            value = data.get(k)
            amount = max(0,min(100,round((value or 0)*100)))
            bar.setValue(amount)
            pct.setText(f"{amount} %" if value is not None else "—")
