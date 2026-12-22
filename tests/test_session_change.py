"""Another track or car loaded while the app is running, on a made-up clock.

The sim runs in the worker's own sleeps: 60 ticks a second into the stand-in
for its memory, and at set times it goes away, comes back or changes."""
import json
from types import SimpleNamespace

import pytest

import gui.worker as module
from telemetry.channel_archive import ChannelArchive
from telemetry.tick_source import BufferRing
from tests.fake_sim import CHANNELS, FakeSim, drive
from tests.test_recording import Connection

RING, HILL, SHORT = ('Ring', 'GP'), ('Hill', 'GP'), ('Ring', 'Short')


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

    def time(self):
        return 1000 + self.now

    def sleep(self, seconds):
        self.now += seconds
        while self.events and self.events[0][0] <= self.now:
            for name, value in self.events.pop(0)[1].items():
                if name == 'do':
                    value(self.worker)
                else:
                    setattr(self, name, value)
        if not self.on:
            self.tick = int(self.now * 60)  # nothing is made up for later
        while self.on and self.tick < self.now * 60:
            self.tick += 1
            self.driven += self.driving
            self.memory.publish(self.tick, self.memory.pack(
                {**drive(self.tick), 'IsOnTrack': self.driving, 'SessionNum': self.session}))
            for connection in Fake.open:
                connection.pending += connection.ring.read_new()
        if self.now >= self.end:
            self.worker.stop()


class Fake(Connection):
    """The connection as the worker sees it, session data as the sim has them."""
    open = []
    world = None
    weekend_info = driver_info = session_info = None

    def __init__(self):
        super().__init__()
        self.ir = SimpleNamespace(startup=lambda: self.world.on)
        self.ring = None
        self.read = 0  # when the session data were read last

    def _cache_session_data(self):
        world = self.world
        self.read = world.now
        self.weekend_info = self.driver_info = self.session_info = None
        if world.on and world.readable:
            self.weekend_info = {'TrackName': world.track[0].lower(), 'TrackDisplayName': world.track[0],
                                 'TrackConfigName': world.track[1]}
            self.driver_info = {'DriverCarIdx': 0, 'Drivers': [{'CarIdx': 0, 'CarScreenName': world.car}]}
            self.session_info = {'Sessions': [{'SessionType': 'Practice'}, {'SessionType': 'Race'}]}

    refresh_session_data = _cache_session_data

    def check_connection(self):
        if self.world.broken:
            raise OSError('planted')
        there = self.world.on and self.world.found
        if self.connected != there or self.weekend_info is None or self.world.now - self.read > 10:
            self._cache_session_data()  # after a break and every ten seconds
        self.connected = there
        return self.connected

    def start_reader(self):
        if self.world.at_start:
            self.world.track, self.world.at_start = self.world.at_start, None
            self._cache_session_data()
        self.ring = BufferRing(self.world.memory.memory)
        Fake.open.append(self)

    def shutdown(self):
        if self in Fake.open:
            Fake.open.remove(self)
        self.connected = False


@pytest.fixture
def run(tmp_path, monkeypatch):
    def play(events, end, at_start=None):
        world = Fake.world = World(events, end)
        world.at_start = at_start
        Fake.open.clear()
        monkeypatch.setattr(module, 'time', world)
        monkeypatch.setattr(module, 'IRacingConnection', Fake)
        monkeypatch.setattr(module, 'RACE_LOGS_DIR', str(tmp_path))
        monkeypatch.setattr(module, 'load_sector_splits', lambda key: maps.append(key))
        monkeypatch.setattr(module.TrackMapper, 'load_from_db', lambda self, key: drawn.append(key))
        monkeypatch.setattr(module.TrackMapper, 'save_to_db', lambda self, key: None)
        monkeypatch.setattr(module, 'get_track_pb', lambda folder, track: {'best_time': track})
        maps, drawn, seen = [], [], []
        worker = world.worker = module.TelemetryWorker()
        worker.fuel_settings = (2.5, True)
        worker.snapshot.connect(lambda snap: seen.append(
            (round(world.now, 1), snap.get('track_name'), (snap.get('track_pb') or {}).get('best_time'))))
        worker.run()
        assert not Fake.open and worker.fuel_settings == (2.5, True)
        assert maps == drawn  # sectors and map are loaded for the same tracks
        folders = []
        for path in sorted(tmp_path.iterdir(), key=lambda path: path.stat().st_ctime_ns):
            meta = json.loads((path / 'session_meta.json').read_text(encoding='utf-8'))
            archive = ChannelArchive.find(path)
            folders.append((meta['track_key'], meta['car_name'],
                            0 if archive is None else len(archive['SessionTick'])))
        return SimpleNamespace(folders=folders, seen=[s for s in seen if s[1]], maps=maps,
                               worker=worker, ended=world.now, driven=world.driven)
    return play


def test_another_track_and_car_before_the_first_lap(run):
    # As it happened: nothing driven, the sim closed for 79 s, then another track and car.
    result = run({5: dict(on=False), 84: dict(on=True, track=HILL, car='B'), 90: dict(driving=True)}, 100)
    (first, car, ticks), (second, other, more) = result.folders
    assert (first, car, ticks) == ('Ring - GP', 'A', 0)
    assert (second, other) == ('Hill - GP', 'B') and more == pytest.approx(600, abs=8)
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
    (first, _, ticks), (second, _, more) = result.folders
    assert (first, ticks, second) == ('Ring - GP', 0, 'Hill - GP')
    assert more == pytest.approx((100 - found) * 60, abs=20)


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
    assert [folder[0] for folder in result.folders] == ['Ring - GP', 'Hill - GP']


def test_two_changes_in_a_row(run):
    result = run({5: dict(on=False), 10: dict(on=True, track=HILL), 20: dict(on=False),
                  30: dict(on=True, track=RING)}, 40)
    assert [folder[0] for folder in result.folders] == ['Ring - GP', 'Hill - GP', 'Ring - GP']


@pytest.mark.parametrize('events', [
    {5: dict(on=False), 9: dict(on=True)},                             # a short break
    {5: dict(on=False), 60: dict(on=True)},                            # a long one, nothing driven
    {5: dict(on=False), 9: dict(on=True, readable=False), 20: dict(readable=True)},
    {35: dict(session=1)},                                             # from practice to the race
    {0.05: dict(readable=False), 35: dict(readable=True)}])            # nothing to read from the start on
def test_the_same_place_goes_on(run, events):
    result = run(events, 80)
    assert [folder[:2] for folder in result.folders] == [('Ring - GP', 'A')]


def test_stopping_while_the_sim_is_away(run):
    assert len(run({5: dict(on=False)}, 20).folders) == 1


def test_a_driven_session_still_ends_when_the_sim_is_gone(run):
    # Laps of 20 s; after five seconds without the sim the files are finished and the worker ends.
    result = run({1: dict(driving=True), 45: dict(on=False)}, 70)
    assert len(result.folders) == 1 and 50 <= result.ended < 52


def test_stopping_while_the_session_before_is_finished(run, monkeypatch):
    monkeypatch.setattr(module, 'generate_lap_analysis', lambda folder: Fake.world.worker.stop())
    result = run({1: dict(driving=True), 45: dict(track=HILL)}, 100)
    assert len(result.folders) == 1 and result.ended < 80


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
