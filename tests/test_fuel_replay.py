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
from engineer.replay.fuel import decision, forecast, main, one_lap_more, replay, report, settled

HZ = 10
SAMPLES = 1800
CROSSINGS = [50, 250, 450, 650, 850, 1050, 1300, 1500, 1700]
FORECAST = ('lap', 'index', 'fuel', 'remaining', 'used', 'counted', 'per_lap', 'pace', 'laps_left', 'rest', 'rest_extra')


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
        'SessionLapsRemainEx': np.full(SAMPLES, 32767),
    }


def over_laps(data, total=8):
    """The race over `total` laps with the seven days on the clock the sim shows for no limit of time."""
    done = np.searchsorted(CROSSINGS, np.arange(SAMPLES), side='right') - 1
    return {**data, 'SessionLapsRemainEx': total - np.clip(done, 0, None),
            'SessionTimeRemain': np.full(SAMPLES, 604800.0)}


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

    # Lap 6: 12.5 l over six laps. It took 25 s, the two before it 20 s; 30 s left: 1.5 laps, 2 to go.
    six = rows[6]
    assert (six['used'], six['per_lap'], six['pace'], six['laps_left']) == (near(2.5), near(12.5 / 6), near(20), 2)
    assert (six['rest'], six['rest_extra']) == (near(17.5 - 25 / 6), near(17.5 - 37.5 / 6))
    assert six['error'] == near(17.5 - 25 / 6 - 13.5)
    # Lap 7: 14.5 l over seven laps, the fastest of the last three of 20 s; 10 s left: 1 to go.
    seven = rows[7]
    assert (seven['per_lap'], seven['pace'], seven['laps_left']) == (near(14.5 / 7), near(20), 1)
    assert (seven['rest'], seven['rest_extra']) == (near(15.5 - 14.5 / 7), near(15.5 - 29 / 7))

    assert [row['laps_left_real'] for row in rows] == [8, 7, 6, 5, 4, 3, 2, 1]
    assert all(row['lasted'] is True for row in rows)


def test_laps_to_go_from_clock_and_pace():
    def laps_left(remaining):
        # One lap of 30 s and 2 l driven, 8 l in the tank.
        points = [{'index': 0, 'time': 0.0, 'fuel': 10.0}, {'index': 300, 'time': 30.0, 'fuel': 8.0}]
        return forecast(points, remaining, 32767)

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


def test_a_lap_over_which_the_tank_rises_is_left_out():
    # Simulated: 10 l are added at sample 1100, in lap 6.
    data = recording()
    data['FuelLevel'][1100:] += 10
    whole, rows = replay(data, session=0, hz=HZ)
    # Up to lap 5 nothing has happened yet, the forecast stands as before.
    assert rows[5]['rest'] == near(14)
    # Lap 6 does not count: 27.5 l, still 2 l and 20 s a lap, 30 s left: 2 to go.
    assert (rows[6]['used'], rows[6]['counted'], rows[5]['counted']) == (near(-7.5), False, True)
    assert (rows[6]['per_lap'], rows[6]['pace'], rows[6]['laps_left']) == (near(2), near(20), 2)
    assert (rows[6]['rest'], rows[6]['rest_extra']) == (near(23.5), near(21.5))
    # Lap 7 counts again: 25.5 l, 1 to go. The finish has 23.5 l.
    assert (rows[7]['counted'], rows[7]['per_lap'], rows[7]['rest']) == (True, near(2), near(23.5))
    assert [row['error'] for row in rows[6:]] == [near(0), near(0)]
    # Whether the earlier forecasts would have held cannot be told any more.
    assert all(row['lasted'] is None and row['error'] is None for row in rows[:6])
    printed = report(whole, rows)
    assert 'Prognosen: 8, davon gegen den Ausgang beurteilbar: 2' in printed
    assert '„reicht“ fälschlich: 0 (zwangsläufig' in printed
    assert '\nRunden mit Boxengasse oder ohne sinkenden Tank zählen nicht zum Mittel.\n\nRunde ' in printed
    assert 'zählen nicht zum Mittel' not in report(*replay(recording(), session=0, hz=HZ))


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
    # From lap 2 on the fastest of the last three took 20 s. 105, 85, 65, 45, 25, 5 s on the
    # clock: 6, 5, 4, 3, 2, 1 to go, as it really was.
    assert [row['laps_left'] for row in rows[2:]] == [row['laps_left_real'] for row in rows[2:]] == [6, 5, 4, 3, 2, 1]
    assert 'Rundenzahl daneben: 1\n' in report(whole, rows)


def test_lap_from_which_the_answer_stays():
    def rows(*values):
        return [{'lap': lap, 'x': value} for lap, value in enumerate(values)]

    # No forecast at the start, then yes, no, yes, yes: settled since lap 3.
    assert settled(rows(None, 1.0, -1.0, 2.0, 3.0), 'x') == 3
    assert settled(rows(None, 1.0, 1.0, 1.0), 'x') == 1
    assert settled(rows(None, -1.0, -2.0), 'x') == 1
    # Changed at the very last forecast.
    assert settled(rows(None, 1.0, 1.0, -0.5), 'x') == 3
    # Exactly nothing left is not enough, like the lap before.
    assert settled(rows(None, 1.0, -1.0, 0.0), 'x') == 2
    # A forecast without a value ends the run, a missing last one leaves none.
    assert settled(rows(None, 1.0, None, 1.0, 1.0), 'x') == 3
    assert settled(rows(None, 1.0, None), 'x') is None
    assert settled([], 'x') is None


def test_answers_of_the_whole_race_and_one_lap_more():
    # 30 l: every forecast leaves 13 to 14 l, 11 to 12 l with one lap more.
    whole, rows = replay(recording(), session=0, hz=HZ)
    assert (settled(rows, 'rest'), settled(rows, 'rest_extra')) == (1, 1)
    # Really 13.5 l at the finish; the thirstiest lap, lap 6, burnt 2.5 l.
    assert one_lap_more(whole, rows) == near(11)
    printed = report(whole, rows)
    assert 'Aussage „reicht“: zuletzt ja, unverändert seit Runde 1\n' in printed
    assert 'Aussage „reicht mit einer Runde mehr“: zuletzt ja, unverändert seit Runde 1\n' in printed
    assert 'Eine Runde mehr hätte 11.000 l gelassen (gerechnet, nicht gefahren: Zielrest minus teuerste Rennrunde).' in printed
    assert 'Aussage „reicht mit einer Runde mehr“ dagegen falsch: 0 von 7' in printed
    # The forecasts were 14 l five times (+0.5), then 13.333 (-0.167) and
    # 13.429 (-0.071) against 13.5 l. Of the five equal errors lap 1 is named.
    assert ('Ja oder nein misst nicht, wie gut der Zielrest getroffen war: sein Fehler lag zwischen '
            '-0.167 l (Runde 6) und +0.500 l (Runde 1).') in printed
    assert printed.endswith('(Runde 1).')

    # 18.3 l: laps 1 to 5 leave tank - (laps to go + 1) * 2 = 0.3 l with one
    # lap more. Lap 6: 5.8 - 3 * 12.5 / 6 = -0.45, lap 7: 3.8 - 2 * 14.5 / 7
    # = -0.34. Really 1.8 l at the finish, 2.5 l short of one lap more: the
    # five times "enough with one lap more" were wrong.
    whole, rows = replay(recording(tank=18.3), session=0, hz=HZ)
    assert [row['rest_extra'] > 0 for row in rows[1:]] == [True] * 5 + [False] * 2
    assert (settled(rows, 'rest'), settled(rows, 'rest_extra')) == (1, 6)
    assert one_lap_more(whole, rows) == near(1.8 - 2.5)
    printed = report(whole, rows)
    assert 'Aussage „reicht mit einer Runde mehr“: zuletzt nein, unverändert seit Runde 6\n' in printed
    assert 'Eine Runde mehr hätte -0.700 l gelassen' in printed
    assert 'Aussage „reicht mit einer Runde mehr“ dagegen falsch: 5 von 7' in printed


def test_answer_that_turns_during_the_race():
    # The race of test_not_enough_shown_wrongly...: lap 1 burns 4 l, the
    # forecasts leave -11.8, -3.8, -1.13, 0.2, 1.0, 0.87, 1.34 l.
    data = recording(tank=20.2)
    data['FuelLevel'] = (data['FuelLevel'] - np.clip(np.arange(SAMPLES) - 50, 0, 200) / 100).astype('f4')
    whole, rows = replay(data, session=0, hz=HZ)
    assert [row['rest'] > 0 for row in rows[1:]] == [False] * 3 + [True] * 4
    printed = report(whole, rows)
    assert 'Aussage „reicht“: zuletzt ja, unverändert seit Runde 4\n' in printed
    # Against 1.7 l at the finish: -13.5 l after lap 1, -0.357 l after lap 7.
    assert 'sein Fehler lag zwischen -13.500 l (Runde 1) und -0.357 l (Runde 7).' in printed
    assert printed.endswith('(Runde 7).')
    # Lap 3 forecast 12.2 - 40 / 3 = -1.133 l and was 2.833 l too low.
    assert (rows[3]['rest'], rows[3]['error']) == (near(12.2 - 40 / 3), near(12.2 - 40 / 3 - 1.7))
    # Really 1.7 l at the finish, the thirstiest lap burnt 4 l.
    assert one_lap_more(whole, rows) == near(1.7 - 4)


def test_no_answer_without_a_forecast_or_a_clean_race():
    # Simulated: pit road in every lap, so there is none to go by.
    data = recording()
    data['OnPitRoad'][::100] = True
    printed = report(*replay(data, session=0, hz=HZ))
    assert 'Aussage „reicht“: keine\n' in printed
    assert 'Aussage „reicht mit einer Runde mehr“: keine\n' in printed
    assert 'sein Fehler' not in printed
    # Simulated top-up of 10 l in lap 6: nobody knows what a lap more would have left.
    data = recording()
    data['FuelLevel'][1100:] += 10
    printed = report(*replay(data, session=0, hz=HZ))
    assert 'Aussage „reicht“: zuletzt ja, unverändert seit Runde 1\n' in printed
    assert 'Eine Runde mehr: nicht beurteilbar' in printed
    # Simulated empty tank, no finish.
    data = recording(crossings=CROSSINGS[:7])
    data['FuelLevel'][1400:] = 0
    whole, rows = replay(data, session=0, hz=HZ)
    assert one_lap_more(whole, rows) is None
    printed = report(whole, rows)
    assert 'Aussage „reicht“: zuletzt ja, unverändert seit Runde 1\n' in printed
    assert 'Eine Runde mehr: nicht beurteilbar' in printed
    # A small top-up of 1 l: the fuel did not last from the start.
    data = recording()
    data['FuelLevel'][1100:] += 1
    assert one_lap_more(*replay(data, session=0, hz=HZ)) is None


def test_forecast_at_the_lap_of_a_decision():
    rows = replay(recording(), session=0, hz=HZ)[1]
    # Lap 6: 17.5 l, 12.5 / 6 = 2.083 l a lap, 2 laps to go, 13.333 l left.
    # 13.333 / 2 = 6.667 l more per lap, 3.2 times the mean. With one lap
    # more 11.25 l over 3 laps: 3.75 l, 1.8 times the mean.
    assert decision(rows, 6)[:3] == [
        'Nach Runde 6: Tank 17.500 l, Mittel 2.083 l, 2 Runden noch',
        '  Zielrest 13.333 l, reicht ja; Spielraum +6.667 l je Runde (+320.0%)',
        '  mit einer Runde mehr 11.250 l, reicht ja; Spielraum +3.750 l je Runde (+180.0%)',
    ]
    # 18.3 l, lap 6: 5.8 l, 1.633 l left over 2 laps, -0.45 l over 3 laps.
    # 0.8167 / 2.0833 = 39.2 %, -0.15 / 2.0833 = -7.2 %.
    rows = replay(recording(tank=18.3), session=0, hz=HZ)[1]
    assert decision(rows, 6)[1:3] == [
        '  Zielrest 1.633 l, reicht ja; Spielraum +0.817 l je Runde (+39.2%)',
        '  mit einer Runde mehr -0.450 l, reicht nein; Spielraum -0.150 l je Runde (-7.2%)',
    ]
    for lap in (0, 8, 99):  # the start has no forecast, lap 8 is the finish
        with pytest.raises(ValueError, match=f'Zu Runde {lap} gibt es keine Prognose'):
            decision(rows, lap)


def test_a_race_over_a_number_of_laps_ends_with_them():
    whole, rows = replay(over_laps(recording()), session=0, hz=HZ)
    assert [row['laps_left'] for row in rows] == [None, 7, 6, 5, 4, 3, 2, 1]
    assert [row['laps_left_real'] for row in rows] == [8, 7, 6, 5, 4, 3, 2, 1]
    # Lap 1: 28 l and 2 l a lap leave 14 l after seven laps and 12 l after eight.
    assert (rows[1]['rest'], rows[1]['rest_extra']) == (near(14), near(12))
    # No time in the table: there is none to run out.
    assert ('    1   28.000   2.000   2.000         -     7     7'
            '    14.000   +0.500      ja    12.000   -1.500      ja') in report(whole, rows)


@pytest.mark.parametrize('total, laps', [(5, 4), (7, 6), (8, 7), (9, 7), (20, 7)])
def test_the_limit_that_comes_first_ends_the_race(total, laps):
    # After lap 1 there are 135 s on the clock, seven laps of 20 s, and one lap less than `total` by their number.
    data = {**over_laps(recording(), total), 'SessionTimeRemain': recording()['SessionTimeRemain']}
    row = replay(data, session=0, hz=HZ)[1][1]
    assert (row['laps_left'], row['rest']) == (laps, near(28 - 2 * laps))


def test_missing_clock_and_missing_lap_limit_are_refused():
    data = recording()
    del data['SessionTimeRemain']
    with pytest.raises(ValueError, match='es fehlt SessionTimeRemain'):
        replay(data, session=0, hz=HZ)
    # Without the lap limit a race over a set number of laps would pass for a
    # timed race.
    data = recording()
    del data['SessionLapsRemainEx']
    with pytest.raises(ValueError, match='es fehlt SessionLapsRemainEx'):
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

    monkeypatch.setattr(module, 'read_ibt', lambda path: (meta, recording()))
    assert main(['race.ibt', '6']) == 0
    printed = capsys.readouterr().out
    assert 'Rundenzahl daneben: 0' in printed
    assert '\n\nNach Runde 6: Tank 17.500 l, Mittel 2.083 l, 2 Runden noch\n  Zielrest 13.333 l, reicht ja;' in printed
    assert 'Keine Empfehlung: den Verbrauch ohne Sparen kennt die Prognose nicht.' in printed
    assert main(['race.ibt']) == 0
    assert 'Nach Runde' not in capsys.readouterr().out
    assert main(['race.ibt', '8']) == 1
    assert capsys.readouterr().out == 'Zu Runde 8 gibt es keine Prognose\n'
    assert main(['race.ibt', 'sechs']) == 2
    assert main(['race.ibt', '²']) == 2
    assert main(['race.ibt', '6', '7']) == 2


def past_the_line(**changes):
    """The race of the table, under way from sample 140 only: the car is then
    90 / 200 * .999 = .4496 of a lap past the line, with 29.1 l."""
    data = recording(**changes)
    data['SessionState'][:140] = 3
    return data


def test_a_shortened_first_lap_counts_as_a_lap_but_not_for_the_means():
    whole, rows = replay(past_the_line(), session=0, hz=HZ)
    assert whole['start']['index'] == 140 and whole['start']['behind'] == near(.44955)
    assert len(whole['laps']) == 8
    assert [(row['lap'], row['index']) for row in rows] == list(enumerate([140] + CROSSINGS[1:-1]))
    assert (rows[0]['fuel'], rows[0]['remaining']) == (near(29.1), near(146))
    # Lap 1 is 110 samples and 1.1 l long: nothing to go by yet.
    for row in rows[:2]:
        assert [row[key] for key in ('used', 'per_lap', 'pace', 'laps_left', 'rest', 'rest_extra', 'error')] == [None] * 7
    # Lap 2: one whole lap, 2 l and 20 s; 115 s on the clock, 6 to go. With lap 1
    # it would be 1.55 l and 15.5 s: 8 to go.
    two = rows[2]
    assert (two['used'], two['per_lap'], two['pace'], two['laps_left']) == (near(2), near(2), near(20), 6)
    assert (two['rest'], two['error']) == (near(14), near(.5))
    # Lap 6: five whole laps, 10.5 l, the fastest of the last three of 20 s; 30 s on the clock, 2 to go.
    six = rows[6]
    assert (six['used'], six['per_lap'], six['pace'], six['laps_left']) == (near(2.5), near(2.1), near(20), 2)
    assert (six['rest'], six['rest_extra']) == (near(13.3), near(11.2))
    assert [row['laps_left_real'] for row in rows] == [8, 7, 6, 5, 4, 3, 2, 1]
    printed = report(whole, rows)
    assert 'Runde 1 begann hinter der Linie; sie zählt als Runde, aber nicht zum Mittel.\n\nRunde ' in printed
    assert 'davon gegen den Ausgang beurteilbar: 6' in printed
    assert 'begann hinter der Linie' not in report(*replay(recording(), session=0, hz=HZ))


def test_what_goes_into_the_tank_in_a_shortened_first_lap_spoils_no_later_forecast():
    # Simulated: 9 l are added at sample 200, on the way to the line that ends lap 1.
    data = past_the_line()
    data['FuelLevel'][200:] += 9
    rows = replay(data, session=0, hz=HZ)[1]
    assert rows[1]['laps_left'] is None
    assert (rows[2]['fuel'], rows[2]['per_lap'], rows[2]['rest']) == (near(35), near(2), near(23))


def test_one_lap_more_is_a_whole_lap():
    # Simulated: lap 1, 1.1 l so far, burns 3 l more. The thirstiest whole lap is still lap 6.
    data = past_the_line()
    data['FuelLevel'][200:] -= 3
    whole, rows = replay(data, session=0, hz=HZ)
    assert one_lap_more(whole, rows) == near(13.5 - 3 - 2.5)
    # A race of one shortened lap has no whole one.
    data = past_the_line()
    data['SessionFlags'][240:] = 1
    whole, rows = replay(data, session=0, hz=HZ)
    assert whole['finish']['index'] == 250 and len(rows) == 1 and rows[0]['lasted'] is True
    assert one_lap_more(whole, rows) is None
    assert 'Eine Runde mehr: nicht beurteilbar' in report(whole, rows)


def pit_stop():
    """The race of the table with a stop made up: pit road from 1000 to 1150,
    so in laps 5 and 6, a litre more burnt on the way in and 10 l filled up at
    1100. Lap 7 burns a litre more too. Tank at the lines from lap 4 on: 22,
    19, 26.5, 23.5 and at the finish 21.5 l."""
    data = recording()
    data['OnPitRoad'][1000:1150] = True
    for sample, litres in ((1000, -1), (1100, 10), (1400, -1)):
        data['FuelLevel'][sample:] += litres
    return data


def test_the_forecast_goes_on_after_a_stop():
    whole, rows = replay(pit_stop(), session=0, hz=HZ)
    assert [row['counted'] for row in rows] == [False, True, True, True, True, False, False, True]
    assert [row['used'] for row in rows[4:]] == [near(2), near(3), near(-7.5), near(3)]
    # Laps 5 and 6: 2 l and 20 s a lap as in laps 1 to 4. 55 s left: 3 to go; 30 s left: 2 to go.
    assert [(row['per_lap'], row['pace'], row['laps_left']) for row in rows[5:7]] == [
        (near(2), near(20), 3), (near(2), near(20), 2)]
    assert [row['rest'] for row in rows[5:7]] == [near(19 - 6), near(26.5 - 4)]
    # Lap 7: 8 l in laps 1 to 4 and 3 l now, five laps in all.
    assert (rows[7]['per_lap'], rows[7]['laps_left'], rows[7]['rest']) == (near(2.2), 1, near(23.5 - 2.2))
    # What was forecast before the stop cannot be held against the finish, the rest can.
    assert [row['error'] for row in rows[:6]] == [None] * 6
    assert [row['error'] for row in rows[6:]] == [near(1), near(-.2)]


def test_a_single_sample_on_pit_road_takes_the_lap_out():
    for sample, laps in ((250, [1]), (251, [2]), (450, [2])):
        data = recording()
        data['OnPitRoad'][sample] = True
        rows = replay(data, session=0, hz=HZ)[1]
        assert [row['lap'] for row in rows[1:] if not row['counted']] == laps, sample
    # A start from the pit lane: lap 1 gives no forecast, lap 2 does.
    data = recording()
    data['OnPitRoad'][:100] = True
    assert [row['laps_left'] is None for row in replay(data, session=0, hz=HZ)[1]] == [True, True] + [False] * 6


@pytest.mark.parametrize('seconds, pace, laps_left', [
    ([40], 40, 3), ([40, 20], 20, 5),                 # 100 s on the clock
    ([20, 20, 40], 20, 5), ([20, 40, 40], 20, 5),     # one or two slow laps take none off the race
    ([20, 40, 40, 40], 40, 3),                        # after the third it is the pace
    ([18, 22, 23, 24], 22, 5), ([25, 24, 22], 22, 5),
    ([20, 'pit', 40], 20, 5), ([20, 25, 26, 'pit', 30], 25, 4), ([20, 'rise', 40], 20, 5)])
def test_the_pace_is_the_fastest_of_the_last_three_laps_that_count(seconds, pace, laps_left):
    points = [{'index': 0, 'time': 0.0, 'fuel': 50.0}]
    for lap in seconds:
        before = points[-1]
        points.append({'index': before['index'] + 1, 'time': before['time'] + (10 if isinstance(lap, str) else lap),
                       'fuel': before['fuel'] + (5 if lap == 'rise' else -2)})
        if lap == 'pit':
            points[-1]['pit'] = True
    row = forecast(points, 100.0, 32767)
    assert (row['pace'], row['laps_left'], row['per_lap']) == (near(pace), laps_left, near(2))
    assert row['rest'] == near(points[-1]['fuel'] - 2 * laps_left)


def test_a_spin_does_not_take_laps_off_the_race():
    # Lap 4 takes 40 s instead of 20: lines at 650 and 1050. The clock shows 55 s: 3 to go, not 2.
    data = recording(crossings=[50, 250, 450, 650, 1050, 1300, 1500, 1700])
    row = replay(data, session=0, hz=HZ)[1][4]
    assert (row['lap'], row['remaining'], row['pace'], row['laps_left'], row['laps_left_real']) == (4, near(55), near(20), 3, 3)


def back_over_the_line(line, following):
    """The race of the table, but past the line at `line` the car rolls back over it and drives on to the
    one at `following`. Tank and clock are as they were. It is over the line again 24 samples later:
    8 samples on, 12 back to .0175 of a lap before the line, 4 to be past it."""
    data = recording()
    i = np.arange(line, following)
    way = np.interp(i, [line, line + 8, line + 20, following - 1], [0, .0425, -.0175, .999])
    data['LapDistPct'][line:following] = way % 1
    crossed = np.flatnonzero((data['LapDistPct'][:-1] > .9) & (data['LapDistPct'][1:] < .1)) + 1
    assert set(crossed) - set(CROSSINGS) == {line + 24}
    return data


@pytest.mark.parametrize('line, following', [(50, 250), (850, 1050), (1500, 1700)])
def test_a_line_crossed_twice_changes_no_forecast(line, following):
    # Taken for a lap, the 2.4 s would be the pace: at 850 with 75 s left 32 laps to go instead of 4.
    whole, rows = replay(back_over_the_line(line, following), session=0, hz=HZ)
    assert [row['index'] for row in rows] == CROSSINGS[:-1] and len(whole['laps']) == 8
    assert (whole, rows) == replay(recording(), session=0, hz=HZ)
    assert [row['laps_left'] for row in rows] == [None, 7, 6, 5, 4, 3, 2, 1]


def started_again(end=700, state=1, race=recording):
    """The race of the table up to sample `end`, then the whole of it in the same session: getting in
    the car for 20 samples, the parade for 20 more, under way from the 40th on. The ticks go on counting."""
    first, second = race(), race()
    second['SessionState'][:20], second['SessionState'][20:40] = state, 3
    data = {name: np.concatenate([values[:end], second[name]]) for name, values in first.items()}
    data['SessionTick'] = 5000 + np.arange(end + SAMPLES)
    return data


def test_a_race_started_again_is_forecast_from_its_own_laps():
    # The first attempt drove three laps. Nothing of them is left: the rows are those of the table.
    whole, rows = replay(started_again(), session=0, hz=HZ)
    assert [row['index'] for row in rows] == [700 + line for line in CROSSINGS[:-1]]
    assert whole['finish']['index'] == 700 + 1700 and len(whole['laps']) == 8
    alone = replay(recording(), session=0, hz=HZ)[1]
    assert [[row[key] for key in FORECAST if key != 'index'] for row in rows[:1]] == [
        [row[key] for key in FORECAST if key != 'index'] for row in alone[:1]]
    for row, expected in zip(rows, alone):
        for key in ('lap', 'laps_left', 'counted', 'laps_left_real'):
            assert row[key] == expected[key], key
        for key in ('fuel', 'remaining', 'used', 'per_lap', 'pace', 'rest', 'error'):
            assert row[key] == (None if expected[key] is None else near(expected[key])), key
