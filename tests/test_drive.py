"""The process that reads a drive for the page Analyse and works it out."""
import builtins
import json
import os
import pickle
import subprocess
import sys

import numpy as np
import pytest

from telemetry import drive
from telemetry.garage import detail
from telemetry.lap_data import FLAG_CHECKERED, FLAG_START_GO, get_lap_times, load_session, load_with_metadata
from telemetry.session_compare import CompareSession, load_compare_session
from tests.test_lap_lines import DRIVE, OUT, TWICE, lap, record
from tests.test_own_times import catalogue, recording
from tests.test_own_times import lap as driven

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def python(*args, job=None):
    return subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, input=json.dumps(job).encode())


@pytest.mark.parametrize('read, laps', [(lambda folder: drive.own(folder).laps, 7),
                                        (lambda folder: load_compare_session(folder).valid_laps, 6)])
def test_the_ticks_are_read_only_once(tmp_path, monkeypatch, read, laps):
    folder = record(tmp_path / 'a_Practice', *TWICE)
    opened, real = [], builtins.open
    monkeypatch.setattr(builtins, 'open', lambda path, *a, **more: opened.append(str(path)) or real(path, *a, **more))
    assert len(read(folder)) == laps
    assert sum(path.endswith('.csv') for path in opened) == 1


@pytest.mark.parametrize('leave_out, count, timed', [
    ((), 7, {1: 90, 4: 92, 5: 89}), (['SimLap'], 7, {1: 90, 4: 92, 5: 89}),
    (['LastLapTime'], 7, {}), (['LapCurrentLapTime'], 7, {}), (['LapDistPct'], 0, {})])
def test_one_reading_tells_the_same_as_two(tmp_path, leave_out, count, timed):
    folder = record(tmp_path / 'a_Practice', *TWICE, leave_out=leave_out)
    laps, meta, bounds, times = load_session(folder)
    assert (laps, meta, bounds) == load_with_metadata(folder / 'telemetry_detailed.csv')
    assert len(laps) == count and times == get_lap_times(folder) == timed


def test_a_recording_that_ends_within_a_row(tmp_path):
    folder = record(tmp_path / 'a_Practice', DRIVE)
    path, whole = folder / 'telemetry_detailed.csv', load_session(folder)
    lines = path.read_text().splitlines()
    for values in 1, 8, len(lines[0].split(',')) - 1:
        path.write_text('\n'.join([*lines[:-1], ','.join(lines[-1].split(',')[:values])]))
        laps, _, _, times = load_session(folder)
        assert times == whole[3] and [*laps] == [*whole[0]]
        assert [laps[n][:-1] for n in laps] == [whole[0][n][:len(laps[n]) - 1] for n in laps]


def test_the_flags_are_those_of_the_sim():
    flags = pytest.importorskip('irsdk').Flags  # reading does without it, loading it takes a third of a second
    assert (FLAG_START_GO, FLAG_CHECKERED) == (flags.start_go, flags.checkered)


def test_the_process_loads_nothing_it_does_not_need():
    done = python('-c', 'import sys, telemetry.drive; print({"matplotlib", "irsdk", "PySide6"} & {*sys.modules})')
    assert done.stdout.split() == [b'set()'], done.stderr


def test_the_window_gets_what_the_process_worked_out(tmp_path):
    folder = record(tmp_path / 'a_Practice', *TWICE)
    done = python('-m', 'telemetry.drive', job={'folder': str(folder)})
    result = pickle.loads(done.stdout)
    assert isinstance(result, drive.Drive) and result.session == 'Practice'
    np.testing.assert_equal(result._asdict(), drive.own(folder)._asdict())
    done = python('-m', 'telemetry.drive', job={'compare': str(folder)})
    result = pickle.loads(done.stdout)
    assert isinstance(result, CompareSession) and result.session_type == 'Practice'
    np.testing.assert_equal(vars(result), vars(load_compare_session(str(folder))))
    for job in 'folder', 'compare':
        done = python('-m', 'telemetry.drive', job={job: str(tmp_path)})
        assert done.returncode and done.stderr.strip() == b'Keine Telemetrie gefunden'


def test_the_lap_the_others_are_compared_with(tmp_path, catalogue):
    # One of the app's own: the fastest of all, the first if none has a time. The first lap of a practice does not count.
    result = drive.own(record(tmp_path / 'a_Practice', [lap(80), lap(92), lap(91), lap(90, end=.1)]))
    assert (result.laps, result.best, [*result.sectors], result.fastest) == ([0, 1, 2, 3], 0, [1, 2, 3], 2)
    assert result.skipped == {0: ''} and sorted(result.delta) == [1, 2, 3]
    assert result.total == pytest.approx(91, abs=.05) and result.possible <= result.total
    result = drive.own(record(tmp_path / 'b_Practice', [OUT, lap(91, scored=False), lap(90, end=.2)]))
    assert (result.best, result.times, result.fastest) == (0, {}, None)
    # An iRacing file: only one that counts.
    recording(tmp_path, '2026-12-22 10-00-00', 'Race', [driven(20.4), driven(20., incident=True), driven(20.6)], event=1)
    db = catalogue()
    result = drive.iracing(detail(db, db.execute("SELECT path FROM files WHERE kind='IBT'").fetchone()[0]))
    assert result.best == result.fastest == 2 and 3 in result.skipped and set(result.sectors) == {2, 4}


def test_a_drive_without_a_lap():
    result = drive.work_out({}, {}, {}, {}, None)
    assert not any((result.laps, result.zones, result.delta, result.sectors, result.report, *result.spread))
    assert result.best is result.fastest is result.possible is result.total is None
