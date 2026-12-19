"""The Live tab shows every decimal number with a comma; lap times stay m:ss.mmm."""
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.test_fuel_advice import fed
from tests.test_fuel_replay import recording

TAGS = re.compile(r'<[^>]*>')
LAP_TIME = re.compile(r'\d+:\d\d\.\d{3}')
POINT = re.compile(r'\d\.\d')


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def store(tmp_path):
    from PySide6.QtCore import QSettings
    return lambda: QSettings(str(tmp_path / 'engineer.ini'), QSettings.IniFormat)


def entry(label, number, last, best, sectors):
    return dict(label=label, car_number=number, driver_name='Name', last_lap=last, best_lap=best, sectors=sectors)


def snapshot(plan):
    return dict(
        connected=True, on_track=True, session_type='Race', session_info={'track_name': 'Ring'},
        track_pb={'best_time': 92.345, 'date': datetime.now() - timedelta(days=3)},
        sector_delta={'sector_idx': 1, 'time': 31.456, 'delta': -0.123, 'is_new_best': False},
        sector_bests=[30.126, 31.456, None],
        drive=dict(gear=4, position=3, speed=50, fuel=19.43, throttle=.83, brake=.36, lap=6),
        qual_data=dict(best_lap=92.345, last_lap=93.5, delta=0.321, sectors_last=[30.126, 31.456, 32.5]),
        timing_data=dict(
            ahead=entry('VOR', 7, 91.234, 90.876, [30.014, 31.02, 29.87]),
            player=entry('ICH', 3, 92.5, 92.345, [30.5, 31.5, 30.1]),
            behind=entry('HINTEN', 9, 93.111, 92.9, [30.7, 31.9, 30.5]),
            catch_ahead=dict(gap=1.234, per_lap_delta=0.456, gaining=True, laps_to_catch=3.2),
            catch_behind=dict(gap=2.346, per_lap_delta=0.123, gaining=True, laps_to_catch=7.7)),
        car_status=dict(rpm=7432, oil_temp=104.6, water_temp=88.2, voltage=13.84, rpm_redline=8500),
        track_outline=[(.1, .1), (.9, .1), (.9, .9), (.1, .9)], map_status='Map aktiv [x] (120 Punkte)',
        cars=[dict(x=.2, y=.1, is_player=True, car_number=3, position=3),
              dict(x=.5, y=.9, car_number=12, position=1)],
        fuel_plan=plan)


@pytest.fixture
def tab(app, store, monkeypatch):
    import gui.live_tab
    from gui.fuel_panel import FuelPanel
    kept = store()
    kept.setValue('reserve', 13.2)
    kept.setValue('refuel', 'yes')
    kept.sync()
    monkeypatch.setattr(gui.live_tab, 'FuelPanel', lambda: FuelPanel(store=store()))
    view = gui.live_tab.LiveTab()
    view.resize(1500, 900)
    # After lap 5 of the made-up race: 20 l, 2 l a lap, 3 laps to go; 16 l reserve, filling up allowed.
    view.on_snapshot(snapshot(fed(recording(), upto=1100).advice(110.0, 30.0, 16.0, True)))
    view.show()
    app.processEvents()
    yield view
    view.close()


def visible_texts(view):
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QLineEdit, QWidget
    found = []
    for widget in view.findChildren(QWidget):
        if widget.isHidden() or view.standby.isAncestorOf(widget):
            continue
        if isinstance(widget, (QLabel, QAbstractButton, QLineEdit)):
            found.append((widget, widget.text()))
        elif isinstance(widget, QComboBox):
            found.extend((widget, widget.itemText(i)) for i in range(widget.count()))
        if widget.toolTip():
            found.append((widget, widget.toolTip()))
    return [(w, TAGS.sub('', t)) for w, t in found]


def test_no_visible_text_has_a_decimal_point_except_lap_times(tab):
    texts = visible_texts(tab)
    # Guard: the scan really saw the tab (labels of all panels and the spin box).
    assert len(texts) > 40, len(texts)
    assert any('13,2 l' == t for _, t in texts)
    bad = [(type(w).__name__, t) for w, t in texts if POINT.search(LAP_TIME.sub('', t))]
    assert bad == []
    # The lap times keep the point of m:ss.mmm.
    assert any('1:32.345' in t for _, t in texts)


def test_the_texts_of_the_live_tab_are_pinned(tab):
    # Counted by hand from the values of snapshot(): one decimal for litres, volts and the tank, two for
    # sector times and gaps, three for deltas; 30.126 s is 30,13 s, 2.346 s is 2,35 s.
    assert tab.strip.values['fuel'].text() == '19,4'
    assert tab.car_status_panel._value_labels['voltage'].text() == '13,8'
    assert tab.car_status_panel._value_labels['oil'].text() == '105'
    assert tab.qual_panel.best_lbl.text() == '1:32.345'
    assert tab.qual_panel.last_lbl.text() == '1:33.500'
    assert tab.qual_panel.delta_lbl.text() == '+0,321'
    assert tab.qual_panel.sector_lbl.text() == 'S1 30,13s    S2 31,46s    S3 32,50s'
    assert tab.pb_label.text() == 'Persönliche Bestzeit    1:32.345  (vor 3 Tagen)'
    assert tab.sector_delta_label.text() == 'S2: 31,456s  (-0,123s)\nS1 30,13s    S2 31,46s    S3 —'
    values = {key: label.text() for key, label in tab.fuel_panel.values.items()}
    assert values == {'lap': 'Runde 5 · 20,0 l', 'range': '10,0 R', 'rest': '14,0 l · Reserve',
                      'extra': '12,0 l · Reserve', 'stop': '1 · Runde 6–7 · +2,0 l'}
    assert tab.fuel_panel.reserve.text() == '13,2 l'
    timing = tab.timing_panel
    text = lambda label: TAGS.sub('', label.text())
    assert text(timing.ahead_lbl) == ('VOR   (#7 Name)Letzte 1:31.234    Beste 1:30.876'
                                      'S1 30,01s    S2 31,02s    S3 29,87s'
                                      'Gap: 1,23s   ·   +0,456s/Rnd schneller   ·   in ~3 Rnd eingeholt')
    assert text(timing.behind_lbl) == ('HINTEN   (#9 Name)Letzte 1:33.111    Beste 1:32.900'
                                       'S1 30,70s    S2 31,90s    S3 30,50s'
                                       'Gap: 2,35s   ·   kommt 0,123s/Rnd näher   ·   holt mich in ~8 Rnd ein')


def test_the_other_branches_of_the_labels(tab):
    snap = snapshot(None)
    # New best sector, a slower sector, an equal sector, no sector time yet.
    tab.on_snapshot(snap | dict(sector_delta={'sector_idx': 0, 'time': 30.5, 'delta': -1.0, 'is_new_best': True},
                                sector_bests=[30.5]))
    assert tab.sector_delta_label.text() == 'S1: 30,500s  · BESTZEIT\nS1 30,50s'
    tab.on_snapshot(snap | dict(sector_delta={'sector_idx': 2, 'time': 29.25, 'delta': 0.5, 'is_new_best': False},
                                sector_bests=[]))
    assert tab.sector_delta_label.text() == 'S3: 29,250s  (+0,500s)'
    tab.on_snapshot(snap | dict(sector_delta={'sector_idx': 2, 'time': 29.25, 'delta': 0, 'is_new_best': False},
                                sector_bests=[]))
    assert tab.sector_delta_label.text() == 'S3: 29,250s'
    # Qualifying delta: unknown, zero, negative.
    qual = tab.qual_panel
    for delta, shown in ((None, '--.--'), (0.0, '0,000'), (-1.5, '-1,500'), (0.0004, '0,000')):
        tab.on_snapshot(snap | dict(qual_data=dict(best_lap=None, last_lap=None, delta=delta)))
        assert qual.delta_lbl.text() == shown
    # The catch lines of the other directions.
    catch = lambda ahead, gaining: tab.timing_panel._render_entry(
        entry('X', 1, None, None, []), dict(gap=0.5, per_lap_delta=0.25, gaining=gaining, laps_to_catch=None), ahead)
    catch = lambda ahead, gaining, inner=catch: TAGS.sub('', inner(ahead, gaining))
    assert 'Gap: 0,50s   ·   -0,250s/Rnd langsamer' in catch(True, False)
    assert 'Gap: 0,50s   ·   verliert 0,250s/Rnd' in catch(False, False)


def test_the_tab_without_values_shows_no_point_either(tab):
    tab.on_snapshot(dict(connected=True, on_track=True))
    assert [t for w, t in visible_texts(tab) if POINT.search(LAP_TIME.sub('', t))] == []


def test_the_painted_text_of_the_map_has_no_decimal(tab):
    # The map paints its texts in paintEvent (title, status of the worker, count of cars, car numbers,
    # percent of the mapping); the worker puts whole numbers into the status, and it is shown as it is.
    assert tab.map_widget._map_status == 'Map aktiv [x] (120 Punkte)'
    assert not POINT.search(tab.map_widget._map_status)


def test_dec_changes_only_the_sign():
    from gui.style import dec
    assert dec(19.43, '.1f') == '19,4'
    assert dec(-0.123, '+.3f') == '-0,123'
    assert dec(0.5, '+.3f') == '+0,500'
    assert dec(7, '.0f') == '7'
    assert dec(1234.5, '.1f') == '1234,5'


@pytest.mark.parametrize('system', ['English', 'German', 'C'])
def test_the_spin_box_shows_a_comma_whatever_the_system_language(app, store, system):
    from PySide6.QtCore import QLocale
    from gui.fuel_panel import FuelPanel
    before = QLocale()
    QLocale.setDefault(QLocale.c() if system == 'C' else QLocale(getattr(QLocale, system)))
    try:
        panel = FuelPanel(store=store())
        panel.reserve.setValue(13.2)
        assert panel.reserve.text() == '13,2 l'
        assert panel.reserve.value() == 13.2
    finally:
        QLocale.setDefault(before)


def type_into(box, text):
    from PySide6.QtTest import QTest
    box.show()
    box.lineEdit().selectAll()
    QTest.keyClicks(box.lineEdit(), text)
    box.interpretText()


@pytest.mark.parametrize('typed, value', [('12,5', 12.5), ('12.5', 12.5), ('7', 7.0), ('0,5', .5), ('0.5', .5)])
def test_the_spin_box_takes_a_comma_and_a_point_and_the_worker_gets_the_same_number(app, store, typed, value):
    from gui.fuel_panel import FuelPanel
    panel = FuelPanel(store=store())
    worker = SimpleNamespace(fuel_settings=None)
    panel.bind(worker)
    type_into(panel.reserve, typed)
    # The number that reaches the worker, the signal and the stored settings is the float, not the text.
    assert panel.reserve.value() == value
    assert worker.fuel_settings == (value, None)
    assert isinstance(worker.fuel_settings[0], float)
    panel.store.sync()
    assert float(store().value('reserve')) == value
    assert panel.reserve.text() == f'{value:.1f}'.replace('.', ',') + ' l'


def test_the_spin_box_keeps_its_range_and_step(app, store):
    from gui.fuel_panel import FuelPanel
    panel = FuelPanel(store=store())
    reserve = panel.reserve
    reserve.setValue(99)
    reserve.stepBy(1)
    assert reserve.value() == 99
    reserve.setValue(1)
    reserve.stepBy(1)
    assert reserve.value() == 1.5
    reserve.stepBy(-3)
    assert reserve.value() == 0
