"""The summary and the images of a finished recording come from a process of
their own, and the app asks for the new list when they are there."""
import gc
import json
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from types import SimpleNamespace

import pytest

from telemetry.finish import finish
from telemetry.lap_analysis import generate_lap_analysis
from telemetry.session_summary import generate_session_summary
from telemetry.recorder import SessionRecorder
from telemetry.session_meta import write_session_meta
from telemetry.tick_source import BufferRing
from telemetry.track_map import TrackMapper
from tests.fake_sim import CHANNELS, FakeSim, drive
from tests.test_recording import Connection


@contextmanager
def printed_to(path):
    """What is printed goes to a file, as it does in the app without a console."""
    with path.open('a', encoding='utf-8', buffering=1) as stream, redirect_stdout(stream), redirect_stderr(stream):
        yield


@pytest.fixture
def recording(tmp_path, monkeypatch):
    """Three and a half laps of 20 s: the folder and what the logger knows of the laps."""
    clock = SimpleNamespace(time=lambda: 1000 + n / 60, monotonic=time.monotonic)
    monkeypatch.setattr('telemetry.tick_source.time', clock)  # each tick comes in its time
    folder, sim, conn = tmp_path / '2026-01-01_10-00_Ring_Practice', FakeSim(CHANNELS), Connection()
    folder.mkdir()
    write_session_meta(folder, conn, 'Ring', 'Ring', 'Practice')
    recorder, ring = SessionRecorder(folder, TrackMapper()), BufferRing(sim.memory)
    for n in range(1, 4201):
        sim.publish(n, sim.pack(drive(n)))
        conn.pending += ring.read_new()
        if n % 6 == 0:
            recorder.process(conn)
    recorder.logger.flush_pending_lap()
    laps = recorder.logger.get_lap_data()
    recorder.close()
    return folder, laps


def test_the_files_are_the_same_as_without_the_process(recording, tmp_path):
    folder, laps = recording
    before, log = {path.name for path in folder.iterdir()}, tmp_path / 'desktop.log'
    here = shutil.copytree(folder, tmp_path / 'here' / folder.name)
    with printed_to(log):
        generate_session_summary(here, laps, track_name='Straße der Prüfung', session_type='Practice')
        generate_lap_analysis(here)
        printed = log.read_text(encoding='utf-8')
        finish(folder, laps, 'Straße der Prüfung', 'Practice')
    made = {path.name for path in folder.iterdir()} - before
    assert made == {path.name for path in here.iterdir()} - before and len(made) == 6
    for name in made:
        if name.endswith('.png'):
            assert (folder / name).read_bytes() == (here / name).read_bytes(), name
        else:  # a report starts with the minute it was made in
            there, own = ([line for line in (path / name).read_text(encoding='utf-8').splitlines() if 'Datum' not in line]
                          for path in (here, folder))
            assert there == own and any('Straße der Prüfung' in line for line in own)
    # What the process says stands behind what was there.
    said = log.read_text(encoding='utf-8')
    assert printed and said == printed * 2


def test_the_summary_gets_everything_the_logger_knows_of_the_laps(tmp_path, monkeypatch):
    # The rows hold more than lap_summary.csv. In the process stand-ins take the place of what draws.
    (tmp_path / 'sitecustomize.py').write_text("""import json, sys, types
from pathlib import Path

def summary(folder, laps, **names):
    Path(folder, 'summary.json').write_text(json.dumps([laps, names]))

def analysis(folder):
    Path(folder, 'analysis').touch()

sys.modules['telemetry.session_summary'] = types.SimpleNamespace(generate_session_summary=summary)
sys.modules['telemetry.lap_analysis'] = types.SimpleNamespace(generate_lap_analysis=analysis)
""")
    monkeypatch.setenv('PYTHONPATH', str(tmp_path))
    laps = [{'Lap': '1', 'LapTime': '', 'More': 12.5, 'None yet': None, 'Text': 'weich, für Nässe'},
            {'Lap': '2', 'LapTime': '90.123', 'More': 0.1 + 0.2, 'None yet': 7, 'Text': ''}]
    finish(tmp_path, laps, 'Straße der Prüfung', 'Race')
    assert (tmp_path / 'analysis').exists() and json.loads((tmp_path / 'summary.json').read_text()) == [
        laps, {'track_name': 'Straße der Prüfung', 'session_type': 'Race'}]


def test_without_a_lap_there_is_nothing_to_make(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, 'run', lambda *command, **how: 1 / 0)
    finish(tmp_path, [], 'Ring', 'Race')
    assert not list(tmp_path.iterdir())


def test_a_process_that_fails_says_so(recording, tmp_path):
    log = tmp_path / 'desktop.log'
    with printed_to(log), pytest.raises(subprocess.CalledProcessError):
        print('before')
        finish(tmp_path / 'Nürburgring', recording[1], 'Ring', 'Race')  # is not there
    said = log.read_text(encoding='utf-8')
    assert said.startswith('before') and 'FileNotFoundError' in said and 'Nürburgring' in said


def test_without_any_output_to_go_to(recording):
    folder, laps = recording
    with redirect_stdout(None), redirect_stderr(None):  # as pythonw has it
        finish(folder, laps, 'Ring', 'Practice')
    assert (folder / 'session_summary.txt').exists()


@pytest.mark.parametrize('foreign', [None, 'notes.txt', 'channels/part_00000.npz'])
def test_the_folder_of_a_session_nobody_drove_in(tmp_path, foreign):
    # It goes with what was made in it. If there is anything else, all of it stays.
    folder, sim, conn = tmp_path / 'recording', FakeSim(CHANNELS), Connection()
    folder.mkdir()
    write_session_meta(folder, conn, 'Ring', 'Ring', 'Practice')
    recorder, ring = SessionRecorder(folder, TrackMapper()), BufferRing(sim.memory)
    for n in range(1, 61):
        sim.publish(n, sim.pack({**drive(n), 'IsOnTrack': False}))
        conn.pending += ring.read_new()
    recorder.process(conn)
    recorder.close()
    if foreign:
        (folder / foreign).write_text('own')
    before = sorted(folder.rglob('*'))
    if foreign and foreign.startswith('channels'):
        with pytest.raises(OSError):
            recorder.discard()
    else:
        recorder.discard()
    assert not recorder.driven and sorted(folder.rglob('*')) == (before if foreign else [])
    assert folder.exists() == bool(foreign) and len(before) >= 5


def test_the_process_does_not_get_in_the_way_of_the_sim(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(subprocess, 'run', lambda command, **how: seen.update(how, command=command))
    finish(tmp_path, [{'Lap': '1'}], 'Ring', 'Race')
    assert seen['creationflags'] & subprocess.BELOW_NORMAL_PRIORITY_CLASS and seen['command'][0] == sys.executable


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication
    import app as module
    from gui.garage_tab import GarageTab
    qt = QApplication.instance() or QApplication([])
    calls = []

    class Worker(QObject):
        snapshot, recorded = Signal(dict), Signal()
        fuel_settings = 0.0, None

        def run(self):
            calls.append('run')

        def stop(self):
            calls.append(('stop', window.isVisible()))

    class Garage(GarageTab):
        def __init__(self, logs):
            super().__init__(logs, root=tmp_path, auto=False)

        def start(self):
            calls.append('list')

        def shutdown(self):
            calls.append('garage')
            super().shutdown()

    monkeypatch.setattr(module, 'RACE_LOGS_DIR', str(tmp_path))
    monkeypatch.setattr(module, 'TelemetryWorker', Worker)
    monkeypatch.setattr(module, 'GarageTab', Garage)
    window = module.MainWindow()
    window.show()
    yield window, calls, qt
    window.thread.quit()
    window.thread.wait()


def test_the_list_is_asked_for_when_a_recording_is_finished(window):
    window, calls, qt = window
    qt.processEvents()
    assert 'list' not in calls
    window.worker.recorded.emit()
    qt.processEvents()
    assert calls.count('list') == 1
    window.close()


def test_closing_takes_the_window_away_and_stops_the_worker_first(window):
    window, calls, _ = window
    assert window.isVisible()
    window.close()
    assert not window.isVisible() and window.thread.isFinished()
    assert [call for call in calls if call != 'run'] == [('stop', False), 'garage']


def test_closing_ends_the_reading_of_drives(window, tmp_path):
    from PySide6.QtCore import QProcess
    window, _, _ = window
    compare = window.compare_tab
    readers = window.analyze_tab.reader, compare.side_a.reader, compare.side_b.reader
    for reader in readers:
        reader.read({'folder': str(tmp_path)})
    processes = [reader.process for reader in readers]
    window.close()
    assert [process.state() for process in processes] == [QProcess.NotRunning] * 3


def test_what_the_start_leaves_is_not_looked_through_every_time(monkeypatch):
    import app as module
    before, left_out = gc.get_freeze_count(), []
    monkeypatch.setattr(module, 'QApplication', lambda argv: SimpleNamespace(
        exec=lambda: left_out.append(gc.get_freeze_count())))
    monkeypatch.setattr(module, 'MainWindow', lambda offline: SimpleNamespace(
        show=lambda: None, strategy_tab=SimpleNamespace(engineer=SimpleNamespace(speaker=SimpleNamespace(on=False)))))
    try:
        with pytest.raises(SystemExit):
            module.main()
    finally:
        gc.unfreeze()
    assert left_out[0] > before
