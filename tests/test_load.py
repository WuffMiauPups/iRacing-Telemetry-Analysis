"""Frame rate and load per recording, checked on made-up disk recordings.

The recordings are laid out by write_ibt from tests/test_continuity.py and the
channel columns are then overwritten with values chosen here, so that every
expected number can be counted by hand. The comment next to each says how."""
import struct
from pathlib import Path

import numpy as np
import pytest

from engineer.data.load import below, load, main, measure, on_track, table
from tests.fake_sim import FakeSim
from tests.test_continuity import write_ibt

CHANNELS = {'SessionTime': ('d', 1), 'SessionTick': ('i', 1), 'IsOnTrack': ('?', 1),
            'Speed': ('f', 1), 'FrameRate': ('f', 1), 'CpuUsageFG': ('f', 1),
            'CpuUsageBG': ('f', 1)}
UNITS = {'FrameRate': 'fps', 'CpuUsageFG': '%', 'CpuUsageBG': '%'}
ROWS = 3000
# Rows 0..99 stand still, rows 100..2999 are driven: 2900 rows.
MOVING = np.arange(ROWS) >= 100
RUNNING = np.where(MOVING, 20.0, 0.0)


def make(path, columns, channels=CHANNELS, units=UNITS):
    """A recording of ROWS rows at 60 Hz whose columns hold the given values
    (the others stay as write_ibt leaves them) and whose channel table
    carries the given units."""
    write_ibt(path, list(range(ROWS)), channels=channels)
    sim = FakeSim(channels)
    blob = bytearray(Path(path).read_bytes())
    start = len(blob) - sim.row_size * ROWS
    for name, values in columns.items():
        code = channels[name][0]
        for row, value in enumerate(values):
            struct.pack_into('<' + code, blob, start + row * sim.row_size + sim.offsets[name], value)
    for i, name in enumerate(channels):
        unit = units.get(name, '').encode()
        blob[144 + 144 * i + 112:144 + 144 * i + 112 + len(unit)] = unit
    Path(path).write_bytes(bytes(blob))


def frame_rate():
    """Rows 0..49 are 0, rows 50..99 are 30, rows 100..2999 are their own
    number, except that row 500 is 0."""
    values = np.arange(ROWS, dtype=float)
    values[:50], values[50:100], values[500] = 0, 30, 0
    return values


def test_below_counts_the_rows_under_the_value():
    # 1000 rows 1..1000, shuffled: 1 % is 10 rows (1..10) below, so the value 11;
    # 0.1 % is 1 row below, the value 2; 99 % is 990 rows below, the value 991.
    values = np.random.default_rng(1).permutation(np.arange(1, 1001))
    assert (below(values, 10), below(values, 1), below(values, 990)) == (11, 2, 991)
    # 200 rows: 200 * 10 // 1000 = 2 rows below 1 %, the value 3; 0 rows below 0.1 %, the minimum 1;
    # 198 rows below 99 %, the value 199.
    values = np.arange(1, 201)[::-1]
    assert (below(values, 10), below(values, 1), below(values, 990)) == (3, 1, 199)
    # One row: it is every percentile.
    assert below(np.array([7.0]), 10) == below(np.array([7.0]), 990) == 7.0


def test_on_track_uses_is_on_track_where_it_changes(tmp_path):
    # IsOnTrack is 0 in rows 0..99, so 2900 rows. The car moves from row 50 on,
    # which would be 2950 rows by speed: the speed must not matter here.
    path = tmp_path / 'a.ibt'
    moving_early = np.where(np.arange(ROWS) >= 50, 20.0, 0.0)
    make(path, dict(IsOnTrack=MOVING.astype(int), Speed=moving_early, FrameRate=frame_rate()))
    result = load(path)
    assert (result['rule'], result['selected'], result['rows']) == ('IsOnTrack', 2900, 3000)


def test_on_track_uses_speed_where_is_on_track_stays(tmp_path):
    # IsOnTrack stays 1. Speed in m/s: 0 (rows 0..99), then 2.7 (9.72 km/h,
    # not above 10) in rows 100..199, then 2.8 (10.08 km/h) in rows 200..2999: 2800 rows.
    path = tmp_path / 'b.ibt'
    speed = np.where(np.arange(ROWS) >= 200, 2.8, np.where(MOVING, 2.7, 0.0))
    make(path, dict(IsOnTrack=np.ones(ROWS, dtype=int), Speed=speed))
    result = load(path)
    assert (result['rule'], result['selected']) == ('Speed', 2800)
    # 2800 rows at 60 Hz: 46.667 s, rounded to milliseconds.
    assert result['seconds'] == 46.667


def test_numbers_of_a_recording_counted_by_hand(tmp_path):
    path = tmp_path / 'c.ibt'
    make(path, dict(IsOnTrack=np.ones(ROWS, dtype=int), Speed=RUNNING, FrameRate=frame_rate(),
                    CpuUsageFG=np.where(MOVING, np.arange(ROWS) / 4, 9999),
                    CpuUsageBG=np.where(MOVING, 0.5, 9999)))
    result = load(path)
    assert result['hz'] == 60 and result['rule'] == 'Speed'
    assert (result['rows'], result['selected']) == (3000, 2900)
    # Pairs of neighbouring rows: 2999. Equal: 49 inside rows 0..49 and 49 inside rows 50..99.
    # All others differ (also 49 -> 50, 99 -> 100, 499 -> 0 -> 501): 2999 - 98 = 2901.
    assert result['fps_changes'] == pytest.approx(2901 / 2999)
    # Rows 0..49 and row 500 are 0; the rows 50..99 are 30 and do not count as 0.
    assert result['zero_file'] == 51
    # Only row 500 is in the 2900 driven rows.
    assert result['zero_rows'] == 1

    # Driven rows without the 0: 100..499 (index 0..399) and 501..2999 (index 400..2898), 2899 values.
    # Median: index 1449 = 501 + (1449 - 400) = 1550.
    # 1 %: 2899 * 10 // 1000 = 28, index 28 is the value 128. 0.1 %: 2899 // 1000 = 2, the value 102.
    assert result['channels']['FrameRate'] == dict(unit='fps', median=1550, low1=128, low01=102)
    # CpuUsageFG is row / 4 over 2900 rows (rows 100..2999, values 25 .. 749.75).
    # Median: mean of the rows 1549 and 1550 (indexes 1449 and 1450) = (387.25 + 387.5) / 2 = 387.375.
    # 99 %: 2900 * 990 // 1000 = 2871, row 100 + 2871 = 2971, value 2971 / 4 = 742.75.
    assert result['channels']['CpuUsageFG'] == dict(unit='%', median=387.375, p99=742.75)
    assert result['channels']['CpuUsageBG'] == dict(unit='%', median=0.5, p99=0.5)
    # GpuUsage is not in the file: no entry at all.
    assert set(result['channels']) == {'FrameRate', 'CpuUsageFG', 'CpuUsageBG'}


def test_units_come_from_the_channel_table(tmp_path):
    path = tmp_path / 'd.ibt'
    make(path, dict(Speed=RUNNING, FrameRate=np.full(ROWS, 60.0)),
         units=dict(FrameRate='Hz', CpuUsageFG='load'))
    channels = load(path)['channels']
    assert (channels['FrameRate']['unit'], channels['CpuUsageFG']['unit']) == ('Hz', 'load')
    assert channels['CpuUsageBG']['unit'] == ''


def test_missing_channels_and_empty_selection(tmp_path):
    # No FrameRate in the file: no entry, no share of changes.
    small = {k: v for k, v in CHANNELS.items() if k != 'FrameRate'}
    path = tmp_path / 'e.ibt'
    make(path, dict(Speed=RUNNING), channels=small)
    result = load(path)
    assert result['fps_changes'] is None and 'FrameRate' not in result['channels']
    # The car never moves: the rows are 0, the values are None.
    path = tmp_path / 'f.ibt'
    make(path, dict(Speed=np.zeros(ROWS), FrameRate=np.full(ROWS, 60.0)))
    result = load(path)
    assert result['selected'] == 0 and result['seconds'] == 0
    assert result['channels']['FrameRate'] == dict(unit='fps', median=None, low1=None, low01=None)
    assert result['channels']['CpuUsageFG'] == dict(unit='%', median=None, p99=None)
    # Neither IsOnTrack that changes nor Speed: no rule to choose rows by.
    with pytest.raises(ValueError, match='Speed'):
        on_track({'IsOnTrack': np.ones(5)})
    only = tmp_path / 'g.ibt'
    make(only, {}, channels={'SessionTime': ('d', 1), 'FrameRate': ('f', 1)})
    with pytest.raises(ValueError):
        load(only)


def test_the_graphics_load_is_read_like_the_processor_load(tmp_path):
    path = tmp_path / 'gpu.ibt'
    with_gpu = {**CHANNELS, 'GpuUsage': ('f', 1)}
    # 0.25 in the driven rows 100..1099 (1000 rows), 0.75 in 1100..2999 (1900 rows), 9 while standing.
    # Of 2900 sorted rows the middle ones (1449, 1450) and the one at 2871 are 0.75.
    load_values = np.where(np.arange(ROWS) >= 1100, 0.75, np.where(MOVING, 0.25, 9.0))
    make(path, dict(Speed=RUNNING, GpuUsage=load_values), channels=with_gpu)
    assert load(path)['channels']['GpuUsage'] == dict(unit='', median=0.75, p99=0.75)


def test_table_puts_recordings_side_by_side(tmp_path, capsys):
    first, second = tmp_path / 'first.ibt', tmp_path / 'second.ibt'
    make(first, dict(IsOnTrack=np.ones(ROWS, dtype=int), Speed=RUNNING, FrameRate=frame_rate(),
                     CpuUsageFG=np.where(MOVING, np.arange(ROWS) / 4, 9999)))
    # The second: FrameRate is 60 in every row; the changes are 0 %.
    make(second, dict(Speed=RUNNING, FrameRate=np.full(ROWS, 60.0)))
    assert main([str(first), str(second)]) == 0
    printed = capsys.readouterr().out
    lines = {line[:34].strip(): line[34:].split() for line in printed.splitlines()}
    assert '  A: first.ibt' in printed and '  B: second.ibt' in printed
    assert lines['Zeilen auf der Strecke'] == ['2900', '2900']
    assert lines['FrameRate Median [fps]'] == ['1550.00', '60.00']
    assert lines['FrameRate 1-%-Wert [fps]'] == ['128.00', '60.00']
    assert lines['FrameRate 0,1-%-Wert [fps]'] == ['102.00', '60.00']
    assert lines['CpuUsageFG Median [%]'][0] == '387.375'
    assert lines['CpuUsageFG 99-%-Wert [%]'][0] == '742.750'
    # The channel exists in the second file but nothing was written to it: 0 in every row.
    assert lines['CpuUsageFG Median [%]'][1] == '0.000'
    # 2901 / 2999 = 96.7 % and 0 %: not every recording changes in nearly every row.
    assert lines['FrameRate ändert sich (Zeilen)'] == ['96.7', '%', '0.0', '%']
    assert 'seltener aktualisierten Zahl' in printed
    assert main([str(first), str(tmp_path / 'missing.ibt')]) == 1


def test_footer_names_the_smoothed_value_where_it_changes_in_every_row(tmp_path):
    path = tmp_path / 'h.ibt'
    make(path, dict(Speed=RUNNING, FrameRate=np.arange(ROWS) + 1.0))
    text = table(['h.ibt'], [load(path)])
    assert 'Average frames per second' in text and 'ersetzt das nicht' in text
    assert 'seltener aktualisierten' not in text
    # Every one of the 2999 pairs differs.
    assert '100.0 %' in text


def test_measure_works_on_plain_arrays():
    # The same as the file route, without a file: 4 rows, hz 2, 3 of them driven.
    result = measure({'hz': 2, 'units': {'FrameRate': 'fps'}},
                     {'Speed': np.array([0, 5, 5, 5.0]), 'FrameRate': np.array([9, 4, 0, 6.0])})
    # Rows 1..3 are driven; the 0 is left out: values 4 and 6, median 5, 1 %: index 2 * 10 // 1000 = 0, the 4.
    assert result['channels']['FrameRate'] == dict(unit='fps', median=5, low1=4, low01=4)
    assert (result['selected'], result['seconds'], result['zero_rows']) == (3, 1.5, 1)

