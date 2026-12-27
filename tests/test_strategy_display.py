"""When the worker starts, keeps and drops the strategy display."""
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from engineer.strategy import driver
from gui.worker import TelemetryWorker, _detect_session_type


class Display:
    def __init__(self, engine, session):
        self.engine, self.session, self.closed = engine, session, False

    def take(self, tick):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setattr(driver, 'Driver', lambda track, car, numbers, hz, tank=None: SimpleNamespace(numbers=numbers, tank=tank))
    monkeypatch.setattr(driver, 'LiveDriver', Display)
    obj = TelemetryWorker()
    obj.recorder = SimpleNamespace(listeners=[])
    race(obj)
    return obj


def race(obj, number=2, kind='Race', track='monza full', car='Ferrari 296 GT3', rival='15'):
    obj._session_type = kind
    obj.conn = SimpleNamespace(
        get=lambda name: number, weekend_info={'TrackName': track},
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
    dict(track='spa 2024 up'), dict(car='BMW M4 GT3 EVO'), dict(kind='Practice'), dict(number=None)])
def test_display_ends_with_the_supported_race(worker, change):
    worker._sync_display()
    first = worker._display
    race(worker, **change)
    worker._sync_display()
    assert first.closed and worker._display is None
    assert worker.recorder.listeners == []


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
