"""Waiting screen with direct access to recordings while the simulator starts."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QColor, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget
from gui.style import text, icon
from gui.session_view import timestamp


class Banner(QFrame):
    def paintEvent(self,event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#161f29"))
            p.drawRoundedRect(self.rect(),14,14)
            p.setBrush(Qt.NoBrush)
            clip = QPainterPath()
            clip.addRoundedRect(self.rect(),14,14)
            p.setClipPath(clip)
            p.scale(self.width()/1000,self.height()/240)
            for i in range(-12,13):
                lane = QPainterPath()
                lane.moveTo(480+i*10,244)
                lane.cubicTo(770+i*6,110,420+i*14,115,693+i*6,55+i*5)
                lane.cubicTo(820+i*6,27+i*5,870+i*8,170+i*6,1010,58+i*7)
                p.setPen(QPen(QColor("#c0f55b" if i==0 else "#395058"),3 if i==0 else .9))
                p.drawPath(lane)


class Standby(QWidget):
    requested = Signal(str)

    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0,0,0,0)
        root.addStretch()
        panel = QWidget()
        panel.setMaximumWidth(1100)
        layout = QVBoxLayout(panel)
        layout.setSpacing(12)
        banner = Banner()
        banner.setMinimumHeight(226)
        body = QVBoxLayout(banner)
        body.setContentsMargins(28,26,28,26)
        body.addWidget(text("LIVE   /   TELEMETRIE","kicker"))
        self.heading = text("Warte auf iRacing","title")
        self.heading.setStyleSheet("font-size:30px;font-weight:700")
        body.addWidget(self.heading)
        self.note = text("Die Anzeige startet automatisch mit der Verbindung.","muted")
        self.note.setWordWrap(True)
        self.note.setMaximumWidth(370)
        body.addWidget(self.note)
        body.addStretch()
        open_data = QPushButton(icon("data","#101719"),"Data Center öffnen",objectName="primary")
        open_data.clicked.connect(lambda: self.requested.emit(""))
        body.addWidget(open_data,0,Qt.AlignLeft)
        layout.addWidget(banner)
        layout.addSpacing(15)
        self.title = text("LETZTE AUFZEICHNUNGEN   /   IBT","kicker")
        layout.addWidget(self.title)
        self.buttons = []
        for _ in range(3):
            btn = QPushButton()
            btn.setMinimumHeight(34)
            btn.setStyleSheet("text-align:left;padding-left:16px;font-size:14px")
            btn.clicked.connect(lambda _,b=btn:self.requested.emit(b.property("recording")))
            layout.addWidget(btn)
            self.buttons.append(btn)
        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(panel,12)
        center.addStretch(1)
        root.addLayout(center)
        root.addStretch()
        self.populate([])

    def populate(self,records):
        sessions = [r for r in records if r["kind"]=="IBT" and r["clean"] and not r["error"]][:3]
        self.title.setVisible(bool(sessions))
        for i,b in enumerate(self.buttons):
            b.setVisible(i<len(sessions))
            if i<len(sessions):
                row = sessions[i]
                b.setProperty("recording",row["path"])
                b.setText(f'{timestamp(row["date"])}      /      {row["track"].title()}     ·     {row["car"]}     ·     {row["mode"]}     ·     {row["clean"]} gewertet')
