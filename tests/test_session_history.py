"""The personal best of a track comes from its own recordings, each read once."""
import json
from datetime import datetime

import pytest

import telemetry.session_history as module
from telemetry.session_history import get_track_pb


@pytest.fixture
def logs(tmp_path, monkeypatch):
    """Recordings by folder name: (track in the metadata, times of the laps)."""
    read = []
    real = module.get_lap_times
    monkeypatch.setattr(module, 'get_lap_times', lambda folder: read.append(folder) or real(folder))

    def write(name, track, *times):
        folder = tmp_path / name
        folder.mkdir(exist_ok=True)
        if track:
            (folder / 'session_meta.json').write_text(json.dumps({'track_name': track}), encoding='utf-8')
        # Without ticks the times come from here, where the first lap has the number 1.
        (folder / 'lap_summary.csv').write_text(
            'Lap,LapTime\n' + ''.join(f'{n},{time}\n' for n, time in enumerate(times, 1)))
        return str(folder)

    def best(track):
        read.clear()
        pb = get_track_pb(str(tmp_path), track)
        return pb and (pb['best_time'], pb['lap_num'], pb['session_dir'], pb['date']), sorted(read)
    return write, best


def test_the_fastest_lap_of_all_sessions_at_the_track(logs):
    write, best = logs
    a = write('2026-01-01_10-00_Ring_Practice', 'Ring', '', 91.5, 90.25, 90.25)
    b = write('2026-01-02_11-30_Ring_Race', None, 92, 90.25)  # an old one, only its name tells the track
    c = write('2026-01-03_10-00_Hill_Race', 'Hill', 60.125)
    d = write('2026-01-04_10-00_Ring_Practice', 'Ring')  # no lap
    # The first of equal ones. Nothing of another track is read.
    assert best('Ring') == ((90.25, 2, a, datetime(2026, 1, 1, 10, 0)), [a, b, d])
    assert best('Hill') == ((60.125, 0, c, datetime(2026, 1, 3, 10, 0)), [c])
    assert best('Lake') == best('') == best(None) == (None, [])
    assert get_track_pb(a + '/nothing', 'Ring') is None


def test_only_what_is_new_or_has_changed_is_read_again(logs):
    write, best = logs
    a = write('2026-01-01_10-00_Ring_Practice', 'Ring', 91)
    b = write('2026-01-02_10-00_Ring_Race', 'Ring', 92)
    assert best('Ring')[1] == [a, b]
    assert best('Ring') == ((91, 0, a, datetime(2026, 1, 1, 10, 0)), [])
    write('2026-01-02_10-00_Ring_Race', 'Ring', 92, 90.5)
    assert best('Ring') == ((90.5, 1, b, datetime(2026, 1, 2, 10, 0)), [b])
    c = write('2026-01-03_10-00_Ring_Race', 'Ring', 89)
    assert best('Ring') == ((89, 0, c, datetime(2026, 1, 3, 10, 0)), [c])
    assert best('Ring')[1] == []
