"""The start page with the last drives, and the outlines of the tracks."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from PySide6.QtWidgets import QApplication, QPushButton

from gui import track_outline
from gui.standby import Standby
from telemetry.names import Names

app = QApplication.instance() or QApplication([])


def record(path, **change):
    return dict(dict(path=path, kind='IBT', error='', car='sfl', track='monza', mode='Race', date='2026-12-26 18-58-00',
                     best=95.914, clean=12, total=13), **change)


@pytest.fixture
def page():
    page = Standby()
    page.resize(1300, 900)
    page.show()
    yield page
    page.close()


def rows(page):
    return [row.record['path'] for row in page.buttons if not row.isHidden()]


def test_the_last_drive_and_the_ones_before_it(page):
    page.populate([record('no lap', clean=0), record('own', kind='CSV'), record('broken', error='x'),
                   record('last'), *(record(f'{i}', best=90.0 + i, mode='Offline Testing') for i in range(7))], Names())
    assert page.track.text() == 'Monza' and page.about.text() == 'sfl\nRennen, 26.12.26, 18:58'
    assert [value.text() for value in page.figures] == ['1:35,914', '12 von 13']
    assert rows(page) == ['0', '1', '2', '3', '4']
    assert page.buttons[1].lines[3:] == ('Testfahrt', '26.12.26, 18:58', '1:31,000')
    page.grab()


def test_a_click_opens_the_drive(page):
    page.populate([record('last'), record('before')], Names())
    asked = []
    page.requested.connect(asked.append)
    page.findChild(QPushButton, 'primary').click()
    page.buttons[0].click()
    assert asked == ['last', 'before']


def test_without_a_drive_only_the_greeting(page):
    page.populate([record('last')], Names())
    assert page.last.isVisible() and page.title.isHidden() and rows(page) == []
    page.populate([], Names())
    assert page.last.isHidden() and rows(page) == []
    page.grab()


def test_an_outline_is_found_with_and_without_accents(monkeypatch):
    square = [(0, 0, 0), (.25, 1, 0), (.5, 1, 1), (.75, 0, 1)]
    monkeypatch.setattr(track_outline, 'SHAPES', {})
    monkeypatch.setattr(track_outline, 'load_track', {'Autodromo - GP': square, 'Nürburgring': square}.get)
    assert track_outline.outline('Autódromo - GP').boundingRect().getRect() == (0, 0, 1, 1)
    assert track_outline.outline('Nürburgring') is not None
    assert track_outline.outline('Suzuka') is None and track_outline.outline(None) is None
