"""Pure data helpers for lap telemetry — shared by the static PNG generator
(`lap_analysis.py`) and the interactive GUI (`gui/lap_plot_widget.py`).

Nothing in this module touches matplotlib or any GUI toolkit.
"""

import os
import csv
import numpy as np
from collections import defaultdict


# Channels to plot (csv_column, display_name, unit, invert_y)
CHANNELS = [
    ('Speed_kmh',           'Speed',         'km/h',  False),
    ('Throttle',            'Gas',           '%',     False),
    ('Brake',               'Bremse',        '%',     False),
    ('Gear',                'Gang',          '',      False),
    ('SteeringWheelAngle',  'Lenkung',       'rad',   False),
    ('SteeringWheelTorque', 'Lenk-Torque',   'Nm',    False),
    ('LapDeltaToBestLap',   'Delta zu Best', 's',     False),
]

# Number of resampled points per lap (0-100% track position)
RESAMPLE_POINTS = 2000

# SessionFlags bits: prefer irsdk.Flags; hard-coded fallback (verified 2026-04).
# The start lights go to green in races only; the green flag is also shown to a
# car on its qualifying laps.
try:
    from irsdk import Flags as _IRFlags
    FLAG_START_GO = _IRFlags.start_go
    FLAG_CHECKERED = _IRFlags.checkered
except Exception:
    FLAG_START_GO = 0x80000000
    FLAG_CHECKERED = 0x00000001


def safe_float(val, default=None):
    if val is None or val == '' or val == 'None':
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def safe_bool(val):
    """Parse True/False/1/0/1.0/0.0 (bool, str, number) → bool or None.

    iRacing's DataLogger serialises booleans with Python's default `True`/
    `False` repr, so csv.DictReader returns those as strings.
    """
    if val is None or val == '':
        return None
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ('true', '1', '1.0'):
        return True
    if s in ('false', '0', '0.0', 'none'):
        return False
    try:
        return float(s) != 0.0
    except ValueError:
        return None


def load_and_group_laps(csv_path):
    """Load telemetry CSV and group rows by lap.

    Returns dict: lap_num -> list of (pct, {channel: value}) sorted by pct.
    Only includes laps where the car was moving and on track.

    For richer analysis needs (filtering, mini-sectors, G-G), use
    `load_with_metadata()` which also returns per-lap pit/flag metadata.
    """
    laps, _, _ = load_with_metadata(csv_path)
    return laps


def load_with_metadata(csv_path):
    """Load + group laps; also return per-lap metadata and race bounds.

    Returns (laps, lap_meta, race_bounds):
      laps         dict lap_num -> list of (pct, values) sorted by pct. Each
                   values dict contains every CHANNELS key plus the extras
                   used by mini_sectors / variance_analysis / viewers:
                   LapCurrentLapTime, LatAccel, LonAccel, SteeringWheelTorque.
      lap_meta     dict lap_num -> {'on_pit_road': bool,
                                    'start_session_time', 'end_session_time',
                                    'session': index into race_bounds}
      race_bounds  one [starting lap, finishing lap] per session of the
                   recording; None for a start or a checkered flag not seen.
    """
    laps = defaultdict(list)
    lap_meta = defaultdict(lambda: {
        'on_pit_road': False,
        'start_session_time': None,
        'end_session_time': None,
        'session': None,
    })
    race_bounds = []
    last_session = None  # SessionNum and SessionTime of the row before

    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            lap = safe_float(row.get('Lap'))
            pct = safe_float(row.get('LapDistPct'))
            speed = safe_float(row.get('Speed_kmh'), 0)
            session_time = safe_float(row.get('SessionTime'))
            flags_raw = safe_float(row.get('SessionFlags'))
            on_pit = safe_bool(row.get('OnPitRoad'))

            if lap is None or pct is None:
                continue
            lap = int(lap)

            # Older recordings have no SessionNum, but SessionTime starts anew
            # with every session.
            session = (row.get('SessionNum'), session_time or 0)
            if (last_session is None or session[0] != last_session[0]
                    or session[1] < last_session[1]):
                bounds = [None, None]
                race_bounds.append(bounds)
                in_starting_lap = False
                last_pct = pct
            last_session = session

            # Race-bound detection uses ALL rows; flags are valid even when
            # the player is stationary (pit box, grid, etc.).
            flags_int = int(flags_raw or 0)
            if bounds[0] is None and flags_int & FLAG_START_GO:
                bounds[:] = [lap, None]
                in_starting_lap = True
            if in_starting_lap:
                # At green the car is near the line, on either side of it and
                # moving or still on the grid. The lap counter may go up once
                # more; the lap it is in half-way round is the first of the race.
                bounds[0] = lap
                in_starting_lap = not last_pct < 0.5 <= pct
            if bounds[1] is None and flags_int & FLAG_CHECKERED:
                bounds[1] = lap
            last_pct = pct

            if pct < 0 or speed < 5:
                continue

            values = {}
            for col, _, _, _ in CHANNELS:
                val = safe_float(row.get(col))
                if col in ('Throttle', 'Brake'):
                    if val is not None:
                        val = val * 100.0
                values[col] = val

            # Extras needed by mini_sectors + variance + G-G scatter that
            # aren't in CHANNELS (SteeringWheelTorque is in CHANNELS now).
            values['LapCurrentLapTime'] = safe_float(row.get('LapCurrentLapTime'))
            values['LatAccel'] = safe_float(row.get('LatAccel'))
            values['LonAccel'] = safe_float(row.get('LonAccel'))

            laps[lap].append((pct, values))

            meta = lap_meta[lap]
            meta['session'] = len(race_bounds) - 1
            if on_pit is True:
                meta['on_pit_road'] = True
            if session_time is not None:
                if meta['start_session_time'] is None or session_time < meta['start_session_time']:
                    meta['start_session_time'] = session_time
                if meta['end_session_time'] is None or session_time > meta['end_session_time']:
                    meta['end_session_time'] = session_time

    for lap_num in laps:
        laps[lap_num].sort(key=lambda x: x[0])

    return dict(laps), dict(lap_meta), race_bounds


def drop_fragments(laps, lap_meta):
    """Remove laps with too little data to analyse, whatever the sample rate."""
    kept = {}
    for lap, ticks in laps.items():
        meta = lap_meta.get(lap, {})
        start, end = meta.get('start_session_time'), meta.get('end_session_time')
        too_short = (start is not None and end is not None
                     and end - start < MIN_LAP_DURATION_S)
        if lap >= 0 and len(ticks) > MIN_LAP_TICKS and not too_short:
            kept[lap] = ticks
    return kept


def filter_laps(laps, lap_meta, race_bounds, session_type, include_all=False):
    """Drop outlap/inlap/start/finish laps based on OnPitRoad + SessionFlags.

    `session_type` is the type the recording began with. A race that follows in
    the same recording is recognised by its start lights. In Practice/Qualifying
    the checkered bit fires for non-finish reasons, so we ignore it there and
    fall back to 'drop first lap only'.

    Returns (filtered_laps_dict, reasons_dict: lap_num -> reason_skipped).
    """
    reasons = {}
    if include_all:
        return dict(laps), reasons

    is_race = (session_type or '').lower().startswith('race')
    first_lap_fallback = min(laps.keys()) if laps else None

    kept = {}
    for lap_num, ticks in laps.items():
        meta = lap_meta[lap_num]
        if meta['on_pit_road']:
            reasons[lap_num] = 'pit (out/in lap)'
            continue

        starting_lap, finishing_lap = race_bounds[meta['session']]
        if starting_lap is not None and lap_num < starting_lap:
            reasons[lap_num] = 'before green flag'
            continue
        if lap_num == starting_lap:
            reasons[lap_num] = 'starting lap (first after green)'
            continue
        in_race = is_race or starting_lap is not None
        if in_race and finishing_lap is not None and lap_num >= finishing_lap:
            reasons[lap_num] = 'finishing lap (spans/after checkered)'
            continue

        # Non-Race fallback: drop only the very first lap (outlap/warmup).
        if not in_race and lap_num == first_lap_fallback:
            reasons[lap_num] = 'first lap of session (no flag data)'
            continue

        kept[lap_num] = ticks

    return kept, reasons


def resample_lap(lap_data, channel, num_points=RESAMPLE_POINTS):
    """Resample a lap's channel data to evenly spaced track positions.

    Returns (pct_array, value_array) with num_points entries, or (None, None)
    if there is not enough data.
    """
    pcts = [p for p, v in lap_data if v.get(channel) is not None]
    vals = [v[channel] for p, v in lap_data if v.get(channel) is not None]

    if len(pcts) < 10:
        return None, None

    target_pcts = np.linspace(min(pcts), max(pcts), num_points)
    resampled = np.interp(target_pcts, pcts, vals)

    return target_pcts * 100, resampled


def find_best_lap(lap_times):
    """Return the lap number with the fastest valid time, or None."""
    best_time = float('inf')
    best_lap = None
    for lap_num, lap_time in lap_times.items():
        if lap_time and 0 < lap_time < best_time:
            best_time = lap_time
            best_lap = lap_num
    return best_lap


# A sim-reported lap time must agree with the tick-level lap clock this
# closely to be attributed to a lap.
LAP_TIME_MATCH_TOLERANCE_S = 0.3
# iRacing publishes LastLapTime up to ~2 s after the S/F crossing. A following
# lap shorter than the first value may not have seen the update yet; a change
# later than the second is something else (e.g. the following lap's own time).
_MIN_TIME_FOR_LAST_LAP_UPDATE_S = 3.0
_MAX_TIME_TO_PUBLISH_S = 4.0
# Recordings without a SessionTime column were sampled at 10 Hz.
_LEGACY_TICK_S = 0.1
# Shorter fragments (pit resets, aborted laps) are not analysed.
MIN_LAP_TICKS = 50
MIN_LAP_DURATION_S = 5.0
# The lap clock is sampled one 60 Hz sim frame ahead of the track position
# (measured: clock-at-line minus official time = 17 ms median over ~300 laps).
_CLOCK_LEAD_S = 1.0 / 60.0
# The last pre-S/F tick must be at least this far round the lap for the
# lap clock to be extrapolated to the line.
_MIN_PCT_FOR_LINE_ESTIMATE = 0.985


def get_lap_times_from_ticks(csv_path):
    """Derive per-lap times from `telemetry_detailed.csv`.

    Keys are the tick-data `Lap` numbers (0-based `continuous_lap`).

    The sim publishes a lap's official time (`LastLapTime`) only after the
    car has crossed the line, so the value belonging to lap k shows up in
    the ticks of lap k+1: usually as the first change shortly after the
    line (replacing the still-stale time of lap k-1), sometimes already on
    the first tick. The value is cross-checked against lap k's own clock
    (`LapCurrentLapTime` extrapolated to the line), so a time is never
    attributed to the wrong lap. When the recording ended before the sim
    published the time, the extrapolated clock is used.

    Returns None when the file or the needed columns are missing — callers
    then fall back to `lap_summary.csv`.
    """
    if not os.path.exists(csv_path):
        return None

    per_lap = {}
    with open(csv_path, 'r', encoding='utf-8', newline='') as f:
        # Plain reader + column indices: this runs over every session folder
        # for the personal-best scan, so it must stay cheap.
        reader = csv.reader(f)
        header = next(reader, None) or []
        try:
            i_lap = header.index('Lap')
            i_pct = header.index('LapDistPct')
            i_last = header.index('LastLapTime')
            i_clock = header.index('LapCurrentLapTime')
        except ValueError:
            return None
        i_time = header.index('SessionTime') if 'SessionTime' in header else None
        width = max(i_lap, i_pct, i_last, i_clock, i_time or 0) + 1
        for row in reader:
            if len(row) < width:
                continue
            lap = safe_float(row[i_lap])
            if lap is None:
                continue
            state = per_lap.setdefault(
                int(lap), {'n': 0, 'start': None, 'age': 0.0, 'seq': [], 'pre': []})
            now = safe_float(row[i_time]) if i_time is not None else None
            if now is None:
                now = state['n'] * _LEGACY_TICK_S
            if state['start'] is None:
                state['start'] = now
            state['age'] = now - state['start']
            # Every change of LastLapTime within the lap: (seconds, value).
            published = safe_float(row[i_last])
            if published is not None and published <= 0:
                published = None
            if not state['seq'] or state['seq'][-1][1] != published:
                state['seq'].append((state['age'], published))
            state['n'] += 1
            pct = safe_float(row[i_pct])
            if pct is not None and pct > 0.5:
                clock = safe_float(row[i_clock])
                if clock is not None:
                    state['pre'] = state['pre'][-1:] + [(pct, clock)]

    lap_times = {}
    for lap in sorted(per_lap):
        estimate = _lap_clock_at_line(per_lap[lap]['pre'])
        if estimate is None or estimate <= 0:
            continue  # lap never reached the S/F line, or its clock never ran
        following = per_lap.get(lap + 1)
        official = None
        if following is not None:
            official = _published_lap_time(following['seq'], estimate,
                                           lap_times.get(lap - 1))
        if official is not None:
            lap_times[lap] = round(official, 3)
        elif following is None or following['age'] < _MIN_TIME_FOR_LAST_LAP_UPDATE_S:
            lap_times[lap] = round(estimate, 3)
        # else: the sim reported no valid time for this lap (reset, tow, …).
    return lap_times


def _published_lap_time(following_seq, estimate, previous_lap_time):
    """Pick the finished lap's official time out of the LastLapTime changes
    seen during the lap that followed it. None if the sim published none."""
    def matches(value):
        return (value is not None
                and abs(value - estimate) <= LAP_TIME_MATCH_TOLERANCE_S)

    # Usual case: published a moment after the line, as the first change.
    if len(following_seq) > 1 and following_seq[1][0] <= _MAX_TIME_TO_PUBLISH_S:
        early = following_seq[1][1]
        if matches(early):
            return early

    # Otherwise it may already have been there on the first tick — unless
    # that value is just the previous lap's time, not yet replaced.
    first = following_seq[0][1]
    is_stale = (first is not None and previous_lap_time is not None
                and round(first, 3) == previous_lap_time)
    if matches(first) and not is_stale:
        return first
    return None


def _lap_clock_at_line(pre_line_ticks):
    """Extrapolate the lap clock to LapDistPct = 1.0 from the last two
    (pct, LapCurrentLapTime) samples before the S/F line."""
    if not pre_line_ticks:
        return None
    pct, clock = pre_line_ticks[-1]
    if pct < _MIN_PCT_FOR_LINE_ESTIMATE:
        return None
    if len(pre_line_ticks) >= 2:
        prev_pct, prev_clock = pre_line_ticks[-2]
        if pct > prev_pct and clock >= prev_clock:
            clock += (1.0 - pct) * (clock - prev_clock) / (pct - prev_pct)
    return clock - _CLOCK_LEAD_S


def get_lap_times(session_dir):
    """Per-lap times for a session, keyed by 0-based tick-data lap number.

    Prefers the tick data (see `get_lap_times_from_ticks`) because older
    `lap_summary.csv` files carry each lap time one row too late. Falls back
    to the summary when the tick data cannot provide times.
    """
    from_ticks = get_lap_times_from_ticks(
        os.path.join(session_dir, 'telemetry_detailed.csv'))
    if from_ticks is not None:
        return from_ticks
    return get_lap_times_from_summary(session_dir)


def get_lap_times_from_summary(session_dir):
    """Read per-lap times from `lap_summary.csv` in the session directory.

    Returned keys are 0-based to match the tick-data `Lap` column
    (`continuous_lap`). `data_logger.py` writes the summary `Lap` as
    `continuous_lap + 1` (1-based for display), so we subtract one here
    — that way callers can look up times by the same lap number they
    find in `load_and_group_laps()` / `load_with_metadata()`.
    """
    lap_times = {}
    summary_path = os.path.join(session_dir, 'lap_summary.csv')
    if not os.path.exists(summary_path):
        return lap_times

    with open(summary_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            lap = safe_float(row.get('Lap'))
            lt = safe_float(row.get('LapTime'))
            if lap is not None and lt is not None and lt > 0:
                lap_times[int(lap) - 1] = lt

    return lap_times
