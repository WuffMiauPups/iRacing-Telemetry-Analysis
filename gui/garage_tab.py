"""Recordings page: searchable source files, session notes and paired laps."""
import csv
import json
import os
import subprocess
import sys
import numpy as np
from pathlib import Path

from PySide6.QtCore import Qt,QProcess,QThread,Signal,QTimer,QStandardPaths,QSettings
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QTableWidget,
    QTableWidgetItem,QLabel,QLineEdit,QComboBox,QPushButton,QTabWidget,QSplitter,
    QAbstractItemView,QFileDialog,QCheckBox,QSpinBox,QPlainTextEdit,QMessageBox)

from telemetry.garage import connect,detail,comparable,outdated,pace,set_priority
from telemetry import channels
from telemetry.lap_stats import LABELS
from telemetry.engineering import exits,lap_data,warnings_for,pair_exits
from telemetry.tick_source import in_front
from gui.engineering_plot import EngineeringPlot
from gui.calibration_tab import CalibrationTab
from gui.style import text as ui_text, clock, font, icon, picture
from gui.session_view import SessionRow, LapOverview, timestamp
from telemetry.tyre_report import tyre_report
from telemetry.sfl_model import CAR, TRACK
from telemetry.sfl_report import report
from telemetry.names import MODES, Names
from telemetry.theme import INK, PANEL, WARN, YOU, A, B, mix
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from datetime import datetime


class SimulationJob(QThread):
    def __init__(self, path, output):
        super().__init__()
        self.path = Path(path)
        self.output = output
        self.error = None

    def run(self):
        try:
            self.output.parent.mkdir(exist_ok=True, parents=True)
            report(self.path.parent, self.path, self.output)
        except Exception as exc:
            self.error = str(exc)



def fmt(value, digits=2):
    if value is None:
        return "—"
    if isinstance(value,str):
        return value
    return f"{value:.{digits}f}".replace(".",",")


def label(text=""):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(True)
    w.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return w


def row(layout,*widgets):
    line = QHBoxLayout()
    for w in widgets:
        line.addWidget(w)
    layout.addLayout(line)


def button(text, fn):
    w = QPushButton(text)
    w.clicked.connect(fn)
    return w


def table(head):
    w = QTableWidget(0,len(head))
    w.setHorizontalHeaderLabels(head)
    w.verticalHeader().hide()
    w.verticalHeader().setDefaultSectionSize(32)
    w.setEditTriggers(QAbstractItemView.NoEditTriggers)
    w.setSelectionBehavior(QAbstractItemView.SelectRows)
    w.setSelectionMode(QAbstractItemView.SingleSelection)
    w.setShowGrid(False)
    w.horizontalHeader().setStretchLastSection(True)
    w.horizontalHeader().setDefaultAlignment(Qt.AlignLeft|Qt.AlignVCenter)
    return w


def fill(w,rows):
    figures = font(13,QFont.Normal)
    w.setUpdatesEnabled(False)
    w.blockSignals(True)
    try:
        w.clearContents()
        w.setRowCount(len(rows))
        for i,rec in enumerate(rows):
            for j,text in enumerate(rec):
                cell = QTableWidgetItem(str(text))
                cell.setToolTip(str(text))
                if cell.text()[:1] in "0123456789+-":
                    cell.setFont(figures)
                w.setItem(i,j,cell)
        w.resizeColumnsToContents()
        for j in range(w.columnCount()):
            if w.columnWidth(j)>340:
                w.setColumnWidth(j,340)
    finally:
        w.blockSignals(False)
        w.setUpdatesEnabled(True)


KINDS = {"Fahrten aus iRacing":"IBT","Eigene Aufzeichnungen":"CSV","Setups":"STO","Hinweise":"Hinweise"}


class GarageTab(QWidget):
    reloaded = Signal()
    index_ready = Signal()

    def __init__(self, logs, dbfile=None, root=None, auto=True):
        super().__init__()
        self.setObjectName("garage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.settings = QSettings("TelemetryLab","GarageV2")
        docs = Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation))
        self.root = Path(root or self.settings.value("root",str(docs/"iRacing")))
        self.dbfile = dbfile or Path(logs)/"garage-v2.sqlite3"
        self.auto = auto
        self.logs = logs
        self.db = connect(self.dbfile)
        self.worker = self.a = self.b = self.alap = None
        self.records = []
        self.stale = False  # the list is older than the records
        self.showing = []
        self.closing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24,18,24,18)
        layout.setSpacing(14)
        self.status = label()
        self.status.setObjectName("muted")
        self.status.setMinimumWidth(280)
        self.rescan = picture(button("Aktualisieren",self.start),"refresh")
        self.browse = picture(button("iRacing-Ordner",self.choose),"folder")
        row(layout,ui_text("Aufzeichnungen","title"),self.status,self.browse,self.rescan)
        layout.itemAt(0).layout().setStretch(1,1)
        layout.itemAt(0).layout().setSpacing(12)
        split = QSplitter()
        layout.addWidget(split)
        left = QWidget()
        library = QVBoxLayout(left)
        library.setContentsMargins(0,0,0,0)
        library.setSpacing(10)
        self.kind = QComboBox()
        for name,kind in KINDS.items():
            self.kind.addItem(name,kind)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Auto, Strecke, Datum, Setup …")
        self.query.setClearButtonEnabled(True)
        self.query.addAction(icon("search"),QLineEdit.LeadingPosition)
        self.clean = QCheckBox("Mit Runden")
        row(library,self.kind,self.clean)
        library.addWidget(self.query)
        self.list = table(["Aufzeichnung"])
        self.list.setItemDelegate(SessionRow(self.list))
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        library.addWidget(self.list)

        self.count = label()
        self.count.setObjectName("muted")
        library.addWidget(self.count)
        self.pin = button("Als A merken",self.pin_a)
        self.unpin = button("A lösen",self.reset_a)
        row(library,self.pin,self.unpin)
        self.ref = label("Zum Vergleichen: eine Runde als A merken, dann eine zweite wählen, das ist B.")
        self.ref.setObjectName("muted")
        library.addWidget(self.ref)
        split.addWidget(left)
        right = QWidget()
        work = QVBoxLayout(right)
        work.setContentsMargins(0,0,0,0)
        work.setSpacing(10)
        self.title = label()
        self.title.setObjectName("heading")
        self.desc = label()
        work.addWidget(self.title)
        self.desc.setObjectName("muted")
        work.addWidget(self.desc)
        self.lap = QComboBox()
        self.skip = QSpinBox()
        self.skip.setRange(0,20)
        self.skip.setToolTip("Die ersten vollständigen Runden pro Datei aus der Pace-Wertung nehmen. Keine automatische Reifenerkennung.")
        self.skip.setSuffix(" auslassen")
        self.skip.lineEdit().setTextMargins(8,0,0,0)
        self.export = picture(button("Runden als CSV",self.save_csv),"export")
        self.job = None
        self.simulate = button("SFL simulieren",self.run_simulation)
        self.simulate.setToolTip("Prognose aus Fixed-Dateien derselben Version gegen die ausgewählte Aufzeichnung testen")
        self.lap.setMinimumWidth(200)
        self.skip.setMinimumWidth(130)
        row(work,self.lap,self.skip,self.export,self.simulate)
        work.itemAt(2).layout().addStretch()
        self.tabs = QTabWidget()
        work.addWidget(self.tabs)
        split.addWidget(right)
        split.setSizes([380,960])
        split.setStretchFactor(1,1)
        split.setChildrenCollapsible(False)
        self.laps = table(["Runde","Zeit","Bremse +\nLenkung s","Lenkung\nmax. °","Tempo\nmax. km/h","Vollgas\n%","ABS\ns","Tank\nl","Asphalt\n°C","Wertung"])
        self.laps.horizontalHeader().setMinimumSectionSize(46)
        for column in range(9):
            self.laps.horizontalHeaderItem(column).setTextAlignment(Qt.AlignCenter)
        self.pace = table(["Messwert","A","B","B − A"])
        self.zones = table(["Bremse % Strecke","Min km/h","Überl. s","Lenkung °","95 % nach s","Lupfer pp","Δ 95 % s","Δ Lupfer pp"])
        self.config = table(["Parameter","A","B"])
        self.splits = table(["Abschnitt","A s","B s","B − A s","Σ Δ s"])
        self.channels = table(["Kanal","Gruppe","Einheit","A","B","Min B","Ø B","Max B","Änderungen B","Beschreibung"])
        self.catalogue = channels.load()
        self.channelinfo = label()
        self.session = table(["Feld","A","B"])
        self.chart = EngineeringPlot()
        self.lapinfo = label()
        self.paceinfo = label()
        self.zoneinfo = label()
        self.only_diff = QCheckBox("Nur Änderungen anzeigen")
        self.only_diff.toggled.connect(self.setup_diff)
        self.overview = LapOverview(self.pick_lap,clock)
        self.lapinfo.setObjectName("muted")
        self.page("Runden",self.overview,self.laps,self.lapinfo)
        self.page("Vergleich",self.paceinfo,self.pace)
        self.tabs.addTab(self.chart,"Kurven")
        self.page("Kurvenausgang",self.zoneinfo,self.zones)
        self.page("Setup",label("Das Setup zu Beginn der Aufzeichnung. Messwerte wie die Fahrzeughöhe können auch durch die Tankfüllung abweichen."),self.only_diff,self.config)
        self.page("Abschnitte",label("21 gleich lange Abschnitte der gewählten Runden. Am Ende der Tabelle stehen die offiziellen Sektoren der Strecke. Positive Werte bedeuten Zeitverlust für B."),self.splits)
        self.page("Kanäle",self.channelinfo,self.channels)
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("Z. B. B · Raidillon hinten leicht · Pouhon bewusst gelupft · frische Slicks")
        self.page("Notiz",label("Lokal pro Aufzeichnung gespeichert. Beschreibe besonders das Heck beim Gasgeben, Kerbs, Reifenalter und Verkehr."),self.note)
        self.note.textChanged.connect(self.save_note)
        self.startinfo = label()
        self.stints = table(["Position","Vollständig","Mit Incident","Gefiltert","Median","Bremse + Lenken","Vollgas %"])
        self.page("Startphase",self.startinfo,self.stints)
        self.tyre_info = label()
        self.wheels = table(["Rad","Ø kPa","Ø °C","P95 °C","Höhe P1 mm","Dämpfer P5 mm/s","P95 mm/s"])
        self.pit_info = label()
        self.pit_values = table(["Session s","Runde","Ort","Rad","Mitte","Neuer Wert"])
        self.page("Reifen",self.tyre_info,self.wheels,self.pit_info,self.pit_values)
        self.page("Session",label("Fahrzeug-, Strecken- und Sessiondaten aus dem Kopf der Aufzeichnung. Fahrernamen und Kennungen werden nicht übernommen."),self.session)
        self.calibration = CalibrationTab(self,table,label,fill)
        self.tabs.addTab(self.calibration,"Kalibrierung")
        self.kind.currentTextChanged.connect(self.filter)
        self.clean.toggled.connect(self.filter)
        self.delay = QTimer(self,singleShot=True,interval=180)
        self.delay.timeout.connect(self.filter)
        self.query.textChanged.connect(lambda: self.delay.start())
        self.list.currentCellChanged.connect(self.select)
        self.lap.currentIndexChanged.connect(self.refresh)
        self.laps.cellClicked.connect(self.pick_lap)
        self.skip.valueChanged.connect(self.refresh)
        self.tabs.currentChanged.connect(self.refresh)
        self.query.setText(self.settings.value("filter","") if auto else "")
        self.delay.stop()
        self.reload()
        self.watch = QTimer(self,interval=45000)
        self.watch.timeout.connect(self.look)
        if auto:
            self.watch.start()
            QTimer.singleShot(100,self.start)

    def page(self,title,*parts):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0,10,0,0)
        layout.setSpacing(10)
        for part in parts:
            if isinstance(part,QLabel):
                part.setObjectName("muted")
            layout.addWidget(part)
        if title=="Vergleich":
            layout.addStretch()  # without a reference there is no table
            layout.setStretch(1,1)
        self.tabs.addTab(panel,title)

    def choose(self):
        p = QFileDialog.getExistingDirectory(self,"iRacing-Ordner mit telemetry und setups",str(self.root))
        if p:
            if not (Path(p)/"telemetry").is_dir():
                QMessageBox.warning(self,"Ordner","Unterordner telemetry fehlt.")
                return
            self.root = Path(p)
            self.settings.setValue("root",p)
            self.reset_a()
            self.start()

    def look(self):
        """Import if there is something new: no process every 45 s for nothing."""
        if outdated({r["path"]:r["stamp"] for r in self.records},self.root,self.logs):
            self.start()

    def start(self):
        if self.closing or self.worker is not None:
            return
        self._before = self.db.execute("PRAGMA data_version").fetchone()[0]
        self.prev_status = self.status.text()
        self.output = ""
        # In a process of its own: a thread that does not get its turn on a busy PC
        # keeps the interpreter meanwhile, and the 60 Hz reader waits with it.
        self.worker = QProcess(self)
        self.worker.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        self.worker.setProcessChannelMode(QProcess.MergedChannels)
        self.worker.readyRead.connect(self.progress)
        self.worker.errorOccurred.connect(self.failed)
        self.worker.finished.connect(self.finished)
        self.rescan.setEnabled(False)
        self.browse.setEnabled(False)
        with in_front():
            self.worker.start(sys.executable,["-m","telemetry.garage",
                *(os.path.abspath(p) for p in (self.dbfile,self.root,self.logs))])
        if self.worker:  # else it did not start
            # The sim and the live view come first.
            set_priority(self.worker.processId(),subprocess.BELOW_NORMAL_PRIORITY_CLASS)

    def progress(self):
        self.output += bytes(self.worker.readAll()).decode("utf-8","replace")
        n,_,total = self.output.strip().rpartition("\n")[2].partition("/")
        if n.isdigit() and total.isdigit():
            self.status.setText(f"Import   {n} / {total}")

    def failed(self,error):
        if error==QProcess.FailedToStart:  # finished does not come then
            self.output = self.worker.errorString()
            self.finished(-1)

    def finished(self,code,*_):
        failure = (self.output.strip().rpartition("\n")[2] or "Einlesen abgebrochen") if code else ""
        self.worker.deleteLater()
        self.worker = None
        if not self.closing:
            with in_front():
                new = failure or not self.records or self.changed() or Names(self.db).known!=self.names.known
                if new:
                    self.reload()
            if not new:
                self.status.setText(self.prev_status)
                if self.db.total_changes!=getattr(self,"_previous_changes",None) or self._before!=self.db.execute("PRAGMA data_version").fetchone()[0]:
                    self.index_ready.emit()
                    self._previous_changes = self.db.total_changes
                if self.tabs.currentWidget() is self.calibration:
                    self.refresh()
            self.rescan.setEnabled(True)
            self.browse.setEnabled(True)
            if failure:
                self.status.setText(failure)

    def shutdown(self):
        if self.closing:
            return
        if self.auto:
            self.settings.setValue("filter", self.query.text())
        self.closing = True
        self.watch.stop()
        self.delay.stop()
        if self.worker:
            # It cannot end before it gets its turn: with low priority that takes
            # seconds on a busy PC.
            set_priority(self.worker.processId(),subprocess.NORMAL_PRIORITY_CLASS)
            self.worker.kill()
            self.worker.waitForFinished(3000)
        if self.job is not None:
            self.job.wait()
        self.db.close()

    def reload(self):
        self.names = Names(self.db)
        self.records = list(self.db.execute(
            "SELECT path,kind,date,car,track,mode,setup,best,clean,total,error,stamp FROM files ORDER BY date DESC,path"))
        if self.a and not any(r["path"]==self.a["path"] and r["stamp"]==self.a["stamp"] for r in self.records):
            self.reset_a()
        nums = [sum(r["kind"]==k and not r["error"] for r in self.records) for k in ("IBT","CSV","STO")]
        errors = sum(bool(r["error"]) for r in self.records)
        self.status.setText(f"{nums[0]} Fahrten aus iRacing   ·   {nums[1]} eigene Aufzeichnungen   ·   {nums[2]} Setups"
                            +(f"   ·   {errors} Hinweise" if errors else ""))
        self.status.setToolTip(str(self.root))
        self.stale = self.window().isVisible() and not self.isVisible()
        if not self.stale:  # else another tab is open, and showEvent makes up for it
            self.filter()
        self.reloaded.emit()
        self.index_ready.emit()

    def showEvent(self,event):
        super().showEvent(event)
        if self.stale:
            self.filter()

    def open_recording(self,path):
        if not path:
            return
        self.kind.setCurrentIndex(self.kind.findData("IBT"))
        self.query.clear()
        self.delay.stop()
        self.filter()
        self.tabs.setCurrentIndex(0)
        for i,r in enumerate(self.showing):
            if r["path"]==path:
                self.list.setCurrentCell(i,0)
                self.list.scrollToItem(self.list.item(i,0))
                break

    def filter(self):
        self.stale = False
        k = self.kind.currentData()
        words = self.query.text().casefold().split()
        self.clean.setEnabled(k in ("IBT","CSV"))
        self.showing = [r for r in self.records if
            (bool(r["error"]) if k=="Hinweise" else r["kind"]==k and not r["error"])
            and (not self.clean.isEnabled() or not self.clean.isChecked() or r["clean"])
            and all(w in " ".join([*(r[c] for c in ("path","car","track","mode","setup","error","date")),
                self.names.car(r["car"]),*self.names.track(r["track"]),MODES.get(r["mode"],"")]).casefold() for w in words)]
        self.count.setText(f"{len(self.showing)} Dateien   ·   {sum(r['clean'] for r in self.showing)} gewertete Runden")
        sessions = k in ("IBT","CSV")
        self.list.horizontalHeader().setVisible(not sessions)
        self.list.blockSignals(True)
        self.list.setColumnCount(1 if sessions else 5)
        self.list.horizontalHeader().setStretchLastSection(sessions)
        self.list.verticalHeader().setDefaultSectionSize(59 if sessions else 32)
        self.list.blockSignals(False)
        if sessions:
            rows = [(r["track"],) for r in self.showing]
            fill(self.list,rows)
            for i,r in enumerate(self.showing):
                cell = self.list.item(i,0)
                track,variant = self.names.track(r["track"])
                mode = MODES.get(r["mode"],r["mode"])
                cell.setData(Qt.UserRole,(track,clock(r["best"]),f"{mode} · {self.names.car(r['car'])}",timestamp(r["date"])))
                cell.setToolTip(" · ".join(filter(None,(track,variant,mode,f"{r['clean']} von {r['total']} Runden gewertet")))
                                +chr(10)+r["path"])
        else:
            self.list.setHorizontalHeaderLabels(["Auto","Datei","Ordner","Typ","Status"])
            rows = [(r["car"],Path(r["path"]).name,Path(r["path"]).parent.name,r["kind"],r["error"] or "OK") for r in self.showing]
            fill(self.list,rows)
        idx = next((i for i,r in enumerate(self.showing) if self.b and self.b["path"]==r["path"]),None)
        if idx is None:
            idx = next((i for i,r in enumerate(self.showing) if r["clean"]),0)
        if rows:
            self.list.setCurrentCell(idx,0)
            if (self.b is None or self.b["path"]!=self.showing[idx]["path"]
                    or self.b["stamp"]!=self.showing[idx]["stamp"]):
                self.select(idx)
        else:
            self.select(-1)

    def select(self,i,*_):
        prev = self.b
        self.b = detail(self.db,self.showing[i]["path"]) if 0<=i<len(self.showing) else None
        self.lap.blockSignals(True)
        old = self.lap.currentData()
        self.lap.clear()
        item = self.b or {}
        valid = [(n,l) for n,l in enumerate(item.get("laps",[])) if not l["reason"]]
        for n,l in valid:
            self.lap.addItem(f"Runde {l['lap']}   {clock(l['time'])}",n)
        if valid:
            best = min(valid,key=lambda pair:pair[1]["time"])[0]
            idx = self.lap.findData(old) if prev and prev["path"]==item["path"] else -1
            self.lap.setCurrentIndex(idx if idx>=0 else self.lap.findData(best))
        self.lap.blockSignals(False)
        self.note.blockSignals(True)
        note = self.db.execute("SELECT note FROM notes WHERE path=?",(item.get("path",""),)).fetchone()
        self.note.setPlainText(note[0] if note else "")
        self.note.blockSignals(False)
        self.pin.setEnabled(item.get("kind")=="IBT" and "meta" in item)
        self.export.setEnabled(bool(item.get("laps")))
        meta = item.get("meta",{})
        self.simulate.setVisible(item.get("kind")=="IBT" and meta.get("car")==CAR
                                 and meta.get("track")==TRACK and bool(valid))
        self.tabs.setEnabled("meta" in item)
        self.tabs.setVisible("meta" in item)
        if "meta" not in item:
            self.title.setText(Path(item["path"]).name if item else "Keine Auswahl")
            text = item.get("error","Suchbegriff oder Filter ändern.")
            if "hash" in item:
                copies = [Path(r[0]) for r in self.db.execute("SELECT path,payload FROM files WHERE kind='STO' AND error=''") if json.loads(r[1])["hash"]==item["hash"]]
                text = (f"{len(copies)} Datei(en) mit identischem Inhalt. Werte findest du im Setup-Reiter der gefahrenen IBT-Datei.\n\n" +
                        "\n".join(map(str,copies))+"\n\nSHA-256\n"+item["hash"])
            self.desc.setText(item.get("path","")+"\n"+text)
            return
        m = item["meta"]
        self.title.setText("   /   ".join(p for p in (*self.names.track(m["track"]),m.get("CarScreenName",m["car"])) if p))
        self.desc.setText("   ·   ".join((MODES.get(item["mode"],item["mode"]),timestamp(item["date"]),
                          "Setup "+m["DriverSetupName"] if m.get("DriverSetupName") else "ohne Setup",f"{m['hz']} Messungen je Sekunde")))
        self.desc.setToolTip(f"{item['path']}\nSetup geladen als {m.get('DriverSetupLoadTypeName','CSV')}, Build {m.get('BuildVersion') or '—'}")
        self.refresh()

    def save_note(self):
        if self.b and not self.closing:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO notes VALUES(?,?)",(self.b["path"],self.note.toPlainText()))

    def pin_a(self):
        self.a = self.b
        self.alap = self.current()
        self.ref.setText(f"A ist {self.names.track(self.a['meta']['track'])[0]}, {timestamp(self.a['date'])}, "
                         +(f"Runde {self.alap['lap']}" if self.alap else "nur das Setup"))
        self.refresh()

    def reset_a(self):
        self.a = self.alap = None
        self.ref.setText("Zum Vergleichen: eine Runde als A merken, dann eine zweite wählen, das ist B.")
        self.refresh()

    def pick_lap(self,i,_):
        idx = self.lap.findData(i)
        if idx>=0:
            self.lap.setCurrentIndex(idx)

    def current(self):
        idx = self.lap.currentData()
        return self.b["laps"][idx] if idx is not None and self.b else None

    def save_csv(self):
        p,_ = QFileDialog.getSaveFileName(self,"Runden ohne Fahrerkennungen exportieren","runden.csv","CSV (*.csv)")
        if not p:
            return
        fields = ["lap","time","reason","FuelLevel","used","TrackTempCrew","AirTemp","trail","lock",
                  "vmax","full","abs_s","LF","RF","LR","RR",*LABELS]
        try:
            with open(p,"x",encoding="utf-8-sig",newline="") as f:
                w = csv.writer(f,delimiter=";")
                w.writerow(fields+[f"S{i}" for i in range(1,22)])
                for l in self.b["laps"]:
                    w.writerow([str(v).replace(".",",") if isinstance(v,float) else v for v in
                                [l.get(k,"") for k in fields]+l.get("sectors",[""]*21)])
        except OSError as e:
            QMessageBox.warning(self,"Export – bitte neuen Dateinamen wählen",str(e))


    def refresh(self,*_):
        if self.closing or not self.b or "meta" not in self.b:
            return
        tab = self.tabs.currentIndex()
        if tab==0:
            laps = self.b["laps"]
            vals = pace(laps,self.skip.value())
            self.overview.show_laps(laps,vals,self.skip.value())
            self.lapinfo.setText("Bremse + Lenkung: so lange war beides zugleich im Spiel. Ein Klick auf einen Punkt im Verlauf wählt die Runde.")
            rows = []
            for n,l in enumerate(laps):
                reason = l["reason"] or ("Ausgelassen" if n<self.skip.value() else "OK")
                if l.get("affected"):
                    reason += " · Abschnitt " + ", ".join(map(str,l["affected"]))
                rows.append([l["lap"],clock(l["time"]),fmt(l.get("trail")),fmt(l.get("lock"),1),fmt(l.get("vmax"),1),
                             fmt(l.get("full"),1),fmt(l.get("abs_s")),fmt(l.get("FuelLevel"),1),
                             fmt(l.get("TrackTempCrew"),1),reason])
            fill(self.laps,rows)
            for column in range(self.laps.columnCount()-1):
                self.laps.setColumnWidth(column,self.laps.columnWidth(column)+8)
            for n,l in enumerate(laps):
                if l["reason"]:
                    self.laps.item(n,9).setForeground(QColor(WARN))
                elif l["time"]==vals.get("best") and n>=self.skip.value():
                    self.laps.item(n,1).setForeground(QColor(YOU))
                    self.laps.item(n,9).setText("Beste Runde")
                for c in range(9):
                    self.laps.item(n,c).setTextAlignment(Qt.AlignCenter)
            if self.current():
                self.laps.selectRow(self.lap.currentData())
        elif tab==1:
            self.compare()
        elif tab==2:
            curves = []
            if comparable(self.a,self.b) and self.alap:
                curves.append((f"A, Runde {self.alap['lap']}",A,self.a,self.alap))
            if self.current():
                curves.append((f"B, Runde {self.current()['lap']}" if curves else f"Runde {self.current()['lap']}",
                               B,self.b,self.current()))
            self.chart.update_laps(curves)
        elif tab==3:
            try:
                events = list(exits(lap_data(self.b,self.current()))) if self.current() else []
                reference = list(exits(lap_data(self.a,self.alap))) if self.alap and comparable(self.a,self.b) else []
                def delta(a,b,key):
                    if not a or a[key] is None or b[key] is None:
                        return "—"
                    return fmt(b[key]-a[key])
                fill(self.zones,[(fmt(e["pct"]),fmt(e["speed"],1),fmt(e["trail"]),
                                  fmt(e["lock"],1),fmt(e["delay"]),fmt(e["drop"],1),
                                  delta(a,e,"delay"),delta(a,e,"drop"))
                                 for a,e in pair_exits(reference,events)])
                self.zoneinfo.setText("B · Δ = B minus A bei eindeutig zuordenbaren Bremszonen (±0,55 % der Rundenlänge). Lenkwinkel beim ersten Gas > 30 % ab Tempo-Minimum. Zeit von dort (Minimum) bis > 95 % Gas. Lupfer = größter Gasrückgang in Prozentpunkten ab 30 % innerhalb von 1,5 s. Auch Kurvenfolgen erzeugen Lupfer. Kein Nachweis von Übersteuern." if events else "Keine verwertbaren Bremszonen in der Auswahl.")
            except Exception as e:
                fill(self.zones,[])
                self.zoneinfo.setText(str(e))
        elif tab==4:
            self.setup_diff()
        elif tab==5:
            rows = []
            paired = comparable(self.a,self.b) and self.alap
            for key,prefix in (("sectors",""),("official","Offiziell ")):
                acc = 0
                times = (self.current() or {}).get(key,[])
                reference = self.alap.get(key,[]) if paired else []
                matched = len(reference)==len(times)
                for n,t in enumerate(times):
                    a = reference[n] if matched else None
                    if matched:
                        acc += t-a
                    rows.append((f"{prefix}{n+1}",fmt(a,3),fmt(t,3),fmt(t-a,3) if matched else "—",fmt(acc,3) if matched else "—"))
            fill(self.splits,rows)
        elif tab==9:
            self.tyres()
        elif tab==8:
            self.opening()
        elif tab==6:
            a = self.a["meta"]["units"] if self.a else {}
            b = self.b["meta"]["units"]
            try:
                raw = lap_data(self.b,self.current()) if self.current() else {}
            except (OSError,ValueError):
                raw = {}
            rows = []
            # Per-car arrays and our own values never appear in disk recordings.
            # The plain CSV uses names of its own.
            unknown = [] if "SessionTick" not in b else [
                k for k in b.keys()-self.catalogue.keys()
                if channels.group(k) not in ("Alle Autos","Abstände")]
            self.channelinfo.setText(
                f"B liefert {len(b)} Kanäle, der Katalog kennt {len(self.catalogue)}."
                + (f" {len(unknown)} davon stehen nicht im Katalog." if unknown else "")
                + " Werte der gewählten Runde in Rohform. Null Änderungen können ein konstantes Signal oder einen "
                "eingefrorenen Wert bedeuten. Bei Kanälen mit mehreren Werten je Messung gilt die Statistik für alle zusammen.")
            for key in sorted(a.keys()|b.keys(),key=lambda k:(channels.group(k),k)):
                vals = raw.get(key)
                stats = ("—","—","—","—")
                if vals is not None:
                    changes = int(np.count_nonzero(np.diff(vals,axis=0)))
                    vals = vals[np.isfinite(vals)]
                    if len(vals):
                        stats = (fmt(vals.min(),4),fmt(vals.mean(dtype=float),4),fmt(vals.max(),4),changes)
                rows.append((key,channels.group(key),b.get(key,a.get(key)),"ja" if key in a else "—",
                             "ja" if key in b else "—",*stats,
                             self.catalogue.get(key,{}).get("desc","")))
            fill(self.channels,rows)
        elif self.tabs.currentWidget() is self.calibration:
            self.calibration.update_item()
        elif tab==10:
            a = self.a["meta"].get("session",{}) if self.a else {}
            b = self.b["meta"].get("session",{})
            fill(self.session,[(k,a.get(k,"—"),b.get(k,"—")) for k in sorted(a.keys()|b.keys())])

    def setup_diff(self,*_):
        if not self.b or "meta" not in self.b:
            return
        def settings(m):
            return {**{k:v for k,v in m.items() if isinstance(v,str) and v},**m["setup"]}
        paired = comparable(self.a,self.b)
        a = settings(self.a["meta"]) if paired else {}
        b = settings(self.b["meta"])
        self.only_diff.setEnabled(paired)
        rows = [(k,a.get(k,"—"),b.get(k,"—")) for k in sorted(a.keys()|b.keys())
                if not paired or not self.only_diff.isChecked() or a.get(k)!=b.get(k)]
        fill(self.config,rows)
        if paired:
            for i,(_,x,y) in enumerate(rows):
                if x!=y:
                    for j in (1,2):
                        self.config.item(i,j).setBackground(QColor(mix(YOU,PANEL,.2)))
                        self.config.item(i,j).setForeground(QColor(INK))

    def compare(self):
        self.pace.setVisible(comparable(self.a,self.b))
        if not comparable(self.a,self.b):
            self.paceinfo.setText("Merke links eine Fahrt aus iRacing als A und wähle dann eine zweite mit demselben Auto auf derselben Strecke. "
                                  "Eigene Aufzeichnungen zählen hier nicht mit, sonst kämen Runden doppelt vor.")
            fill(self.pace,[])
            return
        a,b = [pace(item["laps"],self.skip.value()) for item in (self.a,self.b)]
        warnings = warnings_for(self.a,self.b)
        if self.a["path"]==self.b["path"]:
            warnings.append("gleiche Datei – für Einzelrunden Kurven wählen")
        if min(a.get("n",0),b.get("n",0))<3:
            warnings.append("weniger als drei Runden")
        for key,limit,name in [("FuelLevel",2,"Tank"),("TrackTempCrew",2,"Temperatur")]:
            if key in a and key in b and abs(a[key]-b[key])>limit:
                warnings.append(name)
        self.paceinfo.setText("Gesamte Dateien, Median nach Auslassung. Positive Zeitdifferenz = B langsamer. Keine Kausalaussage.\n"+
                              ("Prüfen: "+", ".join(warnings) if warnings else "Verkehr und Reifenalter separat prüfen."))
        keys = {"n":"Runden","best":"Bestzeit","time":"Median","mad":"Streuung · s","vmax":"Vmax · km/h",
                "trail":"Bremsen + Lenken · s","full":"Vollgas · %","abs_s":"ABS aktiv · s",
                "FuelLevel":"Sprit am Rundenanfang · l","used":"Verbrauch · l","TrackTempCrew":"Strecke · °C",
                **{k:f"{k} Bodenfreiheit · P1 mm" for k in ("LF","RF","LR","RR")},**LABELS}
        rows = []
        for k,title in keys.items():
            if k not in a and k not in b:
                continue
            f = clock if k in ("time","best") else lambda x:fmt(x,0 if k=="n" else 3)
            rows.append((title,f(a.get(k)),f(b.get(k)),fmt(b[k]-a[k],3) if k in a and k in b else "—"))
        fill(self.pace,rows)


    def changed(self):
        return {(r["path"],r["stamp"],r["error"]) for r in self.records} != set(
            tuple(r) for r in self.db.execute("SELECT path,stamp,error FROM files"))

    def opening(self):
        if self.b["kind"]!="IBT":
            self.startinfo.setText("Für die Startphase bitte eine IBT-Datei auswählen.")
            fill(self.stints,[])
            return
        meta = self.b["meta"]
        rows = self.db.execute("""SELECT payload FROM files WHERE kind='IBT' AND error=''
            AND car=? AND track=? AND mode=? AND setup=?""",
            (meta["car"],meta["track"],self.b["mode"],meta["DriverSetupName"]))
        runs = [json.loads(r[0])["laps"] for r in rows]
        runs = [run for run in runs if len(run)>=4]
        self.startinfo.setText(
            f"{len(runs)} Dateien mit mindestens vier vollständigen Runden, gleichem Auto, Layout, Sessiontyp und Setup-Namen. "
            "Alle Builds. Die ersten beiden vollständigen Runden beziehen sich auf den Dateibeginn. "
            "Kein Nachweis kalter Reifen. Traffic, Sprit, Änderungen am Setup und Ausfälle können den Vergleich verzerren.")
        result = []
        for label_,start,end in [("1",0,1),("2",1,2),("3–4",2,4),("5+",4,None)]:
            group = [l for run in runs for l in run[start:end]]
            count = sum("Incident" in l["reason"] for l in group)
            vals = pace(group)
            result.append((label_,len(group),count,vals.get("n",0),
                           clock(vals.get("time")),fmt(vals.get("trail")),fmt(vals.get("full"),1)))
        fill(self.stints,result)

    def tyres(self):
        fill(self.wheels,[])
        fill(self.pit_values,[])
        self.pit_info.setText("")
        if "LFtempM" not in self.b["meta"]["units"]:
            self.tyre_info.setText("Diese Aufzeichnung enthält keine Reifenkanäle.")
            return
        lap = self.current()
        try:
            wheels, events, motion = tyre_report(self.b,lap)
        except (ValueError,OSError,KeyError) as err:
            self.tyre_info.setText(str(err))
            return
        if lap:
            dyn = "   ·   ".join(f"{key} {fmt(val)}" for key,val in motion)
            self.tyre_info.setText(f"B · Runde {lap['lap']}    |    P95 der Beträge    {dyn}\n"
                "Temperatur der Laufflächenmitte, mittlerer Druck, Bodenfreiheit und Dämpfergeschwindigkeit. P1, P5 und P95 sind Perzentile.")
            fill(self.wheels,[(name,*(fmt(v,1) for v in values)) for name,*values in wheels])
        else:
            self.tyre_info.setText("Keine gefilterte Runde. Änderungen in der gesamten Datei stehen unten.")
        fill(self.pit_values,[(fmt(t,2),n,loc,w,k,fmt(v,2)) for t,n,loc,w,k,v in events])
        wear = [e for e in events if e[4]=="Restprofil %"]
        message = ("Kein neuer Restprofilwert. Verschleiß unbekannt." if not wear else
                   "Restprofil ist ein Messwert zum jeweiligen Zeitpunkt. Kein Rückschluss auf späteren Verschleiß.")
        self.pit_info.setText("Gesamte Datei B · Nur beobachtete Wertänderungen in der Reifenmitte. "+message)

    def run_simulation(self):
        if self.job is not None or not self.b:
            return
        name = datetime.now().strftime("SFL-%Y%m%d-%H%M%S-%f.html")
        self.job = SimulationJob(self.b["path"],Path(self.logs)/"simulations"/name)
        self.simulate.setEnabled(False)
        self.simulate.setText("Simuliere …")
        self.job.finished.connect(self.simulation_finished)
        self.job.start()

    def simulation_finished(self):
        job = self.job
        self.job = None
        job.deleteLater()
        if self.closing:
            return
        self.simulate.setEnabled(True)
        self.simulate.setText("SFL simulieren")
        if job.error:
            QMessageBox.warning(self,"SFL-Simulation",job.error)
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(job.output.resolve()))):
            QMessageBox.information(self,"Lokaler Bericht",str(job.output))
