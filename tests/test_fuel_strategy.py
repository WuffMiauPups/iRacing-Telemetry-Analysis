"""Fuel plan to the finish: range, fuel left, stops and what to fill up.

Every case here is made up. No recording of a fuel stop has been looked at
yet, so all stops below are simulated. The expected values are worked out by
hand in the comments, or come from by_trying(), which drives every set of
stop laps lap by lap instead of using the formulas.
"""
import itertools

import pytest

from engineer.strategy import fuel as module
from engineer.strategy.fuel import FIELDS, STOP_COST, TYRE_TIME, laps_with_stops, main, plan, saving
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
    # A reading that is no number is missing data, with stops allowed too.
    for fuel, per_lap, laps in ((float('nan'), 2, 10), (20, float('nan'), 10), (20, 2, float('nan')), (float('inf'), 2, 10)):
        assert shown(plan(fuel, per_lap, laps, capacity=30, reserve=1, refuel=True)) == {'note': 'Daten fehlen'}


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
    assert main([]) == 2 and main(['race.ibt', '-1']) == 2 and main(['race.ibt', 'viel']) == 2 and main(['a', '1', '2', '3']) == 2


def test_saving_for_one_stop_less():
    # Simulated. 20 l, 3 l a lap, 12 laps, 30 l tank, 1.5 l reserve: one stop.
    # None takes (20 - 1.5) / 12 = 1.5417 l a lap, 1.4583 l less, 48.6 %.
    assert shown(saving(20, 3, 12, 30, 1.5, True)) == {
        'saving': near(3 - 18.5 / 12), 'share': near(1 - 18.5 / 36), 'stops': 0, 'note': 'Sparpotenzial unbekannt'}
    # 20 laps: two stops. One stop: 8 laps on 18.5 l take 2.3125 l a lap, the
    # 12 laps after it on 28.5 l would allow 2.375 l. 7 and 13 laps allow less:
    # 28.5 / 13 = 2.19 l. So 2.3125 l, 0.6875 l less, 22.9 %.
    assert shown(saving(20, 3, 20, 30, 1.5, True, limit=0.25)) == {
        'target': near(2.3125), 'saving': near(0.6875), 'share': near(0.6875 / 3), 'stops': 1}
    assert shown(saving(20, 3, 20, 30, 1.5, True, limit=0.2)) == {
        'saving': near(0.6875), 'share': near(0.6875 / 3), 'stops': 1, 'note': 'über dem Sparpotenzial'}
    # 30 laps: three stops. Two stops: 6 + 12 + 12 laps, the tanks of 28.5 l
    # set 2.375 l a lap; 8 + 11 + 11 would ask 2.3125 l of the first stint.
    assert shown(saving(20, 3, 30, 30, 1.5, True, limit=0.5)) == {
        'target': near(2.375), 'saving': near(0.625), 'share': near(0.625 / 3), 'stops': 2}
    # Saving can take more than one stop off. 5 l, 2.5 l a lap, 4 laps, a 5 l
    # tank, 1 l reserve: a lap on 4 l at a time, three stops. At 2 l a lap it
    # is two laps at a time and one stop; two stops are not on offer.
    assert plan(5, 2.5, 4, 5, 1, True)['stops'] == 3
    assert shown(saving(5, 2.5, 4, 5, 1, True, limit=0.5)) == {
        'target': near(2.0), 'saving': near(0.5), 'share': near(0.2), 'stops': 1}
    # 21 l for 10 laps at 2 l with 2 l reserve: 1.9 l a lap, exactly 5 % less.
    assert shown(saving(21, 2, 10, 40, 2, limit=0.05)) == {
        'target': near(1.9), 'saving': near(0.1), 'share': near(0.05), 'stops': 0}
    assert saving(21, 2, 10, 40, 2, limit=0.049)['target'] is None


def test_saving_aims_at_no_stop_where_none_can_be_planned():
    # Filling up forbidden or unclear, no tank size, no stop that keeps the reserve.
    for capacity, refuel in ((30, False), (30, None), (None, True)):
        assert shown(saving(20, 3, 12, capacity, 1.5, refuel, limit=0.5)) == {
            'target': near(18.5 / 12), 'saving': near(3 - 18.5 / 12), 'share': near(1 - 18.5 / 36), 'stops': 0}
    # 4 l with 2 l reserve do not last a 3 l lap to a stop: 5 laps on 2 l.
    assert shown(saving(4, 3, 5, 30, 2, True, limit=0.9)) == {
        'target': near(0.4), 'saving': near(2.6), 'share': near(2.6 / 3), 'stops': 0}


def test_no_saving_where_it_does_not_help():
    assert shown(saving(30, 2, 10, 40, 2, True, limit=0.5)) == {'note': 'reicht ohne Sparen'}
    assert shown(saving(0, 2, 10, 40, 2, True, limit=0.5)) == {'note': 'Tank leer'}
    assert shown(saving(None, 2, 10, 40, 2, True, limit=0.5)) == {'note': 'Daten fehlen'}
    # 1.5 l in the tank and 2 l wanted at the finish: nothing to save with.
    assert shown(saving(1.5, 2, 5, 40, 2, limit=0.5)) == {'note': 'Tank unter der Reserve'}
    assert shown(saving(2, 2, 5, 40, 2, limit=0.5)) == {'note': 'Tank unter der Reserve'}


def by_search(fuel, per_lap, laps, capacity, reserve, goal):
    """Highest fuel per lap that gets by with `goal` stops at most.

    Halves the span between nothing and the fuel per lap of now, and has
    by_trying() count the stops at every step.
    """
    low, high = 0.0, per_lap
    for _ in range(32):
        middle = (low + high) / 2
        tried = by_trying(fuel, middle, laps, capacity, reserve)
        if tried is not None and tried[0] <= goal:
            low = middle
        else:
            high = middle
    return low


def test_saving_against_a_search_over_every_set_of_stop_laps():
    goals, fewer = {}, 0
    for fuel, per_lap, capacity, reserve in itertools.product((3, 5, 6, 12.5), (2, 2.5), (5, 6, 7.5), (0, 1)):
        for laps in range(2, 8):
            now = plan(fuel, per_lap, laps, capacity, reserve, refuel=True)
            result = saving(fuel, per_lap, laps, capacity, reserve, refuel=True, limit=1)
            key = (fuel, per_lap, laps, capacity, reserve)
            if now['state'] == 'reicht':
                assert shown(result) == {'note': 'reicht ohne Sparen'}, key
                continue
            goal = now['stops'] - 1 if now['stops'] else 0
            goals[goal] = goals.get(goal, 0) + 1
            assert result['target'] == pytest.approx(by_search(fuel, per_lap, laps, capacity, reserve, goal), abs=1e-6), key
            assert result['saving'] == near(per_lap - result['target']) and result['saving'] > 0, key
            # At the target the plan has the stops named, the one aimed at or fewer.
            there = plan(fuel, result['target'], laps, capacity, reserve, refuel=True)
            assert there['stops'] == result['stops'] <= goal and (there['state'] == 'reicht') == (goal == 0), key
            fewer += result['stops'] < goal
    # The grid holds enough of every kind: no stop, one and two stops aimed at,
    # and targets that take more than one stop off.
    assert goals[0] >= 50 and goals[1] >= 50 and goals[2] >= 20 and fewer >= 5, (goals, fewer)


def test_command_prints_what_one_lap_more_asks_to_save(monkeypatch, capsys):
    # The made-up race of test_fuel_replay: 30 l, 2 l a lap, 2.5 l in lap 6.
    meta = {'sessions': ['Race'], 'hz': HZ}
    monkeypatch.setattr(module, 'read_ibt', lambda path: (meta, recording()))
    assert main(['race.ibt', '13.2', '10']) == 0
    printed = capsys.readouterr().out.split('\n')
    assert printed[12] == '' and 'Sparpotenzial laut Angabe: 10.0 %.' in printed[13]
    assert printed[14] == 'Wie viel sich sparen lässt, ist nicht gemessen; die Angabe kommt vom Aufruf.'
    assert printed[15].split() == ['Runde', 'Mittel', 'Ersparnis', 'Anteil', 'Sparziel', 'Grund']
    # Lap 1: 28 l, 8 laps with the one more: (28 - 13.2) / 8 = 1.85 l, 0.15 l less, 7.5 %.
    assert printed[16].split() == ['1', '2.000', '0.150', '7.5%', '1.850']
    # Lap 2: 26 l, 7 laps: 12.8 / 7 = 1.829 l, 0.171 l less, 8.6 %.
    assert printed[17].split() == ['2', '2.000', '0.171', '8.6%', '1.829']
    # Lap 6: 17.5 l, 12.5 / 6 = 2.083 l a lap, 3 laps: 4.3 / 3 = 1.433 l, 0.65 l less, 31.2 %.
    assert printed[21].split() == ['6', '2.083', '0.650', '31.2%', '-', 'über', 'dem', 'Sparpotenzial']
    assert len(printed) == 24 and printed[23] == ''

    assert main(['race.ibt', '11.5', '10']) == 0
    # 12 l left after one lap more are above a reserve of 11.5 l.
    assert capsys.readouterr().out.split('\n')[16].split() == ['1', '2.000', '-', '-', '-', 'reicht', 'ohne', 'Sparen']
    assert main(['race.ibt', '13.2']) == 0
    assert 'Sparziel' not in capsys.readouterr().out
    assert main(['race.ibt', '13.2', '101']) == 2 and main(['race.ibt', '13.2', '-1']) == 2 and main(['race.ibt', '13.2', 'x']) == 2


@pytest.mark.parametrize('fuel, laps_left, remaining, still, capacity, laps, seconds', [
    # 2 l and 100 s a lap, 2 l a second at the stop. 10 l last five laps.
    (10, 10, 950, 30, 40, 10, 35),       # nine laps and the stop take 935 s: a tenth is driven
    (10, 10, 935, 30, 40, 9, 34),        # they take as long as the clock runs: no tenth. 8 l for nine laps
    (10, 10, 930, 30, 40, 9, 34),
    (10, 10, 950, 250, 40, 7, 252),      # a stop that costs more than two laps
    (10, 12, 1190, 30, 10, 12, 67),      # a tank of 10 l: two stops and 14 l
    (10, 12, 1160, 30, 10, 11, 66),
    (10, 11, 1005, 30, 10, 10, 35),      # a lap less, and one stop is enough
    (18, 10, 910, 30, 40, 10, None),     # nine laps with the stop, but nine need none: without it there are ten
    (20, 10, 910, 30, 40, 10, None)])    # no stop needed
def test_the_time_of_the_stops_is_taken_off_the_race(fuel, laps_left, remaining, still, capacity, laps, seconds):
    found = laps_with_stops(fuel, 2, laps_left, remaining, 100, (still, 2), capacity, 0, True)
    assert found == (laps, seconds if seconds is None else near(seconds))


@pytest.mark.parametrize('laps_left, remaining, capacity, laps, seconds', [
    (10, 950, 40, 9, 54),                # ten laps take 900 + 30 + 20 + 5 s, nine 800 + 54 s
    (10, 960, 40, 10, 55),
    (12, 1190, 10, 11, 106)])            # two stops, and new tyres at both: 2 x 50 + 6 s
def test_new_tyres_are_added_at_every_stop(laps_left, remaining, capacity, laps, seconds):
    assert laps_with_stops(10, 2, laps_left, remaining, 100, (30, 2), capacity, 0, True, tyres=20) == (laps, near(seconds))


@pytest.mark.parametrize('standing, litres', [
    (27.72, 12.0), (46.58, 63.6), (45.33, 54.85), (39.28, 40.0), (30.35, 20.0), (36.78, 40.0)])
def test_the_time_for_tyres_is_that_of_the_recorded_stops(standing, litres):
    # Standing without service 1.46 s, as at the two stops for fuel only.
    assert 1.46 + litres / 2.6 + TYRE_TIME['Ferrari 296 GT3'] == pytest.approx(standing, abs=1.6)


def test_the_laps_stay_as_they_are_without_a_cost_or_a_stop():
    assert laps_with_stops(10, 2, 10, 930, 100, None, 40, 0, True) == (10, None)
    for refuel in (None, False):
        assert laps_with_stops(10, 2, 10, 930, 100, (30, 2), 40, 0, refuel) == (10, None)
    # The size of the tank is not known; no stop keeps a reserve of 9 l.
    assert laps_with_stops(10, 2, 10, 930, 100, (30, 2), None, 0, True) == (10, None)
    assert laps_with_stops(10, 2, 10, 930, 100, (30, 2), 40, 9, True) == (10, None)
    # The reserve is filled up too: 8 l and 2 l for nine laps.
    assert laps_with_stops(10, 2, 10, 930, 100, (30, 2), 40, 2, True) == (9, near(35))


def test_a_stop_only_for_the_reserve_takes_no_lap_off():
    # 25.7 l at 2.8 l a lap: nine laps leave .5 l, less than the reserve of 1 l. With a stop for that
    # there would be nine laps, but a driver who leaves it out has to do ten, and those need 28 l.
    assert laps_with_stops(25.7, 2.8, 10, 980, 107.5, (21.5, 2.59), 52, 1, True) == (10, None)
    # Without a reserve the same, with less in the tank the stop has to be made.
    assert laps_with_stops(25.7, 2.8, 10, 980, 107.5, (21.5, 2.59), 52, 0, True) == (10, None)
    assert laps_with_stops(25.0, 2.8, 10, 980, 107.5, (21.5, 2.59), 52, 1, True) == (9, near(21.5 + 1.2 / 2.59))


def test_the_cost_of_a_stop_at_spa():
    # Driving through 16.62 s and standing without service as at Monza, 1.46 s.
    assert STOP_COST['Ferrari 296 GT3', 'spa 2024 up'] == (pytest.approx(18.08, abs=.05), 2.59)


@pytest.mark.parametrize('litres, lost', [(32, 34.03), (38, 35.96)])
def test_the_cost_of_a_stop_is_that_of_the_recorded_ones(litres, lost):
    still, rate = STOP_COST['Ferrari 296 GT3', 'monza full']
    assert still + litres / rate == pytest.approx(lost, abs=.5)
