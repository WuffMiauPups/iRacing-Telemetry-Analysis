"""The shape of a track, driven in the app or taken from iRacing recordings.

    python -m telemetry.track_map <.ibt file> ...

stores a map in track_db/ for the track of each recording, in place of the
one there.
"""

import math
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np

import config
from telemetry.recordings import read_ibt
from telemetry.track_db import get_track_key, load_track, save_track


def close_lap(laps, x, z):
    """Turn a driven lap into a map: evenly spaced (pct, x, y), 0-1, y down.

    laps counts on from the LapDistPct the lap began at, x points east and z
    north. No lap ends exactly where it began. That error is spread over the
    whole way and returned as well, as a share of the track size.
    """
    pct = np.arange(config.TRACK_MAP_POINTS) / config.TRACK_MAP_POINTS
    part = (pct - laps[0]) % 1
    axes, error = [], []
    for way in (x, z):
        error.append(np.interp(laps[0] + 1, laps, way) - way[0])
        axes.append(np.interp(laps[0] + part, laps, way) - part * error[-1])

    # Preserve aspect ratio using the larger dimension
    size = max(np.ptp(axis) for axis in axes)
    x, z = ((axis - (axis.min() + axis.max()) / 2) / size for axis in axes)
    return list(zip(pct.tolist(), (0.5 + x).tolist(), (0.5 - z).tolist())), math.hypot(*error) / size


class TrackMapper:
    """Builds the track shape by integrating speed and course over the first
    full lap outside the pit lane, then maps any car's LapDistPct to screen
    coords.

    That lap may begin anywhere and is complete as soon as the car is back
    where it was one lap before.
    """

    def __init__(self, sample_interval=None):
        self.sample_interval = sample_interval if sample_interval is not None else config.TRACK_SAMPLE_INTERVAL
        self.track_points = deque()  # (laps, world_x, world_z), the last lap at most
        self.mapping_complete = False
        self._normalized_points = []
        self._track_key = None

        # World position state
        self._world_x = 0.0
        self._world_z = 0.0
        self._last_time = None

        # Pre-baked lookup table built after mapping completes / loads
        self._lut = None  # list of (x, y) at TRACK_LUT_BUCKETS evenly spaced pct

    def record_tick(self, lap_dist_pct, speed, course, now=None, on_pit_road=False):
        """Record a position tick during the mapping lap.

        Args:
            lap_dist_pct: 0.0-1.0 position around the track
            speed: Car speed in m/s
            course: Direction the car moves in, clockwise from north, in radians
            now: time of the sample in seconds, defaults to the wall clock
            on_pit_road: whether the car is in the pit lane
        """
        if self.mapping_complete:
            return

        if speed is None or course is None or lap_dist_pct is None:
            return

        if now is None:
            now = time.time()
        dt = now - self._last_time if self._last_time is not None else 0.0
        self._last_time = now
        self._world_x += speed * math.sin(course) * dt
        self._world_z += speed * math.cos(course) * dt

        points = self.track_points
        # Handle wraparound (0.99 -> 0.01)
        step = (lap_dist_pct - points[-1][0] + 0.5) % 1.0 - 0.5 if points else 0.0
        # Start over in the pit lane, after a spin, lost ticks or a jump and
        # when going backwards. The sim repeats a time now and then, dt is 0 then.
        if (on_pit_road or speed < config.TRACK_MIN_SPEED or not 0 <= dt <= 0.5
                or not -self.sample_interval < step <= config.TRACK_MAX_GAP):
            points.clear()
        elif not points:
            points.append((lap_dist_pct, self._world_x, self._world_z))
        elif step >= self.sample_interval:
            points.append((points[-1][0] + step, self._world_x, self._world_z))
            while points[-1][0] - points[1][0] >= 1.0:
                points.popleft()

    def check_coverage(self):
        """How much of a lap has been driven without a break, 0.0-1.0."""
        if not self.track_points:
            return 0.0
        return min(1.0, self.track_points[-1][0] - self.track_points[0][0])

    def try_finish_mapping(self):
        """Try to finish mapping if a full lap has been driven.

        Returns True if mapping is now complete.
        """
        if self.mapping_complete:
            return True

        if self.check_coverage() >= 1.0:
            return self.finish_mapping()
        return False

    def finish_mapping(self):
        """Make the last lap the map if it ends where it began.

        It does not if it began on the road out of the pits, beside the
        track. Then the next try has a later beginning.
        """
        points, error = close_lap(*np.array(self.track_points).T)
        if error <= config.TRACK_MAX_CLOSING_ERROR:
            self._normalized_points = points
            self.mapping_complete = True
            self._build_lut()
        return self.mapping_complete

    def _build_lut(self):
        """Pre-compute a fixed-resolution lookup table for get_position.

        Once mapping is done the layout never changes. We pre-compute
        TRACK_LUT_BUCKETS evenly-spaced positions so per-tick lookups
        become O(1) instead of O(log N) per car. The exact same numerical
        result as the original interpolating get_position() at bucket
        boundaries, with negligible error in between.
        """
        if not self._normalized_points:
            self._lut = None
            return
        n = config.TRACK_LUT_BUCKETS
        lut = []
        for i in range(n):
            pct = i / n
            lut.append(self._interpolate_position(pct))
        self._lut = lut

    def get_track_outline(self):
        """Get normalized track outline as list of (x, y) tuples."""
        return [(x, y) for _, x, y in self._normalized_points]

    def get_position(self, lap_dist_pct):
        """Interpolate a car's position from its LapDistPct.

        Fast path: pre-computed LUT (O(1)). Falls back to interpolation
        if the LUT was not built (e.g. legacy code paths).
        """
        if not self.mapping_complete or not self._normalized_points:
            return None
        if lap_dist_pct is None:
            return None

        pct = lap_dist_pct % 1.0

        if self._lut is not None:
            n = len(self._lut)
            idx = int(pct * n)
            if idx >= n:
                idx = n - 1
            return self._lut[idx]

        return self._interpolate_position(pct)

    def _interpolate_position(self, pct):
        """Original O(log N) interpolation. Used to seed the LUT."""
        points = self._normalized_points
        if not points:
            return None

        # Handle pct outside recorded range (wraparound)
        if pct <= points[0][0] or pct >= points[-1][0]:
            p0_pct, p0_x, p0_y = points[-1]
            p1_pct, p1_x, p1_y = points[0]
            span = (1.0 - p0_pct) + p1_pct
            if span > 0:
                if pct >= p0_pct:
                    t = (pct - p0_pct) / span
                else:
                    t = ((1.0 - p0_pct) + pct) / span
                return (p0_x + t * (p1_x - p0_x), p0_y + t * (p1_y - p0_y))
            return (p0_x, p0_y)

        # Binary search for surrounding points
        lo, hi = 0, len(points) - 1
        while lo < hi - 1:
            mid = (lo + hi) // 2
            if points[mid][0] <= pct:
                lo = mid
            else:
                hi = mid

        p0_pct, p0_x, p0_y = points[lo]
        p1_pct, p1_x, p1_y = points[hi]

        span = p1_pct - p0_pct
        if span > 0:
            t = max(0.0, min(1.0, (pct - p0_pct) / span))
            return (p0_x + t * (p1_x - p0_x), p0_y + t * (p1_y - p0_y))

        return (p0_x, p0_y)

    def load_from_db(self, track_key):
        """Try to load a saved track layout from the database.

        Returns True if loaded successfully (no mapping lap needed).
        """
        if track_key is None:
            return False

        points = load_track(track_key)
        if points is None:
            return False

        self._normalized_points = points
        self.mapping_complete = True
        self._track_key = track_key
        self._build_lut()
        return True

    def save_to_db(self, track_key):
        """Save the current track layout to the database, unless a whole one
        has got there in the meantime."""
        if not self.mapping_complete or not self._normalized_points or load_track(track_key):
            return None

        self._track_key = track_key
        return save_track(track_key, self._normalized_points)

    @property
    def point_count(self):
        return len(self._normalized_points) or len(self.track_points)

    @property
    def coverage_pct(self):
        return int(self.check_coverage() * 100)


def map_recording(path):
    """Track key and map of an iRacing recording: one of its fastest full laps, by GPS."""
    meta, d = read_ibt(Path(path))
    key = get_track_key(meta)
    pct = d['LapDistPct'].astype(float)
    gap = config.TRACK_MAX_GAP
    # Laps driven. A jump back counts as one ahead, so they always match the pct.
    step = (np.diff(pct, prepend=pct[0]) + gap) % 1 - gap
    driven = pct[0] + np.cumsum(step)
    laps = np.maximum.accumulate(driven)
    broken = (step > gap) | (laps - driven > gap)

    end = np.searchsorted(laps, laps + 1)  # where a lap from each sample on is full
    start = np.flatnonzero(end < len(laps))
    end = end[start]
    # Best a lap that never leaves the track. Any other outside the pit lane will do until there is a map.
    limits = [d['OnPitRoad'] | (d['PlayerTrackSurface'] != 3)]
    if not load_track(key):
        limits.append(d['OnPitRoad'])
    for outside in limits:
        breaks = np.cumsum(broken | outside)
        whole = np.flatnonzero(breaks[start] == breaks[end])
        if len(whole):
            break
    else:
        raise ValueError('Keine volle Runde ohne Boxengasse' + (' und Ausritt' if len(limits) == 1 else ''))

    # Both in the same unit of length, on the ellipsoid (WGS84) the sim uses
    lat, lon = np.radians(d['Lat']), np.radians(d['Lon'])
    middle = np.median(lat)
    x = lon * math.cos(middle)
    z = lat * 0.9933056 / (1 - 0.0066944 * math.sin(middle) ** 2)

    # Of the fast ones the lap that ends closest to where it began
    took = (end - start)[whole]
    fast = whole[took <= 1.01 * took.min()]
    start, end = start[fast], end[fast]
    best = np.argmin(np.hypot(x[end] - x[start], z[end] - z[start]))
    lap = slice(start[best], end[best] + 1)
    return key, close_lap(laps[lap], x[lap], z[lap])[0]


def main(paths):
    if not paths:
        print(__doc__.strip().splitlines()[2].strip())
        return 2
    failed = 0
    for path in paths:
        try:
            key, points = map_recording(path)
        except (OSError, ValueError) as e:
            print(f'{path}: {e}')
            failed = 1
        else:
            print(f'{key}: {save_track(key, points)}')
    return failed


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
