"""Ways to estimate the fuel per lap, compared on a race.

The recording is the made-up one of test_fuel_replay with a tank that
empties unevenly; nothing here is cut from a real race. All expected values
follow from this table, not from the code.

    lap                1     2     3     4     5     6     7     8 (finish)
    fuel used (l)      3     2     1     2     4    2.5    2     2
    tank after (l)    27    25    24    22    18   15.5  13.5  11.5
    laps to go         7     6     5     4     3     2     1

The laps to go are those of the fuel replay: 20 s a lap against the race
clock. FuelUsePerHour reads 270 kg/h throughout, 0.1 l a second at 0.75 kg/l.
LapLastLapTime reads 0 until the line after lap 2 and 30 s from then on, so
the pit window without lap history answers 3 l a lap from lap 2.
"""
import numpy as np
import pytest

from engineer.replay import methods as module
from engineer.replay.methods import METHODS, compare, estimates, main, report
from tests.test_fuel_replay import CROSSINGS, HZ, SAMPLES, back_over_the_line, near, recording

TANK = [30, 27, 25, 24, 22, 18, 15.5, 13.5, 11.5]


def uneven():
    data = recording()
    i = np.arange(SAMPLES)
    data['FuelLevel'] = np.interp(i, [0, *CROSSINGS, SAMPLES - 1], [30, *TANK, 10.51]).astype('f4')
    data['FuelUsePerHour'] = np.full(SAMPLES, 270.0, dtype='f4')
    data['LapLastLapTime'] = np.where(i < 450, 0, 30).astype('f4')
    return data


def column(table, method, key):
    return [entry[method][key] for entry in table]


def test_each_method_on_one_list_of_laps():
    # Median of 1, 2, 2, 2.5, 3, 4 is 2.25; the last three laps 2, 4, 2.5
    # weigh 1, 2, 3: 17.5 / 6. Without laps 270 / 0.75 / 3600 * 30 s = 3 l.
    assert estimates([3, 2, 1, 2, 4, 2.5], 270.0, 30.0, None) == {
        'Mittel': near(14.5 / 6), 'Median': near(2.25), 'Gewichtet': near(17.5 / 6),
        'Pit-Window': near(14.5 / 6), 'PW ohne Runden': near(3.0)}
    # Two laps weigh 2 and 3, one lap counts alone.
    assert estimates([3, 2], 270.0, 30.0, None)['Gewichtet'] == near(2.4)
    assert estimates([3], 270.0, 30.0, None)['Gewichtet'] == near(3.0)
    # A lap that shows no fuel used (simulated: filled up) is left out by the
    # pit window, 5 / 2, and counted by the mean, 4 / 3.
    assert estimates([3, -1, 2], 270.0, 30.0, None) == {
        'Mittel': near(4 / 3), 'Median': near(2.0), 'Gewichtet': near(7 / 6),
        'Pit-Window': near(2.5), 'PW ohne Runden': near(3.0)}
    # The car's own density: 270 / 0.6 / 3600 * 30 s.
    assert estimates([3], 270.0, 30.0, 0.6)['PW ohne Runden'] == near(3.75)


def test_no_answer_without_laps_or_without_a_lap_time():
    assert estimates([], 270.0, 0.0, None) == dict.fromkeys(METHODS)
    # Before the first lap the pit window itself falls back to the rate.
    assert estimates([], 270.0, 30.0, None) == {
        **dict.fromkeys(METHODS), 'Pit-Window': near(3.0), 'PW ohne Runden': near(3.0)}
    assert estimates([2], 270.0, 0.0, None)['PW ohne Runden'] is None


def test_fuel_per_lap_by_method_after_every_lap():
    whole, table = compare(uneven(), session=0, hz=HZ)
    assert [(entry['lap'], entry['laps_left'], entry['laps_left_real']) for entry in table] == [
        (1, 7, 7), (2, 6, 6), (3, 5, 5), (4, 4, 4), (5, 3, 3), (6, 2, 2), (7, 1, 1)]
    mean = [3, 2.5, 2, 2, 2.4, 14.5 / 6, 16.5 / 7]
    assert column(table, 'Mittel', 'per_lap') == [near(v) for v in mean]
    assert column(table, 'Pit-Window', 'per_lap') == [near(v) for v in mean]
    assert column(table, 'Median', 'per_lap') == [near(v) for v in (3, 2.5, 2, 2, 2, 2.25, 2)]
    assert column(table, 'Gewichtet', 'per_lap') == [near(v) for v in (3, 2.4, 10 / 6, 10 / 6, 17 / 6, 17.5 / 6, 2.5)]
    assert column(table, 'PW ohne Runden', 'per_lap') == [None] + [near(3.0)] * 6


def test_fuel_at_the_finish_and_its_error_by_method():
    whole, table = compare(uneven(), session=0, hz=HZ)
    assert whole['finish']['fuel'] == near(11.5)
    # Tank less laps to go times fuel per lap, e.g. lap 5: 18 - 3 * 2.4.
    rest = {
        'Mittel': [6, 10, 14, 14, 10.8, 15.5 - 14.5 / 3, 13.5 - 16.5 / 7],
        'Median': [6, 10, 14, 14, 12, 11, 11.5],
        'Gewichtet': [6, 10.6, 24 - 50 / 6, 22 - 40 / 6, 9.5, 15.5 - 17.5 / 3, 11],
        'PW ohne Runden': [None, 7, 9, 10, 9, 9.5, 10.5],
    }
    rest['Pit-Window'] = rest['Mittel']
    for method in METHODS:
        per_lap = column(table, method, 'per_lap')
        expected = [None if value is None else near(value) for value in rest[method]]
        assert column(table, method, 'rest') == expected, method
        assert column(table, method, 'rest_extra') == [
            None if value is None else near(value - burnt) for value, burnt in zip(rest[method], per_lap)], method
        assert column(table, method, 'error') == [
            None if value is None else near(value - 11.5) for value in rest[method]], method


def test_a_row_does_not_depend_on_what_follows():
    data = uneven()
    whole, table = compare(data, session=0, hz=HZ)
    # From the line after lap 5 on, the tank stands still: lap 6 burns nothing.
    data['FuelLevel'][1050:] = 18
    changed = compare(data, session=0, hz=HZ)[1]
    for before, after in zip(table[:5], changed):
        for method in METHODS:
            assert (before[method]['per_lap'], before[method]['rest']) == (after[method]['per_lap'], after[method]['rest'])


def test_errors_wait_for_a_finish():
    data = uneven()
    data['SessionFlags'][:] = 0
    whole, table = compare(data, session=0, hz=HZ)
    assert whole['finish'] is None
    assert column(table, 'Mittel', 'rest')[0] == near(6)
    assert all(entry[method]['error'] is None for entry in table for method in METHODS)
    printed = report(whole, table)
    assert printed.startswith('Zielrest tatsächlich: unbekannt, keine Zieldurchfahrt\n')
    assert '|F|' not in printed


def test_a_top_up_leaves_only_the_later_rows_an_error():
    # Simulated: half a litre goes in during lap 4, which then shows 1.5 l
    # used. The finish holds 12 l; what laps 1 to 3 forecast cannot be held
    # against it. After lap 4: 22.5 l, mean 7.5 / 4, 4 laps to go, 15 l.
    data = uneven()
    data['FuelLevel'][700:] += 0.5
    whole, table = compare(data, session=0, hz=HZ)
    assert whole['finish']['fuel'] == near(12.0)
    assert column(table, 'Mittel', 'rest')[:4] == [near(6), near(10), near(14), near(15)]
    for method in METHODS:
        assert column(table, method, 'error')[:3] == [None] * 3, method
        assert None not in column(table, method, 'error')[3:], method
    assert table[3]['Mittel']['error'] == near(3.0)
    assert report(whole, table).split('\n')[-1] == (
        '     Runden               4               4               4               4               4')


def test_missing_channel_is_named():
    data = uneven()
    del data['LapLastLapTime']
    with pytest.raises(ValueError, match='es fehlt LapLastLapTime'):
        compare(data, session=0, hz=HZ)


def test_report_shows_every_method_side_by_side():
    printed = report(*compare(uneven(), session=0, hz=HZ)).split('\n')
    assert printed[0] == 'Zielrest tatsächlich: 11.500 l nach 8 Rennrunden'
    head = 'Runde  noch          Mittel          Median       Gewichtet      Pit-Window  PW ohne Runden'
    assert printed[1:4] == ['', 'Verbrauch je Runde, geschätzt (l)', head]
    assert printed[4] == '    1     7           3.000           3.000           3.000           3.000               -'
    assert printed[8] == '    5     3           2.400           2.000           2.833           2.400           3.000'
    assert printed[11:14] == ['', 'Zielrest (l)', head]
    assert printed[18] == '    5     3          10.800          12.000           9.500          10.800           9.000'
    assert printed[21:24] == ['', 'Zielrest mit einer Runde mehr (l)', head]
    assert printed[28] == '    5     3           8.400          10.000           6.667           8.400           6.000'
    assert printed[31:34] == ['', 'Fehler des Zielrests (l), Prognose minus tatsächlich', head]
    assert printed[38] == '    5     3          -0.700          +0.500          -2.000          -0.700          -2.500'
    # Errors by lap, as printed. Mittel: -5.5 -1.5 +2.5 +2.5 -0.7 -0.833 -0.357,
    # 13.890 / 7. Median: -5.5 -1.5 +2.5 +2.5 +0.5 -0.5 0, 13 / 7. Gewichtet:
    # -5.5 -0.9 +4.167 +3.833 -2 -1.833 -0.5, 18.733 / 7. Without laps:
    # -4.5 -2.5 -1.5 -2.5 -2 -1, 14 / 6.
    assert printed[41:] == [
        ' Mittel |F|           1.984           1.857           2.676           1.984           2.333',
        'größter |F|      5.500 (R1)      5.500 (R1)      5.500 (R1)      5.500 (R1)      4.500 (R2)',
        '     Runden               7               7               7               7               6',
    ]


def test_of_equal_errors_the_earliest_lap_is_named():
    # The even recording: 2 l a lap, 2.5 l in lap 6, 13.5 l at the finish.
    # Mittel is 0.5 l too high after each of laps 1 to 5; Gewichtet is that and
    # 0.5 l too low after lap 6 (17.5 - 2 * 2.25 = 13).
    data = recording()
    data['FuelUsePerHour'] = np.full(SAMPLES, 270.0, dtype='f4')
    data['LapLastLapTime'] = np.zeros(SAMPLES, dtype='f4')
    whole, table = compare(data, session=0, hz=HZ)
    assert column(table, 'Gewichtet', 'error')[4:6] == [near(0.5), near(-0.5)]
    printed = report(whole, table).split('\n')
    assert printed[-2] == 'größter |F|      0.500 (R1)      0.500 (R1)      0.500 (R1)      0.500 (R1)               -'
    assert printed[-1] == '     Runden               7               7               7               7               -'


def test_command_prints_the_comparison(monkeypatch, capsys):
    meta = {'sessions': ['Race'], 'hz': HZ, 'session': {'DriverCarFuelKgPerLtr': '0.600'}}
    monkeypatch.setattr(module, 'read_ibt', lambda path: (meta, uneven()))
    assert main(['race.ibt']) == 0
    printed = capsys.readouterr().out
    assert 'Dichte für das Pit-Window: 0.600 kg/l aus der Aufzeichnung\n' in printed
    # 270 / 0.6 / 3600 * 30 s = 3.75 l a lap without lap history.
    assert '    5     3           2.400           2.000           2.833           2.400           3.750\n' in printed

    monkeypatch.setattr(module, 'read_ibt', lambda path: ({'sessions': ['Race'], 'hz': HZ}, uneven()))
    assert main(['race.ibt']) == 0
    printed = capsys.readouterr().out
    assert 'Dichte für das Pit-Window: 0.750 kg/l, Vorgabe von telemetry.pit_window\n' in printed
    assert '    5     3           2.400           2.000           2.833           2.400           3.000\n' in printed

    monkeypatch.setattr(module, 'read_ibt', lambda path: ({'sessions': ['Practice'], 'hz': HZ}, uneven()))
    assert main(['race.ibt']) == 1
    assert 'kein Rennen' in capsys.readouterr().out
    assert main([]) == 2
    assert main(['race.ibt', '6']) == 2


def test_no_method_takes_a_shortened_first_lap_for_a_whole_one():
    # Under way from sample 140 only: the car is past the line then, .45 into lap 1.
    data = uneven()
    data['SessionState'][:140] = 3
    table = compare(data, session=0, hz=HZ)[1]
    # Whole laps from lap 2 on: 2, 1, 2, 4, 2.5, 2 l. Two of them weigh 2 and 3.
    assert [entry['lap'] for entry in table] == [2, 3, 4, 5, 6, 7]
    mean = [2, 1.5, 5 / 3, 9 / 4, 11.5 / 5, 13.5 / 6]
    assert column(table, 'Mittel', 'per_lap') == [near(v) for v in mean]
    assert column(table, 'Pit-Window', 'per_lap') == [near(v) for v in mean]
    assert column(table, 'Median', 'per_lap') == [near(v) for v in (2, 1.5, 2, 2, 2, 2)]
    assert column(table, 'Gewichtet', 'per_lap') == [near(v) for v in (2, 7 / 5, 10 / 6, 17 / 6, 17.5 / 6, 2.5)]


def test_a_lap_with_a_stop_enters_no_method():
    # Simulated: pit road in lap 4 and 10 l more. Laps 1 to 3 burnt 3, 2 and 1 l: mean and
    # median 2, weighted 10 / 6. After lap 4: 32 l.
    data = uneven()
    data['OnPitRoad'][700:750] = True
    data['FuelLevel'][700:] += 10
    _, table = compare(data, session=0, hz=HZ)
    assert [table[3][method]['per_lap'] for method in METHODS[:3]] == [near(2), near(2), near(10 / 6)]
    assert table[3]['Mittel']['rest'] == near(32 - 4 * 2)
    # Lap 5 counts again: 4 l.
    assert table[4]['Mittel']['per_lap'] == near(10 / 4)


def test_a_line_crossed_twice_enters_no_method():
    data = {**uneven(), 'LapDistPct': back_over_the_line(850, 1050)['LapDistPct']}
    table = compare(data, session=0, hz=HZ)[1]
    # The fuel per lap of the table, lap by lap.
    assert column(table, 'Mittel', 'per_lap') == [near(v) for v in (3, 2.5, 2, 2, 2.4, 14.5 / 6, 16.5 / 7)]
    assert column(table, 'Gewichtet', 'per_lap') == [near(v) for v in (3, 2.4, 10 / 6, 10 / 6, 17 / 6, 17.5 / 6, 2.5)]
