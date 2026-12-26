"""The start page: the last drive and the ones before it, until the simulator is there."""
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from gui.session_view import timestamp
from gui.style import HOVER, clock, font, picture, reading, text
from gui.track_outline import TrackOutline, draw, outline
from telemetry.names import MODES
from telemetry.theme import FONT, INK, MUTED, ON_YOU, PANEL, TEXT, YOU

EARLIER = 5


class Drive(QAbstractButton):
    """One earlier drive as a row: shape and name of the track, car, session, date and best lap."""
    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.record = None

    def sizeHint(self):
        return QSize(600, 58)

    def show_record(self, record, names):
        self.record, self.names = record, names
        track, layout = names.track(record["track"])
        self.lines = (track, layout, names.car(record["car"]), MODES.get(record["mode"], record["mode"]),
                      timestamp(record["date"]), clock(record["best"]))
        self.setAccessibleName(", ".join(part for part in self.lines if part))
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(HOVER if self.underMouse() or self.hasFocus() else PANEL))
            p.drawRoundedRect(self.rect(), 10, 10)
            shape = outline(self.names.full(self.record["track"]))
            if shape:
                draw(p, QRectF(16, 9, 56, 40), shape, MUTED, 2)

            def write(x, y, width, line, size=13, color=MUTED, weight=QFont.Normal, family=FONT, right=False):
                p.setFont(font(size, weight, family))
                p.setPen(QColor(color))
                p.drawText(QRectF(x, y, width, 22), (Qt.AlignRight if right else Qt.AlignLeft) | Qt.AlignVCenter,
                           p.fontMetrics().elidedText(line, Qt.ElideRight, int(width)))
            track, layout, car, mode, date, best = self.lines
            half = (self.width() - 92 - 130) / 2
            write(92, 8, half - 16, track, 15, INK, QFont.DemiBold)
            write(92, 29, half - 16, layout or car)
            write(92 + half, 8, half - 16, car, 13, TEXT)
            write(92 + half, 29, half - 16, f"{mode}, {date}")
            write(self.width() - 134, 18, 116, best, 18, INK, QFont.DemiBold, "Bahnschrift", True)


class Standby(QScrollArea):
    requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("start")
        self.setStyleSheet("#start, #start > QWidget > QWidget {background:transparent}")
        self.setWidgetResizable(True)
        content = QWidget()
        self.setWidget(content)
        center = QHBoxLayout(content)
        center.setContentsMargins(24, 18, 24, 18)
        center.addStretch(1)
        page = QWidget()
        page.setMaximumWidth(1180)
        center.addWidget(page, 30)
        center.addStretch(1)
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        root.addStretch(2)
        root.addWidget(text("Bereit für die nächste Fahrt", "title"))
        self.note = text("Sobald iRacing läuft, erscheint hier die Live-Anzeige.", "muted")
        self.note.setStyleSheet("font-size:14px")
        root.addWidget(self.note)
        root.addSpacing(12)

        self.last = QFrame(objectName="card")
        hero = QHBoxLayout(self.last)
        hero.setContentsMargins(28, 24, 28, 24)
        hero.setSpacing(24)
        facts = QVBoxLayout()
        facts.setSpacing(4)
        facts.addWidget(text("Letzte Fahrt", "kicker"))
        self.track = text("", "title")
        self.track.setStyleSheet("font-size:38px")
        facts.addWidget(self.track)
        self.about = text("", "summary")
        self.about.setStyleSheet("font-size:14px")
        self.about.setWordWrap(True)
        facts.addWidget(self.about)
        facts.addStretch()
        numbers = QHBoxLayout()
        self.figures = []
        for title in ("Beste Runde", "Gewertete Runden"):
            box, value = reading(title, 34)
            self.figures.append(value)
            numbers.addLayout(box)
            numbers.addSpacing(36)
        numbers.addStretch()
        facts.addLayout(numbers)
        facts.addSpacing(16)
        open_last = picture(QPushButton("Fahrt auswerten", objectName="primary"), "analyze", ON_YOU)
        open_last.clicked.connect(lambda: self.requested.emit(self.last.property("recording")))
        facts.addWidget(open_last, 0, Qt.AlignLeft)
        hero.addLayout(facts, 5)
        self.shape = TrackOutline(YOU, 4)
        self.shape.setMinimumSize(260, 280)
        hero.addWidget(self.shape, 4)
        root.addWidget(self.last)

        root.addSpacing(10)
        self.title = text("Davor", "kicker")
        root.addWidget(self.title)
        self.buttons = []
        for _ in range(EARLIER):
            row = Drive()
            row.clicked.connect(lambda _, r=row: self.requested.emit(r.record["path"]))
            root.addWidget(row)
            self.buttons.append(row)
        root.addStretch(3)
        self.populate([], None)

    def populate(self, records, names):
        """records as the catalogue lists them, the newest first."""
        drives = [r for r in records if r["kind"] == "IBT" and r["clean"] and not r["error"]][:EARLIER + 1]
        self.last.setVisible(bool(drives))
        self.title.setVisible(len(drives) > 1)
        for row, record in zip(self.buttons, drives[1:] + [None] * EARLIER):
            row.setVisible(record is not None)
            if record is not None:
                row.show_record(record, names)
        if drives:
            record = drives[0]
            track, layout = names.track(record["track"])
            self.last.setProperty("recording", record["path"])
            self.track.setText(track)
            self.about.setText("\n".join((" / ".join(part for part in (layout, names.car(record["car"])) if part),
                                          f"{MODES.get(record['mode'], record['mode'])}, {timestamp(record['date'])}")))
            self.figures[0].setText(clock(record["best"]))
            self.figures[1].setText(f"{record['clean']} von {record['total']}")
            self.shape.show_track(names.full(record["track"]))
