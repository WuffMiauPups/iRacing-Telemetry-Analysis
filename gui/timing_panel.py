"""TimingPanel — ahead / me / behind blocks with gap + catch info."""

from html import escape
from gui.style import dec
from PySide6.QtWidgets import QFrame, QVBoxLayout, QLabel
from PySide6.QtCore import Qt, Slot


PANEL_QSS = """
QFrame#TimingPanel {
    border: 1px solid #2b3541;
    border-radius: 8px;
    background: #151b23;
}
QLabel#TimingTitle {
    color: #a7b6c8;
    font-weight: bold;
    font-size: 12px;
    letter-spacing: 1px;
    padding: 14px 16px 6px;
}
QLabel.entry {
    color: #ffffff;
    font-size: 15px;
    padding: 9px 14px;
    background: #1a222d;
    border: 1px solid #2b3541;
    border-radius: 6px;
    margin: 2px 12px;
    line-height: 170%;
}
QLabel.entry[player="true"] {
    background: #21302a;
    border: 2px solid #88ad53;
    font-size: 16px;
}
"""


def _fmt_lap(sec):
    if sec is None:
        return "--:--.---"
    m = int(sec // 60)
    s = sec % 60
    return f"{m}:{s:06.3f}"


def _fmt_sectors(sectors):
    if not sectors:
        return "<span style='color:#777'>---</span>"
    return "    ".join(f"<b>S{i+1}</b> {dec(s, '.2f')}s" for i, s in enumerate(sectors))


def _fmt_catch(catch, is_ahead):
    if catch is None:
        return ""
    gap = catch.get('gap')
    delta = catch.get('per_lap_delta', 0)
    gaining = catch.get('gaining', False)
    laps = catch.get('laps_to_catch')

    parts = []
    if gap is not None:
        parts.append(f"<b>Gap:</b> {dec(gap, '.2f')}s")
    if delta:
        if is_ahead:
            if gaining:
                parts.append(f"<span style='color:#c0f55b'>+{dec(abs(delta), '.3f')}s/Rnd schneller</span>")
            else:
                parts.append(f"<span style='color:#ff816f'>-{dec(abs(delta), '.3f')}s/Rnd langsamer</span>")
        else:
            if gaining:
                parts.append(f"<span style='color:#ff816f'>kommt {dec(abs(delta), '.3f')}s/Rnd näher</span>")
            else:
                parts.append(f"<span style='color:#c0f55b'>verliert {dec(abs(delta), '.3f')}s/Rnd</span>")
    if laps is not None and laps > 0:
        if is_ahead:
            parts.append(f"<b style='color:#c0f55b'>in ~{laps:.0f} Rnd eingeholt</b>")
        else:
            parts.append(f"<b style='color:#ff816f'>holt mich in ~{laps:.0f} Rnd ein</b>")
    return "   ·   ".join(parts)


class TimingPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TimingPanel")
        self.setStyleSheet(PANEL_QSS)

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 14)
        v.setSpacing(3)

        title = QLabel("ABSTÄNDE UND RUNDENZEITEN")
        title.setObjectName("TimingTitle")
        v.addWidget(title)

        self.ahead_lbl = QLabel("—")
        self.ahead_lbl.setProperty("class", "entry")
        self.ahead_lbl.setWordWrap(True)
        self.ahead_lbl.setTextFormat(Qt.RichText)
        v.addWidget(self.ahead_lbl)

        self.player_lbl = QLabel("—")
        self.player_lbl.setProperty("class", "entry")
        self.player_lbl.setProperty("player", True)
        self.player_lbl.setWordWrap(True)
        self.player_lbl.setTextFormat(Qt.RichText)
        v.addWidget(self.player_lbl)

        self.behind_lbl = QLabel("—")
        self.behind_lbl.setProperty("class", "entry")
        self.behind_lbl.setWordWrap(True)
        self.behind_lbl.setTextFormat(Qt.RichText)
        v.addWidget(self.behind_lbl)

        v.addStretch(1)

        for lbl in (self.ahead_lbl, self.player_lbl, self.behind_lbl):
            lbl.style().polish(lbl)

    def set_compact(self,compact):
        self.setStyleSheet(PANEL_QSS + ("""
            QLabel#TimingTitle {padding:6px 12px 0}
            QLabel.entry {font-size:13px;padding:4px 10px;margin:0 6px}
            QLabel.entry[player="true"] {font-size:14px}
        """ if compact else ""))
        self.layout().setContentsMargins(0,0,0,6 if compact else 14)

    def _render_entry(self, entry, catch, is_ahead):
        if entry is None:
            return "Keine Zeit für das Fahrzeug vor dir" if is_ahead else "Keine Zeit für das Fahrzeug hinter dir"
        lines = [
            f"<span style='color:#a7b6c8; font-weight:bold; letter-spacing:0.5px;'>"
            f"{entry.get('label', '')}</span>"
            f"   <span style='color:#c8c8c8'>(#{entry.get('car_number', '?')} "
            f"{escape(str(entry.get('driver_name', '?')))})</span>",
            f"<b>Letzte</b> {_fmt_lap(entry.get('last_lap'))}"
            f"    <b>Beste</b> <span style='color:#8fd98f'>{_fmt_lap(entry.get('best_lap'))}</span>",
            f"<span style='color:#c8c8c8'>{_fmt_sectors(entry.get('sectors', []))}</span>",
        ]
        catch_line = _fmt_catch(catch, is_ahead)
        if catch_line:
            lines.append(catch_line)
        return "<br>".join(lines)

    @Slot(dict)
    def update_snapshot(self, snapshot):
        t = snapshot.get('timing_data')
        if not t:
            self.ahead_lbl.setText("<span style='color:#95a6ba'>—</span>")
            self.player_lbl.setText("<span style='color:#888'>Keine Timing-Daten</span>")
            self.behind_lbl.setText("<span style='color:#95a6ba'>—</span>")
            return
        self.ahead_lbl.setText(self._render_entry(t.get('ahead'), t.get('catch_ahead'), True))
        self.player_lbl.setText(self._render_entry(t["player"], None, False) if t.get("player") else "Keine eigene Zeit")
        self.behind_lbl.setText(self._render_entry(t.get('behind'), t.get('catch_behind'), False))
