"""Window means on a made-up track: 100 m long, a row every 2 m at 1, 3, ... 99 m.

A window of ±10 m around metre 51 therefore holds the eleven rows 41 ... 61,
both edges included. Every expected mean is worked out by hand; the comment
next to it says how."""
import struct

import numpy as np
import pytest

import tests.test_continuity as recordings
from engineer.aero.windows import check_units, compare, laps, main, windows
from tests.test_continuity import write_ibt

PLACES = range(1, 100, 2)
# 70 m/s = 252 km/h; front (30 + 34) / 2 = 32 mm; rear (40 + 50) / 2 = 45 mm.
USUAL = {'SessionNum': 0, 'OnPitRoad': False, 'Speed': 70.0, 'Throttle': 1.0, 'Brake': 0.0,
         'LFrideHeight': .030, 'RFrideHeight': .034, 'LRrideHeight': .040, 'RRrideHeight': .050}
KINDS = {'SessionTick': 'i', 'SessionNum': 'i', 'Lap': 'i', 'OnPitRoad': '?', 'LapDist': 'f',
         'LapDistPct': 'f', 'Speed': 'f', 'Throttle': 'f', 'Brake': 'f', 'LFrideHeight': 'f',
         'RFrideHeight': 'f', 'LRrideHeight': 'f', 'RRrideHeight': 'f'}
UNITS = {'LapDist': 'm', 'LapDistPct': '%', 'Speed': 'm/s', 'Throttle': '%', 'Brake': '%',
         'LFrideHeight': 'm', 'RFrideHeight': 'm', 'LRrideHeight': 'm', 'RRrideHeight': 'm'}
TYPES = {'i': 'i4', '?': '?', 'f': 'f4'}
GAS, BRAKE, SPEED = ('Gas nicht über 98 %', 'Bremse nicht unter 1 %', 'Tempo nicht über 220 km/h')


def lap(number, changes=None, places=PLACES):
    """changes: {metre: {channel: value}}"""
    return [{**USUAL, 'Lap': number, 'LapDist': float(x), 'LapDistPct': x / 100,
             **(changes or {}).get(x, {})} for x in places]


def numbered(*parts):
    return [{'SessionTick': 10 + i, **row} for i, row in enumerate(sum(parts, []))]


def channels(rows):
    return {name: np.array([row[name] for row in rows], dtype=TYPES[kind])
            for name, kind in KINDS.items()}


def drive():
    return numbered(
        lap(0, places=range(31, 100, 2)),               # the recording begins at 31 m
        lap(1),
        # 81 instead of 70 m/s in one of eleven rows: mean 70 + 11 / 11 = 71 m/s = 255.6 km/h.
        # LF 52 instead of 30 mm in one row: front 43 instead of 32 there, mean 32 + 11 / 11 = 33.
        # RR 72 instead of 50 mm in one row: rear 56 instead of 45 there, mean 45 + 11 / 11 = 46.
        # The rows at 39 and 63 m lie 12 m away and must not count.
        lap(2, {41: {'Speed': 81.0}, 61: {'LFrideHeight': .052}, 51: {'RRrideHeight': .072},
                39: {'Speed': 10.0, 'Throttle': 0.0}, 63: {'LRrideHeight': .9, 'Brake': 1.0}}),
        lap(3, {41: {'Throttle': .5}}),
        lap(4, {61: {'Brake': .02}}),
        lap(5, {51: {'Speed': 61.0}}),                  # 219.6 km/h
        lap(6, {5: {'OnPitRoad': True}}),               # far from the window
        lap(7, places=range(1, 72, 2)))                 # ends at 71 m, past the window


def test_means_and_reasons_lap_by_lap():
    result = windows(channels(drive()), [51])
    assert [(e['lap'], e['reason'], e['rows']) for e in result] == [
        (0, 'nicht von Linie zu Linie', 11), (1, '', 11), (2, '', 11), (3, GAS, 11),
        (4, BRAKE, 11), (5, SPEED, 11), (6, 'Boxengasse', 11), (7, 'nicht von Linie zu Linie', 11)]
    assert [result[1][k] for k in ('speed', 'front', 'rear')] == pytest.approx(
        [252, 32, 45], abs=1e-4)
    assert [result[2][k] for k in ('speed', 'front', 'rear')] == pytest.approx(
        [255.6, 33, 46], abs=1e-4)
    for e in result:
        if e['reason']:
            assert (e['speed'], e['front'], e['rear']) == (None, None, None)


def test_the_limits_can_be_changed_and_several_reasons_are_named():
    data = channels(numbered(lap(0), lap(1, {51: {'Throttle': .5, 'Brake': .5, 'Speed': 59.0}}),
                             lap(2)))
    assert windows(data, [51])[1]['reason'] == ', '.join([GAS, BRAKE, SPEED])
    # 59 instead of 70 m/s in one of eleven rows: mean 69 m/s = 248.4 km/h.
    loose = windows(data, [51], throttle=40, brake=60, speed=200)[1]
    assert loose['reason'] == ''
    assert loose['speed'] == pytest.approx(248.4, abs=1e-4)
    # ±2 m around 45: rows 43, 45, 47, none of them changed.
    narrow = windows(data, [45], half=2)[1]
    assert (narrow['rows'], narrow['reason']) == (3, '')


def test_a_value_exactly_at_the_limit_does_not_count():
    # Stored as 32-bit numbers: .98 becomes slightly more, .01 slightly less.
    data = channels(numbered(lap(0), lap(1, {51: {'Throttle': .98}}),
                             lap(2, {51: {'Brake': .01}}), lap(3)))
    assert [e['reason'] for e in windows(data, [51])[1:3]] == [GAS, BRAKE]


def test_the_speed_limit_itself_is_not_above_it():
    # 70 m/s is exactly 252 km/h; the limit is 252, then 251.
    data = channels(numbered(lap(0), lap(1), lap(2)))
    assert windows(data, [51], speed=252)[1]['reason'] == 'Tempo nicht über 252 km/h'
    assert windows(data, [51], speed=251)[1]['reason'] == ''


def test_a_lap_is_numbered_by_most_of_its_rows():
    # The counter still says 0 in the first row past the line, then 1 in 49 rows.
    data = channels(numbered(lap(0), lap(1, {1: {'Lap': 0}}), lap(2)))
    assert [e['lap'] for e in laps(data)] == [0, 1, 2]


def test_a_window_without_a_row_is_missing():
    # ±0.4 m around 50: the nearest rows stand at 49 and 51.
    result = windows(channels(numbered(lap(0), lap(1), lap(2))), [50], half=.4)
    assert (result[1]['rows'], result[1]['reason']) == (0, 'keine Messzeile im Fenster')
    assert result[1]['speed'] is None


def test_a_window_reaching_over_the_line_is_refused():
    data = channels(numbered(lap(0), lap(1), lap(2)))
    windows(data, [10, 90])     # 0 to 20 and 80 to 100 just fit
    for metre in (9, 91):
        with pytest.raises(ValueError, match='Start-Ziel-Linie'):
            windows(data, [metre])


def test_lost_ticks_spoil_only_the_windows_they_touch():
    rows = numbered(lap(0), lap(1), lap(2))
    # Lap 1 loses 45 and 47 m: from 43 to 49 m are 6 m in 3 ticks, no jump.
    rows = [r for r in rows if not (r['Lap'] == 1 and r['LapDist'] in (45, 47))]
    first = [e for e in windows(channels(rows), [51, 80]) if e['lap'] == 1]
    assert [(e['rows'], e['reason']) for e in first] == [(9, 'Ticklücke im Fenster'), (10, '')]
    # Without 63 and 65 m the loss begins right behind the last row of the window.
    rows = [r for r in numbered(lap(0), lap(1), lap(2)) if r['LapDist'] not in (63, 65)]
    assert windows(channels(rows), [51])[1]['reason'] == 'Ticklücke im Fenster'


def test_laps_are_cut_at_the_line_and_a_jump_is_no_complete_lap():
    data = channels(numbered(
        lap(0, places=[97, 99]),                                        # rows 0, 1
        lap(1, {21: {'Lap': 0}, 23: {'Lap': 0}}),                       # rows 2 to 51
        lap(2, places=[*range(1, 22, 2), *range(31, 100, 2)]),          # 11 + 35 rows
        lap(3, {x: {'SessionNum': 1} for x in range(51, 100, 2)}),      # 25 + 25 rows
        lap(4, {x: {'SessionNum': 1} for x in PLACES}),
        lap(5, {1: {'SessionNum': 1}, 3: {'SessionNum': 1}, 5: {'SessionNum': 1, 'Lap': 6}},
            places=[1, 3, 5])))
    # The counter falls back to 0 for two rows of lap 1; the lap stays one lap.
    # Lap 2 goes from 21 to 31 m within one tick. The session changes in lap 3.
    # In the last stretch two of three rows say 5.
    assert laps(data) == [
        {'session': 0, 'lap': 0, 'begin': 0, 'end': 2, 'reason': 'nicht von Linie zu Linie'},
        {'session': 0, 'lap': 1, 'begin': 2, 'end': 52, 'reason': ''},
        {'session': 0, 'lap': 2, 'begin': 52, 'end': 98, 'reason': 'Positionssprung'},
        {'session': 0, 'lap': 3, 'begin': 98, 'end': 123, 'reason': 'nicht von Linie zu Linie'},
        {'session': 1, 'lap': 3, 'begin': 123, 'end': 148, 'reason': 'nicht von Linie zu Linie'},
        {'session': 1, 'lap': 4, 'begin': 148, 'end': 198, 'reason': ''},
        {'session': 1, 'lap': 5, 'begin': 198, 'end': 201, 'reason': 'nicht von Linie zu Linie'}]


def test_a_session_change_on_the_line_is_no_crossing():
    later = {x: {'SessionNum': 1} for x in PLACES}
    data = channels(numbered(lap(0), lap(1), lap(2, later), lap(3, later), lap(4, later)))
    assert [(e['lap'], e['reason']) for e in laps(data)] == [
        (0, 'nicht von Linie zu Linie'), (1, 'nicht von Linie zu Linie'),
        (2, 'nicht von Linie zu Linie'), (3, ''), (4, 'nicht von Linie zu Linie')]


def test_missing_channels_and_foreign_units_are_refused():
    data = channels(drive())
    del data['RRrideHeight']
    with pytest.raises(ValueError, match='RRrideHeight'):
        windows(data, [51])
    check_units({'Speed': 'm/s', 'LapDist': 'm'})
    with pytest.raises(ValueError, match='Speed in km/h statt m/s'):
        check_units({'Speed': 'km/h'})


def entries(*values):
    return [{'session': 0, 'lap': i, 'metre': 51, 'rows': 11, 'speed': v, 'front': f, 'rear': r,
             'reason': '' if v else GAS} for i, (v, f, r) in enumerate(values, 1)]


def test_comparison_of_three_recordings():
    first = entries((250, 30, 40), (None, None, None), (260, 33, 41), (252, 36, 45))
    second = entries((256, 31, 40), (258, 32, 43))
    place, = compare([first, second, entries((None, None, None))])
    assert place['metre'] == 51
    a, b, c = place['recordings']
    # 250, 252, 260: middle 252, sum 762 / 3 = 254. 30, 33, 36: 33 and 33. 40, 41, 45: 41 and 42.
    assert a == {'laps': 3,
                 'speed': {'median': 252, 'smallest': 250, 'largest': 260, 'mean': 254},
                 'front': {'median': 33, 'smallest': 30, 'largest': 36, 'mean': 33},
                 'rear': {'median': 41, 'smallest': 40, 'largest': 45, 'mean': 42}}
    # Two values: median and mean are both halfway, 257, 31.5 and 41.5.
    assert b['laps'] == 2 and b['speed'] == {
        'median': 257, 'smallest': 256, 'largest': 258, 'mean': 257}
    assert c == {'laps': 0, 'speed': None, 'front': None, 'rear': None}
    # 257 - 254, 31.5 - 33, 41.5 - 42; nothing to subtract from the third.
    assert place['differences'] == [
        {'earlier': 0, 'later': 1, 'speed': 3, 'front': -1.5, 'rear': -.5},
        {'earlier': 0, 'later': 2, 'speed': None, 'front': None, 'rear': None},
        {'earlier': 1, 'later': 2, 'speed': None, 'front': None, 'rear': None}]
    other = [{**e, 'metre': 60} for e in second]
    with pytest.raises(ValueError, match='denselben Metern'):
        compare([first, other])


def save(path, rows, monkeypatch, track='testring', units=UNITS):
    monkeypatch.setattr(recordings, 'drive', lambda i: rows[i])
    write_ibt(path, range(len(rows)), channels={k: (v, 1) for k, v in KINDS.items()},
              info=f'---\nWeekendInfo:\n TrackName: {track}\n'.encode())
    blob = bytearray(path.read_bytes())
    for i, name in enumerate(KINDS):    # the unit is the last text of a 144-byte table entry
        struct.pack_into('<32s', blob, 144 + 144 * i + 112, units.get(name, '').encode())
    path.write_bytes(bytes(blob))


def test_command_line(tmp_path, monkeypatch, capsys):
    one, two, other, foreign = (tmp_path / f'{name}.ibt'
                                for name in ('one', 'two', 'other', 'foreign'))
    save(one, drive(), monkeypatch)
    # All eleven rows 2 m/s faster: 72 m/s = 259.2 km/h.
    fast = {x: {'Speed': 72.0} for x in PLACES}
    save(two, numbered(lap(0), lap(1, fast), lap(2)), monkeypatch)
    save(other, drive(), monkeypatch, track='elsewhere')
    save(foreign, drive(), monkeypatch, units={**UNITS, 'Speed': 'km/h'})

    assert main([str(one), '--meter', '51', '--runden', '1-3']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == ('Fenster ±10 m, alle Zeilen mit Gas über 98 %, Bremse unter 1 %, '
                        'Tempo über 220 km/h')
    assert [line.split() for line in lines[2:5]] == [
        ['0', '1', '51', '252.000', '32.000', '45.000', '11'],
        ['0', '2', '51', '255.600', '33.000', '46.000', '11'],
        ['0', '3', '51', 'fehlt:', *GAS.split()]]

    assert main([str(one), str(two), '--meter', '51']) == 0
    printed = capsys.readouterr().out
    # One: laps 1 and 2, (252 + 255.6) / 2 = 253.8. Two: lap 1 alone, 259.2.
    assert ['[1]', '2', '253.800', '252.000', '255.600', '253.800'] in [
        line.split() for line in printed.splitlines()]
    assert '[2] minus [1]    Unterschied der Mittel +5.400' in printed
    assert 'fehlt' not in printed

    assert main([str(one), str(other), '--meter', '51']) == 1
    assert 'Verschiedene Strecken: elsewhere, testring' in capsys.readouterr().out
    assert main([str(one), '--meter', '5']) == 1
    assert 'Start-Ziel-Linie' in capsys.readouterr().out
    assert main([str(foreign), '--meter', '51']) == 1
    assert 'Speed in km/h statt m/s' in capsys.readouterr().out
