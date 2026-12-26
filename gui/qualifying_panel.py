"""The driver's best and last lap, large enough to read from a second monitor while driving.

In a qualifying session the panel has an orange edge.
"""
from PySide6.QtCore import Slot
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout

import config
from gui.style import clock, dec, reading, restyle, sized, text
from telemetry.theme import PANEL, YOU


def _format_delta(d):
    if d is None:
        return "—", "none"
    if abs(d) < 0.001:
        return "0,000", "none"
    return dec(d, "+.3f"), "good" if d < 0 else "bad"


class QualifyingPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("QualPanel")
        self.setProperty("emphasized", False)
        self.setStyleSheet(f"""QFrame#QualPanel {{background:{PANEL};border:2px solid {PANEL};border-radius:12px}}
            QFrame#QualPanel[emphasized="true"] {{border-color:{YOU}}}""")
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 10, 18, 12)
        row.setSpacing(24)
        left, self.best_lbl = reading("Beste Runde", config.GUI_QUAL_BEST_FONT_PX)
        left.addStretch()
        self.sector_lbl = sized(text("", "muted"), 14)
        left.addWidget(self.sector_lbl)
        row.addLayout(left, 1)
        right = QVBoxLayout()
        right.setSpacing(6)
        for title, attribute, size in (("Letzte Runde", "last_lbl", config.GUI_QUAL_LAST_FONT_PX),
                                       ("Zur Bestzeit", "delta_lbl", config.GUI_QUAL_DELTA_FONT_PX)):
            box, value = reading(title, size)
            setattr(self, attribute, value)
            right.addLayout(box)
        row.addLayout(right)

    @Slot(dict)
    def update_snapshot(self, snapshot):
        restyle(self, "emphasized", 'Qualify' in (snapshot.get('session_type') or ''))
        q = snapshot.get('qual_data') or {}
        self.best_lbl.setText(clock(q.get('best_lap')))
        self.last_lbl.setText(clock(q.get('last_lap')))
        delta, level = _format_delta(q.get('delta'))
        self.delta_lbl.setText(delta)
        restyle(self.delta_lbl, "level", level)
        self.sector_lbl.setText("    ".join(f"S{i}  {dec(s, '.2f')}" for i, s in
                                            enumerate(q.get('sectors_last') or [], 1)))
