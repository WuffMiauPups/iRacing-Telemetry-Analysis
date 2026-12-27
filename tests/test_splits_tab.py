"""The tab with the lap times of the five driver levels, fed with made-up races."""
import json
import os
import re
import sys
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QPointF, QProcess, Qt, QTimer, Signal
from PySide6.QtGui import QFontDatabase, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget, QWidget

import stufenzeiten as sz
from gui import splits_tab
from gui.style import Shell
from telemetry.garage import connect
from telemetry.names import Names
from telemetry.theme import MUTED, YOU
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

    def open_tab(folder, garage=None):
        tab = splits_tab.SplitsTab(folder)
        tabs.append(tab)
        if garage:
            tab.bind_catalogue(garage)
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
    return [[tab.overview.index(i, j).data() for j in range(3, tab.overview.columnCount())] for i in range(tab.overview.rowCount())]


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
    click(tab.list.horizontalHeader(), 4)
    assert tracks(tab) == ['Kurz', 'Mittel', 'Fast lang', 'Lang']


def test_sorting_starts_at_the_top_and_leaves_gaps_at_the_end(opened, tmp_path):
    for sub in range(1, 41):
        ergebnis(tmp_path, sub, strecke=f'Strecke {sub:02}', zeiten=(100.0 + sub,) * 5, ir=1500 if sub > 3 else 6000)
    tab = opened(tmp_path)
    tab.list.selectRow(30)
    assert tab.title.text().startswith('GT3   /   Strecke 31')
    for first in 'Strecke 04', 'Strecke 40':  # the second click turns the order around
        click(tab.list.horizontalHeader(), 4)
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
    assert [(tab.seasons.item(i, 0).text(), tab.seasons.item(i, 3).text()) for i in range(3)] == [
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


@pytest.fixture
def written(app, monkeypatch):
    """All a chart writes. None of it may be wider than its place."""
    # The offscreen platform brings no fonts of its own.
    fonts = all(QFontDatabase.addApplicationFont(f'C:/Windows/Fonts/{name}.ttf') >= 0 for name in ('segoeui', 'seguisb'))
    lines = []

    class Painter(splits_tab.QPainter):
        def drawText(self, box, flags, line):
            lines.append(line)
            assert not fonts or self.fontMetrics().horizontalAdvance(line) <= box.width(), line
            super().drawText(box, flags, line)
    monkeypatch.setattr(splits_tab, 'QPainter', Painter)
    return lines


@pytest.mark.parametrize('drivers, text', [(0, '—'), (1, '1:40,000*'), (4, '1:41,500*'), (5, '1:42,000')])
def test_few_drivers_are_marked_and_drawn(written, drivers, text):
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


class Garage(QObject):
    """A catalogue of recordings with the driver's own laps in it."""
    index_ready = Signal()

    def __init__(self, folder):
        super().__init__()
        self.db = connect(folder / 'catalogue.sqlite3')
        self.names = Names(self.db)

    def drive(self, date, kind, *laps, car=163, track=525, warm=30):
        path = f'{date} {kind} {car} {track}'
        with self.db:
            self.db.execute("INSERT INTO files (path, stamp, kind, date, track, error) VALUES (?,'1','IBT',?,'ring','')",
                            (path, f'{date} 10-00-00'))
            self.db.execute("INSERT INTO own_laps VALUES (?,'1',?,?,?,?)",
                            (path, car, track, path, json.dumps([[0, kind, time, 1] for time in laps])))
            self.db.execute("INSERT INTO own_heat VALUES (?,'1',?)", (path, json.dumps([warm] * len(laps))))


@pytest.fixture
def garage(tmp_path):
    garage = Garage(tmp_path)
    yield garage
    garage.db.close()


OWN = dict(nummern=(525, 163))
LEVELS = [dict(zeit=t, n=n) for t, n in ((105.0, 9), (103.0, 9), (102.0, 9), (101.0, 2), (100.0, 9))]


@pytest.mark.parametrize('time, level, text', [
    (106.0, None, '1,000 s bis Anfänger'), (105.0, 0, 'Niveau Anfänger\n2,000 s bis Average'),
    (102.5, 1, 'Niveau Average\n0,500 s bis Fortgeschritten'),
    # Two drivers are too few to say what Elite is, so the way leads to Alien.
    (100.5, 2, 'Niveau Fortgeschritten\n0,500 s bis Alien'), (99.0, 4, 'schneller als ein typischer Alien')])
def test_where_the_own_time_stands(time, level, text):
    assert splits_tab.standing(time, LEVELS)[0] == level and splits_tab.verdict(time, LEVELS) == text


def test_without_levels_nothing_is_said():
    assert splits_tab.verdict(100.0, [dict(zeit=None, n=0)] * 5) == ''


def tiles(tab):
    return [[part.text() for part in tile] for tile in tab.own.tiles]


def test_the_own_times_stand_beside_the_levels(opened, tmp_path, garage):
    ergebnis(tmp_path, 1, zeiten=FIVE, **OWN)
    ergebnis(tmp_path, 2, zeiten=(98.0,) * 5, ir=6000, **OWN)
    garage.drive('2026-12-22', 'race', 101.0, 101.5, 102.5)
    garage.drive('2026-12-23', 'quali', 101.25)
    garage.drive('2026-12-24', 'other', 100.5)
    garage.drive('2026-12-24', 'race', 90.0, car=1)  # neither this car nor this track
    garage.drive('2026-12-24', 'race', 90.0, track=1)
    tab = opened(tmp_path, garage)
    row, = tab.overview.rows
    cell = tab.overview.index(0, splits_tab.OWN)
    # A typical Average takes 102 s, an Alien 98 s.
    assert (cell.data(), row['level']) == ('1:41,000', 1) and cell.data(Qt.ForegroundRole).name() == YOU
    assert 'Orange hinterlegt' in tab.found.text() and 'Grau' not in tab.found.text()
    assert tab.chart.own['zeit'] == 101.0
    assert tiles(tab) == [['1:40,500', 'Training, 24.12.26', ''],
                          ['1:41,250', '1 Quali, 2027 S1', 'Niveau Average\n3,750 s bis Alien'],
                          ['1:41,500', '1 Rennen, 2027 S1', '']]  # no lap charts, so no pace of others
    numbers = [tab.numbers.item(5, i).text() for i in range(5)]
    assert numbers == ['Du', '1:41,250', '1:41,000', '1:41,500', '—'] and tab.seasons.item(0, 1).text() == '1:41,000'
    assert [chart for chart in tab.chart.describe(1).splitlines() if 'Du bist' in chart] == [
        'Du bist 1,000 s schneller als typisch']
    tab.grab()


def test_a_time_of_another_season_is_shown_but_not_as_this_one(opened, tmp_path, garage):
    ergebnis(tmp_path, 1, zeiten=FIVE, **OWN)
    ergebnis(tmp_path, 2, zeiten=FIVE, saison=(2026, 4), tag='2026-09-20', **OWN)
    garage.drive('2026-10-01', 'race', 101.0)
    tab = opened(tmp_path, garage)
    cell = tab.overview.index(0, splits_tab.OWN)
    assert cell.data() == '1:41,000' and cell.data(Qt.ForegroundRole).name() == MUTED
    assert cell.data(Qt.ToolTipRole) == '1 Rennen, alle Saisons' and 'Grau: aus einer anderen Saison' in tab.found.text()
    assert [tab.seasons.item(i, 1).text() for i in range(3)] == ['—', '1:41,000', '1:41,000']
    tab.pick_season(1, 0)
    assert tab.about.text().startswith('Saison 2026 S4') and tab.chart.own['here']
    # Long before the first results: it belongs to no season, but counts for all together.
    garage.drive('2025-01-01', 'race', 100.0)
    garage.index_ready.emit()
    assert tab.mine[tab.current][sz.ALLE]['rekord']['zeit'] == 100.0
    assert tab.mine[tab.current]['2026 S4']['rekord']['zeit'] == 101.0


def test_only_tracks_with_an_own_time(opened, tmp_path, garage):
    ergebnis(tmp_path, 1, **OWN)
    ergebnis(tmp_path, 2, strecke='Spa', nummern=(14, 163))
    garage.drive('2026-12-22', 'race', 100.0)
    tab = opened(tmp_path, garage)
    assert tracks(tab) == ['Monza', 'Spa'] and not tab.own.isHidden()
    tab.list.selectRow(1)
    assert tab.own.isHidden() and tab.chart.own is None and tab.numbers.rowCount() == 5
    tab.driven.setChecked(True)
    assert tracks(tab) == ['Monza']


def test_new_own_times_wait_until_the_tab_is_open(opened, tmp_path, garage):
    ergebnis(tmp_path, 1, **OWN)
    tab = opened(tmp_path, garage)
    assert tab.mine == {} and tab.overview.index(0, splits_tab.OWN).data() == '—'
    tab.hide()
    garage.drive('2026-12-22', 'race', 100.0)
    garage.index_ready.emit()
    assert tab.mine == {}
    tab.show()
    assert tab.overview.index(0, splits_tab.OWN).data() == '1:40,000'


def test_the_way_there_takes_three_days(opened, tmp_path, garage):
    ergebnis(tmp_path, 1, zeiten=FIVE, tag='2026-12-15', **OWN)
    ergebnis(tmp_path, 2, strecke='Spa', nummern=(14, 163))
    garage.drive('2026-12-17', 'race', 103.0, 103.5, 104.0)
    garage.drive('2026-12-18', 'race', 102.0, 102.5, 103.0)
    garage.drive('2026-12-19', 'race', 99.0, 99.0)  # two laps are no day on track
    tab = opened(tmp_path, garage)
    card = tab.development
    assert card.isHidden()
    garage.drive('2026-12-20', 'other', 101.4, 101.0, 101.8)
    garage.index_ready.emit()
    assert card.isVisible() and [d['date'][8:] for d in card.chart.days] == ['17', '18', '20']
    # A typical Average takes 102 s, of the other levels there are no drivers.
    assert (card.what.text(), card.headline.text(), card.more.text()) == (
        'Beste Rennrunde je Fahrtag', 'Seit dem 17.12.26 2,0 s schneller', 'Niveau damals unter Average, zuletzt Average')
    tab.kind.setCurrentIndex(2)
    assert [d['zeit'] for d in card.chart.days] == [103.5, 102.5, 101.4]
    assert card.headline.text() == 'Seit dem 17.12.26 2,1 s schneller' and card.more.isHidden()  # no pace of others
    tab.kind.setCurrentIndex(0)  # only the training could stand in for a qualifying
    assert card.isHidden()
    tab.kind.setCurrentIndex(1)
    tab.list.selectRow(1)
    assert tab.title.text().startswith('GT3   /   Spa') and card.isHidden()
    tab.list.selectRow(0)
    assert card.isVisible()
    tab.query.setText('nirgends')
    assert card.isHidden()


def test_a_way_of_nothing_but_training_is_called_that(opened, tmp_path, garage):
    ergebnis(tmp_path, 1, zeiten=FIVE, tag='2026-12-15', **OWN)
    for number in range(3):
        garage.drive(f'2026-12-2{number}', 'other', 103.0, 102.0, 101.0)
    tab = opened(tmp_path, garage)
    assert tab.development.what.text() == 'Training je Fahrtag'
    assert tab.development.headline.text() == 'Seit dem 20.12.26 gleich schnell'


def drove(zeit, warm=25.0, date='2026-12-20', season='2027 S1', kind='race', foreign=False, levels=LEVELS):
    return dict(date=date, season=season, kind=kind, n=9, zeit=zeit, warm=warm, foreign=foreign, levels=levels)


@pytest.mark.parametrize('first, last, headline, more', [
    (drove(106.0), drove(101.4), '4,6 s schneller', 'Niveau damals unter Anfänger, zuletzt Fortgeschritten'),
    (drove(102.52), drove(102.48), 'gleich schnell', 'Niveau damals und zuletzt Average'),
    (drove(102.5), drove(103.5), '1,0 s langsamer', 'Niveau damals Average, zuletzt Anfänger'),
    # The heat of a track is not the driver's fault, nor is a cool one their merit.
    (drove(102.5, 22.4), drove(103.5, 55.0), '1,0 s langsamer, aber auf heißerer Strecke',
     'Niveau damals Average   ·   Strecke damals 22 °C, zuletzt 55 °C'),
    (drove(103.5, 40.0), drove(102.5, 25.0), '1,0 s schneller',
     'Niveau damals Anfänger, zuletzt Average   ·   Strecke damals 40 °C, zuletzt 25 °C'),
    (drove(102.5, None), drove(103.5, 55.0), '1,0 s langsamer', 'Niveau damals Average, zuletzt Anfänger'),
    # A season without results of others has no levels to reach.
    (drove(103.5, foreign=True), drove(102.5), '1,0 s schneller', 'Niveau zuletzt Average'),
    (drove(103.5, foreign=True), drove(102.5, foreign=True), '1,0 s schneller', ''),
    (drove(103.5), drove(102.5, levels=[dict(zeit=None, n=0)] * 5), '1,0 s schneller', 'Niveau damals Anfänger')])
def test_the_way_there_in_words(first, last, headline, more):
    assert splits_tab.in_words([first, drove(90.0), last]) == (f'Seit dem 20.12.26 {headline}', more)


def test_a_day_is_held_against_the_levels_of_its_season(monkeypatch):
    monkeypatch.setattr(sz, 'MIN_FAHRER', 60)
    season = lambda von, zeit, fahrer=99: dict(fahrer=fahrer, von=von, stufen=[dict(beste=dict(zeit=zeit, n=9))] * 5)
    saisons = {sz.ALLE: season('2026-01-06', 1.0), '2027 S1': season('2026-12-15', 4.0),
               '2026 S3': season('2026-07-01', 3.0, fahrer=20), '2026 S2': season('2026-04-07', 2.0)}
    days = [dict(date=date, season=name) for date, name in (
        ('2025-12-01', None), ('2026-04-20', '2026 S2'), ('2026-07-02', '2026 S3'), ('2026-11-02', '2026 S4'),
        ('2026-12-20', '2027 S1'))]
    assert [(d['levels'][0]['zeit'], d['foreign']) for d in splits_tab.compared(days, 'beste', saisons)] == [
        (2.0, True), (2.0, False), (2.0, True), (4.0, True), (4.0, False)]


def chart_of(days, width, kind='beste'):
    chart = splits_tab.DayChart()
    chart.resize(width, chart.heightForWidth(width))
    chart.show_days(days, kind)
    return chart


@pytest.mark.parametrize('width', [380, 566, 1400])
@pytest.mark.parametrize('seasons, each', [(1, 3), (3, 5), (12, 2), (2, 60)])
def test_every_season_has_a_field_of_its_own(written, width, seasons, each):
    names = [f'{2026 + number // 4} S{number % 4 + 1}' for number in range(seasons)]
    days = [drove(100.0 + number % 3, date=f'{name[:4]}-{int(name[-1]) * 3:02}-{number % 28 + 1:02}', season=name)
            for name in names for number in range(each)]
    chart = chart_of(days, width)
    fields = chart.fields()
    assert [name for name, *_ in fields] == names and [day for _, days, *_ in fields for day in days] == chart.days
    edges = [edge for *_, left, right in fields for edge in (left, right)]
    assert edges == sorted(edges) and (edges[0], round(edges[-1])) == (chart.LEFT, width - chart.RIGHT)
    for _, days, places, left, right in fields:
        assert len(places) == each and [left, *places, right] == sorted([left, *places, right])
    chart.grab()
    assert [line for line in written if line[-2:-1] == 'S'][:seasons] in (names, [name[-2:] for name in names])


def test_what_the_chart_of_the_way_there_says(written):
    days = [drove(104.0, 41.0, '2026-04-30', '2026 S2', 'other', True), drove(102.5, 24.0, '2026-12-02', '2026 S4'),
            drove(102.75, None, '2026-12-05', '2026 S4', 'other'), drove(101.5, 21.0, '2027-01-07', None)]
    chart = chart_of(days, 566)
    chart.grab()
    for line in ('2026 S2', '2026 S4', '2027', '1:44,000', '1:41,500', '30', '2', '5', '7', 'Apr', 'Dez', 'Jan', '41°', '24°',
                 '21°', 'Rennen', 'nur Training', 'typischer Fahrer', 'aus anderer Saison', 'Anfänger', 'Alien'):
        assert line in written, line
    # Two drivers are no typical Elite. Only the first time and the last are written out.
    assert 'Elite' not in written and not {'1:42,500', '1:42,750'} & set(written)
    written.clear()
    chart.show_days([dict(day, kind='race', foreign=False, warm=None) for day in days], 'beste')
    chart.grab()
    assert not {'nur Training', 'aus anderer Saison', 'Strecke'} & set(written)


def move(chart, x):
    """Not by way of the platform, which gives the mouse to any window an earlier test has left on top."""
    place = QPointF(x, 80)
    QApplication.sendEvent(chart, QMouseEvent(QEvent.MouseMove, place, chart.mapToGlobal(place), Qt.NoButton,
                                              Qt.NoButton, Qt.NoModifier))


def test_the_mouse_tells_about_a_day(app):
    chart = chart_of([drove(104.0, 41.0, '2026-04-30', '2026 S2', 'other', True), drove(102.5, 24.0), drove(101.5, None)],
                     566, 'pace')
    middle = chart.fields()[1][2][0]
    move(chart, middle + 5)
    assert chart.hasMouseTracking() and chart.hover == 1 and not chart.grab().isNull()
    assert [chart.describe(number) for number in range(3)] == [
        '30.04.26, Training, 9 Runden\n1:44,000  Median der Trainingsrunden\nNiveau Anfänger\n1,000 s bis Average\n'
        'Stufen aus einer anderen Saison\nStrecke 41 °C',
        '20.12.26, Rennen, 9 Runden\n1:42,500  Median der Rennrunden\nNiveau Average\n0,500 s bis Fortgeschritten\nStrecke 24 °C',
        '20.12.26, Rennen, 9 Runden\n1:41,500  Median der Rennrunden\nNiveau Fortgeschritten\n1,500 s bis Alien']
    move(chart, 5)  # beside the days
    assert chart.hover is None
    move(chart, middle)
    assert chart.hover == 1
    QApplication.sendEvent(chart, QEvent(QEvent.Leave))
    assert chart.hover is None


def test_names_move_apart_only_where_they_have_to():
    assert splits_tab.apart([10, 40, 80], 15) == [10, 40, 80] and splits_tab.apart([], 15) == []
    places = splits_tab.apart([10, 12, 13, 60], 15)
    assert all(b - a >= 14.9 for a, b in zip(places, places[1:])) and places[3] == 60
    assert sum(places[:3]) == pytest.approx(35)


def test_a_wide_chart_is_higher_and_the_card_makes_room_for_it(opened, tmp_path, garage):
    ergebnis(tmp_path, 1, zeiten=FIVE, **OWN)
    for number in range(3):
        garage.drive(f'2026-12-2{number}', 'race', 103.0, 102.0, 101.0)
    tab = opened(tmp_path, garage)
    heights = []
    for width in (1300, 2400):
        tab.resize(width, 1400)
        QApplication.processEvents()
        chart = tab.development.chart
        assert chart.height() == chart.heightForWidth(chart.width())
        heights.append(chart.height())
    assert heights[0] < heights[1]
