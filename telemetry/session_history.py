"""Cross-session personal-best tracker.

Walks the race_logs/ directory, reads the lap times of every session at a
track (told by session_meta.json, or else the folder name), and finds the
all-time fastest lap. Used on the Live tab to show "PB Hockenheim: 1:30.12
(vor 5 Tagen)" when you return to a track you've driven before.
"""

import os
import re
from datetime import datetime
from functools import lru_cache

from telemetry.session_meta import load_session_meta
from telemetry.lap_data import get_lap_times


# Folder suffixes for session-type parsing. Ordered longest-first so
# e.g. "_Lone_Qualify" matches before "_Qualify".
_SESSION_SUFFIXES = ('Offline_Testing', 'Lone_Qualify', 'Time_Attack',
                     'Practice', 'Qualify', 'Race')


def _folder_track_name(folder_basename):
    """Extract a track name from '2026-04-20_18-46_<track>_<session_type>'.

    Returns None if parsing fails. Strips known session-type suffixes.
    """
    # Strip the 'YYYY-MM-DD_HH-MM_' prefix (16 chars + underscore).
    m = re.match(r'\d{4}-\d{2}-\d{2}_\d{2}-\d{2}_(.+)', folder_basename)
    if not m:
        return None
    rest = m.group(1)
    for suffix in _SESSION_SUFFIXES:
        if rest.endswith('_' + suffix):
            return rest[:-(len(suffix) + 1)].replace('_', ' ')
    return rest.replace('_', ' ')


def _folder_date(folder_basename):
    """Return datetime parsed from folder name, or None."""
    m = re.match(r'(\d{4}-\d{2}-\d{2}_\d{2}-\d{2})_', folder_basename)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), '%Y-%m-%d_%H-%M')
    except ValueError:
        return None


@lru_cache(maxsize=None)
def _fastest_lap(session_dir, _state):
    """(seconds, lap number) of the fastest lap, None without one. Reading a
    long recording takes seconds, so it is read once in each `_state`."""
    return min(((seconds, lap) for lap, seconds in get_lap_times(session_dir).items()
                if seconds and seconds > 0), default=None)


def _state(session_dir):
    """Changes with every change of the files the lap times are read from."""
    paths = (os.path.join(session_dir, name) for name in ('telemetry_detailed.csv', 'lap_summary.csv'))
    return tuple((stat.st_mtime_ns, stat.st_size) for stat in map(os.stat, filter(os.path.exists, paths)))


def get_track_pb(race_logs_dir, track_name):
    """The fastest lap at this track across all sessions. None if never driven.

    Returns: {
        'best_time': float,           # seconds
        'session_dir': str,           # path of the session
        'date': datetime | None,      # session start time
        'lap_num': int,               # 0-based tick-data lap number
    }
    """
    if not track_name or not os.path.isdir(race_logs_dir):
        return None

    pb = None
    for name in os.listdir(race_logs_dir):
        session_dir = os.path.join(race_logs_dir, name)
        if not os.path.isdir(session_dir):
            continue
        meta = load_session_meta(session_dir) or {}
        if (meta.get('track_name') or _folder_track_name(name)) != track_name:
            continue
        fastest = _fastest_lap(session_dir, _state(session_dir))
        if fastest and (pb is None or fastest[0] < pb['best_time']):
            pb = {
                'best_time': fastest[0],
                'session_dir': session_dir,
                'date': _folder_date(name),
                'lap_num': fastest[1],
            }
    return pb
