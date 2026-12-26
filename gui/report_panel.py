"""The report above the charts: the corners that cost the most time to click on, and a sentence each on the rest."""
from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractButton, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from gui.style import HOVER, SELECTED, dec, icon, restyle, sized, text
from telemetry import race_report
from telemetry.race_report import Corner, Pass, Report
from telemetry.theme import PANEL

TOO_FEW = "Für einen Bericht braucht es drei gewertete Runden in vollem Tempo."
NO_CORNERS = "Ohne Wechsel zwischen Vollgas und Bremse lassen sich hier keine Kurven abgrenzen."
MEANING = ("Typischer Verlust je Runde gegen deine schnellste Durchfahrt, aus {} Runden. "
           "Ein Klick zeigt die Kurve im Diagramm.")
# The sentences on this one are about as long as they get.
CORNER = Corner(.4, .5, .28, 28, Pass(128, 128, 128, 172), Pass(100, 100, 122, 200), (.2, .2), 8)
SAMPLE = Report(28, 88.888, .28, [CORNER], .88)


class Sentence(QLabel):
    """Keeps the room the longest sentence needs. If it grew with its words, the charts below would have to be drawn again."""
    def __init__(self, longest):
        super().__init__(longest, objectName="summary")
        self.longest = longest
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignTop)

    def heightForWidth(self, width):
        self.ensurePolished()
        room = self.fontMetrics().boundingRect(QRect(0, 0, width, 9999), Qt.TextWordWrap, self.longest).height()
        return max(room, super().heightForWidth(width))


class CornerCard(QAbstractButton):
    """A corner to click on: its name, what it costs per lap, and what the fastest pass did differently."""
    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # all as wide as each other, whatever they say
        self.setMinimumWidth(170)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 11, 16, 12)
        root.setSpacing(4)
        head = QHBoxLayout()
        self.name = sized(text("", "heading"), 16)
        self.name.setWordWrap(True)
        head.addWidget(self.name, 1)
        self.loss = sized(text("", "figure"), 19)
        restyle(self.loss, "level", "bad")
        head.addWidget(self.loss, 0, Qt.AlignTop)
        root.addLayout(head)
        self.words = Sentence(race_report.corner_words(CORNER, "R28"))
        root.addWidget(self.words)
        root.addStretch()

    def tell(self, corner=None, name=" ", loss=" ", words=""):
        self.corner = corner
        self.name.setText(name)
        self.loss.setText(loss)
        self.words.setText(words)
        self.setAccessibleName(f"{name}: {loss} je Runde. {words}" if corner else "")

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(SELECTED if self.isDown() else HOVER if self.underMouse() or self.hasFocus() else PANEL))
            p.drawRoundedRect(self.rect(), 12, 12)


class ReportPanel(QWidget):
    chosen = Signal(float, float, str)  # a corner: from and to as shares of the lap, and its name

    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(text("Wo die Zeit liegt", "heading"))
        self.note = text("", "muted")
        self.note.setWordWrap(True)
        head.addWidget(self.note, 1)
        self.fold = QToolButton(objectName="quiet")
        self.fold.setStyleSheet("padding:3px")
        self.fold.clicked.connect(lambda: self.set_folded(not self.folded))
        head.addWidget(self.fold)
        root.addLayout(head)
        self.body = QWidget()
        root.addWidget(self.body)
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.cards = [CornerCard() for _ in range(race_report.CORNERS)]
        for card in self.cards:
            card.clicked.connect(lambda _, c=card: self.chosen.emit(c.corner.start, c.corner.end, c.name.text()))
            row.addWidget(card, 1)
        body.addLayout(row)
        rest = QGridLayout()
        rest.setHorizontalSpacing(14)
        rest.setVerticalSpacing(4)
        rest.setColumnStretch(1, 1)
        self.straights = Sentence(race_report.straight_words(SAMPLE))
        self.steady = Sentence(race_report.steady_words(SAMPLE, [.45]))
        for i, (title, words) in enumerate((("Geraden", self.straights), ("Konstanz", self.steady))):
            rest.addWidget(text(title, "kicker"), i, 0, Qt.AlignTop)
            rest.addWidget(words, i, 1)
        body.addLayout(rest)
        self.timer = QTimer(self, singleShot=True, interval=0)
        self.timer.timeout.connect(self.step)
        self.set_folded(False)
        self.clear()

    def set_folded(self, folded):
        """Folded away it leaves its room to the charts, on a small screen they need it."""
        self.folded = folded
        self.body.setVisible(not folded)
        self.fold.setIcon(icon("unfold" if folded else "fold"))
        self.fold.setToolTip("Bericht ausklappen" if folded else "Bericht einklappen")

    def clear(self, reason=""):
        """Nothing to tell, for this reason. Without one the panel is gone."""
        self.timer.stop()
        self.waiting, self.measured = [], {}
        self.note.setText(reason)
        self.body.hide()
        self.fold.hide()
        self.setVisible(bool(reason))

    def start(self, laps, times, names, zones):
        """Work out the report on {lap: ticks}. zones are the middles of the braking zones the chart numbers."""
        self.clear(TOO_FEW)
        if len(laps) < race_report.MIN_LAPS:
            return
        self.waiting, self.times, self.names, self.zones = list(laps.items()), times, names, zones
        self.note.setText(MEANING.format(len(laps)))
        for card in self.cards:
            card.tell()
            card.setEnabled(False)
            card.show()
        self.straights.setText("")
        self.steady.setText("")
        self.body.setVisible(not self.folded)
        self.fold.show()
        self.timer.start()

    def step(self):
        """One lap at a time: in between the window and the reader of the live data get their turn."""
        if self.waiting:
            lap, ticks = self.waiting.pop(0)
            self.measured[lap] = race_report.measure(ticks, self.times.get(lap))
            self.timer.start()
        else:
            self.tell(race_report.report(self.measured))

    def tell(self, result):
        if result is None or not result.corners:
            return self.clear(NO_CORNERS if result else TOO_FEW)
        self.measured = {}
        self.note.setText(MEANING.format(result.laps))
        corners = race_report.costly(result)
        for card, corner in zip(self.cards, corners):
            card.tell(corner, race_report.corner_name(corner, self.zones), dec(corner.loss, ".2f") + " s",
                      race_report.corner_words(corner, self.names[corner.lap]))
            card.setEnabled(True)
        for card in self.cards[len(corners):]:
            card.hide()
        self.straights.setText(race_report.straight_words(result))
        self.steady.setText(race_report.steady_words(result, self.zones))
