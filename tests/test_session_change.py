"""One recording for every session while the app is running, on a made-up clock.

The sim runs in the worker's own sleeps: 60 ticks a second into the stand-in
for its memory, and at set times it goes away, comes back or changes."""
import csv
import json
import struct
import threading
import time
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace

import irsdk
import pytest
from PySide6.QtCore import Qt

import gui.worker as module
from gui.worker import _car
from telemetry.channel_archive import ChannelArchive
from telemetry.connection import IRacingConnection
from telemetry.session_meta import write_session_meta
from telemetry.tick_source import BufferRing, TickReader
from tests.fake_sim import CHANNELS, FakeSim, drive
from tests.test_recording import Connection

RING, HILL, SHORT = ('Ring', 'GP'), ('Hill', 'GP'), ('Ring', 'Short')
WEEKEND = ('Practice', 'Lone Qualify', 'Race')


class World:
    """The clock and the sim. `events` maps seconds to changes of the sim."""

    def __init__(self, events, end):
        self.events, self.end = sorted(events.items()), end
        self.now, self.tick = 0.0, 0
        self.memory = FakeSim(CHANNELS)
        self.on, self.track, self.car, self.driving, self.readable = True, RING, 'A', False, True
        self.found = True  # whether the worker's connection finds the sim; the reader has its own
        self.broken = False  # whether asking for the connection fails
        self.driven = 0  # ticks published with the driver on the track
        self.session = 0
        self.at_start = None  # track that is loaded while the first session is set up
        self.worker = None
        self.server, self.kinds = 1, WEEKEND
        self.counter = 0  # SessionTick runs so far ahead of this clock, on every server another number
        self.begun = 0    # tick at which the session began
        self.late = 0     # seconds until a change shows in the session data
        self.slips = {}   # {tick: SessionNum} of ticks with a wrong one
        self.missed = ()  # ticks the reader never sees
        self.visit = 0    # how often the sim has come back
        self.log = []     # (visit, server, session, SessionTick) of every tick driven and seen
        self.asked = 0    # how often the worker looked for the sim
        self.data = [(0, self.told())]

    def told(self):
        return self.track, self.car, self.server, self.kinds

    def time(self):
        return 1000 + self.now

    def stamp(self):
        """The clock of the reader."""
        return 1000 + self.tick / 60

    def sleep(self, seconds):
        until = self.now + seconds
        while self.events and self.events[0][0] <= until:
            at, changes = self.events.pop(0)
            self.go(at)
            for name, value in changes.items():
                if name == 'do':
                    value(self.worker)
                else:
                    setattr(self, name, value)
            self.data.append((self.now + self.late, self.told()))
            if 'session' in changes or 'server' in changes:
                self.begun = self.tick
            if 'server' in changes:
                self.memory = FakeSim(CHANNELS)  # the sim was started anew
            if 'server' in changes or changes.get('on'):
                self.visit += 1
                for connection in Fake.open:
                    connection.connect()
        self.go(until)
        if self.now >= self.end:
            self.worker.stop()

    def go(self, until):
        self.now = max(self.now, until)
        if not self.on:
            self.tick = int(self.now * 60)  # nothing is made up for later
        while self.on and self.tick < self.now * 60:
            self.tick += 1
            if self.tick in self.missed:
                continue
            number, session = self.tick + self.counter, self.slips.get(self.tick, self.session)
            self.memory.publish(number, self.memory.pack(
                {**drive(self.tick - self.begun), 'SessionTick': number, 'IsOnTrack': self.driving, 'SessionNum': session}))
            if self.driving:
                self.driven += 1
                self.log.append((self.visit, self.server, self.session, number))
            for connection in Fake.open:
                connection.pending += connection.ring.read_new()


class Sim:
    """What the worker asks of pyirsdk itself."""

    def __init__(self, world):
        self.world = world

    def startup(self):
        self.world.asked += 1
        return self.world.on

    def __getitem__(self, name):
        return {'SessionNum': self.world.session}[name]


class Fake(Connection):
    """The connection as the worker sees it, session data as the sim has them."""
    open = []
    world = None
    weekend_info = driver_info = session_info = None

    def __init__(self):
        super().__init__()
        self.ir = Sim(self.world)
        self.ring = None
        self.read = 0  # when the session data were read last

    def _cache_session_data(self):
        world = self.world
        self.read = world.now
        self.weekend_info = self.driver_info = self.session_info = None
        if world.on and world.readable:
            track, car, server, kinds = next(told for at, told in reversed(world.data) if at <= world.now)
            self.weekend_info = {'TrackName': track[0].lower(), 'TrackDisplayName': track[0],
                                 'TrackConfigName': track[1], 'SubSessionID': server}
            self.driver_info = {'DriverCarIdx': 0, 'Drivers': [{'CarIdx': 0, 'CarScreenName': car}]}
            self.session_info = {'Sessions': [{'SessionType': kind} for kind in kinds]}

    refresh_session_data = _cache_session_data

    def check_connection(self):
        if self.world.broken:
            raise OSError('planted')
        there = self.world.on and self.world.found
        if self.connected != there or self.weekend_info is None or self.world.now - self.read > 10:
            self._cache_session_data()  # after a break and every ten seconds
        if not there:
            self._tick = None
        self.connected = there
        return self.connected

    def start_reader(self):
        if self.world.at_start:
            self.world.track, self.world.at_start = self.world.at_start, None
            self.world.data.append((0, self.world.told()))
            self._cache_session_data()
        self.reader = TickReader()
        self.connect()
        Fake.open.append(self)

    def connect(self):
        self.reader._drop_ring()
        self.ring = self.reader._ring = BufferRing(self.world.memory.memory)

    def shutdown(self):
        if self in Fake.open:
            Fake.open.remove(self)
        self.connected = False


@pytest.fixture
def run(tmp_path, monkeypatch):
    def play(events, end, at_start=None, finish=None, **start):
        world = Fake.world = World(events, end)
        world.at_start = at_start
        vars(world).update(start)
        world.data = [(0, world.told())]
        Fake.open.clear()
        monkeypatch.setattr(module, 'time', world)
        monkeypatch.setattr('telemetry.tick_source.time', SimpleNamespace(time=world.stamp, monotonic=time.monotonic))
        monkeypatch.setattr(module, 'finish', finish or (lambda *recording: None), raising=False)
        monkeypatch.setattr(module, 'IRacingConnection', Fake)
        monkeypatch.setattr(module, 'RACE_LOGS_DIR', str(tmp_path))
        monkeypatch.setattr(module, 'load_sector_splits', lambda key: maps.append(key))
        monkeypatch.setattr(module.TrackMapper, 'load_from_db', lambda self, key: drawn.append(key))
        monkeypatch.setattr(module.TrackMapper, 'save_to_db', lambda self, key: None)
        monkeypatch.setattr(module, 'get_track_pb', lambda folder, track: {'best_time': track})

        def describe(folder, conn, key, name, kind):
            begun.append((key, _car(conn.driver_info or {}), kind, (conn.weekend_info or {}).get('SubSessionID')))
            write_session_meta(folder, conn, key, name, kind)

        monkeypatch.setattr(module, 'write_session_meta', describe)
        maps, drawn, seen, pictures, begun = [], [], [], [], []
        worker = world.worker = module.TelemetryWorker()
        worker.fuel_settings = (2.5, True)
        worker.snapshot.connect(lambda snap: seen.append(
            (round(world.now, 1), snap.get('track_name'), (snap.get('track_pb') or {}).get('best_time'))))
        worker.snapshot.connect(lambda snap: pictures.append((world.now, snap)))
        worker.run()
        assert worker._stop  # it does not give up by itself, whatever the sim does
        assert not Fake.open and worker.fuel_settings == (2.5, True)
        assert maps == drawn  # sectors and map are loaded for the same tracks
        folders, recordings = [], []
        for path in sorted(tmp_path.iterdir(), key=lambda path: path.stat().st_ctime_ns):
            meta = json.loads((path / 'session_meta.json').read_text(encoding='utf-8'))
            archive = ChannelArchive.find(path)
            folders.append((meta['track_key'], meta['car_name'],
                            0 if archive is None else len(archive['SessionTick'])))
            recordings.append(SimpleNamespace(
                path=path, kind=meta['session_type'], server=meta['session']['SubSessionID'],
                ticks=[] if archive is None else archive['SessionTick'].tolist()))
        return SimpleNamespace(folders=folders, seen=[s for s in seen if s[1]], maps=maps,
                               worker=worker, ended=world.now, driven=world.driven,
                               recordings=recordings, pictures=pictures, world=world,
                               begun=begun)  # (track, car, type, server) of every recording, kept or not
    return play


def kinds(result):
    return [recording.kind for recording in result.recordings]


def driven(world, by=slice(0, 3)):
    """The ticks driven, apart for every visit, server and session."""
    return [[tick for *_, tick in group] for _, group in groupby(world.log, key=lambda entry: entry[by])]


def test_another_track_and_car_before_the_first_lap(run):
    # As it happened: nothing driven, the sim closed for 79 s, then another track and car.
    result = run({5: dict(on=False), 84: dict(on=True, track=HILL, car='B'), 90: dict(driving=True)}, 100)
    (track, car, ticks), = result.folders  # of the first one nothing is left
    assert (track, car) == ('Hill - GP', 'B') and ticks == pytest.approx(600, abs=8)
    assert [begun[:2] for begun in result.begun] == [('Ring - GP', 'A'), ('Hill - GP', 'B')]
    assert result.maps == ['Ring - GP', 'Hill - GP']
    # Name and best time of the new track from the first picture after the change on.
    assert {seen[1:] for seen in result.seen if seen[0] < 84} == {('Ring', 'Ring')}
    assert {seen[1:] for seen in result.seen if seen[0] > 84.3} == {('Hill', 'Hill')}


@pytest.mark.parametrize('change, key, car', [
    (dict(track=SHORT), 'Ring - Short', 'A'), (dict(car='B'), 'Ring - GP', 'B')])
def test_a_change_without_a_noticed_break(run, change, key, car):
    # Seen at the next reading of the session data; what is driven after it is in the new folder.
    result = run({3: dict(driving=True), 6: dict(driving=False), 10: change, 45: dict(driving=True)}, 50)
    assert [folder[:2] for folder in result.folders] == [('Ring - GP', 'A'), (key, car)]
    assert [folder[2] for folder in result.folders] == [pytest.approx(180, abs=8), pytest.approx(300, abs=8)]


@pytest.mark.parametrize('found', [84, 87])
def test_no_tick_of_the_new_track_in_the_old_folder(run, found):
    # The driver is on the track at once, and the reader may find the sim before the worker does.
    result = run({5: dict(on=False, found=False), 84: dict(on=True, track=HILL, driving=True),
                  found + .01: dict(found=True)}, 100)
    (track, _, ticks), = result.folders  # the old one had stayed with a tick in it
    assert track == 'Hill - GP' and result.maps == ['Ring - GP', 'Hill - GP']
    assert ticks == result.driven == pytest.approx((100 - 84) * 60, abs=20)


def test_no_tick_is_lost_where_the_place_stays(run):
    # Up to the break, and from the first one the reader sees after it.
    result = run({3: dict(driving=True), 5.05: dict(on=False, found=False), 8: dict(on=True), 9: dict(found=True)}, 20)
    assert [folder[2] for folder in result.folders] == [result.driven] and result.driven > 800


def test_ticks_are_recorded_while_the_connection_cannot_be_asked(run):
    waiting = []
    result = run({3: dict(driving=True), 5: dict(broken=True),
                  15: dict(do=lambda worker: waiting.append(len(worker.conn.pending))), 16: dict(broken=False)}, 20)
    assert waiting[0] <= 40 and result.folders[0][2] == result.driven


def test_nothing_of_the_session_before_is_left(run):
    def leave(worker):
        worker._session_sector_bests = [30.0, 31.0, 32.0]
        worker._cached_gap_ahead = worker._fuel_error = 1
    result = run({3: dict(do=leave), 5: dict(on=False), 10: dict(on=True, track=HILL)}, 20)
    assert result.worker._session_sector_bests == [None] * 3
    assert result.worker._cached_gap_ahead is None and result.worker._fuel_error is None


def test_a_track_loaded_while_the_session_is_set_up(run):
    result = run({}, 5, at_start=HILL)
    assert [begun[0] for begun in result.begun] == ['Ring - GP', 'Hill - GP']


def test_two_changes_in_a_row(run):
    result = run({5: dict(on=False), 10: dict(on=True, track=HILL), 20: dict(on=False),
                  30: dict(on=True, track=RING)}, 40)
    assert [begun[0] for begun in result.begun] == ['Ring - GP', 'Hill - GP', 'Ring - GP']


@pytest.mark.parametrize('events', [
    {5: dict(on=False), 9: dict(on=True)},                             # a short break
    {5: dict(on=False), 60: dict(on=True)},                            # a long one, nothing driven
    {5: dict(on=False), 9: dict(on=True, readable=False), 20: dict(readable=True)},
    {0.05: dict(readable=False), 35: dict(readable=True)}])            # nothing to read from the start on
def test_the_same_place_goes_on(run, events):
    result = run(events, 80)
    assert [begun[:2] for begun in result.begun] == [('Ring - GP', 'A')]


def test_stopping_while_the_sim_is_away(run):
    assert len(run({5: dict(on=False)}, 20).begun) == 1


def test_a_driven_session_still_ends_when_the_sim_is_gone(run):
    # Laps of 20 s; after five seconds without the sim the files are finished. The worker waits for it
    # without a new folder, looking twice a second, and closing the window ends that within one.
    finished, done = [], threading.Event()

    def finish(folder, laps, track, kind):
        finished.append((folder, len(laps), track, kind))
        done.set()

    result = run({1: dict(driving=True), 45: dict(on=False), 60: dict(do=lambda worker: done.wait(5) or 1 / 0)}, 600,
                 finish=finish)
    recording, = result.recordings
    assert finished == [(str(recording.path), 2, 'Ring', 'Practice')] and [recording.ticks] == driven(result.world)
    ended, = [at for at, snap in result.pictures if snap['map_status'].startswith('Session beendet')]
    assert 50 <= ended < 51 and result.ended < 601
    assert result.world.asked <= 2 + (600 - 50) * 2


def test_stopping_while_the_session_before_is_finished(run):
    done = []

    def finish(folder, laps, track, kind):
        threading.Event().wait(.5)
        done.append(kind)

    result = run({1: dict(driving=True), 45: dict(session=1, do=lambda worker: worker.stop())}, 100, finish=finish)
    assert result.ended < 46 and done == ['Practice']


def test_session_data_of_a_sim_started_anew_are_read_again():
    # pyirsdk itself looks only when the count of updates has gone up; a new sim begins to count again.
    memory = FakeSim(CHANNELS).memory
    at = len(memory)
    memory += bytes(1000)

    def tell(update, server, kind):
        text = (f'---\nWeekendInfo:\n SubSessionID: {server}\n\nSessionInfo:\n Sessions:\n'
                f' - SessionNum: 0\n   SessionType: {kind}\n\n').encode()
        memory[at:] = text.ljust(1000, b'\0')
        struct.pack_into('<3i', memory, 12, update, len(text), at)

    conn = IRacingConnection()
    conn.ir._shared_mem, conn.ir._header = memory, irsdk.Header(memory)
    said = []
    for update, server, kind in ((40, 1, 'Practice'), (3, 2, 'Race')):
        tell(update, server, kind)
        conn.refresh_session_data()
        said.append((conn.weekend_info, conn.session_info['Sessions'][0]['SessionType']))
    assert said == [({'SubSessionID': 1}, 'Practice'), ({'SubSessionID': 2}, 'Race')]


def test_a_place_not_known_at_first_is_taken_over_once():
    worker = module.TelemetryWorker()
    worker.conn = SimpleNamespace(weekend_info=None, driver_info=None)
    cars = {'DriverCarIdx': 0, 'Drivers': [{'CarIdx': 0, 'CarScreenName': 'A'}]}
    ring = {'TrackDisplayName': 'Ring', 'TrackConfigName': 'GP'}
    for weekend, drivers, moved in ((None, None, False), (ring, None, False), (ring, cars, False),
                                    (ring, cars, False), (None, None, False),
                                    ({**ring, 'TrackConfigName': 'Short'}, cars, True)):
        worker.conn.weekend_info, worker.conn.driver_info = weekend, drivers
        assert worker._elsewhere() is moved


def test_every_session_of_a_server_has_its_recording(run):
    # The files of the one before are finished meanwhile, which is held up here to the end.
    held, finished = threading.Event(), []

    def finish(folder, laps, track, kind):
        held.wait(20)
        finished.append(kind)

    result = run({1: dict(driving=True), 40.55: dict(session=1), 70.25: dict(session=2),
                  95: dict(do=lambda worker: held.set())}, 100, finish=finish)
    assert kinds(result) == ['Practice', 'Lone Qualify', 'Race'] and sorted(finished) == sorted(kinds(result))
    assert [recording.path.name[17:] for recording in result.recordings] == [
        'Ring_Practice', 'Ring_Lone_Qualify', 'Ring_Race']
    # Apart at the very tick at which the session number changes, none is lost and none is there twice.
    assert [recording.ticks for recording in result.recordings] == driven(result.world)
    assert [ticks[0] for ticks in driven(result.world)[1:]] == [40.55 * 60 + 1, 70.25 * 60 + 1]
    # The live view does not stand still at a change and names the new session at once.
    assert max(b - a for (a, _), (b, _) in zip(result.pictures, result.pictures[1:])) < .5
    assert {snap['session_type'] for at, snap in result.pictures if 40.8 < at < 70} == {'Lone Qualify'}
    assert all(snap['connected'] for at, snap in result.pictures if at > 1)


def test_two_heats_on_the_same_server(run):
    # Of the same type, so only the session number tells them apart.
    result = run({1: dict(driving=True), 45: dict(session=1)}, 70, kinds=('Race', 'Race'))
    assert kinds(result) == ['Race', 'Race'] and [recording.ticks for recording in result.recordings] == driven(result.world)


def test_the_live_view_goes_on_while_it_is_not_clear_which_session_it_is(run):
    result = run({1: dict(driving=True), 45: dict(server=2, kinds=('Race',), counter=30000, late=3)}, 60)
    # The fuel tells how long ago the tick shown is: the car starts with 40 l and uses 0.01 l a second.
    late = [at - 45 - (40 - snap['drive']['fuel']) * 100 for at, snap in result.pictures if 45.3 < at < 47.8]
    assert len(late) > 20 and max(map(abs, late)) < .2


def test_the_live_view_goes_on_while_a_busy_disk_makes_the_folder(run, monkeypatch):
    real = module.SessionRecorder

    def slow(*args):
        threading.Event().wait(1)  # of real time
        return real(*args)

    monkeypatch.setattr(module, 'SessionRecorder', slow)
    result = run({1: dict(driving=True), 45: dict(session=1)}, 60)
    told = [at for at, snap in result.pictures if snap.get('map_status') == 'Aufzeichnung wird angelegt …']
    assert sum(at < 10 for at in told) > 1 and sum(at > 40 for at in told) > 1
    assert [recording.ticks for recording in result.recordings] == driven(result.world)


def test_the_app_is_started_in_the_middle_of_a_weekend(run):
    result = run({1: dict(driving=True), 20: dict(session=2)}, 40, session=1)
    assert kinds(result) == ['Lone Qualify', 'Race']
    assert [recording.ticks for recording in result.recordings] == driven(result.world)


def test_a_change_with_the_driver_in_the_garage(run):
    result = run({20: dict(session=1), 40: dict(session=2)}, 60)
    assert [begun[2] for begun in result.begun] == list(WEEKEND) and result.recordings == []


def test_nothing_is_left_of_a_session_nobody_drove_in(run, monkeypatch):
    # Clearing up is held up here, which neither the next recording nor the live view waits for.
    held, cleared = threading.Event(), []
    real = module.SessionRecorder.discard

    def discard(self):
        inside = sorted(path.name for path in Path(self._folder).iterdir())
        cleared.append((held.wait(20), inside))
        real(self)

    monkeypatch.setattr(module.SessionRecorder, 'discard', discard)
    result = run({20: dict(session=1), 21: dict(driving=True), 40: dict(driving=False), 41: dict(session=2),
                  50: dict(do=lambda worker: held.set())}, 55)
    # What was there: all that is made at the start of a recording and with its first ticks.
    everything = ['channels', 'lap_summary.csv', 'session_meta.json', 'setup_history.jsonl',
                  'telemetry_detailed.csv', 'tick_losses.json']
    assert cleared == [(True, everything)] * 2 and [begun[2] for begun in result.begun] == list(WEEKEND)
    assert kinds(result) == ['Lone Qualify'] and [recording.ticks for recording in result.recordings] == driven(result.world)
    assert max(b - a for (a, _), (b, _) in zip(result.pictures, result.pictures[1:])) < .5


def test_a_driven_session_stays_even_if_nothing_of_it_could_be_written(run, monkeypatch, capsys):
    def full(*tick, **more):
        raise OSError('planted: no space left')

    monkeypatch.setattr('telemetry.recorder.DataLogger.log_tick', full)
    monkeypatch.setattr('telemetry.recorder.ChannelRecorder.add', full)
    result = run({1: dict(driving=True), 5: dict(session=1), 5.5: dict(driving=False)}, 20)
    assert result.driven > 200 and [(recording.kind, recording.ticks) for recording in result.recordings] == [
        ('Practice', []), ('Lone Qualify', [])]
    assert 'planted' in capsys.readouterr().out


@pytest.mark.parametrize('between', [.02, .3, 3])
def test_two_changes_within_seconds(run, between):
    result = run({1: dict(driving=True), 45: dict(session=1), 45 + between: dict(session=2)}, 60)
    assert kinds(result) == list(WEEKEND) and len(result.recordings[1].ticks) == pytest.approx(60 * between, abs=1)
    assert [recording.ticks for recording in result.recordings] == driven(result.world)


# (how long the sim is gone, whether laps are driven, how far the counter of the new server is off)
SERVERS = [(pause, laps, counter) for pause in (0, .5, 2, 30) for laps in (False, True) for counter in (-900, 40000)]


@pytest.mark.parametrize('pause, laps, counter', SERVERS)
def test_another_server_with_the_same_track_and_car(run, pause, laps, counter):
    result = run({1: dict(driving=laps), 45: dict(on=pause == 0), 45 + pause: dict(on=True, server=2, counter=counter),
                  50 + pause: dict(driving=True)}, 70 + pause)
    assert [begun[2:] for begun in result.begun] == [('Practice', 1), ('Practice', 2)]
    assert [recording.server for recording in result.recordings] == [1, 2][not laps:]
    assert [recording.ticks for recording in result.recordings] == driven(result.world)


@pytest.mark.parametrize('laps', [False, True])
@pytest.mark.parametrize('pause', [0, 2, 30])
def test_the_type_is_right_although_the_session_data_are_still_the_old_ones(run, pause, laps):
    # The first session of the new server is a race, the old one began with a practice.
    result = run({1: dict(driving=laps), 45: dict(on=pause == 0),
                  45 + pause: dict(on=True, server=2, kinds=('Race',), counter=30000, late=3), 49 + pause: dict(driving=True)},
                 70 + pause)
    whole = [('Practice', 1), ('Race', 2)]
    assert [begun[2:] for begun in result.begun] == whole
    assert [(recording.kind, recording.server) for recording in result.recordings] == whole[not laps:]
    assert [recording.ticks for recording in result.recordings] == driven(result.world)


def test_the_type_of_the_next_session_waits_for_a_list_that_can_be_read(run):
    result = run({1: dict(driving=True), 44: dict(readable=False), 45: dict(session=2), 48: dict(readable=True)}, 60)
    assert kinds(result) == ['Practice', 'Race']
    assert [recording.ticks for recording in result.recordings] == driven(result.world)


def test_a_race_after_a_test_drive_without_a_server(run):
    # Neither has a server, both are session 0, and no lap was finished.
    result = run({1: dict(driving=True), 8: dict(on=False), 40: dict(on=True, server=0, kinds=('Race',), counter=-900)},
                 60, server=0, kinds=('Offline Testing',))
    assert kinds(result) == ['Offline Testing', 'Race']
    assert [recording.ticks for recording in result.recordings] == driven(result.world)


def test_a_race_started_again_stays_one_recording(run):
    # The clock of the session starts again, its number stays and the counter goes on.
    result = run({1: dict(driving=True), 45: dict(session=0)}, 70)
    assert result.world.begun == 45 * 60 and [recording.ticks for recording in result.recordings] == [
        sum(driven(result.world), [])]


@pytest.mark.parametrize('laps', [False, True])
@pytest.mark.parametrize('counter', [0, -900])
def test_coming_back_to_the_very_same_session(run, laps, counter):
    # After a minute, with the sim still running or started anew: then its counter began again.
    result = run({1: dict(driving=True), 45 if laps else 8: dict(on=False), 105: dict(on=True, counter=counter)}, 130)
    assert set(kinds(result)) == {'Practice'}
    ticks, whole = [recording.ticks for recording in result.recordings], driven(result.world)
    assert ticks == whole if laps else ticks == [sum(whole, [])]


@pytest.mark.parametrize('counter', [0, -900])
def test_the_app_goes_on_however_often_the_sim_comes_back(run, counter):
    events, at = {1: dict(driving=True)}, 45
    for n in range(1, 6):
        events.update({at: dict(on=False), at + 20: dict(on=True, counter=n * counter)})
        at += 50
    result = run(events, at)
    assert [recording.ticks for recording in result.recordings] == driven(result.world) and len(result.recordings) == 6
    # The live view is there again within a second.
    for back in range(65, at, 50):
        assert next(shown for shown, snap in result.pictures if shown > back and snap['connected']) - back <= 1


@pytest.mark.parametrize('gone', [.3, 2, 4.5])
def test_a_short_break_stays_in_the_recording(run, gone):
    # With a finished lap. The reader sees the sim before the worker does.
    result = run({1: dict(driving=True), 45: dict(on=False, found=False), 45 + gone: dict(on=True),
                  45.3 + gone: dict(found=True)}, 70)
    assert [recording.ticks for recording in result.recordings] == [sum(driven(result.world), [])]


@pytest.mark.parametrize('number', [99, -1, 2])
@pytest.mark.parametrize('at', range(1800, 1806))
def test_a_single_tick_with_a_wrong_session_number(run, number, at):
    result = run({1: dict(driving=True, slips={at: number})}, 45)
    assert [recording.ticks for recording in result.recordings] == driven(result.world) and kinds(result) == ['Practice']


def test_lost_ticks_are_told_by_the_recording_they_are_missing_in(run):
    # Two before the change, one in the new session and five after a short break in it.
    missed = {1000, 1001, 2800, 3601, 3602, 3603, 3604, 3605}
    result = run({1: dict(driving=True, missed=missed), 45: dict(session=1), 60: dict(do=lambda worker: None)}, 70)
    losses = [json.loads((recording.path / 'tick_losses.json').read_text(encoding='utf-8')) for recording in result.recordings]
    assert [[(gap['session_tick'], gap['lost'], gap['session']) for gap in loss['gaps']] for loss in losses] == [
        [(1002, 2, 0)], [(2801, 1, 1), (3606, 5, 1)]]
    assert [loss['lost'] for loss in losses] == [2, 6]
    shown = {round(at): snap['lost_ticks'] for at, snap in result.pictures if 'lost_ticks' in snap}
    assert (shown[10], shown[40], shown[46], shown[50], shown[65]) == (0, 2, 0, 1, 6)


def broken_from(at, cured=1e9):
    """Makes every picture fail in this span of time."""
    real = module.TelemetryWorker._build_snapshot

    def picture(self, *args):
        if at <= Fake.world.now < cured:
            raise ValueError('planted')
        return real(self, *args)
    return picture


def test_an_error_does_not_make_folder_after_folder(run, monkeypatch, capsys):
    monkeypatch.setattr(module.TelemetryWorker, '_build_snapshot', broken_from(30))
    result = run({1: dict(driving=True), 60: dict(session=1)}, 300)
    # What was there by then is finished, and the next session is tried again, once.
    assert kinds(result) == ['Practice', 'Lone Qualify'] and 30 * 60 <= result.recordings[0].ticks[-1] < 31 * 60
    assert capsys.readouterr().out.count('planted') == 2
    assert [snap['map_status'] for _, snap in result.pictures if 'Fehler' in snap['map_status']] == [
        'Aufzeichnung nach einem Fehler beendet. Weiter mit der nächsten Session.'] * 2


def test_an_error_right_after_a_break(run, monkeypatch):
    # Whether it is the same session is not known yet. It is, so nothing new begins.
    monkeypatch.setattr(module.TelemetryWorker, '_build_snapshot', broken_from(32))
    result = run({1: dict(driving=True), 30: dict(on=False), 32: dict(on=True)}, 100)
    assert kinds(result) == ['Practice'] and result.recordings[0].ticks == driven(result.world)[0]


def test_what_came_during_a_step_that_fails_is_recorded(run, monkeypatch):
    def picture(self, *args):
        Fake.world.sleep(.5)
        raise ValueError('planted')

    monkeypatch.setattr(module.TelemetryWorker, '_build_snapshot', picture)
    result = run({0: dict(driving=True)}, 10)
    assert result.recordings[0].ticks[-1] >= .45 * 60


@pytest.mark.parametrize('again', [dict(session=1), dict(track=HILL), dict(on=False)])
def test_after_an_error_the_next_session_is_whole(run, monkeypatch, again):
    monkeypatch.setattr(module.TelemetryWorker, '_build_snapshot', broken_from(30, 40))
    result = run({1: dict(driving=True), 50: again, 57: dict(on=True)}, 80)
    assert len(result.recordings) == 2 and result.recordings[1].ticks[0] >= 50 * 60
    if 'session' in again:
        assert result.recordings[1].ticks == driven(result.world, slice(2, 3))[1]


@pytest.mark.parametrize('step, folders', [('_create_session_dir', 2), ('SessionRecorder', 3)])
def test_an_error_at_the_start_of_a_recording(run, monkeypatch, capsys, step, folders):
    # Before or after its folder was made. It is not tried again and again, and the next session is whole.
    real = getattr(module, step)

    def broken(*args):
        if 40 < Fake.world.now < 60:
            raise OSError('planted')
        return real(*args)

    monkeypatch.setattr(module, step, broken)
    result = run({1: dict(driving=True), 45: dict(session=1), 70: dict(session=2)}, 90)
    whole = driven(result.world)
    assert capsys.readouterr().out.count('Loop aborted: planted') == 1
    assert len(result.recordings) == folders
    assert [(recording.kind, recording.ticks) for recording in result.recordings if recording.ticks] == [
        ('Practice', whole[0]), ('Race', whole[2])]


def test_the_window_can_be_closed_while_two_recordings_are_finished(run):
    done = []

    def finish(folder, laps, track, kind):
        threading.Event().wait({'Practice': 1.2, 'Lone Qualify': .8}.get(kind, 0))  # the last one is through first
        done.append(kind)

    result = run({1: dict(driving=True), 45: dict(session=1), 90: dict(session=2), 92: dict(do=lambda worker: worker.stop())},
                 200, finish=finish)
    assert result.ended < 93 and sorted(done) == ['Lone Qualify', 'Practice', 'Race']
    assert [recording.ticks for recording in result.recordings] == driven(result.world)


def test_a_finished_recording_is_announced_when_its_files_are_whole(run, monkeypatch):
    seen = []

    def finish(folder, laps, track, kind):
        # Everything of the recording is closed by now, the archive too.
        seen.append((kind, [lap['Lap'] for lap in laps], len(ChannelArchive.find(folder)['SessionTick'])))

    real = module.TelemetryWorker.__init__

    def init(self):
        real(self)
        self.recorded.connect(lambda: seen.append('announced'), Qt.DirectConnection)

    monkeypatch.setattr(module.TelemetryWorker, '__init__', init)
    result = run({1: dict(driving=True), 45: dict(session=1), 50: dict(session=2)}, 55, finish=finish)
    ticks = [len(recording.ticks) for recording in result.recordings]
    assert seen.count('announced') == 3 and seen[-1] == 'announced'
    assert sorted(entry for entry in seen if entry != 'announced') == [
        ('Lone Qualify', [], ticks[1]), ('Practice', ['1', '2'], ticks[0]), ('Race', [], ticks[2])]


def test_a_lap_finished_right_before_the_change_is_in_the_summary(run):
    # The sim tells its time a moment later, which the recording does not live to see.
    given = {}
    result = run({1: dict(driving=True), 30.5: dict(session=1)}, 45,
                 finish=lambda folder, laps, track, kind: given.update({kind: laps}))
    with (result.recordings[0].path / 'lap_summary.csv').open(encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    assert [row['Lap'] for row in rows] == ['1', '2'] and rows[-1]['LapTime'] == ''
    assert [{name: lap[name] for name in rows[0]} for lap in given['Practice']] == rows
