"""One drive, read and worked out for the pages Analyse and Vergleich.

    python -m telemetry.drive

with the job as JSON on stdin: {"folder": ...} for one of the app's own recordings, {"path", "stamp", "laps"} from
garage.detail() for an iRacing file, {"compare": folder} for the page Vergleich. It writes the pickled Drive to stdout,
for the page Vergleich a CompareSession, or why there is none to stderr.

In a process of its own because it takes seconds. A thread would keep the interpreter meanwhile, and the window and the
60 Hz reader would wait with it. The process has to start fast: nothing here may import matplotlib, Qt or irsdk.
"""
import json
import pickle
import sys
from typing import NamedTuple

import numpy as np

from telemetry.ibt_analysis import analysis_data
from telemetry.lap_data import (CHANNELS, drop_fragments, filter_laps, find_best_lap, lap_labels, load_session,
                                resample_lap)
from telemetry.mini_sectors import compute_lap_sectors, compute_theoretical_best, position_times
from telemetry.race_report import Report, measure, report
from telemetry.session_compare import _resolve_session_type, load_compare_session
from telemetry.variance_analysis import (cluster_events_across_laps, detect_brake_points, detect_brake_zones,
                                         detect_steering_events, detect_throttle_releases)

# Positions on the track in %, as many as the curves have points. At 60 Hz a lap has roughly 6000 samples; this
# keeps about one point per metre without making zooming sluggish.
PLACES = np.linspace(0, 100, 4000)


class Drive(NamedTuple):
    laps: list           # the numbers of all laps to show, in the order of driving
    labels: dict         # {lap: its name}
    times: dict          # {lap: seconds}, for some laps too short to show as well
    skipped: dict        # {lap that does not count: why, '' for own recordings}
    best: int | None     # the lap the others are compared with
    zones: list          # its braking zones, see detect_brake_zones()
    curves: dict         # {channel: {lap: (positions in %, values)}}
    delta: dict | None   # {lap: seconds behind the best one at PLACES}, None when that one has no clock
    sectors: dict        # {lap that counts: the times of its mini sectors}
    possible: float | None  # the fastest of them added up
    donors: list         # the lap each of those is from
    fastest: int | None  # the lap that counts with the lowest sum of sectors
    total: float | None  # that sum
    spread: list         # where it was braked, lifted and turned in, see cluster_events_across_laps()
    report: Report | None
    session: str | None = None  # own recordings only


def own(folder):
    """The Drive of one of the app's own recordings."""
    laps, meta, bounds, times = load_session(folder)
    laps = drop_fragments(laps, meta)
    session = _resolve_session_type(folder)
    _, reasons = filter_laps(laps, meta, bounds, session)
    best = find_best_lap({lap: time for lap, time in times.items() if lap in laps})
    if best is None:
        best = min(laps, default=None)
    return work_out(laps, times, dict.fromkeys(reasons, ""), lap_labels(laps, meta), best)._replace(session=session)


def iracing(job):
    """The Drive of an iRacing file."""
    laps, times, skipped = analysis_data(job)
    best = find_best_lap({lap: time for lap, time in times.items() if lap in laps and lap not in skipped})
    return work_out(laps, times, skipped, {lap: f"R{lap}" for lap in laps}, best)


def work_out(laps, times, skipped, labels, best):
    """The Drive of {lap: ticks}."""
    numbers = sorted(laps)
    counted = {lap: ticks for lap, ticks in laps.items() if lap not in skipped}
    sectors = {lap: compute_lap_sectors(ticks, lap_time=times.get(lap)) for lap, ticks in counted.items()}
    possible, donors = compute_theoretical_best(sectors)
    totals = {lap: sum(parts) for lap, parts in sectors.items() if None not in parts}
    fastest = min(totals, key=totals.get, default=None)
    return Drive(
        numbers, labels, times, skipped, best,
        detect_brake_zones(laps[best if best is not None else numbers[0]]) if laps else [],
        {channel: curves(laps, numbers, channel) for channel, *_ in CHANNELS if channel != "LapDeltaToBestLap"},
        behind(laps, numbers, times, best) if best is not None else {},
        sectors, possible, donors, fastest, totals.get(fastest),
        [cluster_events_across_laps({lap: detect(ticks) for lap, ticks in counted.items()})
         for detect in (detect_brake_points, detect_throttle_releases, detect_steering_events)],
        report({lap: measure(ticks, times.get(lap)) for lap, ticks in counted.items()}))


def curves(laps, numbers, channel):
    drawn = {lap: resample_lap(laps[lap], channel, len(PLACES)) for lap in numbers}
    return {lap: curve for lap, curve in drawn.items() if curve[0] is not None}


def behind(laps, numbers, times, best):
    """The delta of a Drive."""
    clock = position_times(laps[best], times.get(best), PLACES)
    if clock is None:
        return None
    result = {}
    for lap in numbers:
        other = position_times(laps[lap], times.get(lap), PLACES)
        if lap != best and other is not None and np.isfinite(other - clock).any():
            result[lap] = other - clock
    return result


def main():
    sys.stderr.reconfigure(encoding="utf-8")
    job = json.load(sys.stdin)
    try:
        if "compare" in job:
            result = load_compare_session(job["compare"])
        else:
            result = own(job["folder"]) if "folder" in job else iracing(job)
    except FileNotFoundError:
        sys.exit("Keine Telemetrie gefunden")
    except Exception as e:
        sys.exit(str(e))
    pickle.dump(result, sys.stdout.buffer, pickle.HIGHEST_PROTOCOL)


if __name__ == "__main__":
    from telemetry import drive  # not this module, __main__: the window could not load a Drive of that one
    drive.main()
