"""Live tab — real-time telemetry display fed by TelemetryWorker snapshots."""

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QSizePolicy, QScrollArea, QFrame,
)
from PySide6.QtCore import Qt, Slot

from gui.standby import Standby
from gui.drive_strip import DriveStrip
from gui.timing_panel import TimingPanel
from gui.qualifying_panel import QualifyingPanel
from gui.map_widget import MapWidget
from gui.car_status_panel import CarStatusPanel
from gui.fuel_panel import FuelPanel
from gui.style import dec


HEADER_QSS = """
QLabel#LiveHeader {font-size:17px;font-weight:600}
QLabel#LiveHeader[state="disconnected"] {color:#b2bfce}
QLabel#TrackPB {font-size:14px;color:#c0f55b;font-weight:600}
QLabel#SectorDelta {background:#151b23;border:1px solid #28313c;border-radius:8px;
                    font-size:19px;padding:10px 16px;font-weight:600;color:#aab8ca}
QLabel#SectorDelta[sign="neg"],QLabel#SectorDelta[sign="best"] {color:#c0f55b}
QLabel#SectorDelta[sign="pos"] {color:#ff816f}
"""


def _fmt_pb_time(sec):
    m = int(sec // 60)
    s = sec % 60
    return f"{m}:{s:06.3f}"


def _fmt_pb_ago(dt):
    if dt is None:
        return ""
    from datetime import datetime
    delta = datetime.now() - dt
    days = delta.days
    if days == 0:
        return "heute"
    if days == 1:
        return "gestern"
    if days < 30:
        return f"vor {days} Tagen"
    if days < 365:
        return f"vor {days // 30} Monaten"
    return f"vor {days // 365} Jahren"


class LiveTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._build_ui()

    def _build_ui(self):
        from PySide6.QtWidgets import QStackedLayout
        self.stack = QStackedLayout(self)
        self.standby = Standby()
        self.stack.addWidget(self.standby)
        self.dashboard = QWidget()
        self.stack.addWidget(self.dashboard)
        root = QVBoxLayout(self.dashboard)
        root.setContentsMargins(18, 12, 18, 16)
        root.setSpacing(10)

        self.header = QLabel("Warte auf iRacing …")
        self.header.setObjectName("LiveHeader")
        self.header.setProperty("state", "disconnected")
        self.header.setStyleSheet(HEADER_QSS)
        info = QHBoxLayout()
        self.header.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        info.addWidget(self.header,3)

        self.pb_label = QLabel("")
        self.pb_label.setObjectName("TrackPB")
        self.pb_label.setStyleSheet(HEADER_QSS)
        self.pb_label.setVisible(False)
        self.pb_label.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.pb_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        info.addWidget(self.pb_label,2)
        root.addLayout(info)
        self.strip = DriveStrip()
        root.addWidget(self.strip)

        self.sector_delta_label = QLabel("Sektorzeiten ab der ersten Runde")
        self.sector_delta_label.setObjectName("SectorDelta")
        self.sector_delta_label.setProperty("sign", "none")
        self.sector_delta_label.setStyleSheet(HEADER_QSS)
        self.sector_delta_label.setWordWrap(True)

        body = QHBoxLayout()
        body.setSpacing(10)
        root.addLayout(body, 1)

        left = QVBoxLayout()
        left.setSpacing(10)
        body.addLayout(left, 3)

        self.qual_panel = QualifyingPanel()
        self.timing_panel = TimingPanel()

        left.addWidget(self.qual_panel)
        times = QScrollArea()
        times.setFrameShape(QFrame.NoFrame)
        times.setWidgetResizable(True)
        times.setWidget(self.timing_panel)
        times.setMinimumHeight(155)
        left.addWidget(times, 1)
        self.fuel_panel = FuelPanel()
        left.addWidget(self.fuel_panel, 0)

        # Right column: map on top, car-status panel below.
        right = QVBoxLayout()
        right.setSpacing(10)
        body.addLayout(right, 4)

        self.map_widget = MapWidget()
        self.map_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        right.addWidget(self.map_widget, 4)
        right.addWidget(self.sector_delta_label)

        self.car_status_panel = CarStatusPanel()
        right.addWidget(self.car_status_panel, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().height()<770
        if getattr(self,"_compact",None) != compact:
            self._compact = compact
            self.timing_panel.set_compact(compact)
            self.qual_panel.set_compact(compact)

    def _set_header(self, text, state):
        self.header.setText(text)
        if self.header.property("state") != state:
            self.header.setProperty("state", state)
            self.header.style().unpolish(self.header)
            self.header.style().polish(self.header)

    @Slot(dict)
    def on_snapshot(self, snapshot):
        if not snapshot.get('connected'):
            self.stack.setCurrentWidget(self.standby)
            status = snapshot.get("map_status","")
            if status and "Warte" not in status:
                self.standby.note.setText(status)
            return
        if self.stack.currentWidget()!=self.dashboard:
            self.stack.setCurrentWidget(self.dashboard)
        if not snapshot.get('on_track'):
            self._set_header("Nicht auf der Strecke", "off_track")
        else:
            sess = snapshot.get('session_info') or {}
            track = sess.get('track_name', '?')
            stype = snapshot.get('session_type', '?')
            self._set_header(f"{track}    /    {stype}", "driving")

        self._update_pb_label(snapshot)
        self._update_sector_delta_label(snapshot)

        self.strip.update_snapshot(snapshot)
        self.qual_panel.update_snapshot(snapshot)
        self.timing_panel.update_snapshot(snapshot)
        self.map_widget.update_snapshot(snapshot)
        self.car_status_panel.update_snapshot(snapshot)
        self.fuel_panel.update_snapshot(snapshot)

    def _update_pb_label(self, snapshot):
        pb = snapshot.get('track_pb')
        track = snapshot.get('track_name', '') or ''
        if not pb or not isinstance(pb, dict):
            self.pb_label.setVisible(False)
            return
        best = pb.get('best_time')
        if best is None:
            self.pb_label.setVisible(False)
            return
        ago = _fmt_pb_ago(pb.get('date'))
        ago_txt = f"  ({ago})" if ago else ""
        self.pb_label.setText(f"Persönliche Bestzeit    {_fmt_pb_time(best)}{ago_txt}")
        self.pb_label.setVisible(True)

    def _update_sector_delta_label(self, snapshot):
        sd = snapshot.get('sector_delta')
        bests = snapshot.get('sector_bests') or []

        # Always render the bests summary on the second line.
        bests_txt_parts = []
        for i, b in enumerate(bests):
            if b is None:
                bests_txt_parts.append(f"S{i+1} —")
            else:
                bests_txt_parts.append(f"S{i+1} {dec(b, '.2f')}s")
        bests_txt = "    ".join(bests_txt_parts) if bests_txt_parts else ""

        if not sd:
            self.sector_delta_label.setText(
                "Sektorzeiten ab der ersten Runde"
                + (f"\n{bests_txt}" if bests_txt else ""))
            self._set_sector_sign("none")
            return

        idx = sd.get('sector_idx', 0)
        t = sd.get('time')
        delta = sd.get('delta') or 0.0
        is_new_best = sd.get('is_new_best', False)

        if is_new_best:
            head = f"S{idx+1}: {dec(t, '.3f')}s  · BESTZEIT"
            sign = "best"
        elif delta < 0:
            head = f"S{idx+1}: {dec(t, '.3f')}s  ({dec(delta, '+.3f')}s)"
            sign = "neg"
        elif delta > 0:
            head = f"S{idx+1}: {dec(t, '.3f')}s  ({dec(delta, '+.3f')}s)"
            sign = "pos"
        else:
            head = f"S{idx+1}: {dec(t, '.3f')}s"
            sign = "none"

        self.sector_delta_label.setText(
            head + (f"\n{bests_txt}" if bests_txt else ""))
        self._set_sector_sign(sign)

    def _set_sector_sign(self, sign):
        if self.sector_delta_label.property("sign") != sign:
            self.sector_delta_label.setProperty("sign", sign)
            self.sector_delta_label.style().unpolish(self.sector_delta_label)
            self.sector_delta_label.style().polish(self.sector_delta_label)
