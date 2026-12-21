"""Per-car channel coverage. Every expected number is counted by hand from
the small tables written out in the test, not taken from the code."""
import json
import tempfile
from pathlib import Path

import numpy as np
import pytest

from engineer.data.car_channels import archive_chunks, coverage, main
from telemetry.channel_archive import ChannelArchive

NAN = np.nan


def in_chunks(*chunks):
    return lambda: iter(chunks)


def by_name(result):
    return {row['channel']: row for row in result['rows']}


def test_counts_cells_that_differ_from_the_fill_value():
    # Three slots, four ticks in two chunks. Only slot 0 holds a car.
    first = {
        'CarIdxLapDistPct': np.array([[-1, -1, -1], [0.1, -1, -1]], dtype='f4'),
        'CarIdxOnPitRoad': np.array([[False, False, False], [True, False, False]]),
        'CarIdxP2P_Count': np.array([[-1, -1, -1], [-1, -1, -1]], dtype='i4'),
        'CarIdxClass': np.array([[4049, 0, 0], [4049, 0, 0]], dtype='i4'),
    }
    second = {
        'CarIdxLapDistPct': np.array([[0.2, -1, -1], [0.3, -1, -1]], dtype='f4'),
        'CarIdxOnPitRoad': np.array([[True, False, False], [False, False, False]]),
        'CarIdxP2P_Count': np.array([[-1, -1, -1], [-1, -1, -1]], dtype='i4'),
        'CarIdxClass': np.array([[4049, 0, 0], [4049, 0, 0]], dtype='i4'),
    }
    result = coverage(in_chunks(first, second))
    assert (result['ticks'], result['slots'], result['empty_slots']) == (4, 3, [1, 2])
    rows = by_name(result)

    # 4 ticks x 3 slots = 12 cells. Slot 0 leaves -1 in ticks 2, 3 and 4.
    lap = rows['CarIdxLapDistPct']
    assert (lap['fill'], lap['cells'], lap['differing']) == (-1, 12, 3)
    assert lap['share'] == pytest.approx(3 / 12)
    assert (lap['slots_with_data'], lap['status']) == (1, 'liefert Werte')

    # True in ticks 2 and 3 only.
    pit = rows['CarIdxOnPitRoad']
    assert (pit['fill'], pit['differing']) == (0, 2)

    # Never leaves the fill value in any slot.
    p2p = rows['CarIdxP2P_Count']
    assert (p2p['fill'], p2p['differing'], p2p['status']) == (-1, 0, 'fehlend')

    # Constant, but not the value of the empty slots: 4 cells of slot 0.
    car_class = rows['CarIdxClass']
    assert (car_class['fill'], car_class['differing'], car_class['slots_with_data']) == (0, 4, 1)
    assert car_class['status'] == 'liefert Werte'


def test_empty_slot_with_a_constant_of_its_own_is_not_data():
    # Slots 1 to 3 never change. Slot 3 holds -1 where the other two hold 0.
    chunk = {
        'CarIdxLap': np.array([[0, -1, -1, -1], [1, -1, -1, -1]], dtype='i4'),
        'CarIdxPosition': np.array([[1, 0, 0, -1], [2, 0, 0, -1]], dtype='i4'),
    }
    result = coverage(in_chunks(chunk))
    assert result['empty_slots'] == [1, 2, 3]
    position = by_name(result)['CarIdxPosition']
    # Two of the three empty slots hold 0. Only slot 0 delivers: 1 and 2.
    assert (position['fill'], position['other_fills']) == (0, 1)
    assert (position['differing'], position['slots_with_data']) == (2, 1)
    assert position['share'] == pytest.approx(2 / 8)
    assert by_name(result)['CarIdxLap']['other_fills'] == 0


def test_cells_missing_from_a_part_are_neither_fill_nor_data():
    # CarIdxGear is absent in the second chunk; the reader hands out NaN there.
    first = {
        'CarIdxLap': np.array([[0, -1], [0, -1]], dtype='i4'),
        'CarIdxGear': np.array([[5, -1], [6, -1]], dtype='i4'),
    }
    second = {
        'CarIdxLap': np.array([[1, -1], [1, -1]], dtype='i4'),
        'CarIdxGear': np.array([[NAN, NAN], [NAN, NAN]]),
    }
    result = coverage(in_chunks(first, second))
    # The gap must not turn slot 1 into a used slot.
    assert result['empty_slots'] == [1]
    gear = by_name(result)['CarIdxGear']
    # 8 cells, 4 of them unrecorded. Of the 4 recorded, 5 and 6 differ from -1.
    assert (gear['fill'], gear['cells'], gear['unrecorded'], gear['differing']) == (-1, 8, 4, 2)
    assert gear['share'] == pytest.approx(2 / 4)


def test_channel_that_was_never_recorded_is_named_as_such():
    chunk = {
        'CarIdxLap': np.array([[0, -1], [1, -1]], dtype='i4'),
        'CarIdxRPM': np.array([[NAN, NAN], [NAN, NAN]]),
    }
    rpm = by_name(coverage(in_chunks(chunk)))['CarIdxRPM']
    assert (rpm['differing'], rpm['unrecorded'], rpm['status']) == (0, 4, 'nicht aufgezeichnet')


def test_without_an_empty_slot_there_is_no_fill_value():
    chunk = {'CarIdxLap': np.array([[0, 5], [1, 6]], dtype='i4')}
    with pytest.raises(ValueError):
        coverage(in_chunks(chunk))


def write_archive(session_dir):
    """Two parts of two ticks each; CarIdxGear exists only in the first."""
    folder = Path(session_dir) / 'channels'
    folder.mkdir()
    index = {name: {'unit': '', 'desc': '', 'type': 2, 'count': count}
             for name, count in (('SessionTime', 1), ('Speed', 1),
                                 ('CarIdxLapDistPct', 3), ('CarIdxGear', 3))}
    (folder / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    np.savez_compressed(
        folder / 'part_00000.npz',
        SessionTime=np.array([0.0, 1.0]), Speed=np.array([10.0, 20.0], dtype='f4'),
        CarIdxLapDistPct=np.array([[-1, -1, -1], [0.5, -1, -1]], dtype='f4'),
        CarIdxGear=np.array([[0, -1, -1], [2, -1, -1]], dtype='i4'))
    np.savez_compressed(
        folder / 'part_00001.npz',
        SessionTime=np.array([2.0, 3.0]), Speed=np.array([30.0, 40.0], dtype='f4'),
        CarIdxLapDistPct=np.array([[0.6, -1, -1], [0.7, -1, -1]], dtype='f4'))


def test_recording_is_read_in_chunks_that_ignore_part_borders(capsys):
    with tempfile.TemporaryDirectory(prefix='irtelemetry_') as session_dir:
        write_archive(session_dir)
        archive = ChannelArchive.find(session_dir)
        # Chunks of three ticks cut across the two-tick parts.
        result = coverage(archive_chunks(archive, size=3))
        assert main([session_dir]) == 0
        assert main([str(Path(session_dir) / 'channels')]) == 1

    assert (result['ticks'], result['slots'], result['empty_slots']) == (4, 3, [1, 2])
    rows = by_name(result)
    # Speed and SessionTime are not per-car channels.
    assert sorted(rows) == ['CarIdxGear', 'CarIdxLapDistPct']
    # 0.5, 0.6 and 0.7 in slot 0 out of 12 cells.
    assert (rows['CarIdxLapDistPct']['differing'], rows['CarIdxLapDistPct']['unrecorded']) == (3, 0)
    # Gear: 6 cells recorded in part 0, 6 missing in part 1; 0 and 2 differ from -1.
    gear = rows['CarIdxGear']
    assert (gear['fill'], gear['differing'], gear['unrecorded']) == (-1, 2, 6)
    assert gear['share'] == pytest.approx(2 / 6)

    printed = capsys.readouterr().out
    assert 'Ticks: 4 · Slots je Kanal: 3 · leere Slots: 2 · belegte Slots: 1' in printed
    assert 'Keine Kanalaufzeichnung' in printed


def test_only_the_per_car_channels_are_loaded(monkeypatch):
    loaded = set()
    load = np.lib.npyio.NpzFile.__getitem__

    def spy(part, name):
        loaded.add(name)
        return load(part, name)

    with tempfile.TemporaryDirectory(prefix='irtelemetry_') as session_dir:
        write_archive(session_dir)
        archive = ChannelArchive.find(session_dir)
        monkeypatch.setattr(np.lib.npyio.NpzFile, '__getitem__', spy)
        coverage(archive_chunks(archive, size=3))
    # SessionTime gives the length of the recording; Speed is not needed.
    assert loaded == {'SessionTime', 'CarIdxLapDistPct', 'CarIdxGear'}
