"""The circuit in the strategy tab, as the painter puts it into the window."""
import math
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication

from gui import strategy_tab


@pytest.fixture
def drawn(monkeypatch):
    app = QApplication.instance() or QApplication([])
    boxes = []

    class Painter(QPainter):
        def drawPath(self, path):
            boxes.append(self.combinedTransform().map(path).boundingRect())
            super().drawPath(path)

    monkeypatch.setattr(strategy_tab, 'QPainter', Painter)

    def draw(track, width, height):
        board = strategy_tab.Board()
        board.track = track
        board.resize(width, height)
        boxes.clear()
        board.grab()
        app.processEvents()
        return boxes[0]
    return draw


def oval(wide, high):
    """A circuit as the maps are stored: the longer side goes from 0 to 1, the other is in the middle."""
    turn = [i / 400 for i in range(400)]
    return [[t, .5 + wide/2 * math.cos(2*math.pi*t), .5 + high/2 * math.sin(2*math.pi*t)] for t in turn]


@pytest.mark.parametrize('wide, high', [(1, 1), (.58, 1), (1, .4)])
@pytest.mark.parametrize('width, height', [(1200, 650), (2000, 900), (900, 1000), (720, 394)])
def test_the_circuit_keeps_its_shape(drawn, wide, high, width, height):
    box = drawn(oval(wide, high), width, height)
    assert box.width() / box.height() == pytest.approx(wide / high, rel=.001)


def test_the_circuit_stays_in_its_field(drawn):
    box = drawn(oval(1, 1), 1200, 650)
    # Beside the edge of the panel and the text to the right of it, with room for the width of the line.
    assert box.left() > 367 and box.right() < 582 and box.top() > 426 and box.bottom() < 637
