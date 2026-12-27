"""Pure data layer for the Compare tab.

Loads a session folder (`race_logs/<date>_<track>_<type>/`) into a
`CompareSession` dataclass: curves and clock of every lap that counts, per-lap
times, 21-mini-sector times, best lap, theoretical best. That takes seconds, so
the app has `telemetry.drive` do it. Has no PySide6 / matplotlib imports —
GUI wiring lives in `gui/compare_tab.py` and `gui/compare_plot_widget.py`.

Same-track compatibility is the only hard gate for v1: cross-track overlays
would produce nonsense deltas (different LapDistPct geometry). Car mismatch
is surfaced as a soft warning by the GUI, not blocked here.
"""

import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from telemetry.lap_data import (
    CHANNELS, drop_fragments, filter_laps, lap_labels, load_session,
    resample_lap,
)
from telemetry.mini_sectors import (
    compute_lap_sectors, compute_theoretical_best, position_times,
    N_MINI_SECTORS, MINI_PER_MAIN,
)
from telemetry.session_meta import load_session_meta
from telemetry.session_history import _folder_track_name

# Channels to overlay, in plot order. We deliberately drop
# `LapDeltaToBestLap` because the page has an A-vs-B delta panel of its own.
COMPARE_CHANNELS = [c for c in CHANNELS if c[0] != 'LapDeltaToBestLap']
# Where the clocks of two laps are compared, in % of the lap.
PLACES = np.linspace(0, 100, 2001)


@dataclass
class CompareSession:
    session_dir: str
    label: str
    track_key: Optional[str]
    track_name: Optional[str]
    session_type: Optional[str]
    car_name: Optional[str]
    curves: dict = field(default_factory=dict)              # {channel: {lap_num: what resample_lap() gives}}
    clocks: dict = field(default_factory=dict)              # {lap_num: what position_times() gives at PLACES}
    labels: dict = field(default_factory=dict)              # {lap_num: name to show}
    lap_times: dict = field(default_factory=dict)           # {lap_num: seconds}
    lap_sectors: dict = field(default_factory=dict)         # {lap_num: [21 × float|None]}
    valid_laps: list = field(default_factory=list)          # sorted lap nums, pit/outlap filtered
    best_lap: Optional[int] = None
    best_lap_total: Optional[float] = None
    theoretical_best: Optional[float] = None


def _resolve_session_type(session_dir):
    """session_meta.json first; fall back to parsing the folder name."""
    meta = load_session_meta(session_dir) or {}
    st = meta.get('session_type')
    if st:
        return st
    folder = os.path.basename(os.path.normpath(session_dir))
    for suffix in ('Race', 'Qualify', 'Lone_Qualify', 'Practice',
                   'Offline_Testing', 'Time_Attack'):
        if folder.endswith('_' + suffix):
            return suffix.replace('_', ' ')
    return None


def _derive_label(session_dir, meta):
    folder = os.path.basename(os.path.normpath(session_dir))
    track = (meta or {}).get('track_name') or _folder_track_name(folder) or folder
    stype = (meta or {}).get('session_type') or _resolve_session_type(session_dir) or ''
    # Pull the date from the folder prefix if present (YYYY-MM-DD_HH-MM_...).
    date_part = folder[:16] if len(folder) >= 16 and folder[4] == '-' else ''
    parts = [p for p in (date_part, track, stype) if p]
    return '  '.join(parts) if parts else folder


def load_compare_session(session_dir) -> CompareSession:
    """Load a session directory into a CompareSession. It has no laps if none
    counts.

    Any exception raised by the underlying loaders propagates so the GUI can
    report it to the user instead of silently getting an empty tab:
    FileNotFoundError if there's no telemetry CSV.
    """
    laps, lap_meta, race_bounds, lap_times = load_session(session_dir)

    meta = load_session_meta(session_dir) or {}
    track_key = meta.get('track_key')
    track_name = meta.get('track_name') or _folder_track_name(
        os.path.basename(os.path.normpath(session_dir)))
    session_type = meta.get('session_type') or _resolve_session_type(session_dir)
    car_name = meta.get('car_name')
    label = _derive_label(session_dir, meta)

    # Mirror AnalyzeTab: drop trivially-short laps before applying the
    # pit/green-checkered filter.
    sized = drop_fragments(laps, lap_meta)
    kept, _reasons = filter_laps(sized, lap_meta, race_bounds, session_type)

    lap_sectors = {ln: compute_lap_sectors(kept[ln], lap_time=lap_times.get(ln))
                   for ln in kept}
    tb_total, _donors = compute_theoretical_best(lap_sectors)

    # best_lap = valid lap whose 21 mini-sector times sum to the lowest total
    # (mirrors AnalyzeTab._load_sector_and_variance). Falls back to fastest
    # `lap_times` entry if no lap has a complete sector set.
    best_lap = None
    best_lap_total = None
    for ln, secs in lap_sectors.items():
        if any(s is None for s in secs):
            continue
        total = sum(secs)
        if best_lap_total is None or total < best_lap_total:
            best_lap_total = total
            best_lap = ln
    if best_lap is None:
        # Fallback: fastest recorded lap time among kept laps.
        for ln in kept:
            lt = lap_times.get(ln)
            if lt is None or lt <= 0:
                continue
            if best_lap_total is None or lt < best_lap_total:
                best_lap_total = lt
                best_lap = ln

    valid_laps = sorted(kept.keys())

    return CompareSession(
        session_dir=session_dir,
        label=label,
        track_key=track_key,
        track_name=track_name,
        session_type=session_type,
        car_name=car_name,
        curves={channel: {ln: resample_lap(ticks, channel) for ln, ticks in kept.items()}
                for channel, *_ in COMPARE_CHANNELS},
        clocks={ln: position_times(ticks, lap_times.get(ln), PLACES) for ln, ticks in kept.items()},
        labels=lap_labels(sized, lap_meta),
        lap_times={ln: lap_times.get(ln) for ln in kept},
        lap_sectors=lap_sectors,
        valid_laps=valid_laps,
        best_lap=best_lap,
        best_lap_total=best_lap_total,
        theoretical_best=tb_total,
    )


def sessions_are_compatible(a: CompareSession, b: CompareSession):
    """Return (bool, reason).

    Compatible means "same track". Tries track_key first (from
    session_meta.json, authoritative); falls back to the folder-derived
    track name. If only one side has a track_key, we fall back rather than
    reject — older sessions without the meta file are still usable.
    """
    if a is None or b is None:
        return False, "Session fehlt"

    if a.track_key and b.track_key:
        if a.track_key == b.track_key:
            return True, ""
        return False, (f"Verschiedene Strecken: "
                       f"{a.track_name or a.track_key} vs "
                       f"{b.track_name or b.track_key}")

    # Folder-name fallback.
    a_folder = _folder_track_name(os.path.basename(os.path.normpath(a.session_dir)))
    b_folder = _folder_track_name(os.path.basename(os.path.normpath(b.session_dir)))
    if a_folder and b_folder and a_folder == b_folder:
        return True, ""
    return False, (f"Verschiedene Strecken: "
                   f"{a.track_name or a_folder or '?'} vs "
                   f"{b.track_name or b_folder or '?'}")


def _fmt_time(seconds):
    if seconds is None:
        return '—'
    m = int(seconds // 60)
    s = seconds - m * 60
    return f'{m}:{s:05.2f}'


def build_sector_comparison(a: CompareSession, lap_a: int,
                            b: CompareSession, lap_b: int):
    """Build the sector-delta table rows.

    21 mini-sectors (S1..S21) + 3 main sectors (M1..M3, 7 minis each) +
    1 total. Row schema:
        {'sector': str, 'a_time': float|None, 'b_time': float|None,
         'delta': float|None, 'faster': 'A'|'B'|None}

    Delta is `b - a`: negative means B was faster at that sector.
    """
    a_secs = (a.lap_sectors.get(lap_a) if a else None) or [None] * N_MINI_SECTORS
    b_secs = (b.lap_sectors.get(lap_b) if b else None) or [None] * N_MINI_SECTORS

    rows = []

    def _row(name, at, bt):
        delta = None
        faster = None
        if at is not None and bt is not None:
            delta = bt - at
            if delta < 0:
                faster = 'B'
            elif delta > 0:
                faster = 'A'
        return {'sector': name, 'a_time': at, 'b_time': bt,
                'delta': delta, 'faster': faster}

    # 21 mini-sectors.
    for i in range(N_MINI_SECTORS):
        rows.append(_row(f'S{i+1}', a_secs[i], b_secs[i]))

    # 3 main sectors (7 minis each).
    for m in range(3):
        lo = m * MINI_PER_MAIN
        hi = lo + MINI_PER_MAIN
        a_slice = a_secs[lo:hi]
        b_slice = b_secs[lo:hi]
        at = sum(a_slice) if all(x is not None for x in a_slice) else None
        bt = sum(b_slice) if all(x is not None for x in b_slice) else None
        rows.append(_row(f'M{m+1}', at, bt))

    # Total.
    at = sum(a_secs) if all(x is not None for x in a_secs) else None
    bt = sum(b_secs) if all(x is not None for x in b_secs) else None
    rows.append(_row('Total', at, bt))

    return rows
