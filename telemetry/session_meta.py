"""Per-session metadata written at session start.

Saved as session_meta.json in the session directory. Needed so that
post-session reanalysis can reload the track outline (via track_key)
and apply session-type-aware filtering without requiring an active
iRacing connection.
"""

import json
import os
import sys
from datetime import datetime

from telemetry.recordings import PRIVATE_FIELDS, is_setting


SCHEMA_VERSION = 3
FILENAME = 'session_meta.json'


def _scalars(section):
    """Plain values of a session section, without anything personal."""
    if not isinstance(section, dict):
        return {}
    return {k: v for k, v in section.items()
            if not isinstance(v, (dict, list)) and k not in PRIVATE_FIELDS}


def _flat_setup(section, path=()):
    """Setup tree as {'Chassis / LeftFront / Camber': '-3.0 deg'}."""
    result = {}
    for key, value in (section or {}).items():
        if isinstance(value, dict):
            result.update(_flat_setup(value, path + (key,)))
        elif is_setting(key) and value is not None:
            result[' / '.join(path + (key,))] = str(value)
    return result


def _splits(section):
    return [float(s['SectorStartPct']) for s in (section or {}).get('Sectors', [])]


def write_session_meta(session_dir, conn, track_key, track_name, session_type):
    """Write session_meta.json to the session directory.

    Best-effort: fields that can't be resolved (missing YAML, disconnect)
    are stored as None but the file is always written.
    """
    wi = di = None
    track_config_name = None
    car_name = None
    player_car_idx = None

    try:
        wi = conn.weekend_info
        if wi:
            track_config_name = wi.get('TrackConfigName')
    except Exception as e:
        print(f"[session_meta] reading weekend_info: {e}", file=sys.stderr)

    try:
        di = conn.driver_info
        if di:
            player_car_idx = di.get('DriverCarIdx')
            drivers = di.get('Drivers') or []
            if player_car_idx is not None and 0 <= player_car_idx < len(drivers):
                car_name = drivers[player_car_idx].get('CarScreenName')
    except Exception as e:
        print(f"[session_meta] reading driver_info: {e}", file=sys.stderr)

    details, setup, splits = {}, {}, []
    try:
        details = {**_scalars(wi), **_scalars((wi or {}).get('WeekendOptions')),
                   **_scalars(di)}
        setup = _flat_setup(getattr(conn, 'car_setup', None))
        splits = _splits(getattr(conn, 'split_time_info', None))
    except Exception as e:
        print(f"[session_meta] reading session details: {e}", file=sys.stderr)

    meta = {
        'schema_version': SCHEMA_VERSION,
        'recording_context': {key: obj[key] for obj, keys in (
            (wi, ('BuildVersion', 'TrackID', 'TrackVersion', 'TrackLength')),
            (di, ('DriverCarVersion', 'DriverSetupName', 'DriverSetupIsModified',
                  'DriverSetupLoadTypeName', 'DriverSetupPassedTech')))
            if isinstance(obj, dict) for key in keys if key in obj},
        'session': details,
        'setup': setup,
        'splits': splits,
        'track_key': track_key,
        'track_name': track_name,
        'track_config_name': track_config_name,
        'session_type': session_type,
        'session_start_iso': datetime.now().isoformat(timespec='seconds'),
        'car_name': car_name,
        'player_car_idx': player_car_idx,
    }

    path = os.path.join(session_dir, FILENAME)
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[session_meta] writing {path}: {e}", file=sys.stderr)


def load_session_meta(session_dir):
    """Load session_meta.json. Returns dict, or None if missing/malformed."""
    path = os.path.join(session_dir, FILENAME)
    if not os.path.exists(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"[session_meta] loading {path}: {e}", file=sys.stderr)
        return None


def capture_setup(folder, conn, previous=None):
    """Append changed live setups with a simulator clock, including practice → race."""
    from telemetry.calibration import digest, settings
    try:
        session = conn.get("SessionNum")
        clock = conn.get("SessionTime")
        values = _flat_setup(conn.car_setup)
        if not values or clock is None or session is None:
            return previous
        key = (int(session), digest(values))
        if key != previous:
            record = dict(session=int(session), time=float(clock), setup=values,
                          id=digest(settings({"setup":values})))
            line = json.dumps(record,ensure_ascii=False,allow_nan=False)
            with open(os.path.join(folder,"setup_history.jsonl"),"a",encoding="utf-8") as f:
                f.write(line+"\n")
        return key
    except Exception as exc:
        print(f"[setup history] {exc}",file=sys.stderr)
        return previous
