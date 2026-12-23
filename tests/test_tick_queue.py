"""Ticks that fall out of the reader's full queue are counted and placed, and
no other thread ever sees a state in between. Which ticks go on from the one
before, and which begin something else.

The queue is made a few ticks long. SessionTick runs 5 ahead of the sim's
counter, so the two cannot be mixed up. Expected values are counted by hand."""
import json
import threading
import time
from itertools import count
from types import SimpleNamespace

import pytest

import config
from engineer.data.continuity import held
from gui.style import Shell
from gui.worker import TelemetryWorker
from telemetry.channel_archive import ChannelArchive
from telemetry.recorder import SessionRecorder
from telemetry.tick_source import BufferRing, Moment, TickReader, how_far
from telemetry.track_map import TrackMapper
from tests.fake_sim import CHANNELS, FakeSim, drive
from tests.test_recording import Connection

FEW = {'SessionTick': ('i', 1), 'SessionNum': ('i', 1)}


def small(monkeypatch, size, kind=TickReader):
    """A reader whose queue holds `size` ticks: size seconds of 1 tick."""
    with monkeypatch.context() as patched:
        patched.setattr(config, 'SAMPLE_HZ', 1)
        patched.setattr(config, 'TICK_QUEUE_S', size)
        return kind()


def connect(reader, sim):
    reader._drop_ring()
    reader._ring = BufferRing(sim.memory)


def publish(sim, n):
    sim.publish(n, sim.pack({'SessionTick': n + 5, 'SessionNum': 1}))


def feed(reader, sim, *published):
    """One batch per tick, as the thread does it."""
    for n in published:
        publish(sim, n)
        reader._add(reader._ring.read_new())


def numbers(ticks):
    return [tick.number for tick in ticks]


def short(gaps):
    """(tick, lost, fell out of the queue)"""
    return [(gap['tick'], gap['lost'], gap.get('queue', False)) for gap in gaps]


def test_no_access_waits_for_itself():
    # The lock cannot be entered twice: whoever holds it must not ask for it
    # again. First in the file, because every later test would hang, not fail.
    reader = TickReader()
    for access in (lambda: reader.lost, lambda: reader.gaps, reader.drain, reader._drop_ring, lambda: reader.cut([])):
        thread = threading.Thread(target=access, daemon=True)
        thread.start()
        thread.join(2)
        assert not thread.is_alive()


def test_an_overflow_across_batches_is_one_entry_at_the_next_drain(monkeypatch):
    sim, reader = FakeSim(FEW), small(monkeypatch, 4)
    connect(reader, sim)
    # Exactly full: nothing has fallen out.
    feed(reader, sim, 10, 11, 12, 13)
    assert reader.lost == 0
    # Six more, one by one: 10..15 fall out, 16..19 stay.
    feed(reader, sim, 14, 15, 16, 17, 18, 19)
    assert reader.lost == 6 and reader.gaps == []
    ticks = reader.drain()
    assert numbers(ticks) == [16, 17, 18, 19]
    first = {'tick': 16, 'lost': 6, 'time': ticks[0].time, 'session_tick': 21,
             'session': 1, 'queue': True}
    assert reader.gaps == [first] and reader.lost == 6
    # Draining alone never counts, and neither does a queue with room.
    assert reader.drain() == [] and reader.gaps == [first] and reader.lost == 6
    feed(reader, sim, 20, 21, 22, 23)
    assert numbers(reader.drain()) == [20, 21, 22, 23]
    assert reader.gaps == [first] and reader.lost == 6
    # Five into four: 24 falls out, 25 is the first one left.
    feed(reader, sim, 24, 25, 26, 27, 28)
    assert numbers(reader.drain()) == [25, 26, 27, 28]
    assert short(reader.gaps) == [(16, 6, True), (25, 1, True)] and reader.lost == 7


def test_a_batch_larger_than_the_queue(monkeypatch):
    sim, reader = FakeSim(FEW), small(monkeypatch, 4)
    ring = BufferRing(sim.memory)
    batch = []
    for n in range(10, 21):
        publish(sim, n)
        batch += ring.read_new()
    # 10 and 11 wait, then 12..20 come at once: 17..20 stay, 10..16 are 7.
    reader._add(batch[:2])
    reader._add(batch[2:])
    assert reader.lost == 7
    assert numbers(reader.drain()) == [17, 18, 19, 20]
    assert short(reader.gaps) == [(17, 7, True)] and reader.lost == 7


def test_losses_of_the_ring_stay_and_the_order_is_that_of_the_ticks(monkeypatch):
    sim, reader = FakeSim(FEW), small(monkeypatch, 3)
    connect(reader, sim)
    # Never published: 12, 15 and 18. Read: 10 11 13 14 16 17 19, of which the
    # last three stay. 10, 11, 13 and 14 fall out: 4. The loss at 13 lies in the
    # part that fell out, the one at 16 at the first tick left, 19 behind it.
    feed(reader, sim, 10, 11, 13, 14, 16, 17, 19)
    assert reader.lost == 7                     # 3 of the ring, 4 of the queue
    assert short(reader.gaps) == [(13, 1, False), (16, 1, False), (19, 1, False)]
    assert numbers(reader.drain()) == [16, 17, 19]
    assert short(reader.gaps) == [(13, 1, False), (16, 1, False), (16, 4, True), (19, 1, False)]
    assert reader.lost == 7                     # 10..19 are 10 ticks, 3 came through


def test_an_overflow_during_a_change_of_the_connection(monkeypatch):
    sim, reader = FakeSim(FEW), small(monkeypatch, 4)
    # 11 and 14 are lost in the first connection, 21 in the second. Left are
    # 13, 15, 20 and 22; 10 and 12 fell out, the first one left is still of the
    # first connection.
    connect(reader, sim)
    feed(reader, sim, 10, 12, 13, 15)
    connect(reader, sim)
    feed(reader, sim, 20, 22)
    assert numbers(reader.drain()) == [13, 15, 20, 22]
    expected = [(12, 1, False), (13, 2, True), (15, 1, False), (22, 1, False)]
    assert short(reader.gaps) == expected and reader.lost == 5

    # A third one, the first tick left is of the new connection: 30, 32 (31 is
    # lost), then 40 41 42 43 45 (44 is lost). Left 41 42 43 45, out 30 32 40.
    connect(reader, sim)
    feed(reader, sim, 30, 32)
    connect(reader, sim)
    feed(reader, sim, 40, 41, 42, 43, 45)
    reader._drop_ring()
    assert reader.lost == 5 + 2 + 3
    assert numbers(reader.drain()) == [41, 42, 43, 45]
    assert short(reader.gaps) == expected + [(32, 1, False), (41, 3, True), (45, 1, False)]
    assert reader.lost == 10


def test_a_loss_already_read_but_not_yet_queued_comes_last(monkeypatch):
    sim, reader = FakeSim(FEW), small(monkeypatch, 2)
    connect(reader, sim)
    feed(reader, sim, 10, 11, 12)
    # The thread has read 14 (13 is lost) when the consumer drains 11 and 12.
    publish(sim, 14)
    batch = reader._ring.read_new()
    assert numbers(reader.drain()) == [11, 12]
    expected = [(11, 1, True), (14, 1, False)]
    assert short(reader.gaps) == expected and reader.lost == 2
    reader._add(batch)
    assert short(reader.gaps) == expected and reader.lost == 2
    assert numbers(reader.drain()) == [14]
    assert short(reader.gaps) == expected and reader.lost == 2


def test_numbers_that_come_again_after_a_restart_of_the_counter(monkeypatch):
    clock = iter(range(1000, 2000))
    monkeypatch.setattr('telemetry.tick_source.time',
                        SimpleNamespace(time=lambda: next(clock), monotonic=time.monotonic))
    sim, reader = FakeSim(FEW), small(monkeypatch, 3)
    connect(reader, sim)
    feed(reader, sim, 10, 12)                   # 11 is lost
    for n in (9, 10, 11):                       # a new session: only 11 is read
        publish(sim, n)
    reader._add(reader._ring.read_new())
    feed(reader, sim, 12, 13)
    # Read 10 12 | 11 12 13. The first two fall out, the loss at the first 12
    # stays in front although another 12 is still in the queue.
    assert numbers(reader.drain()) == [11, 12, 13]
    assert short(reader.gaps) == [(12, 1, False), (11, 2, True)]


@pytest.mark.parametrize('last, ticks, far, reached', [
    ((0, 100), [(0, 101), (0, 102)], 2, 102),
    ((0, 100), [(0, 160), (0, 161)], 2, 161),             # 59 are lost
    ((0, 100), [(0, 161), (0, 162)], 0, 100),             # 60 are: a second and more is a break
    ((0, 100), [(0, 101), (0, 50), (0, 51)], 1, 101),     # the counter began again
    ((0, 100), [(0, 101), (1, 102), (1, 103)], 1, 101),   # the next session of the server
    ((0, 100), [(0, 101), (7, 102), (0, 103)], 3, 103),   # a slip
    ((0, 100), [(0, 101), (0, 900), (0, 103)], 3, 103),   # another one
    ((0, 100), [(7, 101), (1, 102), (1, 103)], 1, 100),   # one right before the next session
    ((0, 100), [(0, 101), (1, 102)], 1, 101),             # not to be told yet
    ((None, None), [(2, 5), (2, 6)], 2, 6),
    ((1, None), [(1, 5), (1, 6)], 2, 6),
    ((1, None), [(0, 5), (0, 6)], 0, None)])
def test_how_far_ticks_go_on(last, ticks, far, reached):
    sim = FakeSim({**FEW, 'SessionTime': ('d', 1)})
    ring, given = BufferRing(sim.memory), []
    for number, (session, tick) in enumerate(ticks, 1):
        sim.publish(number, sim.pack({'SessionNum': session, 'SessionTick': tick, 'SessionTime': tick / 60}))
        given += ring.read_new()
    own, at = how_far(Moment(*last, None), given)
    assert (own, at.tick) == (far, reached)
    # Where no more are to come the newest one is told too, whatever it is.
    alone = far == len(ticks) - 1
    assert how_far(Moment(*last, None), given, more=False) == (len(ticks) if alone else far, at)


@pytest.mark.parametrize('step', [1, 0])  # the clock may stand still between two batches
def test_the_losses_are_handed_over_at_a_tick(monkeypatch, step):
    sim, reader = FakeSim(FEW), small(monkeypatch, 4)
    clock = count(1000, step)
    monkeypatch.setattr('telemetry.tick_source.time', SimpleNamespace(time=lambda: next(clock), monotonic=time.monotonic))
    connect(reader, sim)
    # 15 is the first tick of another recording. Lost before it are 11 and 10, which falls out of the
    # queue, right before it 14, and behind it 17 and 19, which nobody has drained yet.
    feed(reader, sim, 10, 12, 13, 15, 16)
    waiting = reader.drain()[2:]
    feed(reader, sim, 18, 20)
    assert short(reader.cut(waiting)) == [(12, 1, False), (12, 1, True)]
    assert short(reader.gaps) == [(15, 1, False), (18, 1, False), (20, 1, False)] and reader.lost == 3
    assert reader.cut(waiting) == [] and reader.lost == 3
    # What nobody has drained yet comes later than everything drained.
    assert short(reader.cut([])) == [(15, 1, False)] and reader.lost == 2
    reader.drain()
    assert short(reader.cut([])) == [(18, 1, False), (20, 1, False)] and reader.gaps == [] and reader.lost == 0
    # So do ticks that have fallen out of the queue since then.
    feed(reader, sim, 21, 22, 23, 24, 25)
    assert reader.cut([]) == [] and reader.lost == 1


class Watched(TickReader):
    """Lets another thread act right before and right after every change of a
    field. If it is locked out, it gets its turn when the change is complete."""

    def __init__(self):
        self.__dict__.update(look=None, threads=[])
        super().__init__()

    def __setattr__(self, name, value):
        self.let_in()
        super().__setattr__(name, value)
        self.let_in()

    def let_in(self):
        if self.look and threading.current_thread() is threading.main_thread():
            thread = threading.Thread(target=self.look, daemon=True)
            self.threads.append(thread)
            thread.start()
            thread.join(.2)

    def during(self, step, look):
        self.__dict__['look'] = look
        try:
            step()
        finally:
            self.__dict__['look'] = None
        assert self.threads
        for thread in self.threads:
            thread.join(5)
            assert not thread.is_alive()


def test_nobody_sees_losses_twice_while_the_connection_changes():
    sim, reader = FakeSim(FEW), Watched()
    reader._ring = BufferRing(sim.memory)
    for n in (10, 12, 15):                      # 11, then 13 and 14 are lost
        publish(sim, n)
        reader._ring.read_new()
    seen = []
    reader.during(reader._drop_ring, lambda: seen.append((short(reader.gaps), reader.lost)))
    assert reader._ring is None
    assert seen and all(state == ([(12, 1, False), (15, 2, False)], 3) for state in seen)


def test_nobody_sees_losses_twice_while_ticks_are_added_or_drained(monkeypatch):
    sim, reader = FakeSim(FEW), small(monkeypatch, 2, Watched)
    connect(reader, sim)
    feed(reader, sim, 10, 11)
    publish(sim, 13)                            # 12 is lost, 10 will fall out
    batch = reader._ring.read_new()
    seen = []
    reader.during(lambda: reader._add(batch), lambda: seen.append(short(reader.gaps)))
    assert seen and all(gaps == [(13, 1, False)] for gaps in seen)
    assert reader.lost == 2
    seen.clear()
    reader.during(reader.drain, lambda: seen.append(reader.lost))
    assert seen and set(seen) == {2}
    assert short(reader.gaps) == [(11, 1, True), (13, 1, False)]


def test_a_drain_in_the_middle_of_adding_counts_nothing_twice(monkeypatch):
    sim, reader = FakeSim(FEW), small(monkeypatch, 2, Watched)
    connect(reader, sim)
    feed(reader, sim, 10, 11)
    publish(sim, 12)
    batch = reader._ring.read_new()
    got = []
    reader.during(lambda: reader._add(batch), lambda: got.extend(reader.drain()))
    got += reader.drain()
    # 10, 11 and 12 were published: each came through or is counted, once.
    assert len(got) + reader.lost == 3
    assert numbers(got) == sorted(set(numbers(got)))
    assert sum(gap['lost'] for gap in reader.gaps) == reader.lost


def test_the_count_is_one_state_of_the_reader(monkeypatch):
    class Drained(Watched):
        def _all_gaps(self):
            gaps = super()._all_gaps()
            self.let_in()
            return gaps

    sim, reader = FakeSim(FEW), small(monkeypatch, 2, Drained)
    connect(reader, sim)
    feed(reader, sim, 10, 11, 12)               # 10 falls out
    seen = []
    # Someone drains after `lost` has added up the entries.
    reader.during(lambda: seen.append(reader.lost), reader.drain)
    assert seen == [1] and reader.lost == 1


def test_a_second_thread_gets_or_finds_counted_every_tick(monkeypatch, capsys):
    """The thread itself, over a made-up memory that publishes 1..TOTAL without
    the multiples of 97, up to three ticks per poll. It breaks once and
    connects again."""
    TOTAL, BREAK = 20000, 8000                  # 97 * 206 = 19982
    sim = FakeSim(FEW)
    state = {'last': 0, 'broken': False}

    class Feeding(BufferRing):
        def read_new(self):
            if state['last'] == BREAK and not state['broken']:
                state['broken'] = True
                raise OSError('planted')
            # A new ring starts at the newest tick: one alone, so none is skipped.
            for _ in range(1 if self._last is None else 3):
                if state['last'] < (TOTAL if state['broken'] else BREAK):
                    state['last'] += 1
                    if state['last'] % 97:
                        publish(sim, state['last'])
            return super().read_new()

    class Irsdk:
        is_initialized = False
        is_connected = True
        _shared_mem = sim.memory

        def startup(self):
            self.is_initialized = True
            return True

        def shutdown(self):
            self.is_initialized = False

    monkeypatch.setattr('telemetry.tick_source.irsdk.IRSDK', Irsdk)
    monkeypatch.setattr('telemetry.tick_source.BufferRing', Feeding)
    monkeypatch.setattr(config, 'TICK_POLL_S', 0)
    reader = small(monkeypatch, 50)
    until = time.monotonic() + 60
    reader.start()
    while reader.lost < 100 and time.monotonic() < until:
        time.sleep(.001)                        # more than the queue holds
    seen, rounds = [], 0
    while state['last'] < TOTAL and time.monotonic() < until:
        seen += numbers(reader.drain())
        ring_losses = [gap['tick'] for gap in reader.gaps if 'queue' not in gap]
        assert len(ring_losses) == len(set(ring_losses))
        rounds += 1
        if rounds % 50 == 0:
            time.sleep(.01)
    reader.stop()
    assert not reader.is_alive()
    seen += numbers(reader.drain())

    assert capsys.readouterr().out.count('planted') == 1
    assert seen == sorted(set(seen)) and seen[-1] == TOTAL
    gaps = reader.gaps
    assert len(seen) + reader.lost == TOTAL
    assert sum(gap['lost'] for gap in gaps) == reader.lost
    # One loss of the ring per multiple of 97, seen at the tick behind it.
    assert [(gap['tick'], gap['lost']) for gap in gaps if 'queue' not in gap] == \
        [(97 * k + 1, 1) for k in range(1, 207)]
    assert [gap['tick'] for gap in gaps] == sorted(gap['tick'] for gap in gaps)
    # Every other hole in what came through is one entry of the queue.
    holes, last = [], 0
    for n in seen:
        out = sum(1 for m in range(last + 1, n) if m % 97)
        if out:
            holes.append((n, out))
        last = n
    assert holes and [(gap['tick'], gap['lost']) for gap in gaps if 'queue' in gap] == holes


def test_the_file_and_the_status_line_hold_them_without_a_change(tmp_path, monkeypatch):
    sim, reader = FakeSim(CHANNELS), small(monkeypatch, 10)
    connect(reader, sim)
    conn = Connection()
    conn.reader, conn.drain_ticks = reader, reader.drain
    recorder = SessionRecorder(tmp_path, TrackMapper())
    for n in range(1, 41):
        if n != 20:                             # never published
            sim.publish(n, sim.pack(drive(n)))
            reader._add(reader._ring.read_new())
        if n in (6, 40):
            recorder.process(conn)
            losses = json.loads((tmp_path / 'tick_losses.json').read_text(encoding='utf-8'))
            if n == 6:
                assert losses == {'schema': 1, 'lost': 0, 'gaps': []}
    # 31..40 are left. 7..30 are 24 ticks, 20 was never there: 23 fell out.
    assert losses['lost'] == 24 and losses['gaps'] == reader.gaps
    assert short(losses['gaps']) == [(21, 1, False), (31, 23, True)]
    assert losses['gaps'][1]['queue'] is True and losses['gaps'][1]['session_tick'] == 31
    assert held(tmp_path) == 'Vom Leser festgehalten: 24 verlorene Ticks in 2 Lücken'
    recorder.close()
    assert not recorder._reported
    assert ChannelArchive.find(tmp_path)['SessionTick'].tolist() == \
        [*range(1, 7), *range(31, 41)]

    worker = TelemetryWorker()
    worker.conn = SimpleNamespace(connected=True, get=lambda name: None, driver_info={},
                                  session_info={}, reader=reader)
    snapshot = worker._build_snapshot(False, None)
    said = []
    label = SimpleNamespace(text=lambda: '', setText=said.append, setStyleSheet=lambda style: None)
    Shell.update_status(SimpleNamespace(status=label),
                        {'connected': True, 'on_track': True, 'lost_ticks': snapshot['lost_ticks']})
    assert said == ['●   Auf Strecke · 24 Ticks verloren']
