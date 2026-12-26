"""On-demand view of automatically extracted session features."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)
from gui.session_view import timestamp
from gui.style import clock, dec, picture
from telemetry.calibration import attach, candidates, changes, export_sessions, settings


class CalibrationTab(QTabWidget):
    def __init__(self, garage, table, label, fill):
        super().__init__()
        self.garage, self.fill = garage, fill
        self.hits = []
        self.description = label()
        self.matches = table(["Referenz", "R", "Zeit", "Tank l", "Asphalt °C", "Luft °C",
                              "Wind m/s", "Nässe", "Setup Δ"])
        for column in range(1, 9):
            self.matches.horizontalHeaderItem(column).setTextAlignment(Qt.AlignCenter)
        self.matches.cellDoubleClicked.connect(self.pin)
        self.page("Passende Runden", self.description, self.matches,
                  label("Doppelklick übernimmt die Referenz als A. Gleiche Versionen, Nässe, Regenfreigabe, Reifenmischung und BoP. Maximal 5 l, 4 °C Luft und Asphalt, 20 Prozentpunkte Feuchte, 2 Prozentpunkte Niederschlag und 2,5 m/s Windvektor. Verkehr, Reifenalter und Gummiauftrag bleiben offen."),
                  self.actions(("Alle Aufzeichnungen als JSONL…", self.export)))
        self.summary = label()
        self.diff = table(["Quelle", "Einstellung", "Vorher", "Jetzt"])
        self.page("Setup-Verlauf", self.summary, self.diff)
        self.events = table(["Session", "s", "R", "Ereignis", "Von %", "Bis %"])
        self.page("Vorfälle", label("Verdacht aus Schwimmwinkel über 30° oder Incident-Zuwachs. Die Position bezeichnet das Signal, nicht zwingend die Ursache."),self.events)
        self.pits = table(["Session", "s", "R", "Ort", "Rad", "Rest % A/M/I", "Karkasse °C A/M/I", "kPa"])
        self.images = table(["Titel", "Bild-ID"])
        self.images.cellDoubleClicked.connect(self.preview)
        self.images.setMaximumHeight(115)
        self.page("Reifen && Bilder",label("Nur Änderungen von Verschleiß oder Karkassentemperatur in der Box oder bis 10 s danach. Neue Reifen sind möglich. A/M/I = außen, Mitte, innen. Bilder gehören zur ausgewählten Datei."),
                  self.pits, self.images, self.actions(("Bild zuordnen…",self.add_image),
                  ("Ansehen",self.preview),("Zuordnung entfernen",self.remove_image)))

    def actions(self,*items):
        bar = QWidget()
        layout = QHBoxLayout(bar)
        for text, action in items:
            button = QPushButton(text)
            if action==self.export:
                picture(button,"export")
            button.clicked.connect(action)
            layout.addWidget(button)
        layout.addStretch()
        layout.setContentsMargins(0, 0, 0, 0)
        return bar

    def page(self, title, *items):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(10)
        for item in items:
            if isinstance(item, QLabel):
                item.setObjectName("muted")
            layout.addWidget(item)
        self.addTab(panel, title)

    def update_item(self):
        g = self.garage
        b = g.b
        m = b["meta"]
        previous, self.hits = candidates(g.db,b,g.current())
        self.description.setText(
            "Automatische Suche für die oben gewählte Runde · je Datei der ähnlichste Treffer. Δ zählt geänderte Setup-Felder."
            if self.hits else "Keine passende externe Runde. Nur vollständige IBT-Runden mit bekannten Bedingungen und Setup werden verglichen. CSV läuft separat.")
        self.fill(self.matches,[(timestamp(date),l["lap"],clock(l["time"]),dec(l["FuelLevel"],".1f"),
                                 dec(l["TrackTempCrew"],".1f"),dec(l["AirTemp"],".1f"),dec(l["WindVel"],".2f"),
                                 dec(l["TrackWetness"],".0f"),len(diff))
                                for _,_,date,l,diff in self.hits])
        for i in range(self.matches.rowCount()):
            for j in range(1,self.matches.columnCount()):
                self.matches.item(i,j).setTextAlignment(Qt.AlignCenter)
        rows = []
        if previous:
            rows.extend((timestamp(previous[0]),k,x,y) for k,x,y in previous[1])
        last = settings(m)
        for r in m.get("history",[]):
            now = settings(r)
            rows.extend((f"S{r['session']} · {r['time']:.1f} s",k,x,y) for k,x,y in changes(last,now))
            last = now
        for lap in b["laps"]:
            for key, edits in lap.get("adjustments",{}).items():
                before = lap.get(key)
                for i, val in edits:
                    rows.append((f"R{lap['lap']} · Tick {i}",key,before,val))
                    before = val
        prior = f"Vergleich mit {previous[0]}" if previous else "Keine frühere kompatible IBT"
        self.summary.setText(f"{prior} · {len(m['setup'])} Setup-Felder · {len(m.get('history',[]))} Live-Stände. IBT liefert einen Stand pro Datei. Berechnete Aero-Werte, Radlasten und Federwege bleiben im Reiter Setup.")
        self.fill(self.diff,rows)
        self.fill(self.events,[(e["session"],e["time"],e["lap"],e["type"],e["start_pct"],e["end_pct"])
                               for e in b.get("events",[])])
        def trio(values):
            return " / ".join("–" if v is None else f"{v:.1f}" for v in values)
        self.fill(self.pits,[(e["session"],e["time"],e["lap"],"Box" if e["pit"] else "danach",
                              w,trio(v["wear_pct"]),trio(v["carcass_C"]),v["pressure_kPa"])
                             for e in b.get("pit_updates",[]) for w,v in e["wheels"].items()])
        self.reload_images()

    def pin(self,index,*_):
        from telemetry.garage import detail
        g = self.garage
        _,path,date,lap,_ = self.hits[index]
        item = detail(g.db,path)
        if not item or lap not in item.get("laps",[]):
            return
        g.a,g.alap = item,lap
        g.ref.setText(f"A · {date} · {item['meta']['track']} · R{lap['lap']}")
        g.tabs.setCurrentWidget(g.chart)

    def reload_images(self):
        g = self.garage
        self.pictures = list(g.db.execute("SELECT name,hash FROM tyre_images WHERE path=?",(g.b["path"],)))
        self.fill(self.images,[(n,h[:12]) for n,h in self.pictures])
        if self.pictures:
            self.images.selectRow(0)

    def add_image(self):
        files,_ = QFileDialog.getOpenFileNames(self,"Reifenbilder auswählen","","Bilder (*.png *.jpg *.jpeg *.webp)")
        for name in files:
            try:
                if Path(name).stat().st_size>25*1024**2 or QPixmap(name).isNull():
                    raise ValueError("Bild nicht lesbar oder größer als 25 MB.")
                attach(self.garage.db,self.garage.b["path"],name)
            except (OSError,ValueError) as exc:
                QMessageBox.warning(self,"Reifenbild",str(exc))
        self.reload_images()

    def preview(self,*_):
        i = self.images.currentRow()
        if i<0:
            return
        g = self.garage
        raw = g.db.execute("SELECT image FROM tyre_images WHERE path=? AND hash=?",
                           (g.b["path"],self.pictures[i][1])).fetchone()
        if raw:
            pix = QPixmap()
            pix.loadFromData(raw[0])
            dialog = QDialog(self)
            dialog.setWindowTitle(self.pictures[i][0])
            image = QLabel()
            image.setPixmap(pix.scaled(1000,650,Qt.KeepAspectRatio,Qt.SmoothTransformation))
            QVBoxLayout(dialog).addWidget(image)
            dialog.exec()

    def remove_image(self):
        i = self.images.currentRow()
        if i<0 or QMessageBox.question(self,"Zuordnung entfernen","Gespeicherte Bildkopie entfernen? Die Originaldatei bleibt erhalten.")!=QMessageBox.Yes:
            return
        g = self.garage
        with g.db:
            g.db.execute("DELETE FROM tyre_images WHERE path=? AND hash=?",(g.b["path"],self.pictures[i][1]))
        self.reload_images()

    def export(self):
        name,_ = QFileDialog.getSaveFileName(self,"Lokaler Modelldatensatz","kalibrierung.jsonl","JSON Lines (*.jsonl)")
        if name:
            try:
                n = export_sessions(self.garage.db,name)
                QMessageBox.information(self,"Export",f"{n} Aufzeichnungen exportiert.")
            except (OSError,ValueError) as exc:
                QMessageBox.warning(self,"Export",str(exc))
