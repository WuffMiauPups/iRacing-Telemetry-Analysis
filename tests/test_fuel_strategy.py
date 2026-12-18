"""Fuel plan to the finish: range, fuel left, stops and what to fill up.

Every case here is made up. No recording of a fuel stop has been looked at
yet, so all stops below are simulated. The expected values are worked out by
hand in the comments, or come from by_trying(), which drives every set of
stop laps lap by lap instead of using the formulas.
"""
import itertools

import pytest

from engineer.strategy import fuel as module
from engineer.strategy.fuel import FIELDS, main, plan
from tests.test_fuel_replay import HZ, recording


def near(value):
    return pytest.approx(value, abs=1e-9)


def shown(result):
    return {key: value for key, value in result.items() if value is not None}


def test_enough_without_a_stop():
    # 30 l at 2 l a lap: 15 laps of range, 10 to go leave 10 l, 2 l are wanted.
    assert shown(plan(30, 2, 10, capacity=40, reserve=2, refuel=True)) == {
        'range': near(15), 'rest': near(10), 'state': 'reicht', 'missing': 0, 'stops': 0}
    # 22 l leave exactly the reserve.
    assert plan(22, 2, 10, reserve=2)['state'] == 'reicht'
    # Without a reserve, a tank that runs out on the finish line is enough.
    assert shown(plan(20, 2, 10)) == {'range': near(10), 'rest': near(0), 'state': 'reicht', 'missing': 0, 'stops': 0}


def test_one_lap_more_can_eat_into_the_reserve():
    # 20 l at 2 l a lap, 1 l reserve: 9 laps leave 2 l, 10 laps leave nothing.
    assert plan(20, 2, 9, reserve=1)['state'] == 'reicht'
    more = plan(20, 2, 10, reserve=1)
    assert (more['rest'], more['state'], more['missing']) == (near(0), 'Reserve', near(1))
    # 11 laps are 2 l short of the finish and 3 l short of the reserve.
    short = plan(20, 2, 11, reserve=1)
    assert (short['rest'], short['state'], short['missing']) == (near(-2), 'fehlt', near(3))


def test_one_stop_and_its_window():
    # Simulated. 20 l, 3 l a lap, 12 laps, 30 l tank, 1.5 l reserve.
    # Needed 36 + 1.5, so 17.5 l are missing. (20 - 1.5) / 3: 6 laps before
    # the stop at the latest. A full tank does (30 - 1.5) / 3 = 9 laps, so the
    # stop cannot come before lap 3. After lap 6 the tank holds 2 l.
    assert shown(plan(20, 3, 12, capacity=30, reserve=1.5, refuel=True)) == {
        'range': near(20 / 3), 'rest': near(-16), 'state': 'fehlt', 'missing': near(17.5),
        'stops': 1, 'earliest': 3, 'latest': 6, 'add': near(17.5)}
    # 21 l for 10 laps at 2 l: 1 l into the reserve of 2 l. One stop, any lap.
    assert shown(plan(21, 2, 10, capacity=40, reserve=2, refuel=True)) == {
        'range': near(10.5), 'rest': near(1), 'state': 'Reserve', 'missing': near(1),
        'stops': 1, 'earliest': 1, 'latest': 9, 'add': near(1)}


def test_the_tank_limits_what_goes_in():
    # Simulated. As above with 20 laps: 61.5 l needed, 41.5 l missing. 6 laps,
    # then 9 a tank: two stops. After lap 6 only 30 - 2 = 28 l fit. The first
    # stop cannot come before lap 20 - 2 * 9 = 2.
    assert shown(plan(20, 3, 20, capacity=30, reserve=1.5, refuel=True)) == {
        'range': near(20 / 3), 'rest': near(-40), 'state': 'fehlt', 'missing': near(41.5),
        'stops': 2, 'earliest': 2, 'latest': 6, 'add': near(28)}
    # 30 laps: 6 + 9 + 9 are not enough, three stops, the first from lap 3.
    three = plan(20, 3, 30, capacity=30, reserve=1.5, refuel=True)
    assert (three['stops'], three['earliest'], three['latest'], three['add']) == (3, 3, 6, near(28))
    # 10 l, 1 l a lap, 12 laps: ten laps, then two more. A 2 l tank does them
    # after one stop at lap 10; a 1 l tank needs a second stop at lap 11.
    assert (plan(10, 1, 12, capacity=2, refuel=True)['stops'], plan(10, 1, 12, capacity=1, refuel=True)['stops']) == (1, 2)
    assert plan(10, 1, 12, capacity=1, refuel=True)['latest'] == 10


def test_no_stops_where_filling_up_is_forbidden_or_unclear():
    forbidden = plan(20, 3, 12, capacity=30, reserve=1.5, refuel=False)
    assert shown(forbidden) == {'range': near(20 / 3), 'rest': near(-16), 'state': 'fehlt',
                                'missing': near(17.5), 'note': 'Betankung verboten'}
    assert plan(20, 3, 12, capacity=30, reserve=1.5)['note'] == 'Reglement ungeklärt'
    assert plan(20, 3, 12, capacity=30, reserve=1.5)['stops'] is None
    assert plan(20, 3, 12, reserve=1.5, refuel=True)['note'] == 'Tankvolumen fehlt'
    # Enough fuel needs no rule.
    assert plan(30, 2, 10, refuel=False)['note'] is None


def test_no_stop_that_keeps_the_reserve():
    note = 'kein Stopp hält die Reserve'
    # One lap to go and 1 l short: there is no line left to stop at.
    assert shown(plan(1, 2, 1, capacity=30, refuel=True)) == {
        'range': near(0.5), 'rest': near(-1), 'state': 'fehlt', 'missing': near(1), 'note': note}
    # 4 l with 2 l reserve do not last the 3 l lap to the first stop.
    assert plan(4, 3, 5, capacity=30, reserve=2, refuel=True)['note'] == note
    # A 4 l tank with 2 l reserve does not last a 3 l lap either.
    assert plan(4, 3, 5, capacity=4, reserve=2, refuel=True)['note'] == note
    assert plan(6, 3, 5, capacity=4, reserve=2, refuel=True)['stops'] is None


def test_empty_tank_and_missing_data():
    assert shown(plan(0, 2, 10, capacity=30, refuel=True)) == {'state': 'leer', 'note': 'Tank leer'}
    assert plan(-0.2, 2, 10)['state'] == 'leer'
    for fuel, per_lap, laps in ((None, 2, 10), (20, None, 10), (20, 2, None), (20, 0, 10), (20, -1, 10), (20, 2, 0)):
        assert shown(plan(fuel, per_lap, laps, capacity=30, refuel=True)) == {'note': 'Daten fehlen'}
    assert tuple(plan(None, None, None)) == FIELDS


def by_trying(fuel, per_lap, laps, capacity, reserve):
    """Fewest stops and the first and last lap the first of them can be in.

    Tries every set of stop laps and drives it lap by lap, the tank filled
    up at each stop. A set is out if less than the reserve is in the tank at
    a line where the car stops or at the finish.
    """
    for count in range(laps):
        first = []
        for stops in itertools.combinations(range(1, laps), count):
            tank, kept = fuel, True
            for lap in range(1, laps + 1):
                tank -= per_lap
                if lap in stops or lap == laps:
                    kept = kept and tank >= reserve - 1e-9
                if lap in stops:
                    tank = capacity
            if kept:
                first.append(stops[0] if stops else None)
        if first:
            return (count, min(first), max(first)) if count else (0, None, None)
    return None


def test_stops_and_window_against_every_set_of_stop_laps():
    cases = 0
    by_state = dict.fromkeys(('reicht', 'Reserve', 'fehlt'), 0)
    for fuel, per_lap, capacity, reserve in itertools.product(
            (4, 5, 8, 12.5, 20), (2, 2.5, 3.3), (20, 22.5, 30), (0, 1, 2.5)):
        for laps in range(1, 10):
            result = plan(fuel, per_lap, laps, capacity, reserve, refuel=True)
            tried = by_trying(fuel, per_lap, laps, capacity, reserve)
            cases += 1
            by_state[result['state']] += 1
            key = (fuel, per_lap, laps, capacity, reserve)
            if tried is None:
                assert (result['stops'], result['note']) == (None, 'kein Stopp hält die Reserve'), key
                continue
            assert (result['stops'], result['earliest'], result['latest']) == tried, key
            assert (result['state'] == 'reicht') == (tried[0] == 0), key
            if result['stops']:
                # What goes in at the latest stop fits, and either tops the
                # tank up or leaves exactly the reserve at the finish.
                after = fuel - result['latest'] * per_lap + result['add']
                left = after - (laps - result['latest']) * per_lap
                assert after <= capacity + 1e-9 and result['add'] > 0, key
                assert after == near(capacity) or (result['stops'] == 1 and left == near(reserve)), key
    assert cases == 1215
    # The grid holds all three states and all kinds of answers.
    assert min(by_state.values()) > 50, by_state


def test_small_tanks_against_every_set_of_stop_laps():
    # Tanks of two or three laps: several stops, and stops that need their own lap.
    seen = set()
    for fuel, per_lap, capacity, reserve in itertools.product((3, 5, 6), (2, 2.5), (5, 6, 7.5), (0, 1)):
        for laps in range(2, 11):
            result = plan(fuel, per_lap, laps, capacity, reserve, refuel=True)
            tried = by_trying(fuel, per_lap, laps, capacity, reserve)
            key = (fuel, per_lap, laps, capacity, reserve)
            if tried is None:
                assert result['stops'] is None, key
            else:
                assert (result['stops'], result['earliest'], result['latest']) == tried, key
            seen.add(result['stops'])
    assert {0, 1, 2, 3, 4, None} <= seen


def test_command_prints_the_plan_after_every_lap(monkeypatch, capsys):
    # The made-up race of test_fuel_replay: 30 l, 2 l a lap, 2.5 l in lap 6.
    meta = {'sessions': ['Race'], 'hz': HZ, 'session': {'DriverCarFuelMaxLtr': '100.000', 'DriverCarMaxFuelPct': '0.500'}}
    monkeypatch.setattr(module, 'read_ibt', lambda path: (meta, recording()))
    assert main(['race.ibt', '13']) == 0
    printed = capsys.readouterr().out.split('\n')
    assert printed[1] == 'Reserve: 13.000 l · Tankvolumen: 50.000 l'
    assert printed[2] == 'Betankung: Reglement ungeklärt, deshalb keine Stopp-Angaben.'
    assert printed[4].split() == ['Runde', 'Tank', 'Mittel', 'noch', 'Reichw.', 'Rest', 'Zustand', 'fehlt',
                                  '+1', 'Runde:', 'Rest', 'Zustand', 'fehlt']
    # Lap 1: 28 l, 7 to go leave 14 l; 8 leave 12 l, 1 l into the reserve.
    assert printed[5].split() == ['1', '28.000', '2.000', '7', '14.00', '14.000', 'reicht', '0.000',
                                  '12.000', 'Reserve', '1.000']
    # Lap 6: 17.5 l, 12.5 / 6 a lap, 2 to go: 17.5 - 25 / 6 and 17.5 - 6.25.
    assert printed[10].split() == ['6', '17.500', '2.083', '2', '8.40', '13.333', 'reicht', '0.000',
                                   '11.250', 'Reserve', '1.750']
    assert len(printed) == 13 and printed[12] == ''

    assert main(['race.ibt', '14.5']) == 0
    # 14 l left after lap 1 are 0.5 l into a reserve of 14.5 l; 12 l are 2.5 l.
    assert capsys.readouterr().out.split('\n')[5].split()[5:] == ['14.000', 'Reserve', '0.500', '12.000', 'Reserve', '2.500']

    monkeypatch.setattr(module, 'read_ibt', lambda path: ({'sessions': ['Race'], 'hz': HZ}, recording(tank=13.0)))
    assert main(['race.ibt']) == 0
    printed = capsys.readouterr().out.split('\n')
    assert printed[1] == 'Reserve: 0.000 l · Tankvolumen: unbekannt'
    # 13 l: after lap 1 11 l for 7 laps at 2 l, 3 l short; 5 l with a lap more.
    assert printed[5].split() == ['1', '11.000', '2.000', '7', '5.50', '-3.000', 'fehlt', '3.000',
                                  '-5.000', 'fehlt', '5.000']
    # Simulated: after lap 7 the tank reads 13 - 14.5 = -1.5 l, there is no plan.
    assert printed[11].split() == ['7', '-1.500', '2.071', '1', '-', '-', 'leer', '-', '-', 'leer', '-']

    monkeypatch.setattr(module, 'read_ibt', lambda path: ({'sessions': ['Practice'], 'hz': HZ}, recording()))
    assert main(['race.ibt']) == 1
    assert 'kein Rennen' in capsys.readouterr().out
    assert main([]) == 2 and main(['race.ibt', '-1']) == 2 and main(['race.ibt', 'viel']) == 2 and main(['a', '1', '2']) == 2
