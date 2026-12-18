"""Fuel forecast after every lap of a race.

The recording here is made up, not cut from a real race: 180 seconds at
10 Hz, one race session, every event placed by hand. All expected values
follow from this table, not from the code.

    sample    0   recording begins, race under way, 160 s on the race clock
             50   crosses the line: the start, 30 l in the tank
            250   lap 1          (20 s a lap up to lap 5)
            450   lap 2
            650   lap 3
            850   lap 4
           1050   lap 5
           1300   lap 6          (25 s)
           1500   lap 7          (20 s)
           1600   the race clock runs out and reads -1 from then on
           1650   chequered flag is shown
           1700   lap 8: the finish
           1799   last sample

From the start the tank loses 0.01 l per sample: 2 l in a 20 s lap, 2.5 l in
lap 6, 13.5 l left at the finish. The clock reads 160 - sample / 10.

The tank that reads empty and the tank that is filled up are simulated; no
recording of either has been looked at yet.
"""
import numpy as np
import pytest

from engineer.replay import fuel as module
from engineer.replay.fuel import forecast, main, replay, report

HZ = 10
SAMPLES = 1800
CROSSINGS = [50, 250, 450, 650, 850, 1050, 1300, 1500, 1700]
FORECAST = ('lap', 'index', 'fuel', 'remaining', 'used', 'per_lap', 'pace', 'laps_left', 'rest', 'rest_extra')


def recording(crossings=CROSSINGS, tank=30.0):
    i = np.arange(SAMPLES)
    position = np.zeros(SAMPLES)
    edges = [0, *crossings, SAMPLES]
    for a, b in zip(edges, edges[1:]):
        position[a:b] = (i[a:b] - a) / (b - a) * .999
    remaining = 160 - i / HZ
    remaining[remaining < 0] = -1
    return {
        'SessionTick': 5000 + i,
        'SessionNum': np.zeros(SAMPLES, dtype=int),
        'SessionState': np.where(i < 1650, 4, 5),
        'SessionFlags': np.where(i >= 1650, 1, 0).astype('u4'),
        'LapDistPct': position.astype('f4'),
        'FuelLevel': (tank - np.clip(i - 50, 0, None) / 100).astype('f4'),
        'OnPitRoad': np.zeros(SAMPLES, dtype=bool),
        'SessionTimeRemain': remaining,
        'SessionLapsTotal': np.full(SAMPLES, 32767),
    }


def near(value):
    return pytest.approx(value, abs=1e-4)


def test_one_forecast_per_crossing_before_the_finish():
    whole, rows = replay(recording(), session=0, hz=HZ)
    assert whole['finish']['index'] == 1700 and len(whole['laps']) == 8
    assert [row['index'] for row in rows] == CROSSINGS[:-1]
    assert [row['lap'] for row in rows] == [0, 1, 2, 3, 4, 5, 6, 7]

    # At the start nothing has been driven: 30 l, 155 s, no forecast.
    start = rows[0]
    assert (start['fuel'], start['remaining']) == (near(30), near(155))
    assert [start[key] for key in ('used', 'per_lap', 'pace', 'laps_left', 'rest', 'rest_extra', 'error')] == [None] * 7

    # Laps 1 to 5: 2 l and 20 s a lap. Clock 135, 115, 95, 75, 55 s, so
    # 6.75, 5.75, 4.75, 3.75, 2.75 laps: 7, 6, 5, 4, 3 to go, eight in all.
    for row, tank, clock, left in zip(rows[1:6], (28, 26, 24, 22, 20), (135, 115, 95, 75, 55), (7, 6, 5, 4, 3)):
        assert (row['fuel'], row['remaining'], row['used']) == (near(tank), near(clock), near(2))
        assert (row['per_lap'], row['pace'], row['laps_left']) == (near(2), near(20), left)
        # tank - left * 2 is 14 every time, one lap more leaves 12; really 13.5.
        assert (row['rest'], row['rest_extra']) == (near(14), near(12))
        assert (row['error'], row['error_extra']) == (near(.5), near(-1.5))

    # Lap 6: 125 s and 12.5 l over six laps, 30 s left: 1.44 laps, 2 to go.
    six = rows[6]
    assert (six['used'], six['per_lap'], six['pace'], six['laps_left']) == (near(2.5), near(12.5 / 6), near(125 / 6), 2)
    assert (six['rest'], six['rest_extra']) == (near(17.5 - 25 / 6), near(17.5 - 37.5 / 6))
    assert six['error'] == near(17.5 - 25 / 6 - 13.5)
    # Lap 7: 145 s and 14.5 l over seven laps, 10 s left: 1 to go.
    seven = rows[7]
    assert (seven['per_lap'], seven['pace'], seven['laps_left']) == (near(14.5 / 7), near(145 / 7), 1)
    assert (seven['rest'], seven['rest_extra']) == (near(15.5 - 14.5 / 7), near(15.5 - 29 / 7))

    assert [row['laps_left_real'] for row in rows] == [8, 7, 6, 5, 4, 3, 2, 1]
    assert all(row['lasted'] is True for row in rows)


def test_laps_to_go_from_clock_and_pace():
    def laps_left(remaining):
        # One lap of 30 s and 2 l driven, 8 l in the tank.
        points = [{'index': 0, 'time': 0.0, 'fuel': 10.0}, {'index': 300, 'time': 30.0, 'fuel': 8.0}]
        return forecast(points, remaining)

    assert laps_left(59)['laps_left'] == 2
    assert laps_left(60)['laps_left'] == 2
    assert laps_left(60.5)['laps_left'] == 3
    # Clock run out, no flag yet: the lap under way still has to be finished.
    assert laps_left(0)['laps_left'] == 1
    assert laps_left(-1)['laps_left'] == 1
    # 59 s: two laps of 2 l leave 4 l, a third leaves 2 l.
    assert (laps_left(59)['rest'], laps_left(59)['rest_extra']) == (near(4), near(2))
    # 100 s: four laps need all 8 l, a fifth is 2 l short.
    assert (laps_left(100)['rest'], laps_left(100)['rest_extra']) == (near(0), near(-2))


def test_laps_one_to_five_do_not_depend_on_what_follows():
    original = replay(recording(), session=0, hz=HZ)[1]

    # After the crossing that ends lap 5 everything is different: shorter
    # laps, five times the consumption, another clock, the flag at once.
    data = recording(crossings=CROSSINGS[:6] + [1150, 1250, 1350, 1450, 1550, 1650, 1750])
    after = np.arange(SAMPLES) > 1050
    data['FuelLevel'] = np.where(after, 20 - (np.arange(SAMPLES) - 1050) * .05, data['FuelLevel']).astype('f4')
    data['SessionTimeRemain'] = np.where(after, data['SessionTimeRemain'] + 300, data['SessionTimeRemain'])
    data['SessionFlags'] = np.where(np.arange(SAMPLES) >= 1300, 1, 0).astype('u4')
    changed = replay(data, session=0, hz=HZ)[1]

    def forecasts(rows):
        return [{key: row[key] for key in FORECAST} for row in rows]

    assert forecasts(changed)[:6] == forecasts(original)[:6]
    assert forecasts(changed)[6] != forecasts(original)[6]
    assert changed[5]['error'] != original[5]['error']  # hindsight does differ

    # The same holds when the recording simply stops at that crossing.
    cut = {name: values[:1051] for name, values in recording().items()}
    whole, rows = replay(cut, session=0, hz=HZ)
    assert whole['finish'] is None
    assert forecasts(rows) == forecasts(original)[:6]
    assert all(row['lasted'] is None and row['error'] is None for row in rows)


def test_enough_shown_wrongly_is_counted_when_the_tank_runs_empty():
    # Simulated: the tank reads 0 from sample 1400, the car never reaches the
    # line again. Laps 1 to 6 each forecast 13 to 14 l at the finish.
    data = recording(crossings=CROSSINGS[:7])
    data['FuelLevel'][1400:] = 0
    whole, rows = replay(data, session=0, hz=HZ)
    assert whole['finish'] is None and len(rows) == 7
    assert all(row['lasted'] is False and row['error'] is None for row in rows)
    printed = report(whole, rows)
    assert 'Zielrest tatsächlich: unbekannt, keine Zieldurchfahrt' in printed
    assert 'Prognosen: 7, davon gegen den Ausgang beurteilbar: 6' in printed
    assert '„reicht“ fälschlich: 6\n' in printed
    assert '„reicht nicht“ fälschlich: 0' in printed
    assert 'Rundenzahl daneben: unbekannt' in printed


def test_not_enough_shown_wrongly_is_counted_when_the_car_finishes():
    # Lap 1 burns 4 l instead of 2 (0.02 l per sample), the tank starts at
    # 20.2 l and holds 20.2 - 4 - 14.5 = 1.7 l at the finish.
    data = recording(tank=20.2)
    i = np.arange(SAMPLES)
    data['FuelLevel'] = (data['FuelLevel'] - np.clip(i - 50, 0, 200) / 100).astype('f4')
    whole, rows = replay(data, session=0, hz=HZ)
    assert whole['finish']['fuel'] == near(1.7)
    # Mean per lap 4, 3, 8/3, 2.5, 2.4 l with 7, 6, 5, 4, 3 laps to go.
    assert [row['rest'] for row in rows[1:6]] == [near(16.2 - 28), near(14.2 - 18), near(12.2 - 40 / 3),
                                                 near(10.2 - 10), near(8.2 - 7.2)]
    printed = report(whole, rows)
    assert '„reicht nicht“ fälschlich: 3' in printed
    # The car finished without a stop, so "enough" could not have been wrong.
    assert '„reicht“ fälschlich: 0 (zwangsläufig: von jeder beurteilten Prognose bis ins Ziel stieg der Tank nie und war nie leer)\n' in printed
    assert 'Rundenzahl daneben: 0' in printed


def test_a_tank_that_rises_makes_the_forecast_unknown():
    # Simulated: 10 l are added at sample 1100, in lap 6.
    data = recording()
    data['FuelLevel'][1100:] += 10
    whole, rows = replay(data, session=0, hz=HZ)
    # Up to lap 5 nothing has happened yet, the forecast stands as before.
    assert rows[5]['rest'] == near(14)
    # From lap 6 on the tank is fuller than a lap earlier: no forecast.
    assert rows[6]['used'] == near(-7.5)
    assert [rows[6][key] for key in ('per_lap', 'laps_left', 'rest', 'rest_extra')] == [None] * 4
    assert rows[7]['rest'] is None
    # Whether the earlier forecasts would have held cannot be told any more.
    assert all(row['lasted'] is None and row['error'] is None for row in rows[:6])
    printed = report(whole, rows)
    assert 'Prognosen: 8, davon gegen den Ausgang beurteilbar: 0' in printed
    assert '„reicht“ fälschlich: 0\n' in printed


def test_a_small_top_up_leaves_only_the_later_forecasts_to_judge():
    # Simulated: 1 l is added at sample 1100, less than lap 6 burns. At the
    # line the tank is still 1.5 l lower than a lap before, so the forecast
    # goes on: 18.5 l, 11.5 l over six laps, 2 laps to go.
    data = recording()
    data['FuelLevel'][1100:] += 1
    whole, rows = replay(data, session=0, hz=HZ)
    assert (rows[6]['used'], rows[6]['rest']) == (near(1.5), near(18.5 - 23 / 6))
    # Before the top-up nobody can tell whether the fuel would have lasted,
    # after it the tank only fell: 14.5 l at the finish.
    assert [row['lasted'] for row in rows] == [None] * 6 + [True, True]
    assert rows[5]['error'] is None and rows[6]['error'] == near(18.5 - 23 / 6 - 14.5)
    printed = report(whole, rows)
    assert 'Prognosen: 8, davon gegen den Ausgang beurteilbar: 2' in printed
    # The remark speaks of the judged forecasts only, not of the whole race.
    assert ('„reicht“ fälschlich: 0 (zwangsläufig: von jeder beurteilten Prognose bis ins Ziel '
            'stieg der Tank nie und war nie leer)\n') in printed


def test_wrong_number_of_laps_is_counted():
    # Lap 1 takes 30 s instead of 20, so every later crossing comes 100
    # samples later. The clock still runs out at 1600; lap 8 ends at 1750.
    crossings = [50, 350, 550, 750, 950, 1150, 1350, 1550, 1750]
    whole, rows = replay(recording(crossings=crossings), session=0, hz=HZ)
    assert len(whole['laps']) == 8
    # After lap 1: 125 s on the clock, 30 s a lap: 4.17 laps, 5 to go. Really 7.
    assert (rows[1]['laps_left'], rows[1]['laps_left_real']) == (5, 7)
    # After lap 2: 105 s, 25 s a lap: 4.2 laps, 5 to go. Really 6.
    assert (rows[2]['laps_left'], rows[2]['laps_left_real']) == (5, 6)
    # Laps 3 to 7: 85, 65, 45, 25, 5 s at 23.33, 22.5, 22, 21.67, 21.43 s a
    # lap: 4, 3, 3, 2, 1 to go against 5, 4, 3, 2, 1.
    assert [row['laps_left'] for row in rows[3:]] == [4, 3, 3, 2, 1]
    assert 'Rundenzahl daneben: 4' in report(whole, rows)


def test_missing_clock_and_lap_races_are_refused():
    data = recording()
    del data['SessionTimeRemain']
    with pytest.raises(ValueError, match='es fehlt SessionTimeRemain'):
        replay(data, session=0, hz=HZ)
    # Without the lap limit a race over a set number of laps would pass for a
    # timed race.
    data = recording()
    del data['SessionLapsTotal']
    with pytest.raises(ValueError, match='es fehlt SessionLapsTotal'):
        replay(data, session=0, hz=HZ)
    data = recording()
    data['SessionLapsTotal'] = np.full(SAMPLES, 20)
    with pytest.raises(ValueError, match='feste Rundenzahl'):
        replay(data, session=0, hz=HZ)
    # Without a start there is nothing to forecast.
    whole, rows = replay(recording(), session=3, hz=HZ)
    assert whole['start'] is None and rows == []


def test_command_prints_the_table(monkeypatch, capsys):
    meta = {'sessions': ['Race'], 'hz': HZ}
    monkeypatch.setattr(module, 'read_ibt', lambda path: (meta, recording()))
    assert main(['race.ibt']) == 0
    printed = capsys.readouterr().out
    assert 'Zielrest tatsächlich: 13.500 l nach 8 Rennrunden' in printed
    # Start: 30 l, 155 s = 02:35,00, eight laps really to go, no forecast.
    assert ('    0   30.000       -       -  02:35,00     -     8'
            '         -        -       -         -        -       -') in printed
    # Lap 1: 28 l, 2 l used, 135 s = 02:15,00, 7 to go, 14 l (+0.5), 12 l (-1.5).
    assert ('    1   28.000   2.000   2.000  02:15,00     7     7'
            '    14.000   +0.500      ja    12.000   -1.500      ja') in printed
    assert 'Prognosen: 8, davon gegen den Ausgang beurteilbar: 7' in printed
    assert 'Die Spalten real (Runden, die wirklich noch kamen) und Fehler stehen erst nach dem Rennen fest.' in printed
    assert '„reicht“ fälschlich: 0 (zwangsläufig:' in printed and 'Rundenzahl daneben: 0' in printed

    monkeypatch.setattr(module, 'read_ibt', lambda path: ({'sessions': ['Practice'], 'hz': HZ}, recording()))
    assert main(['race.ibt']) == 1
    assert 'kein Rennen' in capsys.readouterr().out
    assert main([]) == 2
