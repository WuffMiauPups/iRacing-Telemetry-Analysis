"""Pure data helpers for lap telemetry — shared by the static PNG generator
(`lap_analysis.py`) and the interactive GUI (`gui/lap_plot_widget.py`).

Nothing in this module touches matplotlib or any GUI toolkit.
"""

import os
import csv
import numpy as np
from collections import defaultdict
from operator import itemgetter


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

# The last tick before the start/finish line and the first one after it are this
# close to it (share of a lap); a car moves less than that in one tick.
LINE_PCT = 0.01

# SessionFlags bits, irsdk_Flags. The start lights go to green in races only;
# the green flag is also shown to a car on its qualifying laps.
FLAG_START_GO = 0x80000000
FLAG_CHECKERED = 0x00000001

# What is kept of every tick: the channels to plot, and what mini_sectors,
# variance_analysis and the viewers need besides.
_KEPT = (*(col for col, *_ in CHANNELS), 'LapCurrentLapTime', 'LatAccel', 'LonAccel')
_COLUMNS = {*_KEPT, 'Lap', 'LapDistPct', 'SessionTime', 'SessionFlags', 'OnPitRoad', 'SessionNum', 'SimLap'}
# Without one of these the ticks do not tell the lap times.
_TIMING = {'Lap', 'LapDistPct', 'LastLapTime', 'LapCurrentLapTime'}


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
                                    'session': index into race_bounds,
                                    'sim_lap': the sim's own lap number; None
                                               in recordings without SimLap}
      race_bounds  one [starting lap, finishing lap] per session of the
                   recording; None for a start or a checkered flag not seen.
    """
    with open(csv_path, encoding='utf-8', newline='') as f:
        rows = csv.reader(f)
        return _group_laps(next(rows, []), rows)


def load_session(session_dir):
    """What load_with_metadata() and get_lap_times() tell about a recording,
    with a single reading of its ticks: (laps, lap_meta, race_bounds, lap_times).
    """
    lap_times = {}
    with open(os.path.join(session_dir, 'telemetry_detailed.csv'), encoding='utf-8', newline='') as f:
        rows = csv.reader(f)
        header = next(rows, [])
        timed = _TIMING <= set(header)
        if timed:
            rows = _time_laps(header, rows, lap_times)
        grouped = _group_laps(header, rows)
    return *grouped, lap_times if timed else get_lap_times_from_summary(session_dir)


def _group_laps(header, rows):
    """See load_with_metadata()."""
    laps = defaultdict(list)
    lap_meta = defaultdict(lambda: {
        'on_pit_road': False,
        'start_session_time': None,
        'end_session_time': None,
        'session': None,
        'sim_lap': None,
    })
    race_bounds = []
    last_session = None  # SessionNum and SessionTime of the row before
    last_lap = None
    crossed = False

    names = [name for name in header if name in _COLUMNS]
    if not {'Lap', 'LapDistPct'} <= set(names):
        return {}, {}, []
    wanted = itemgetter(*map(header.index, names))

    for row in rows:
        if len(row) < len(header):  # the last one, if the app was killed
            row = row + [None] * (len(header) - len(row))
        row = dict(zip(names, wanted(row)))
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

        # The number goes up one row late: the first tick past the line
        # still counts to the lap that ended there.
        crossed_before, crossed = crossed, _crosses_line(last_pct, pct)
        if lap != last_lap:
            began_at_line = crossed or crossed_before
            lap_meta[lap]['sim_lap'] = safe_float(row.get('SimLap'))
        last_lap, last_pct = lap, pct

        # In a lap that began elsewhere (pits, grid, reset) that tick would
        # draw a line from the start/finish line to the place it began at.
        if pct < 0 or speed < 5 or (crossed and not began_at_line):
            continue

        values = {col: safe_float(row.get(col)) for col in _KEPT}
        for col in ('Throttle', 'Brake'):
            if values[col] is not None:
                values[col] *= 100.0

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


def _crosses_line(last_pct, pct):
    """Has the car crossed the start/finish line between two ticks?"""
    return last_pct > 1 - LINE_PCT and abs(pct) < LINE_PCT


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


def lap_labels(laps, lap_meta):
    """Name of each lap as shown to the user: 'R' and the sim's lap number, or
    the key itself in recordings without one.

    Pass the laps left by drop_fragments, so that every view gives a lap the
    same name. The sim counts anew in every session; where a number comes back,
    the name says which one of them it is ('R1', 'R1 #2').
    """
    labels, seen = {}, defaultdict(int)
    for lap in sorted(laps):
        number = lap_meta[lap]['sim_lap']
        name = f'R{lap if number is None else number:g}'
        seen[name] += 1
        labels[lap] = name if seen[name] == 1 else f'{name} #{seen[name]}'
    return labels


def lap_channel(lap_data, channel):
    """(positions, values) of one channel on the lap's own ticks."""
    pcts = [p for p, v in lap_data if v.get(channel) is not None]
    vals = [v[channel] for p, v in lap_data if v.get(channel) is not None]
    return pcts, vals


def resample_lap(lap_data, channel, num_points=RESAMPLE_POINTS):
    """Resample a lap's channel data, see `resample`."""
    return resample(*lap_channel(lap_data, channel), num_points)


def resample(pcts, vals, num_points=RESAMPLE_POINTS):
    """Resample one lap's curve to evenly spaced track positions.

    Returns (pct_array, value_array) with num_points entries, or (None, None)
    if there is not enough data.
    """
    if len(pcts) < 10:
        return None, None

    target_pcts = np.linspace(min(pcts), max(pcts), num_points)
    resampled = np.interp(target_pcts, pcts, vals)

    return target_pcts * 100, resampled


def lap_spread(curves):
    """Standard deviation between laps at the same place of the track.

    `curves` holds one (positions, values) per lap, in order of position.
    Returns (positions, deviation) of the line to draw; the deviation is NaN
    where fewer than two laps have data.
    """
    curves = [(np.asarray(p), np.asarray(v)) for p, v in curves]
    # Every tick counts: a car that spins or stops changes its speed within a
    # few centimetres.
    places = []
    for pcts, _ in curves:
        # The line jumps where a lap begins, ends or has two ticks in one
        # place: a point right beside each of these.
        twice = pcts[1:][np.diff(pcts) == 0]
        places += [pcts, np.nextafter(pcts[-1:], np.inf),
                   np.nextafter(np.append(twice, pcts[0]), -np.inf)]
    places = np.unique(np.concatenate(places))

    def spread(places):
        count, total, squares = np.zeros((3, len(places)))
        for pcts, vals in curves:
            here = np.interp(places, pcts, vals, left=np.nan, right=np.nan)
            driven = np.isfinite(here)
            count += driven
            total[driven] += here[driven]
            squares[driven] += here[driven] ** 2
        count[count < 2] = np.nan
        return np.sqrt(np.maximum(squares / count - (total / count) ** 2, 0))

    line = np.array([places, spread(places)])
    tolerance = 1e-4 * np.nanmax(line[1], initial=0)
    # Where the speed of one lap jumps, there is no straight line from this place
    # to the next: at a crash, or from the first tick of a lap, which can be the
    # one past the line at its end. Halve such a way as long as that shows.
    begin, end = line[:, :-1], line[:, 1:]
    for _ in range(8):
        straight = (begin + end) / 2
        middle = np.array([straight[0], spread(straight[0])])
        off = np.abs(middle[1] - straight[1]) > tolerance
        off &= (begin[0] < middle[0]) & (middle[0] < end[0])
        begin, middle, end = begin[:, off], middle[:, off], end[:, off]
        line = np.hstack([line, middle])
        begin, end = np.hstack([begin, middle]), np.hstack([middle, end])
    line = line[:, np.argsort(line[0])]

    # That is far more than a picture can show. Drop every second place as long
    # as the line through its neighbours stays the same.
    for _ in range(6):
        straight = np.interp(line[0, 1:-1:2], *line[:, ::2])
        keep = np.ones(line.shape[1], bool)
        keep[1:-1:2] = ~(np.abs(straight - line[1, 1:-1:2]) <= tolerance)
        line = line[:, keep]
    return line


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
# iRacing publishes LastLapTime up to ~2 s after the S/F crossing. A recording
# that ends sooner than the first value may not have seen the update; a change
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
    attributed to the wrong lap. When the recording ended right after the line,
    before the sim could publish the time, the extrapolated clock is used. Any
    other lap without an official time was not scored and gets none.

    Returns None when the file or the needed columns are missing — callers
    then fall back to `lap_summary.csv`.
    """
    if not os.path.exists(csv_path):
        return None

    lap_times = {}
    with open(csv_path, encoding='utf-8', newline='') as f:
        rows = csv.reader(f)
        header = next(rows, [])
        if not _TIMING <= set(header):
            return None
        for _ in _time_laps(header, rows, lap_times):
            pass
    return lap_times


def _time_laps(header, rows, lap_times):
    """Hand the rows on, and after the last one fill in lap_times. See
    get_lap_times_from_ticks()."""
    per_lap = {}
    last_lap = last_pct = last_now = None  # of the row before
    finished = finished_at = None  # last lap seen to end at the line, and when
    # Column indices: this runs over every session folder for the personal-best
    # scan, so it must stay cheap.
    i_lap, i_pct, i_last, i_clock = map(header.index, ('Lap', 'LapDistPct', 'LastLapTime', 'LapCurrentLapTime'))
    i_time = header.index('SessionTime') if 'SessionTime' in header else None
    width = max(i_lap, i_pct, i_last, i_clock, i_time or 0) + 1
    for n, row in enumerate(rows):
        yield row
        if len(row) < width:
            continue
        lap, pct = safe_float(row[i_lap]), safe_float(row[i_pct])
        if lap is None or pct is None:
            continue
        now = safe_float(row[i_time]) if i_time is not None else None
        if now is None:
            now = n * _LEGACY_TICK_S
        if last_now is not None and now < last_now:
            # A new session: its first tick still has the old lap number.
            last_now, last_pct, finished = now, pct, None
            continue
        if last_lap is not None and _crosses_line(last_pct, pct):
            finished, finished_at = last_lap, now
        last_lap, last_pct, last_now = int(lap), pct, now

        state = per_lap.setdefault(
            last_lap, {'start': now, 'seq': [], 'pre': [], 'shown': None})
        # Every change of LastLapTime within the lap: (seconds, value).
        published = safe_float(row[i_last])
        if published is not None and published <= 0:
            published = None
        if not state['seq'] or state['seq'][-1][1] != published:
            state['seq'].append((now - state['start'], published))
        if pct > 0.5:
            clock = safe_float(row[i_clock])
            if clock is not None:
                state['pre'] = state['pre'][-1:] + [(pct, clock)]
                state['shown'] = published

    if finished is not None and (now - finished_at >= _MIN_TIME_FOR_LAST_LAP_UPDATE_S
                                 or published != per_lap[finished]['shown']):
        finished = None  # the sim had its say

    for lap in sorted(per_lap):
        estimate = _lap_clock_at_line(per_lap[lap]['pre'])
        if estimate is None or estimate <= 0:
            continue  # lap never reached the S/F line, or its clock never ran
        following = per_lap.get(lap + 1)
        official = None
        if following is not None:
            official = _published_lap_time(following['seq'], estimate,
                                           per_lap[lap]['shown'])
        if official is not None:
            lap_times[lap] = round(official, 3)
        elif lap == finished:
            lap_times[lap] = round(estimate, 3)
        # else: the sim reported no valid time for this lap (reset, tow, …).


def _published_lap_time(following_seq, estimate, shown_before):
    """Pick the finished lap's official time out of the LastLapTime changes
    seen during the lap that followed it. None if the sim published none.
    `shown_before` is the LastLapTime the lap itself ended with."""
    def matches(value):
        return (value is not None
                and abs(value - estimate) <= LAP_TIME_MATCH_TOLERANCE_S)

    # Usual case: published a moment after the line, as the first change.
    if len(following_seq) > 1 and following_seq[1][0] <= _MAX_TIME_TO_PUBLISH_S:
        early = following_seq[1][1]
        if matches(early):
            return early

    # Otherwise it may already have been there on the first tick — unless
    # that value is just an earlier lap's time, not yet replaced.
    first = following_seq[0][1]
    if matches(first) and first != shown_before:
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

    Returned keys are 0-based to match the tick-data `Lap` column. Only old
    recordings, whose ticks hold no lap times, are read here; their rows
    are numbered from 1, so we subtract one — that way callers can look up
    times by the same lap number they find in `load_with_metadata()`.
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
