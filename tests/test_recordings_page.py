"""The recordings page with a made-up drive: readable names, and every part of it can be drawn."""
import os
import sys

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from gui import garage_tab
from telemetry.garage import connect
from tests.test_catalogue_import import wait
from tests.test_own_times import catalogue, lap, recording

app = QApplication.instance() or QApplication([])


@pytest.fixture
def tab(tmp_path, catalogue, monkeypatch):
    errors = []  # Qt only reports exceptions from painting and slots, it does not pass them on
    monkeypatch.setattr(sys, 'excepthook', lambda kind, error, trace: errors.append(repr(error)))
    recording(tmp_path, '2026-12-22 10-00-00', 'Race', [lap(20.5), lap(20.0), lap(19.0, incident=True)], event=1)
    recording(tmp_path, '2026-12-23 11-00-00', 'Practice', [lap(20.2), lap(20.4)], event=2)
    catalogue()
    tab = garage_tab.GarageTab(tmp_path / 'logs', tmp_path / 'catalogue.sqlite3', tmp_path, auto=False)
    tab.resize(1300, 850)
    tab.show()
    yield tab
    tab.close()
    tab.shutdown()
    assert errors == []


def listed(tab):
    return [tab.list.item(i, 0).data(Qt.UserRole) for i in range(tab.list.rowCount())]


def test_drives_are_listed_and_found_by_their_readable_names(tab):
    race = ('Algarve', '0:20,002', 'Rennen · Super Formula Lights 324', '22.12.26, 10:00')
    practice = ('Algarve', '0:20,202', 'Training · Super Formula Lights 324', '23.12.26, 11:00')
    assert listed(tab) == [practice, race]
    assert tab.title.text() == 'Algarve   /   Grand Prix   /   Super Formula Lights 324'
    for words, found in (('rennen lights', [race]), ('grand prix training', [practice]), ('monza', [])):
        tab.query.setText(words)
        tab.filter()  # the field waits for the next key first
        assert listed(tab) == found


def test_a_catalogue_from_before_the_names_gets_them(tab):
    db = connect(tab.dbfile)
    with db:
        db.execute('DELETE FROM names')
    db.close()
    tab.reload()
    assert listed(tab)[0][0] == 'Algarve Gp'
    told = []
    tab.reloaded.connect(lambda: told.append(tab.names.track('algarve gp')[0]))  # the start page
    tab.start()
    wait(lambda: tab.worker is None)
    assert listed(tab)[0][0] == 'Algarve' and told == ['Algarve']


def test_every_part_of_the_page_can_be_drawn(tab):
    tab.pin_a()
    tab.list.setCurrentCell(1, 0)
    assert tab.laps.item(1, 9).text() == 'Beste Runde' and tab.laps.item(2, 9).text().startswith('Incident')
    for i in range(tab.tabs.count()):
        tab.tabs.setCurrentIndex(i)
        assert not tab.grab().isNull(), tab.tabs.tabText(i)
    assert '●' in tab.chart.info.text()  # two laps on top of each other are told apart by their colours
    for kind in range(tab.kind.count()):
        tab.kind.setCurrentIndex(kind)
        tab.grab()
