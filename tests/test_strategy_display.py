"""When the worker starts, keeps and drops the strategy display."""
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from engineer.strategy import driver
from gui import worker as module
from gui.worker import TelemetryWorker, _detect_session_type


class Display:
    def __init__(self, engine, session):
        self.engine, self.session, self.closed = engine, session, False

    def take(self, tick):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def worker(monkeypatch, tmp_path):
    monkeypatch.setattr(driver, 'Driver', lambda track, car, numbers, hz, tank, lane: SimpleNamespace(
        numbers=numbers, tank=tank, car=car, lane=lane))
    monkeypatch.setattr(module, 'PIT_LANES', str(tmp_path / 'pit_lanes.json'))
    monkeypatch.setattr(driver, 'LiveDriver', Display)
    obj = TelemetryWorker()
    obj.recorder = SimpleNamespace(listeners=[])
    race(obj)
    return obj


def race(obj, number=2, kind='Race', track='monza full', car='Ferrari 296 GT3', rival='15', **weekend):
    obj._session_type = kind
    obj.conn = SimpleNamespace(
        get=lambda name: number, weekend_info={'TrackName': track, **weekend},
        driver_info={'DriverCarIdx': 0, 'Drivers': [
            {'CarIdx': 0, 'CarNumber': '26', 'CarScreenName': car},
            {'CarIdx': 1, 'CarNumber': rival, 'CarScreenName': car}]})


def test_same_race_keeps_its_display(worker):
    worker._sync_display()
    first = worker._display
    worker._sync_display()
    assert worker._display is first and not first.closed
    assert worker.recorder.listeners == [first.take]


@pytest.mark.parametrize('change', [
    dict(kind='Practice'), dict(number=None), dict(track='langley', TrackType='short oval', TrackLength='0.6 km'), dict(track='nowhere')])
def test_the_display_ends_with_the_race(worker, change):
    worker._sync_display()
    first = worker._display
    race(worker, **change)
    worker._sync_display()
    assert first.closed and worker._display is None
    assert worker.recorder.listeners == []


@pytest.mark.parametrize('change', [dict(track='spa 2024 up'), dict(car='BMW M4 GT3 EVO')])
def test_every_car_and_road_course_has_its_own_display(worker, change):
    worker._sync_display()
    first = worker._display
    race(worker, **change)
    worker._sync_display()
    assert first.closed and worker.recorder.listeners == [worker._display.take]
    engine = worker._display.engine
    assert (engine.lane.track, engine.car) == (change.get('track', 'monza full'), change.get('car', 'Ferrari 296 GT3'))
    worker._sync_display()
    assert worker._display.engine is engine


def test_pit_road_is_looked_for_before_the_race(worker):
    # Where it begins at Silverstone is not in the directory. Whoever drives in shows it.
    race(worker, kind='Practice', track='silverstone 2019 gp')
    worker._sync_display()
    worker._sync_display()
    lane = worker._lane
    assert lane.missing and worker._display is None and worker.recorder.listeners == [lane.take]
    # The type of the session could not be read at first: from now on the display does that.
    race(worker, track='silverstone 2019 gp')
    worker._sync_display()
    assert worker._display.engine.lane is lane and worker.recorder.listeners == [worker._display.take]


def test_only_the_pit_road_of_the_track_that_is_driven_is_looked_for(worker):
    race(worker, kind='Practice', track='silverstone 2019 gp')
    worker._sync_display()
    first = worker._lane
    race(worker, kind='Practice', track='somewhere', TrackLength='4.00 km')
    worker._sync_display()
    assert worker._lane is not first and worker.recorder.listeners == [worker._lane.take]
    race(worker, kind='Practice', track='langley', TrackType='short oval', TrackLength='0.6 km')
    worker._sync_display()
    assert worker._lane is None and worker.recorder.listeners == []
    # After an oval the next road course has its display.
    race(worker)
    worker._sync_display()
    assert worker.recorder.listeners == [worker._display.take]


def test_pit_road_is_looked_for_after_the_race_too(worker):
    race(worker, track='silverstone 2019 gp')
    worker._sync_display()
    first = worker._display
    race(worker, kind='Practice', track='silverstone 2019 gp')
    worker._sync_display()
    assert first.closed and worker._lane is first.engine.lane and worker.recorder.listeners == [worker._lane.take]


def test_a_track_that_could_not_be_read_at_first_gets_its_display_later(worker):
    race(worker, track='somewhere')
    worker._sync_display()
    assert worker._display is None and worker.recorder.listeners == []  # how long is a lap there?
    race(worker, track='somewhere', TrackLength='4.00 km')
    worker._sync_display()
    assert worker._display.engine.lane.length == 4000. and worker.recorder.listeners == [worker._display.take]


def test_a_track_with_a_new_name_keeps_its_display(worker):
    race(worker, track='monza 2030', TrackID=239)  # the directory knows it by its number
    worker._sync_display()
    first = worker._display
    worker._sync_display()
    assert worker._display is first and not first.closed and first.engine.lane.track == 'monza 2030'


def test_nothing_is_looked_for_where_pit_road_is_known(worker):
    race(worker, kind='Practice')
    worker._sync_display()
    assert not worker._lane.missing and worker.recorder.listeners == []


def test_another_race_gets_a_new_display(worker):
    worker._sync_display()
    first = worker._display
    race(worker, number=3)
    worker._sync_display()
    assert first.closed and worker._display is not first
    assert worker.recorder.listeners == [worker._display.take]


def test_a_changed_field_only_refreshes_the_car_numbers(worker):
    # A new display would throw away the sector times of the race so far.
    worker._sync_display()
    first = worker._display
    race(worker, rival='77')
    worker._sync_display()
    assert worker._display is first and not first.closed
    assert first.engine.numbers == {0: '26', 1: '77'}


def test_the_display_knows_what_the_tank_holds(worker):
    size = dict(DriverCarFuelMaxLtr=104.0, DriverCarMaxFuelPct=.2)
    worker._sync_display()
    assert worker._display.engine.tank is None  # not known yet
    worker.conn.driver_info.update(size)
    worker._sync_display()
    assert worker._display.engine.tank == pytest.approx(20.8)
    worker.conn.driver_info = None  # cannot be read for a moment
    worker._sync_display()
    assert worker._display.engine.tank == pytest.approx(20.8)
    race(worker, number=3)
    worker.conn.driver_info.update(size)
    worker._sync_display()  # the next race knows it from the start
    assert worker._display.engine.tank == pytest.approx(20.8)


def test_what_the_engineer_says_is_kept_with_the_recording(worker, tmp_path):
    worker._sync_display()
    assert not hasattr(worker._display, 'log')  # no folder yet
    race(worker, number=3)
    worker._session_dir = str(tmp_path)
    worker._sync_display()
    assert worker._display.log == str(tmp_path / 'engineer_calls.jsonl')
    assert worker.recorder.listeners == [worker._display.take]


def test_unreadable_session_data_changes_nothing(worker):
    worker._sync_display()
    first = worker._display
    worker.conn.weekend_info = worker.conn.driver_info = None
    worker._sync_display()
    assert worker._display is first and not first.closed
    assert first.engine.numbers == {0: '26', 1: '15'}


def test_unreadable_session_list_changes_nothing(worker):
    worker._sync_display()
    first = worker._display
    worker.conn.session_info = None
    worker._session_type = _detect_session_type(worker.conn)
    worker._sync_display()
    assert worker._display is first and not first.closed
    assert worker.recorder.listeners == [first.take]


def test_unreadable_session_list_does_not_hide_a_new_session(worker):
    worker._sync_display()
    first = worker._display
    race(worker, number=3)
    worker.conn.session_info = None
    worker._session_type = _detect_session_type(worker.conn)
    worker._sync_display()
    assert first.closed and worker._display is None


def test_nothing_starts_without_session_data(worker):
    worker.conn.weekend_info = worker.conn.driver_info = worker.conn.session_info = None
    worker._session_type = _detect_session_type(worker.conn)
    worker._sync_display()
    assert worker._display is None and worker.recorder.listeners == []
