"""A small excerpt of a live archive and of a disk recording is written, read
back and checked for losses.

The excerpts are generated here, not cut from real drives: one second of
simulated driving from tests/fake_sim.py. The archive goes through the live
reader and recorder; the disk recording is laid out by write_ibt below, which
follows the same format description as the project's reader and so cannot
catch a misreading both share.

Every expected position is counted by hand from the tick list written out in
the test, not taken from the code."""
import struct
import tempfile
from pathlib import Path

import numpy as np
import pytest

import config
from engineer.data.continuity import continuity, load, main
from telemetry.channel_archive import ChannelRecorder
from telemetry.recordings import read_ibt
from telemetry.tick_source import BufferRing
from tests.fake_sim import CHANNELS, KINDS, FakeSim, drive

# One second of driving, ticks 10 to 69.
COMPLETE = list(range(10, 70))
# The same second without ticks 30 and 31, and tick 41 carries the session
# time of tick 40. Ticks 10..29 are samples 0..19, so tick 32 is sample 20
# and follows a gap of two ticks. Tick 41 is sample 41 - 10 - 2 = 29.
DAMAGED = [n for n in COMPLETE if n not in (30, 31)]
REPEATED = {41: 40}
LOSSES = {'samples': 58, 'session_changes': [], 'gaps': [(20, 2)], 'lost_ticks': 2,
          'duplicate_ticks': [], 'resets': [], 'duplicate_times': [29]}
NONE = {'samples': 60, 'session_changes': [], 'gaps': [], 'lost_ticks': 0,
        'duplicate_ticks': [], 'resets': [], 'duplicate_times': []}


def rows(sim, ticks, repeated):
    for n in ticks:
        values = drive(n)
        if n in repeated:
            values['SessionTime'] = drive(repeated[n])['SessionTime']
        yield n, sim.pack({name: values[name] for name in values if name in sim.channels})


def write_archive(session_dir, ticks, repeated=()):
    """Through the reader and recorder the live tool uses. Returns the ticks
    the reader itself counted as lost."""
    sim = FakeSim(CHANNELS)
    ring = BufferRing(sim.memory)
    recorder = ChannelRecorder(session_dir)
    for n, row in rows(sim, ticks, repeated):
        sim.publish(n, row)
        tick, = ring.read_new()
        recorder.add(tick)
    recorder.close()
    assert recorder.error is None
    return ring.lost


def write_ibt(path, ticks, repeated=(), rate=60, channels=CHANNELS,
              info=b'---\nWeekendInfo:\n TrackName: testring\n'):
    """A disk recording laid out as the sim's SDK describes it: header,
    disk sub-header, variable table, session text, then one row per tick."""
    sim = FakeSim(channels)
    body = b''.join(row for _, row in rows(sim, ticks, repeated))
    table = 144
    text = table + 144 * len(channels)
    data = text + len(info)
    head = bytearray(data)
    struct.pack_into('<10i', head, 0, 2, 1, rate, 0, len(info), text,
                     len(channels), table, 1, sim.row_size)
    struct.pack_into('<2i', head, 48, 0, data)
    struct.pack_into('<i', head, 140, len(ticks))
    for i, (name, (code, count)) in enumerate(channels.items()):
        struct.pack_into('<4i32s64s32s', head, table + 144 * i, KINDS[code],
                         sim.offsets[name], count, 0, name.encode(), b'', b'')
    head[text:data] = info
    Path(path).write_bytes(bytes(head) + body)


def test_excerpts_of_archive_and_disk_recording_read_back_complete(monkeypatch, capsys):
    # Parts of 20 ticks: the excerpt spans three files.
    monkeypatch.setattr(config, 'ARCHIVE_PART_TICKS', 20)
    with tempfile.TemporaryDirectory(prefix='irtelemetry_') as folder:
        session = Path(folder) / 'session'
        session.mkdir()
        assert write_archive(session, COMPLETE) == 0
        archive = load(session)
        assert len(list((session / 'channels').glob('part_*.npz'))) == 3
        assert archive['SessionTick'].tolist() == COMPLETE
        # drive() puts tick n at session time 100 + n / 60.
        assert np.allclose(archive['SessionTime'], [100 + n / 60 for n in COMPLETE])
        assert archive['CarIdxPosition'][0].tolist() == [1, 2, 3, 4]
        assert continuity(archive) == NONE

        path = Path(folder) / 'excerpt.ibt'
        write_ibt(path, COMPLETE)
        meta, disk = read_ibt(path)
        assert meta['hz'] == 60 and meta['track'] == 'testring'
        assert disk['SessionTick'].tolist() == COMPLETE
        assert np.allclose(disk['SessionTime'], [100 + n / 60 for n in COMPLETE])
        # Six samples per tick, tick + i / 6.
        assert disk['SteeringWheelTorque_ST'].shape == (60, 6)
        assert np.allclose(disk['SteeringWheelTorque_ST'][3], [13 + i / 6 for i in range(6)])
        assert continuity(load(path)) == NONE

        assert main([str(path)]) == 0
        assert main([folder]) == 1
        del meta, disk   # the disk recording stays mapped while they live
    printed = capsys.readouterr().out
    assert 'Samples: 60 · Sessionwechsel: 0' in printed
    assert 'Lücken: 0 · verlorene Ticks: 0' in printed
    assert 'Keine Kanalaufzeichnung' in printed


def test_gap_and_repeated_timestamp_are_reported_exactly(monkeypatch, capsys):
    # With parts of 20 ticks the gap sits exactly on the border of two files.
    monkeypatch.setattr(config, 'ARCHIVE_PART_TICKS', 20)
    with tempfile.TemporaryDirectory(prefix='irtelemetry_') as folder:
        session = Path(folder) / 'session'
        session.mkdir()
        # The live reader noticed the same two ticks missing.
        assert write_archive(session, DAMAGED, REPEATED) == 2
        assert continuity(load(session)) == LOSSES

        path = Path(folder) / 'excerpt.ibt'
        write_ibt(path, DAMAGED, REPEATED)
        assert continuity(load(path)) == LOSSES
        assert main([str(session)]) == 0
    printed = capsys.readouterr().out
    assert 'Samples: 58 · Sessionwechsel: 0' in printed
    assert 'Lücken: 1 · verlorene Ticks: 2' in printed
    assert 'doppelte Ticks: 0 · doppelte Zeitstempel: 1 · Resets: 0' in printed
    assert 'Lücken (Index: verlorene Ticks): 20: 2' in printed
    assert 'doppelte Zeitstempel bei: 29' in printed


def test_a_disk_recording_gets_no_line_about_the_reader(capsys):
    with tempfile.TemporaryDirectory(prefix='irtelemetry_') as folder:
        path = Path(folder) / 'excerpt.ibt'
        write_ibt(path, COMPLETE)
        (Path(folder) / 'tick_losses.json').write_text('{}', encoding='utf-8')
        assert main([str(path)]) == 0
    printed = capsys.readouterr().out
    assert 'Resets bei: –' in printed.splitlines()[-1]
    assert 'Vom Leser' not in printed


def test_session_change_is_no_gap_and_a_reset_is_named():
    data = {
        # Steps: 1, 1, 0, 1, -5, 1, then 96 into the next session, 1.
        'SessionTick': [5, 6, 7, 7, 8, 3, 4, 100, 101],
        'SessionNum': [0, 0, 0, 0, 0, 0, 0, 1, 1],
        'SessionTime': [1.0, 1.1, 1.2, 1.2, 1.3, 0.5, 0.6, 0.0, 0.1],
    }
    assert continuity(data) == {
        'samples': 9, 'session_changes': [7], 'gaps': [], 'lost_ticks': 0,
        'duplicate_ticks': [3], 'resets': [5], 'duplicate_times': [3]}


def test_several_gaps_add_up():
    data = {
        # Steps: 1, 3, 1, 2, 1. Two and one tick are missing.
        'SessionTick': [1, 2, 5, 6, 8, 9],
        'SessionNum': [0] * 6,
        'SessionTime': [0.1, 0.2, 0.3, 0.4, 0.5, 0.6],
    }
    result = continuity(data)
    assert (result['gaps'], result['lost_ticks']) == ([(2, 2), (4, 1)], 3)
    assert result['duplicate_times'] == []


def test_recording_without_the_needed_channels_is_refused(capsys):
    data = {'SessionTick': [1, 2, 3], 'SessionTime': [0.1, 0.2, 0.3]}
    with pytest.raises(ValueError, match='SessionNum'):
        continuity(data)

    without = {name: kind for name, kind in CHANNELS.items()
               if name not in ('SessionNum', 'SessionTick')}
    with tempfile.TemporaryDirectory(prefix='irtelemetry_') as folder:
        path = Path(folder) / 'old.ibt'
        write_ibt(path, COMPLETE, channels=without)
        assert main([str(path)]) == 1
    printed = capsys.readouterr().out
    assert 'es fehlt SessionTick, SessionNum' in printed
    assert 'Samples' not in printed
