"""The reader keeps where it lost ticks, the recorder writes that next to the
recording, the app and the continuity check name it.

The recordings are made up through tests/fake_sim.py. The sim's counter runs
1000 ahead of SessionTick, so the two cannot be mixed up. Every expected
position below is counted by hand from the planted losses, not taken from
the code."""
import json
import struct
import time
from types import SimpleNamespace

import numpy as np
import pytest

from engineer.data.continuity import continuity, main
from gui.style import Shell
from gui.worker import TelemetryWorker
from telemetry.channel_archive import ChannelArchive
from telemetry.recorder import SessionRecorder
from telemetry.tick_source import BufferRing, TickReader
from telemetry.track_map import TrackMapper
from tests.fake_sim import CHANNELS, FakeSim, drive
from tests.test_recording import Connection

# SessionTick 1..300. Not published at all, so the reader never sees them:
# 50 (single), 100..102 (in a row), 210 (off track), 279..280 (after the new
# connection). The driver is off the track for SessionTick 200..220.
MISSING = {50, 100, 101, 102, 210, 279, 280}
OFF_TRACK = range(200, 221)
RECONNECT_AFTER = 250
# Entries: the first tick seen again after each loss.
EXPECTED = [
    {'tick': 1051, 'lost': 1, 'session_tick': 51, 'session': 2},
    {'tick': 1103, 'lost': 3, 'session_tick': 103, 'session': 2},
    {'tick': 1211, 'lost': 1, 'session_tick': 211, 'session': 2},
    {'tick': 1281, 'lost': 2, 'session_tick': 281, 'session': 2},
]
# The archive holds only ticks on track: 300 - 7 missing - 20 more off track
# (200..220 is 21 ticks, 210 of them already missing) = 273 samples.
# Before SessionTick 51 lie 1..49: index 49.
# Before 103: 1..102 without 50, 100..102: index 98.
# Before 221: 1..199 without 50, 100..102: index 195; 200..220 are 21 ticks.
# Before 281: 1..280 without the 4 above, 200..220 and 279..280: index 253.
ARCHIVE_GAPS = [(49, 1), (98, 3), (195, 21), (253, 2)]


def record(folder, checks=None):
    sim = FakeSim(CHANNELS)
    conn = Connection()
    conn.reader = TickReader()
    conn.reader._ring = BufferRing(sim.memory)
    recorder = SessionRecorder(folder, TrackMapper())
    for n in range(1, 301):
        if n not in MISSING:
            values = drive(n)
            values.update(SessionNum=2, IsOnTrack=n not in OFF_TRACK)
            sim.publish(n + 1000, sim.pack(values))
            conn.pending += conn.reader._ring.read_new()
        if n % 6 == 0:
            recorder.process(conn)
            if checks:
                checks(n, conn.reader)
        if n == RECONNECT_AFTER:
            conn.reader._drop_ring()
            conn.reader._ring = BufferRing(sim.memory)
    return recorder, conn.reader


def written(folder):
    return json.loads((folder / 'tick_losses.json').read_text(encoding='utf-8'))


def without_time(gaps):
    return [{k: v for k, v in gap.items() if k != 'time'} for gap in gaps]


def test_the_file_holds_the_planted_losses_and_the_archive_agrees(tmp_path, capsys):
    seen = {}

    def checks(n, reader):
        if n in (6, 48, 54, RECONNECT_AFTER - 4):
            seen[n] = written(tmp_path)
        if n == RECONNECT_AFTER - 4:
            seen['ring'] = reader._ring

    before = time.time()
    recorder, reader = record(tmp_path, checks)
    after = time.time()
    # Written with the first batch while nothing is lost, again once a loss came.
    assert seen[6] == {'schema': 1, 'lost': 0, 'gaps': []}
    assert seen[48] == seen[6]
    assert seen[54]['lost'] == 1 and without_time(seen[54]['gaps']) == EXPECTED[:1]
    # The losses before the new connection are kept by the reader.
    assert seen['ring'] is not reader._ring
    assert seen[RECONNECT_AFTER - 4]['lost'] == 5
    assert reader.lost == 7 and without_time(reader.gaps) == EXPECTED
    assert reader._ring.lost == 2 and without_time(reader._ring.gaps) == EXPECTED[3:]
    assert sum(gap['lost'] for gap in reader.gaps) == reader.lost

    # close() writes the file even if it is gone.
    (tmp_path / 'tick_losses.json').unlink()
    recorder.close()
    assert not recorder._reported
    losses = written(tmp_path)
    assert losses['schema'] == 1 and losses['lost'] == 7
    assert without_time(losses['gaps']) == EXPECTED
    assert all(isinstance(gap['time'], float) and before <= gap['time'] <= after
               for gap in losses['gaps'])
    assert [p.name for p in tmp_path.glob('tick_losses*')] == ['tick_losses.json']

    archive = ChannelArchive.find(tmp_path)
    ticks = archive['SessionTick']
    assert len(ticks) == 273
    result = continuity(archive)
    assert result['gaps'] == ARCHIVE_GAPS
    by_session_tick = {gap['session_tick']: gap for gap in losses['gaps']}
    # On track the archive finds the same places, with the same number lost.
    for index, lost in (ARCHIVE_GAPS[0], ARCHIVE_GAPS[1], ARCHIVE_GAPS[3]):
        assert by_session_tick[int(ticks[index])]['lost'] == lost
    # Off track: the file names the one lost tick at SessionTick 211, which the
    # archive never holds. The archive only sees 21 ticks missing before 221,
    # the lost one among 20 that were off track, and no entry is there.
    assert 211 not in ticks.tolist()
    index, lost = ARCHIVE_GAPS[2]
    assert (int(ticks[index]), lost) == (221, 21) and 221 not in by_session_tick

    assert main([str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == \
        'Vom Leser festgehalten: 7 verlorene Ticks in 4 Lücken'


def test_two_recordings_with_one_reader_keep_their_own_losses(tmp_path):
    sim, conn = FakeSim(CHANNELS), Connection()
    conn.reader = TickReader()
    conn.reader._ring = BufferRing(sim.memory)
    first, second = (SessionRecorder(tmp_path / name, TrackMapper()) for name in ('first', 'second'))
    for n in range(1, 301):
        if n not in MISSING:
            sim.publish(n + 1000, sim.pack({**drive(n), 'SessionNum': 2}))
            conn.pending += conn.reader._ring.read_new()
        if n == 150:
            first.process(conn, ticks=conn.pending[:-30])
            conn.pending = conn.pending[-30:]
        elif n == 282:  # 121 and what follows is of the second one, and half of it waits already
            first.leave(conn.pending)
            assert [gap['session_tick'] for gap in conn.reader.gaps] == [211, 281] and conn.reader.lost == 3
            second.process(conn)
    second.process(conn)
    first.close()  # beside the second one, and later than its losses
    second.close()
    assert [without_time(written(tmp_path / name)['gaps']) for name in ('first', 'second')] == [EXPECTED[:2], EXPECTED[2:]]
    assert [written(tmp_path / name)['lost'] for name in ('first', 'second')] == [4, 3]
    assert [ChannelArchive.find(tmp_path / name)['SessionTick'][0] for name in ('first', 'second')] == [1, 121]


def test_no_empty_tick_gets_behind_the_reader(tmp_path):
    sim = FakeSim(CHANNELS)
    conn = Connection()
    conn.reader = TickReader()
    conn.reader._ring = BufferRing(sim.memory)
    recorder = SessionRecorder(tmp_path, TrackMapper())
    heard, session = [], []
    recorder.listeners.append(lambda tick: heard.append(tick.layout.value(tick.data, 'SessionTick')))
    empty = {60, 61, 119, 120, 200}  # 120 and 200 are the last of a batch, 60 the last and 61 the first
    for n in range(1, 241):
        sim.publish(n + 1000, bytes(sim.row_size) if n in empty else sim.pack({**drive(n), 'SessionNum': 2}))
        conn.pending += conn.reader._ring.read_new()
        if n % 20 == 0:
            recorder.process(conn)
            session.append(conn.get('SessionNum'))  # what the worker takes for the session under way
    recorder.close()
    assert heard == [n for n in range(1, 241) if n not in empty]
    assert session == [2] * 12
    assert [(gap['tick'], gap['lost'], gap['session']) for gap in conn.reader.gaps] == [
        (1062, 2, 2), (1121, 2, 2), (1201, 1, 2)]


def test_losses_in_one_batch_are_kept_one_by_one():
    sim = FakeSim(CHANNELS)
    ring = BufferRing(sim.memory)
    sim.publish(10, sim.pack({'SessionTick': 5, 'SessionNum': 1}))
    ring.read_new()
    # 11, 13 and 15 never come; 12, 14 and 16 fill the three buffers and are
    # read in one batch.
    for n in (12, 14, 16):
        sim.publish(n, sim.pack({'SessionTick': n - 5, 'SessionNum': 1}))
    batch = ring.read_new()
    assert [t.number for t in batch] == [12, 14, 16]
    assert ring.gaps == [
        {'tick': 12, 'lost': 1, 'time': batch[0].time, 'session_tick': 7, 'session': 1},
        {'tick': 14, 'lost': 1, 'time': batch[1].time, 'session_tick': 9, 'session': 1},
        {'tick': 16, 'lost': 1, 'time': batch[2].time, 'session_tick': 11, 'session': 1}]
    assert ring.lost == 3

    # Without the channels the entry says None.
    bare = FakeSim({'Speed': ('f', 1)})
    ring = BufferRing(bare.memory)
    for n in (1, 3):
        bare.publish(n, bare.pack({'Speed': 1.0}))
        ring.read_new()
    assert without_time(ring.gaps) == [
        {'tick': 3, 'lost': 1, 'session_tick': None, 'session': None}]


@pytest.mark.parametrize('before', (None, 900))
@pytest.mark.parametrize('first', (1, 2, 5157))
def test_nothing_is_lost_before_the_first_tick_of_a_sim(first, before):
    sim = FakeSim(CHANNELS)
    ring = BufferRing(sim.memory)
    if before:  # the reader has seen a session already
        sim.publish(before, sim.pack(drive(before)))
        assert len(ring.read_new()) == 1
        # The sim starts over: no number, nothing in the buffers.
        for i in range(sim.BUFFERS):
            struct.pack_into('<3i', sim.memory, 48 + 16 * i, 0, sim.first_buffer + i * sim.row_size, 0)
        sim.memory[sim.first_buffer:] = bytes(sim.BUFFERS * sim.row_size)
    for _ in range(3):
        assert ring.read_new() == []
    sim.publish(first, sim.pack(drive(first)))
    assert [tick.number for tick in ring.read_new()] == [first]
    assert (ring.lost, ring.gaps) == (0, [])
    sim.publish(first + 3, sim.pack(drive(first + 3)))  # from then on every one counts
    ring.read_new()
    assert (ring.lost, [gap['tick'] for gap in ring.gaps]) == (2, [first + 3])


def test_a_failing_write_does_not_stop_the_recording(tmp_path, monkeypatch, capsys):
    def broken(self):
        raise OSError('disk full')

    monkeypatch.setattr(SessionRecorder, '_write_losses', broken)
    recorder, _ = record(tmp_path)
    recorder.close()
    expected = [n for n in range(1, 301) if n not in MISSING and n not in OFF_TRACK]
    assert ChannelArchive.find(tmp_path)['SessionTick'].tolist() == expected
    assert not (tmp_path / 'tick_losses.json').exists()
    printed = capsys.readouterr().out
    assert printed.count('[recorder]') == 1 and 'disk full' in printed


def test_without_a_reader_nothing_is_written(tmp_path):
    missing = Connection()
    del missing.reader
    for folder, conn in ((tmp_path / 'none', Connection()), (tmp_path / 'gone', missing)):
        assert getattr(conn, 'reader', None) is None
        sim = FakeSim(CHANNELS)
        ring = BufferRing(sim.memory)
        folder.mkdir()
        recorder = SessionRecorder(folder, TrackMapper())
        for n in range(1, 13):
            sim.publish(n, sim.pack(drive(n)))
            conn.pending += ring.read_new()
            if n % 6 == 0:
                recorder.process(conn)
        recorder.close()
        assert not recorder._reported
        assert not list(folder.glob('tick_losses*'))
        assert len(ChannelArchive.find(folder)['SessionTick']) == 12


def test_the_snapshot_and_the_status_line_name_the_count():
    worker = TelemetryWorker()
    worker.conn = SimpleNamespace(connected=True, get=lambda name: None,
                                  driver_info={}, session_info={})
    assert worker._build_snapshot(False, None)['lost_ticks'] == 0
    worker.conn.reader = None
    assert worker._build_snapshot(False, None)['lost_ticks'] == 0
    worker.conn.reader = SimpleNamespace(lost=3)
    assert worker._build_snapshot(False, None)["lost_ticks"] == 3

    class Label:
        value = ''

        def text(self):
            return self.value

        def setText(self, value):
            self.value = value

        def setStyleSheet(self, style):
            pass

    shell = SimpleNamespace(status=Label())

    def status(**snapshot):
        Shell.update_status(shell, snapshot)
        return shell.status.value

    assert status(connected=True, on_track=True, lost_ticks=3) == '●   Auf Strecke · 3 Ticks verloren'
    assert status(connected=True, on_track=True, lost_ticks=1) == '●   Auf Strecke · 1 Tick verloren'
    assert status(connected=True, on_track=True, lost_ticks=0) == '●   Auf Strecke'
    assert status(connected=True, on_track=False, lost_ticks=2) == '●   Verbunden · 2 Ticks verloren'
    assert status(connected=True, on_track=False, lost_ticks=0) == '●   Verbunden'
    assert status(connected=False, on_track=False, lost_ticks=4) == '●   Warte auf iRacing'
    assert status(connected=False) == '●   Warte auf iRacing'


def test_the_continuity_check_says_what_the_reader_kept(tmp_path, capsys):
    sim = FakeSim(CHANNELS)
    conn = Connection()
    recorder = SessionRecorder(tmp_path, TrackMapper())
    ring = BufferRing(sim.memory)
    for n in range(1, 7):
        sim.publish(n, sim.pack(drive(n)))
        conn.pending += ring.read_new()
    recorder.process(conn)
    recorder.close()

    lines = {}
    for name, content in (('missing', None), ('kept', {'schema': 1, 'lost': 0, 'gaps': []}),
                          ('broken', '{"schema": 1, "lo')):
        path = tmp_path / 'tick_losses.json'
        if content is not None:
            path.write_text(content if isinstance(content, str) else json.dumps(content),
                            encoding='utf-8')
        assert main([str(tmp_path)]) == 0
        lines[name] = capsys.readouterr().out.splitlines()
    assert lines['missing'][-1] == 'Vom Leser nicht festgehalten (Aufzeichnung ohne tick_losses.json)'
    assert lines['kept'][-1] == 'Vom Leser festgehalten: 0 verlorene Ticks in 0 Lücken'
    assert lines['broken'][-1] == 'Vom Leser festgehalten: nicht lesbar (tick_losses.json)'
    # Its own report comes first, unchanged.
    assert lines['kept'][-2] == lines['missing'][-2]
    assert len(lines['kept']) == len(lines['missing'])


def test_the_reader_keeps_the_losses_of_every_earlier_connection():
    sim = FakeSim(CHANNELS)
    reader = TickReader()
    assert reader.gaps == [] and reader.lost == 0

    def connect(session, numbers):
        """A new ring; the first number is read alone, nothing is lost there."""
        reader._ring = BufferRing(sim.memory)
        for n in numbers:
            sim.publish(n, sim.pack({'SessionTick': n - 5, 'SessionNum': session}))
            reader._ring.read_new()

    # Connection 1 reads 10, then 12: tick 11 is lost, 12 is seen again.
    connect(1, (10, 12))
    first = {'tick': 12, 'lost': 1, 'session_tick': 7, 'session': 1}
    assert without_time(reader.gaps) == [first] and reader.lost == 1
    reader._drop_ring()
    # Without a ring the earlier losses stay, once, however often it is called.
    reader._drop_ring()
    assert without_time(reader.gaps) == [first] and reader.lost == 1

    # Connection 2 reads 20, then 23: 21 and 22 are lost.
    connect(2, (20, 23))
    second = {'tick': 23, 'lost': 2, 'session_tick': 18, 'session': 2}
    assert without_time(reader.gaps) == [first, second] and reader.lost == 3
    reader._drop_ring()
    assert without_time(reader.gaps) == [first, second] and reader.lost == 3

    # Connection 3 reads 30, 31, then 35: 32, 33 and 34 are lost.
    connect(3, (30, 31, 35))
    third = {'tick': 35, 'lost': 3, 'session_tick': 30, 'session': 3}
    assert without_time(reader.gaps) == [first, second, third]
    assert reader.lost == 6 and sum(g['lost'] for g in reader.gaps) == 6


class Spy:
    """Counts the replacements of tick_losses.json and can fail the first one."""

    def __init__(self, real, fail_first=False):
        self.real, self.calls, self.fail_first = real, [], fail_first

    def __call__(self, source, target):
        if not str(target).endswith('tick_losses.json'):  # the archive replaces files too
            return self.real(source, target)
        self.calls.append((source, target))
        if self.fail_first and len(self.calls) == 1:
            raise OSError('disk full')
        self.real(source, target)


def batches(tmp_path, reader):
    """A recorder that sees one tick per call to feed()."""
    sim = FakeSim(CHANNELS)
    ring = BufferRing(sim.memory)
    conn = Connection()
    conn.reader = reader
    recorder = SessionRecorder(tmp_path, TrackMapper())
    number = [0]

    def feed():
        number[0] += 1
        sim.publish(number[0], sim.pack(drive(number[0])))
        conn.pending += ring.read_new()
        recorder.process(conn)

    return recorder, feed


def test_the_file_is_replaced_as_a_whole_and_only_when_the_count_changes(tmp_path, monkeypatch):
    import os
    spy = Spy(os.replace)
    monkeypatch.setattr('telemetry.recorder.os.replace', spy)
    path = os.path.join(tmp_path, 'tick_losses.json')
    reader = SimpleNamespace(lost=0, gaps=[])
    recorder, feed = batches(tmp_path, reader)

    # Nothing lost: written with the first batch, then left alone.
    feed()
    assert len(spy.calls) == 1 and written(tmp_path) == {'schema': 1, 'lost': 0, 'gaps': []}
    feed()
    feed()
    assert len(spy.calls) == 1
    # Three ticks lost in one gap: one entry, sum 3, written once.
    reader.gaps = [{'tick': 9, 'lost': 3, 'time': 1.5, 'session_tick': 4, 'session': 1}]
    reader.lost = 3
    feed()
    feed()
    assert len(spy.calls) == 2 and written(tmp_path)['lost'] == 3
    # A second gap of 2: the file says 5 in two entries, once more written.
    reader.gaps.append({'tick': 20, 'lost': 2, 'time': 2.5, 'session_tick': 15, 'session': 1})
    reader.lost = 5
    feed()
    feed()
    assert len(spy.calls) == 3
    assert written(tmp_path)['lost'] == 5 and len(written(tmp_path)['gaps']) == 2
    # Always the temporary file onto the real one, and nothing is left over.
    assert spy.calls == [(path + '.tmp', path)] * 3
    assert [p.name for p in tmp_path.glob('tick_losses*')] == ['tick_losses.json']
    # close() writes once more even when nothing changed.
    recorder.close()
    assert len(spy.calls) == 4


def test_the_number_in_the_file_is_the_sum_of_its_entries(tmp_path):
    # A reader that disagrees with its own entries: the file adds the entries up
    # (2 + 3 = 5), so that it never contradicts itself.
    reader = SimpleNamespace(lost=99, gaps=[
        {'tick': 5, 'lost': 2, 'time': 0.5, 'session_tick': 1, 'session': 1},
        {'tick': 9, 'lost': 3, 'time': 0.9, 'session_tick': 5, 'session': 1}])
    recorder, feed = batches(tmp_path, reader)
    feed()
    assert written(tmp_path)['lost'] == 5
    assert written(tmp_path)['gaps'] == reader.gaps


def test_a_failed_write_is_tried_again_with_the_next_batch(tmp_path, monkeypatch, capsys):
    import os
    spy = Spy(os.replace, fail_first=True)
    monkeypatch.setattr('telemetry.recorder.os.replace', spy)
    recorder, feed = batches(tmp_path, SimpleNamespace(lost=0, gaps=[]))
    feed()
    assert not (tmp_path / 'tick_losses.json').exists()
    assert capsys.readouterr().out.count('[recorder]') == 1
    # The count did not change, but it was never written: written now.
    feed()
    assert len(spy.calls) == 2
    assert written(tmp_path) == {'schema': 1, 'lost': 0, 'gaps': []}
    assert [p.name for p in tmp_path.glob('tick_losses*')] == ['tick_losses.json']


def test_the_continuity_check_survives_every_kind_of_broken_file(tmp_path, capsys):
    sim = FakeSim(CHANNELS)
    conn = Connection()
    recorder = SessionRecorder(tmp_path, TrackMapper())
    ring = BufferRing(sim.memory)
    for n in range(1, 7):
        sim.publish(n, sim.pack(drive(n)))
        conn.pending += ring.read_new()
    recorder.process(conn)
    recorder.close()
    path = tmp_path / 'tick_losses.json'

    broken = 'Vom Leser festgehalten: nicht lesbar (tick_losses.json)'
    cases = {
        'no keys': '{}',                                           # KeyError
        'no count': '{"schema": 1, "lost": null, "gaps": []}',     # int(None): TypeError
        'no list': '{"schema": 1, "lost": 1, "gaps": 5}',          # len(5): TypeError
        'not a number': '{"schema": 1, "lost": "x", "gaps": []}',  # ValueError
        'no text': None,                                           # a folder: OSError
    }
    for name, content in cases.items():
        path.unlink(missing_ok=True)
        if path.is_dir():
            path.rmdir()
        if content is None:
            path.mkdir()
        else:
            path.write_text(content, encoding='utf-8')
        assert main([str(tmp_path)]) == 0, name
        assert capsys.readouterr().out.splitlines()[-1] == broken, name


def test_a_disk_recording_with_a_capital_extension_gets_no_line_either(tmp_path, capsys):
    from tests.test_continuity import COMPLETE, write_ibt
    path = tmp_path / 'EXCERPT.IBT'
    write_ibt(path, COMPLETE)
    assert main([str(path)]) == 0
    assert 'Samples: 60' in capsys.readouterr().out
    assert main([str(path)]) == 0
    assert 'Vom Leser' not in capsys.readouterr().out
