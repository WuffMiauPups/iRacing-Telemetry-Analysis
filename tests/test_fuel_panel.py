"""The fuel panel of the Live tab: what it shows for a plan and how it keeps its settings."""
from types import SimpleNamespace

import numpy as np
import pytest

from engineer.strategy.advice import FIELDS
from tests.test_fuel_advice import TICKED, fed, ticked
from tests.test_fuel_replay import recording
from tests.test_leader import advice as leader_advice, race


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


def labels(panel):
    return {key: (label.text(), label.property('level')) for key, label in panel.values.items()} | {'note': panel.note.text()}


EMPTY = {'lap': ('—', 'none'), 'range': ('—', 'none'), 'rest': ('—', 'none'), 'extra': ('—', 'none'), 'stop': ('—', 'none')}


def test_the_panel_shows_the_plan_of_the_strategy(app, store):
    from gui.fuel_panel import FuelPanel
    panel = FuelPanel(store=store())
    # After lap 5 of the made-up race: 20 l, 2 l a lap, 3 laps to go. 10 laps of
    # range, 14 l at the finish and 12 l with a lap more; the reserve is 13.2 l.
    advisor = fed(recording(), upto=1100)
    panel.update_snapshot({'fuel_plan': advisor.advice(110.0, 30.0, 13.2, True)})
    assert labels(panel) == {'lap': ('Runde 5 · 20,0 l', 'none'), 'range': ('10,0 R', 'none'),
                             'rest': ('14,0 l · reicht', 'good'), 'extra': ('12,0 l · Reserve', 'warn'),
                             'stop': ('keiner', 'good'), 'note': 'Boxenzeit nicht eingerechnet'}
    # Enough for a lap more too: nothing to say about stops.
    panel.update_snapshot({'fuel_plan': advisor.advice(110.0, 30.0, 11.8, True)})
    assert labels(panel)['extra'] == ('12,0 l · reicht', 'good') and labels(panel)['note'] == ''
    # The same without the right to fill up: nothing on stops, not even 'none', and why.
    for refuel, why in ((None, 'Reglement ungeklärt'), (False, 'Betankung verboten')):
        panel.update_snapshot({'fuel_plan': advisor.advice(110.0, 30.0, 13.2, refuel)})
        assert labels(panel) == {'lap': ('Runde 5 · 20,0 l', 'none'), 'range': ('10,0 R', 'none'),
                                 'rest': ('14,0 l · reicht', 'good'), 'extra': ('12,0 l · Reserve', 'warn'),
                                 'stop': ('—', 'none'), 'note': why + ' · Boxenzeit nicht eingerechnet'}
    # 16 l reserve: 2 l are missing. Not known whether filling up is allowed: no stop, and why.
    panel.update_snapshot({'fuel_plan': advisor.advice(110.0, 30.0, 16.0, None)})
    assert labels(panel) == {'lap': ('Runde 5 · 20,0 l', 'none'), 'range': ('10,0 R', 'none'),
                             'rest': ('14,0 l · Reserve', 'warn'), 'extra': ('12,0 l · Reserve', 'warn'),
                             'stop': ('—', 'none'), 'note': 'Reglement ungeklärt · Boxenzeit nicht eingerechnet'}
    panel.update_snapshot({'fuel_plan': advisor.advice(110.0, 30.0, 16.0, False)})
    assert labels(panel)['stop'] == ('—', 'none') and labels(panel)['note'] == 'Betankung verboten · Boxenzeit nicht eingerechnet'
    # Allowed: 4 l can be used, 2 laps; one stop at the end of lap 6 or 7, 2 l to fill up.
    panel.update_snapshot({'fuel_plan': advisor.advice(110.0, 30.0, 16.0, True)})
    assert labels(panel)['stop'] == ('1 · Runde 6–7 · +2,0 l', 'warn') and labels(panel)['note'] == 'Boxenzeit nicht eingerechnet'
    # 18.5 l reserve: 1.5 l to use is no lap, no stop keeps the reserve.
    panel.update_snapshot({'fuel_plan': advisor.advice(110.0, 30.0, 18.5, True)})
    assert labels(panel)['stop'] == ('—', 'none')
    assert labels(panel)['note'] == 'kein Stopp hält die Reserve · Boxenzeit nicht eingerechnet'


def test_the_panel_names_the_time_of_the_stop(app, store):
    from gui.fuel_panel import FuelPanel
    panel = FuelPanel(store=store())
    # See test_the_plan_takes_the_time_of_the_stop_off_the_race: six laps to go, 21 s for the stop.
    panel.update_snapshot({'fuel_plan': fed(recording(tank=8.0), upto=300).advice(30.0, 30.0, 0.0, True, (15.0, 1.0))})
    assert labels(panel) == {'lap': ('Runde 1 · 6,0 l', 'none'), 'range': ('3,0 R', 'none'),
                             'rest': ('-6,0 l · fehlt', 'bad'), 'extra': ('-8,0 l · fehlt', 'bad'),
                             'stop': ('1 · Runde 2–4 · +6,0 l', 'warn'),
                             'note': 'Boxenzeit 21 s eingerechnet, Zeit für die Reifen fehlt'}
    for flags, note in ((0x3F, 'Boxenzeit 31 s eingerechnet, mit vier neuen Reifen'), (0x30, 'Boxenzeit 21 s eingerechnet, ohne Reifenwechsel'),
                        (0x3E, 'Boxenzeit 21 s eingerechnet, Zeit für die Reifen fehlt')):
        advisor = fed(ticked(flags), upto=300, layout=TICKED)
        panel.update_snapshot({'fuel_plan': advisor.advice(30.0, 30.0, 0.0, True, (15.0, 1.0), 10.0)})
        assert labels(panel)['note'] == note


def test_the_panel_names_the_lap_the_leader_adds(app, store):
    from gui.fuel_panel import FuelPanel
    panel = FuelPanel(store=store())
    panel.update_snapshot({'fuel_plan': leader_advice(race(60), upto=450)})
    assert labels(panel)['rest'] == ('12,0 l · reicht', 'good') and labels(panel)['note'] == 'eine Runde mehr durch den Führenden eingerechnet'
    panel.update_snapshot({'fuel_plan': leader_advice(race(40), upto=450)})
    assert labels(panel)['rest'] == ('14,0 l · reicht', 'good') and labels(panel)['note'] == ''
    # 22 l less and no filling up: the lap comes after the word on the rules and on the time of a stop.
    data = race(60)
    data['FuelLevel'] = data['FuelLevel'] - np.float32(22)
    panel.update_snapshot({'fuel_plan': leader_advice(data, upto=450, refuel=False)})
    assert labels(panel)['note'].endswith('Boxenzeit nicht eingerechnet · eine Runde mehr durch den Führenden eingerechnet')


def test_the_panel_shows_why_there_is_no_plan(app, store):
    from gui.fuel_panel import FuelPanel
    panel = FuelPanel(store=store())
    advisor = fed(recording(), upto=1100)
    panel.update_snapshot({'fuel_plan': advisor.advice(110.0, 30.0, 0.0, True)})
    assert labels(panel)['rest'] == ('14,0 l · reicht', 'good')
    # Old data wipe the plan that was shown.
    panel.update_snapshot({'fuel_plan': advisor.advice(120.0, 30.0, 0.0, True)})
    assert labels(panel) == EMPTY | {'note': 'Daten veraltet'}
    panel.update_snapshot({'fuel_plan': fed(recording(), upto=60).advice(6.0)})
    assert labels(panel) == EMPTY | {'lap': ('Runde 0 · 30,0 l', 'none'), 'note': 'Prognose ab der ersten Runde'}
    panel.update_snapshot({'fuel_plan': fed(recording(), lambda number: 'Practice').advice(179.9)})
    assert labels(panel) == EMPTY | {'note': 'kein Rennen'}
    panel.update_snapshot({'fuel_plan': fed(recording(tank=13.0), upto=1600).advice(160.0, 30.0, 0.0, True)})
    assert labels(panel)['rest'] == ('leer', 'bad') and labels(panel)['note'] == 'Tank leer'
    # The empty tank is the reason shown, with or without the right to fill up.
    panel.update_snapshot({'fuel_plan': fed(recording(tank=13.0), upto=1600).advice(160.0, 30.0, 0.0, None)})
    assert labels(panel)['rest'] == ('leer', 'bad') and labels(panel)['note'] == 'Tank leer'
    # No plan from the worker at all.
    panel.update_snapshot({'fuel_plan': None})
    assert labels(panel) == EMPTY | {'note': 'Strategie nicht verfügbar'}
    panel.update_snapshot({})
    assert labels(panel) == EMPTY | {'note': 'Strategie nicht verfügbar'}
    panel.update_snapshot({'fuel_plan': dict.fromkeys(FIELDS)})
    assert labels(panel) == EMPTY | {'note': ''}


def test_the_settings_are_passed_on_and_kept(app, store):
    from gui.fuel_panel import FuelPanel
    panel = FuelPanel(store=store())
    assert panel.settings() == (0.0, None)
    got = []
    panel.changed.connect(lambda reserve, refuel: got.append((reserve, refuel)))
    panel.reserve.setValue(2.5)
    panel.refuel.setCurrentIndex(1)
    assert got == [(2.5, None), (2.5, True)] and panel.settings() == (2.5, True)
    panel.store.sync()
    again = FuelPanel(store=store())
    assert again.settings() == (2.5, True)
    again.refuel.setCurrentIndex(2)
    again.store.sync()
    assert FuelPanel(store=store()).settings() == (2.5, False)
    # The worker gets them as one value, at once and on every change.
    worker = SimpleNamespace(fuel_settings=(0.0, None))
    again.bind(worker)
    assert worker.fuel_settings == (2.5, False)
    again.reserve.setValue(4.0)
    assert worker.fuel_settings == (4.0, False)
    again.reserve.setValue(2.5)
    again.store.sync()
    # Loading the stored settings is no change.
    seen = []
    last = FuelPanel(store=store())
    last.changed.connect(lambda *settings: seen.append(settings))
    assert seen == []


def test_the_live_tab_shows_the_panel(app, store, monkeypatch):
    import gui.live_tab
    from gui.fuel_panel import FuelPanel
    monkeypatch.setattr(gui.live_tab, 'FuelPanel', lambda: FuelPanel(store=store()))
    view = gui.live_tab.LiveTab()
    advice = fed(recording(), upto=1100).advice(110.0, 30.0, 13.2, None)
    view.on_snapshot(dict(connected=True, on_track=False, fuel_plan=advice))
    assert view.fuel_panel.values['rest'].text() == '14,0 l · reicht'
    view.close()


# The longest texts the panel can get: 99 laps, 100 l in the tank, 100 l short, nine stops.
LONGEST = dict.fromkeys(FIELDS) | {'lap': 99, 'fuel': 100.0, 'stop_from': 99, 'stop_to': 100,
                                   'plan': {'state': 'Reserve', 'range': 999.9, 'rest': -100.0, 'stops': 9,
                                            'add': 100.0, 'note': 'kein Stopp hält die Reserve'},
                                   'extra': {'rest': -100.0, 'state': 'Reserve'}}


@pytest.mark.parametrize('width, height', [(1500, 900), (1280, 720)])
def test_the_live_tab_keeps_its_size_with_the_longest_plan(app, store, monkeypatch, width, height):
    import gui.live_tab
    from gui.fuel_panel import FuelPanel
    monkeypatch.setattr(gui.live_tab, 'FuelPanel', lambda: FuelPanel(store=store()))
    view = gui.live_tab.LiveTab()
    view.resize(width, height)
    view.on_snapshot(dict(connected=True, on_track=True, fuel_plan=LONGEST))
    view.show()
    app.processEvents()
    panel = view.fuel_panel
    assert labels(panel) == {'lap': ('Runde 99 · 100,0 l', 'none'), 'range': ('999,9 R', 'none'),
                             'rest': ('-100,0 l · Reserve', 'warn'), 'extra': ('-100,0 l · Reserve', 'warn'),
                             'stop': ('9 · Runde 99–100 · +100,0 l', 'warn'),
                             'note': 'kein Stopp hält die Reserve · Boxenzeit nicht eingerechnet'}
    # The tab needs no more room than the window gives it, so the right column is not pushed out.
    needed = view.minimumSizeHint()
    assert needed.width() <= width and needed.height() <= height, (needed.width(), needed.height())
    assert (view.width(), view.height()) == (width, height)
    # And no value of the panel is cut.
    assert panel.width() >= panel.minimumSizeHint().width()
    for label in [*panel.values.values(), panel.note]:
        assert label.width() >= label.minimumSizeHint().width(), label.text()
    view.close()


def plan_of(state, range_, rest, stops=None, add=None, note=None):
    return {'state': state, 'range': range_, 'rest': rest, 'stops': stops, 'add': add, 'note': note}


def test_the_texts_of_plans_made_by_hand():
    from engineer.strategy.fuel import plan
    from gui.fuel_panel import texts
    # One stop lap: from and to are the same lap, so it is named once. 1.0 l left at the
    # finish (state Reserve), 1.0 l short with a lap more (state fehlt), 2 l to fill up.
    advice = dict.fromkeys(FIELDS) | {'lap': 5, 'fuel': 20.0, 'stop_from': 7, 'stop_to': 7,
                                      'plan': plan_of('Reserve', 10.0, 1.0, stops=1, add=2.0),
                                      'extra': {'rest': -1.0, 'state': 'fehlt'}}
    assert texts(advice) == {'lap': ('Runde 5 · 20,0 l', 'none'), 'range': ('10,0 R', 'none'),
                             'rest': ('1,0 l · Reserve', 'warn'), 'extra': ('-1,0 l · fehlt', 'bad'),
                             'stop': ('1 · Runde 7 · +2,0 l', 'warn'), 'note': 'Boxenzeit nicht eingerechnet'}
    # A range of 0 laps is still a known range, the stops are not known.
    advice['plan'] = plan_of('fehlt', 0.0, -6.0)
    assert texts(advice) == {'lap': ('Runde 5 · 20,0 l', 'none'), 'range': ('0,0 R', 'none'),
                             'rest': ('-6,0 l · fehlt', 'bad'), 'extra': ('-1,0 l · fehlt', 'bad'),
                             'stop': ('—', 'none'), 'note': 'Boxenzeit nicht eingerechnet'}
    # Less than a lap to go: the strategy has no state, so there is the lap and the reason.
    advice['plan'], advice['extra'] = plan(20.0, 2.0, 0.5), plan(20.0, 2.0, 1.5)
    assert texts(advice) == EMPTY | {'lap': ('Runde 5 · 20,0 l', 'none'), 'note': 'Daten fehlen'}
    # Nothing at all: no word either, not None.
    assert texts(dict.fromkeys(FIELDS)) == EMPTY | {'note': ''}


def test_the_new_panel_shows_nothing_and_has_its_places(app, store):
    from PySide6.QtWidgets import QDoubleSpinBox
    from gui.fuel_panel import FuelPanel
    panel = FuelPanel(store=store())
    assert panel.objectName() == 'card'
    assert labels(panel) == EMPTY | {'note': ''}
    # Two columns, the stop across both; the settings below.
    grid = panel.layout()
    places = {'lap': (0, 0, 'Stand'), 'range': (0, 1, 'Reichweite'), 'rest': (2, 0, 'Rest im Ziel'),
              'extra': (2, 1, 'Mit einer Runde mehr'), 'stop': (4, 0, 'Stopp')}
    for key, (row, column, caption) in places.items():
        assert grid.itemAtPosition(row, column).widget().text() == caption
        assert grid.itemAtPosition(row + 1, column).widget() is panel.values[key]
    assert grid.getItemPosition(grid.indexOf(panel.values['stop'])) == (5, 0, 1, 2)
    assert grid.itemAtPosition(5, 1).widget() is panel.values['stop']
    assert grid.getItemPosition(grid.indexOf(panel.values['range']))[2:] == (1, 1)
    settings_row = grid.itemAtPosition(6, 0).layout()
    assert grid.getItemPosition(grid.indexOf(settings_row)) == (6, 0, 1, 2)
    assert panel.note.wordWrap()
    # The reserve: 0 to 99 l in steps of half a litre, one decimal.
    reserve = panel.reserve
    assert isinstance(reserve, QDoubleSpinBox)
    assert (reserve.minimum(), reserve.maximum(), reserve.decimals(), reserve.singleStep(), reserve.suffix()) == (0, 99, 1, .5, ' l')
    reserve.setValue(13.2)
    assert panel.settings() == (13.2, None)
    assert [panel.refuel.itemText(i) for i in range(panel.refuel.count())] == ['ungeklärt', 'erlaubt', 'verboten']


def test_the_colours_follow_the_levels(app, store):
    from PySide6.QtGui import QPalette
    from gui.fuel_panel import FuelPanel
    from gui.style import QSS
    from telemetry.theme import GAIN, INK, LOSS, WARN
    panel = FuelPanel(store=store())
    panel.setStyleSheet(QSS)  # the app sets it for all windows
    panel.show()
    app.processEvents()
    colour = lambda key: panel.values[key].palette().color(QPalette.WindowText).name()
    advice = dict.fromkeys(FIELDS) | {'lap': 5, 'fuel': 20.0, 'stop_from': 7, 'stop_to': 7,
                                      'plan': plan_of('reicht', 10.0, 14.0, stops=0),
                                      'extra': {'rest': -1.0, 'state': 'fehlt'}}
    panel.update_snapshot({'fuel_plan': advice})
    assert [colour(k) for k in ('lap', 'rest', 'extra', 'stop')] == [INK, GAIN, LOSS, GAIN]
    advice['plan'] = plan_of('Reserve', 10.0, 1.0, stops=1, add=2.0)
    panel.update_snapshot({'fuel_plan': advice})
    assert [colour(k) for k in ('rest', 'stop')] == [WARN, WARN]
    panel.update_snapshot({})
    assert [colour(k) for k in panel.values] == [INK] * 5


def test_the_stored_settings_have_a_fixed_format(app, store):
    from gui.fuel_panel import FuelPanel
    panel = FuelPanel(store=store())
    panel.reserve.setValue(2.5)
    panel.refuel.setCurrentIndex(1)
    panel.store.sync()
    raw = store()
    assert (float(raw.value('reserve')), raw.value('refuel')) == (2.5, 'yes')
    panel.refuel.setCurrentIndex(2)
    panel.store.sync()
    assert store().value('refuel') == 'no'
    panel.refuel.setCurrentIndex(0)
    panel.store.sync()
    assert store().value('refuel') == ''
    # What cannot be read is the default, not an error.
    raw = store()
    raw.setValue('reserve', 'abc')
    raw.setValue('refuel', 'maybe')
    raw.sync()
    assert FuelPanel(store=store()).settings() == (0.0, None)


def test_loading_the_stored_settings_writes_nothing(app, store):
    from gui.fuel_panel import FuelPanel

    class Recording:
        def __init__(self, inner):
            self.inner, self.writes = inner, []

        def value(self, key, default=None):
            return self.inner.value(key, default)

        def setValue(self, key, value):
            self.writes.append((key, value))

    kept = store()
    kept.setValue('reserve', 2.5)
    kept.setValue('refuel', 'yes')
    kept.sync()
    recording = Recording(store())
    panel = FuelPanel(store=recording)
    assert panel.settings() == (2.5, True)
    assert recording.writes == []
    panel.reserve.setValue(3.0)
    assert recording.writes == [('reserve', 3.0), ('refuel', 'yes')]


def test_the_panel_takes_only_the_room_it_needs_in_the_live_tab(app, store, monkeypatch):
    import gui.live_tab
    from gui.fuel_panel import FuelPanel
    monkeypatch.setattr(gui.live_tab, 'FuelPanel', lambda: FuelPanel(store=store()))
    view = gui.live_tab.LiveTab()
    view.on_snapshot(dict(connected=True, on_track=True, fuel_plan=None))
    view.show()
    heights = []
    for height in (900, 1180):  # as wide as before, so the writing keeps its size
        view.resize(1280, height)
        app.processEvents()
        heights.append(view.fuel_panel.height())
    # The extra 280 px go to the list of times, not to the panel.
    assert view.fuel_panel.isVisible() and heights[0] == heights[1], heights
    view.close()
