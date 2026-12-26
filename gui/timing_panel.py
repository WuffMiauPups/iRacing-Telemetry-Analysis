"""TimingPanel: the car ahead, the driver and the car behind with their times and how the gaps develop."""
from PySide6.QtCore import Slot
from PySide6.QtWidgets import QFrame, QGridLayout, QVBoxLayout

from gui.style import clock, dec, restyle, sized, text
from telemetry.theme import PANEL, RAISED, YOU, mix

TITLES = dict(ahead="Vor dir", player="Du", behind="Hinter dir")


def catch_text(catch, is_ahead):
    """How the gap develops in one sentence, and whether that is good for the driver."""
    delta = dec(abs(catch.get('per_lap_delta') or 0), '.3f')
    gaining, laps = catch.get('gaining', False), catch.get('laps_to_catch')
    soon = f", in etwa {laps:.0f} Runden " if laps else ""
    if not catch.get('per_lap_delta'):
        return "", "none"
    if is_ahead:
        return (f"{delta} s je Runde schneller" + (soon and soon + "eingeholt"), "good") if gaining else (
            f"{delta} s je Runde langsamer", "bad")
    return (f"kommt {delta} s je Runde näher" + (soon and soon + "dran"), "bad") if gaining else (
        f"verliert {delta} s je Runde", "good")


class Entry(QFrame):
    """One car: who drives it, the lap times, and the gap for the other two."""
    def __init__(self, key):
        super().__init__(objectName="entry")
        self.setStyleSheet(f"QFrame#entry {{background:{mix(YOU, PANEL, .13) if key == 'player' else RAISED};border-radius:9px}}")
        self.key = key
        grid = QGridLayout(self)
        grid.setContentsMargins(14, 8, 14, 8)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(1)
        grid.setColumnStretch(0, 1)
        grid.addWidget(text(TITLES[key], "kicker"), 1, 0)
        self.name = sized(text("—", "driver"), 16)
        grid.addWidget(self.name, 2, 0)
        self.figures = {}
        for column, (part, title) in enumerate((("last", "Letzte"), ("best", "Beste"), ("gap", "Abstand")), 1):
            head = text(title if part != "gap" or key != "player" else "", "kicker")
            value = sized(text("—", "figure"), 19)
            value.setMinimumWidth(74)
            grid.addWidget(head, 1, column)
            grid.addWidget(value, 2, column)
            self.figures[part] = value
        if key == "player":
            self.figures["gap"].setText("")
        self.catch = text("", "summary")
        grid.addWidget(self.catch, 3, 0, 1, 4)
        self.sectors = text("", "muted")
        grid.addWidget(self.sectors, 4, 0, 1, 4)
        grid.setRowStretch(0, 1)  # what is left over goes above and below
        grid.setRowStretch(5, 1)

    def show_car(self, entry, catch):
        self.name.setText("Keine Zeit" if entry is None else
                          f"#{entry.get('car_number', '?')}  {entry.get('driver_name', '?')}")
        entry, catch = entry or {}, catch or {}
        self.figures["last"].setText(clock(entry.get('last_lap')))
        self.figures["best"].setText(clock(entry.get('best_lap')))
        if self.key != "player":
            gap = catch.get('gap')
            self.figures["gap"].setText("—" if gap is None else f"{dec(gap, '.2f')} s")
        line, level = catch_text(catch, self.key == "ahead")
        self.catch.setText(line)
        self.catch.setVisible(bool(line))
        restyle(self.catch, "level", level)
        sectors = entry.get('sectors') or []
        self.sectors.setText("    ".join(f"S{i}  {dec(s, '.2f')}" for i, s in enumerate(sectors, 1)))
        self.sectors.setVisible(bool(sectors))


class TimingPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(6)
        title = text("Abstände und Rundenzeiten", "kicker")
        title.setContentsMargins(6, 0, 0, 2)
        layout.addWidget(title)
        self.entries = {key: Entry(key) for key in TITLES}
        for entry in self.entries.values():
            layout.addWidget(entry, 1)

    @Slot(dict)
    def update_snapshot(self, snapshot):
        timing = snapshot.get('timing_data') or {}
        for key, entry in self.entries.items():
            entry.show_car(timing.get(key), timing.get('catch_' + key))
