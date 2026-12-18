"""Second-screen readouts driven by the existing snapshot signal."""
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QProgressBar
from gui.style import text, LIME


class DriveStrip(QFrame):
    def __init__(self):
        super().__init__(objectName="card")
        line = QHBoxLayout(self)
        line.setContentsMargins(22,12,22,12)
        self.values = {}
        for key,title in (("position","POSITION"),("lap","RUNDE"),("speed","KM/H"),
                          ("gear","GANG"),("fuel","TANK  /  L")):
            box = QVBoxLayout()
            box.setSpacing(0)
            box.addWidget(text(title,"kicker"))
            val = text("—","readout")
            val.setStyleSheet("font-size:34px;font-weight:700;color:"+(LIME if key=="gear" else "#f2f6fb"))
            box.addWidget(val)
            self.values[key] = val
            line.addLayout(box,1)
        self.pedals = {}
        gauges = QVBoxLayout()
        for key,name,color in (("throttle","GAS",LIME),("brake","BREMSE","#ff816f")):
            pair = QHBoxLayout()
            cap = text(name,"kicker")
            cap.setFixedWidth(70)
            pair.addWidget(cap)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setRange(0,100)
            bar.setFixedHeight(10)
            bar.setStyleSheet("QProgressBar {background:#2b3541;border:0;border-radius:4px}"
                              "QProgressBar::chunk {border-radius:4px;background:"+color+"}")
            pair.addWidget(bar,1)
            pct = text("—","muted")
            pct.setFixedWidth(45)
            pair.addWidget(pct)
            self.pedals[key] = (bar,pct)
            gauges.addLayout(pair)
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
                result = f"{value:.1f}".replace(".",",")
            else:
                result = str(value)
            w.setText(result)
        for k,(bar,pct) in self.pedals.items():
            value = data.get(k)
            amount = max(0,min(100,round((value or 0)*100)))
            bar.setValue(amount)
            pct.setText(f"{amount} %" if value is not None else "—")
