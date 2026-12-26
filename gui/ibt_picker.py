"""Indexed IBT selection. Only the chosen file's telemetry is read."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QVBoxLayout, QWidget)
from gui.session_view import SessionRow, timestamp
from gui.style import text, icon
from telemetry.ibt_analysis import catalogue, match
from telemetry.names import MODES, Names


def combo(*values):
    box = QComboBox()
    box.addItems(values)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(5)
    return box


def badges(r):
    parts = [MODES.get(r["mode"],r["mode"]),r["rules"]]
    if r["pole_qualifying"]:
        parts.append("Pole-Event")
    if r["grid"]:
        parts.append(f"Q{r['grid']}")
    if r["finish"]:
        parts.append(f"P{r['finish']}")
    if r["class_finish"] and r["class_finish"]!=r["finish"]:
        parts.append(f"Kl. P{r['class_finish']}")
    return " · ".join(parts)


class IbtPicker(QWidget):
    chosen = Signal(str)

    def __init__(self):
        super().__init__()
        self.records = []
        self.shown = []
        self.names = Names()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Auto, Strecke, Datum, Setup …")
        self.query.setClearButtonEnabled(True)
        self.query.addAction(icon("search"),QLineEdit.LeadingPosition)
        self.setup = combo("Alle Setups","Fixed","Open","Unbekannt")
        self.setup.setToolTip("Reglement der Session. Ein Standardsetup in einer offenen Serie zählt als Open.")
        self.mode = combo("Alle Sessions","Rennen","Qualifying","Training","Test","Warm-up")
        self.outcome = combo("Alle Ergebnisse","Siege","Pole","Pole-Quali","Pole + Sieg","Podium","Top 5",
                             "Klassen-P1","Ziel erfasst","Ziel offen")
        self.outcome.setToolTip("Platzierung nach Ziellinie und Zielflagge laut Telemetrie. Pole erfordert eine gezeitete P1 im Qualifying. Pole-Quali zeigt Qualifying-Dateien desselben Events. Keine nachträglichen Strafen.")
        self.official = QCheckBox("Offiziell")
        self.official.setToolTip("Nur Sessions mit iRacing-Kennzeichnung Official")
        self.clean = QCheckBox("Gewertet")
        self.clean.setToolTip("Nur Dateien mit mindestens einer gewerteten Runde")
        self.count = text("","muted")
        self.list = QListWidget()
        self.list.setItemDelegate(SessionRow(self.list))
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        pane = QVBoxLayout(self)
        pane.setContentsMargins(0,0,0,0)
        pane.setSpacing(8)
        pane.addWidget(self.query)
        for group in ((self.setup,self.mode),(self.outcome,self.official,self.clean)):
            line = QHBoxLayout()
            for field in group:
                line.addWidget(field,1 if isinstance(field,QComboBox) else 0)
            pane.addLayout(line)
        pane.addWidget(self.count)
        pane.addWidget(self.list,1)
        self.query.textChanged.connect(self.filter)
        for box in (self.setup,self.mode,self.outcome):
            box.currentIndexChanged.connect(self.filter)
        for check in (self.official,self.clean):
            check.toggled.connect(self.filter)
        self.list.currentRowChanged.connect(self.select)

    def reload(self, db):
        self.names = Names(db)
        records = catalogue(db)
        if records != self.records:
            self.records = records
            self.filter()

    def select(self,i):
        if 0<=i<len(self.shown):
            self.chosen.emit(self.shown[i]["path"])

    def filter(self,*_):
        from PySide6.QtCore import QSize
        index = self.list.currentRow()
        prev = self.shown[index] if 0<=index<len(self.shown) else None
        args = (self.setup.currentText(),self.mode.currentText(),self.outcome.currentText(),
                self.official.isChecked(),self.clean.isChecked(),self.query.text())
        self.shown = [r for r in self.records if match(r,*args)]
        count = len(self.shown)
        info = f"{count} von {len(self.records)} Fahrten"
        if count and all(r["official"]=="1" and (r["mode"]=="Race" or r["pole_qualifying"]) and r["event"] not in (None,"","0")
                         for r in self.shown):
            info += f"   ·   {len(set(r['event'] for r in self.shown))} Rennen"
        self.count.setText(info)
        self.list.setUpdatesEnabled(False)
        self.list.blockSignals(True)
        self.list.clear()
        selected = -1
        for i,r in enumerate(self.shown):
            item = QListWidgetItem()
            item.setSizeHint(QSize(0,58))
            result = badges(r)
            track, layout = self.names.track(r["track"])
            right = " · ".join([v for v in (f"Q{r['grid']}" if r["grid"] else "",
                                           f"P{r['finish']}" if r["finish"] else "") if v])
            if r["pole_qualifying"]:
                right = "Pole-Quali"
            name = self.names.car(r["car"])
            mode = MODES.get(r["mode"],r["mode"])
            item.setData(Qt.UserRole,(track,right or mode,name if not right else f"{mode} · {name}",timestamp(r["date"])))
            item.setToolTip("\n".join(filter(None,(f"{r['display_track'] or track} · {layout}".strip(" ·"),f"{name} · {result}",
                f"{r['clean']} von {r['total']} Runden gewertet",r["setup"]))))
            self.list.addItem(item)
            if prev and r["path"]==prev["path"]:
                selected = i
        if selected>=0:
            self.list.setCurrentRow(selected)
        self.list.blockSignals(False)
        self.list.setUpdatesEnabled(True)
        if prev and selected<0:
            self.chosen.emit("")
        elif selected>=0 and prev["stamp"]!=self.shown[selected]["stamp"]:
            self.select(selected)
