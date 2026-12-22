"""The tab with the lap times of the five driver levels, fed with made-up races."""
import os
import re
import sys
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from PySide6.QtCore import QEventLoop, QPoint, QProcess, Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget, QWidget

import stufenzeiten as sz
from gui import splits_tab
from gui.style import Shell
from tests.test_stufenzeiten import ergebnis

FIVE = (100.0, 101.0, 102.0, 103.0, 104.0)


@pytest.fixture(autouse=True)
def app(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(sz, 'MIN_FAHRER', 1)
    errors = []  # Qt only reports exceptions from painting and slots, it does not pass them on
    monkeypatch.setattr(sys, 'excepthook', lambda kind, error, trace: errors.append(repr(error)))
    yield app
    assert errors == []


def wait(tab):
    for _ in range(1500):
        if tab.process is None:
            return
        loop = QEventLoop()
        QTimer.singleShot(20, loop.quit)
        loop.exec()
    raise AssertionError('still reading')


@pytest.fixture
def opened(app):
    tabs = []

    def open_tab(folder):
        tab = splits_tab.SplitsTab(folder)
        tabs.append(tab)
        tab.resize(1450, 850)
        tab.show()
        wait(tab)
        tab.grab()
        return tab
    yield open_tab
    for tab in tabs:
        tab.shutdown()
        tab.close()


def rows(tab):
    return [[tab.overview.index(i, j).data() for j in range(2, tab.overview.columnCount())] for i in range(tab.overview.rowCount())]


def click(header, section):
    QTest.mouseClick(header.viewport(), Qt.LeftButton, pos=QPoint(header.sectionViewportPosition(section) + 20, 20))


def tracks(tab):
    return [row['kombi'][1] for row in tab.overview.rows]


def test_new_races_appear_and_nothing_is_read_twice(opened, tmp_path):
    ergebnis(tmp_path, 1, zeiten=FIVE)
    tab = opened(tmp_path)
    assert rows(tab) == [['—', '1:42,000', '—', '—', '—', '1']]
    assert tab.status.text().startswith('1 trockene Rennen')
    tab.look()  # the first run made a folder of its own, so there is one more look
    wait(tab)
    tab.look()
    assert tab.process is None
    ergebnis(tmp_path, 2, zeiten=(103.0,) * 5, ir=6000)
    tab.look()
    wait(tab)
    assert rows(tab) == [['—', '1:42,000', '—', '—', '1:43,000', '2']]


def test_an_empty_or_missing_folder_is_no_error(opened, tmp_path):
    for folder in (tmp_path, tmp_path / 'missing'):
        tab = opened(folder)
        assert rows(tab) == [] and tab.status.text().startswith('Noch keine Rennen')


def test_a_failed_run_is_shown_and_tried_again(opened, tmp_path):
    ergebnis(tmp_path, 1)
    (tmp_path / '_stufen').write_text('a file where the folder should be')
    tab = opened(tmp_path)
    assert tab.status.text().startswith('Einlesen fehlgeschlagen') and tab.refresh.isEnabled()
    os.remove(tmp_path / '_stufen')
    tab.look()
    wait(tab)
    assert len(rows(tab)) == 1 and tab.status.text().startswith('1 trockene Rennen')


def test_the_reader_stops_with_the_app_and_rests_while_hidden(opened, tmp_path):
    tab = opened(tmp_path)
    assert tab.watch.isActive()
    tab.hide()
    assert not tab.watch.isActive()
    tab.start()
    process = tab.process
    tab.shutdown()
    assert tab.process is None and process.state() == QProcess.NotRunning


def test_times_are_sorted_by_length_not_by_spelling(opened, tmp_path):
    for sub, (track, time) in enumerate({'Lang': 605.0, 'Kurz': 59.9, 'Mittel': 100.0, 'Fast lang': 599.0}.items(), 1):
        ergebnis(tmp_path, sub, strecke=track, zeiten=(time,) * 5)
    tab = opened(tmp_path)
    assert tracks(tab) == ['Fast lang', 'Kurz', 'Lang', 'Mittel']
    click(tab.list.horizontalHeader(), 3)
    assert tracks(tab) == ['Kurz', 'Mittel', 'Fast lang', 'Lang']


def test_sorting_starts_at_the_top_and_leaves_gaps_at_the_end(opened, tmp_path):
    for sub in range(1, 41):
        ergebnis(tmp_path, sub, strecke=f'Strecke {sub:02}', zeiten=(100.0 + sub,) * 5, ir=1500 if sub > 3 else 6000)
    tab = opened(tmp_path)
    tab.list.selectRow(30)
    assert tab.title.text().startswith('GT3   /   Strecke 31')
    for first in 'Strecke 04', 'Strecke 40':  # the second click turns the order around
        click(tab.list.horizontalHeader(), 3)
        assert tab.list.rowAt(0) == 0 and tracks(tab)[0] == first
        assert sorted(tracks(tab)[-3:]) == ['Strecke 01', 'Strecke 02', 'Strecke 03']
        assert tab.overview.rows[tab.list.currentIndex().row()]['kombi'][1] == 'Strecke 31'


def test_a_refresh_keeps_selection_and_place(opened, tmp_path):
    for sub in range(1, 41):
        ergebnis(tmp_path, sub, strecke=f'Strecke {sub:02}')
    tab = opened(tmp_path)
    tab.list.selectRow(4)
    tab.list.verticalScrollBar().setValue(20)
    ergebnis(tmp_path, 99, strecke='Neu, ganz oben')
    tab.look()
    wait(tab)
    assert len(rows(tab)) == 41 and tab.current[1] == 'Strecke 05'
    assert tracks(tab)[tab.list.rowAt(0)] == 'Strecke 21'


def test_clearing_the_search_shows_the_selected_row(opened, tmp_path):
    for sub in range(1, 61):
        ergebnis(tmp_path, sub, strecke=f'Strecke {sub:02}')
    tab = opened(tmp_path)
    tab.query.setText('strecke 45')
    assert tracks(tab) == ['Strecke 45']
    tab.query.clear()
    row = tab.list.visualRect(tab.list.currentIndex())
    assert tab.current[1] == 'Strecke 45' and tab.list.viewport().rect().contains(row)


def test_seasons_side_by_side_and_together(opened, tmp_path):
    ergebnis(tmp_path, 1, zeiten=(100.0,) * 5)
    ergebnis(tmp_path, 2, zeiten=(103.0,) * 5, saison=(2026, 3))
    tab = opened(tmp_path)
    assert rows(tab)[0][1] == '1:40,000' and tab.about.text().startswith('Saison 2027 S1')
    assert [(tab.seasons.item(i, 0).text(), tab.seasons.item(i, 2).text()) for i in range(3)] == [
        ('2027 S1', '1:40,000'), ('2026 S3', '1:43,000'), ('alle Saisons', '1:41,500')]
    tab.pick_season(1, 0)
    assert tab.about.text().startswith('Saison 2026 S3') and tab.numbers.item(1, 2).text() == '1:43,000'
    tab.period.setCurrentIndex(tab.period.findData(sz.ALLE))
    assert rows(tab)[0][1] == '1:41,500' and tab.about.text().startswith('Alle Saisons')
    tab.period.setCurrentIndex(tab.period.findData('2026 S3'))
    assert rows(tab)[0][1] == '1:43,000'


def test_kind_of_time_and_top_five(opened, tmp_path):
    ergebnis(tmp_path, 1, zeiten=[100.0 + i for i in range(8)])
    tab = opened(tmp_path)
    assert rows(tab)[0][1] == '1:43,500'
    tab.who.setCurrentIndex(1)
    assert rows(tab)[0][1] == '1:42,000' and tab.chart.picked[1]['source'] == '1 Split'
    tab.kind.setCurrentIndex(0)  # the made-up qualifying laps are half a second faster
    assert rows(tab)[0][1] == '1:41,500'


def test_filter_by_class_and_words(opened, tmp_path):
    ergebnis(tmp_path, 1)
    ergebnis(tmp_path, 2, klasse=(74, 'Global Mazda MX-5 Cup'))
    tab = opened(tmp_path)
    for query, found in (('ferrari MONZA', ['GT3']), ('mx-5', ['Global Mazda MX-5 Cup']), ('spa', [])):
        tab.query.setText(query)
        assert [row['kombi'][0] for row in tab.overview.rows] == found
        tab.grab()
    assert tab.title.text() == 'Keine Kombination gefunden'
    tab.query.clear()
    tab.group.setCurrentIndex(tab.group.findData('GT3'))
    assert len(rows(tab)) == 1 and tab.title.text().startswith('GT3')


@pytest.mark.parametrize('drivers, text', [(0, '—'), (1, '1:40,000*'), (4, '1:41,500*'), (5, '1:42,000')])
def test_few_drivers_are_marked_and_drawn(app, monkeypatch, drivers, text):
    # The offscreen platform brings no fonts of its own.
    fonts = all(QFontDatabase.addApplicationFont(f'C:/Windows/Fonts/{name}.ttf') >= 0 for name in ('segoeui', 'seguisb'))
    written = []

    class Painter(splits_tab.QPainter):
        def drawText(self, box, flags, line):
            written.append(line)
            assert not fonts or self.fontMetrics().horizontalAdvance(line) <= box.width(), line
            super().drawText(box, flags, line)
    monkeypatch.setattr(splits_tab, 'QPainter', Painter)
    field = [dict(id=i, ir=6000 if i < drivers else 1500, platz=9, quali=None, beste=100.0 + i % 5, pace=None)
             for i in range(drivers + 9)]
    levels = sz.stufen([field])
    chart = splits_tab.LevelChart()
    chart.resize(560, chart.height())
    chart.show_levels(levels, 'beste', [dict(level['beste'], source='x') for level in levels])
    chart.grab()
    assert text in written and [chart.describe(row) for row in range(5)]
    written.clear()
    chart.show_levels(levels, 'quali', [dict(level['quali'], source='x') for level in levels])
    chart.grab()
    assert written == ['Für diese Auswahl gibt es keine Zeiten.']


def test_the_app_knows_an_icon_for_every_tab(app):
    source = (Path(__file__).parents[1] / 'app.py').read_text(encoding='utf-8')
    names = re.findall(r'addTab\(self\.\w+, "(.+?)"\)', source)
    assert 'Splitzeiten' in names
    window, tabs = QMainWindow(), QTabWidget()
    for name in names:
        tabs.addTab(QWidget(), name)
    assert len(Shell(window, tabs, offline=True).nav) == len(names)
