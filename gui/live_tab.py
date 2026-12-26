"""Live page: what the TelemetryWorker sends, or the start page while the simulator is not there."""
from datetime import datetime

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QScrollArea, QSizePolicy, QStackedLayout, QVBoxLayout,
                               QWidget)

from gui.car_status_panel import CarStatusPanel
from gui.drive_strip import DriveStrip
from gui.fuel_panel import FuelPanel
from gui.map_widget import MapWidget
from gui.qualifying_panel import QualifyingPanel
from gui.standby import Standby
from gui.style import clock, dec, reading, restyle, scale, sized, text
from gui.timing_panel import TimingPanel
from telemetry.names import MODES, short
from telemetry.theme import BEST, GAIN, LOSS, PANEL, mix


def _fmt_pb_ago(dt):
    if dt is None:
        return ""
    days = (datetime.now() - dt).days
    if days == 0:
        return "heute"
    if days == 1:
        return "gestern"
    if days < 30:
        return f"vor {days} Tagen"
    if days < 60:
        return "vor einem Monat"
    if days < 365:
        return f"vor {days // 30} Monaten"
    return "vor einem Jahr" if days < 730 else f"vor {days // 365} Jahren"


class SectorTile(QFrame):
    """The best time of a sector; for the sector just finished its time and what it lost or gained."""
    def __init__(self, number):
        super().__init__(objectName="sector")
        self.setStyleSheet(f"QFrame#sector {{background:{PANEL};border-radius:12px}}" + "".join(
            f'QFrame#sector[state="{state}"] {{background:{mix(color, PANEL, .18)}}}'
            for state, color in (("best", BEST), ("good", GAIN), ("bad", LOSS))))
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 9, 16, 9)
        box, self.time = reading(f"Sektor {number}", 24)
        row.addLayout(box, 1)
        self.delta = sized(text("", "figure"), 16)
        row.addWidget(self.delta, 0, Qt.AlignRight | Qt.AlignBottom)

    def show_sector(self, best, last):
        """last: the sector just finished as the worker sends it, None if it was another one."""
        state, delta = "none", ""
        if last and last.get('is_new_best'):
            state, delta = "best", "Bestzeit"
        elif last and last.get('delta'):
            state, delta = "good" if last['delta'] < 0 else "bad", dec(last['delta'], '+.3f')
        value = last.get('time') if last else best
        self.time.setText("—" if value is None else dec(value, '.3f'))
        self.delta.setText(delta)
        restyle(self.delta, "level", state)
        restyle(self, "state", state)


class LiveTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.scale = 1
        self.stack = QStackedLayout(self)
        self.standby = Standby()
        self.stack.addWidget(self.standby)
        self.dashboard = QWidget()
        self.stack.addWidget(self.dashboard)
        root = QVBoxLayout(self.dashboard)
        root.setContentsMargins(24, 18, 24, 18)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(14)
        self.header = text("", "title")
        self.header.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.addWidget(self.header, 3)
        self.pb_label = text("", "summary")
        self.pb_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.pb_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(self.pb_label, 2)
        root.addLayout(head)
        self.strip = DriveStrip()
        root.addWidget(self.strip)

        body = QHBoxLayout()
        body.setSpacing(12)
        root.addLayout(body, 1)
        left = QVBoxLayout()
        left.setSpacing(12)
        body.addLayout(left, 3)
        self.qual_panel = QualifyingPanel()
        left.addWidget(self.qual_panel)
        self.timing_panel = TimingPanel()
        times = QScrollArea()
        times.setFrameShape(QFrame.NoFrame)
        times.setWidgetResizable(True)
        times.setWidget(self.timing_panel)
        times.setMinimumHeight(155)
        left.addWidget(times, 1)
        self.fuel_panel = FuelPanel()
        left.addWidget(self.fuel_panel)

        right = QVBoxLayout()
        right.setSpacing(12)
        body.addLayout(right, 4)
        self.map_widget = MapWidget()
        self.map_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        right.addWidget(self.map_widget, 1)
        self.sector_row = QHBoxLayout()
        self.sector_row.setSpacing(12)
        right.addLayout(self.sector_row)
        self.sectors = []
        self.car_status_panel = CarStatusPanel()
        right.addWidget(self.car_status_panel)
        self._update_sectors({})

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Read from far away while driving: a larger window is for larger figures.
        size = event.size()
        self.set_scale(round(min(1.6, max(.8, min(size.height() / 930, size.width() / 1350))), 1))

    def set_scale(self, factor):
        if factor != self.scale:
            self.scale = factor
            scale(self.dashboard, factor)
            self.map_widget.set_scale(factor)

    @Slot(dict)
    def on_snapshot(self, snapshot):
        if not snapshot.get('connected'):
            self.stack.setCurrentWidget(self.standby)
            status = snapshot.get("map_status", "")
            if status and "Warte" not in status:
                self.standby.note.setText(status)
            return
        if self.stack.currentWidget() != self.dashboard:
            self.stack.setCurrentWidget(self.dashboard)
        if snapshot.get('on_track'):
            track = (snapshot.get('session_info') or {}).get('track_name') or ''
            kind = snapshot.get('session_type') or ''
            self.header.setText("  /  ".join(part for part in (short(track), MODES.get(kind, kind)) if part))
        else:
            self.header.setText("Nicht auf der Strecke")
        self._update_pb_label(snapshot.get('track_pb'))
        self._update_sectors(snapshot)
        for part in (self.strip, self.qual_panel, self.timing_panel, self.map_widget, self.car_status_panel,
                     self.fuel_panel):
            part.update_snapshot(snapshot)

    def _update_pb_label(self, pb):
        best = pb.get('best_time') if isinstance(pb, dict) else None
        ago = _fmt_pb_ago(pb.get('date')) if best is not None else ""
        self.pb_label.setText("" if best is None else
                              f"Persönliche Bestzeit  {clock(best)}" + (f"  ({ago})" if ago else ""))

    def _update_sectors(self, snapshot):
        bests, last = snapshot.get('sector_bests') or [], snapshot.get('sector_delta') or {}
        while len(self.sectors) < max(3, len(bests)):
            self.sectors.append(SectorTile(len(self.sectors) + 1))
            self.sector_row.addWidget(self.sectors[-1], 1)
            scale(self.dashboard, self.scale)
        for i, tile in enumerate(self.sectors):
            tile.show_sector(bests[i] if i < len(bests) else None, last if last.get('sector_idx') == i else None)
