"""Tests for telemetry.session_compare — the pure data layer behind the
Compare tab. No PySide6 / matplotlib imports here so they stay fast.
"""

import json
import os
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from telemetry.lap_data import get_lap_times, load_with_metadata, resample_lap
from telemetry.mini_sectors import position_times
from telemetry.session_compare import (
    COMPARE_CHANNELS,
    PLACES,
    CompareSession,
    build_sector_comparison,
    load_compare_session,
    sessions_are_compatible,
)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

TICK_HEADER = [
    'Timestamp', 'SessionTime', 'Lap', 'LapDistPct', 'Speed_kmh',
    'Throttle', 'Brake', 'Gear', 'SteeringWheelAngle', 'SteeringWheelTorque',
    'LapDeltaToBestLap', 'LapCurrentLapTime', 'LatAccel', 'LonAccel',
    'SessionFlags', 'OnPitRoad',
]


def _write_tick_csv(path, laps):
    """Write a telemetry_detailed.csv covering `laps` (list of (lap_num,
    lap_time_seconds)). For each lap we synthesize 100 ticks linearly spaced
    over LapDistPct [0, 1]. LapCurrentLapTime grows linearly 0 → lap_time.
    Speed stays at 150 km/h (well above the 5 km/h stationary filter).
    """
    rows = []
    session_time = 0.0
    for lap_num, lap_time in laps:
        n = 100
        for i in range(n):
            pct = i / (n - 1)            # 0.0 → 1.0 exactly
            lclt = pct * lap_time
            rows.append({
                'Timestamp': session_time,
                'SessionTime': session_time,
                'Lap': lap_num,
                'LapDistPct': pct,
                'Speed_kmh': 150.0,
                'Throttle': 0.8,
                'Brake': 0.0,
                'Gear': 4,
                'SteeringWheelAngle': 0.1,
                'SteeringWheelTorque': 5.0,
                'LapDeltaToBestLap': 0.0,
                'LapCurrentLapTime': lclt,
                'LatAccel': 0.0,
                'LonAccel': 0.0,
                'SessionFlags': 4,       # green flag bit
                'OnPitRoad': 'False',
            })
            session_time += lap_time / n

    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(','.join(TICK_HEADER) + '\n')
        for r in rows:
            f.write(','.join(str(r.get(col, '')) for col in TICK_HEADER) + '\n')


def _write_summary_csv(path, lap_times):
    """lap_times: dict of 1-based lap num -> lap_time seconds."""
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write('Lap,LapTime,FuelUsed\n')
        for lap, lt in lap_times.items():
            f.write(f'{lap},{lt},0.5\n')


def _write_meta(path, **kwargs):
    meta = {
        'schema_version': 1,
        'track_key': kwargs.get('track_key'),
        'track_name': kwargs.get('track_name'),
        'track_config_name': None,
        'session_type': kwargs.get('session_type', 'Practice'),
        'session_start_iso': '2026-04-23T14:00:00',
        'car_name': kwargs.get('car_name', 'FormulaVee'),
        'player_car_idx': 0,
    }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(meta, f)


def _build_session_dir(td, folder_name, lap_times_1based, **meta_kwargs):
    """Create a populated session dir under `td`. `lap_times_1based` maps
    1-based (summary) lap numbers to lap times — the same convention the
    data logger writes. Tick data is keyed 0-based automatically."""
    session_dir = os.path.join(td, folder_name)
    os.makedirs(session_dir)
    # tick data uses 0-based lap numbers (continuous_lap)
    tick_laps = [(lap - 1, lt) for lap, lt in lap_times_1based.items()]
    _write_tick_csv(os.path.join(session_dir, 'telemetry_detailed.csv'), tick_laps)
    _write_summary_csv(os.path.join(session_dir, 'lap_summary.csv'),
                       lap_times_1based)
    _write_meta(os.path.join(session_dir, 'session_meta.json'), **meta_kwargs)
    return session_dir


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestLoadCompareSession(unittest.TestCase):
    def test_basic_load(self):
        with tempfile.TemporaryDirectory() as td:
            # 3 laps, 1:30 / 1:29 / 1:31. Practice session (non-Race) drops
            # the first lap as a warmup, leaving laps 1 and 2 (0-based).
            sd = _build_session_dir(
                td, '2026-04-23_14-00_Hockenheim_Practice',
                {1: 90.0, 2: 89.0, 3: 91.0},
                track_key='hockenheim_gp', track_name='Hockenheim')

            s = load_compare_session(sd)
            self.assertIsNotNone(s)
            self.assertEqual(s.track_key, 'hockenheim_gp')
            self.assertEqual(s.track_name, 'Hockenheim')
            self.assertEqual(s.session_type, 'Practice')
            # Non-race fallback drops first lap (0-based lap 0).
            self.assertEqual(s.valid_laps, [1, 2])
            # Best lap is lap 1 (summary lap 2, time 89.0).
            self.assertEqual(s.best_lap, 1)
            # Lap times stored 0-based.
            self.assertAlmostEqual(s.lap_times[1], 89.0)
            self.assertAlmostEqual(s.lap_times[2], 91.0)

    def test_best_lap_is_zero_based_key(self):
        with tempfile.TemporaryDirectory() as td:
            sd = _build_session_dir(
                td, '2026-04-23_14-00_Spa_Practice',
                {1: 120.0, 2: 118.0, 3: 119.0})
            s = load_compare_session(sd)
            self.assertIsNotNone(s.best_lap)
            for laps in (s.valid_laps, s.lap_times, s.clocks, *s.curves.values()):
                self.assertIn(s.best_lap, laps,
                              "best_lap must be a key in laps (off-by-one regression)")

    def test_curves_and_clocks_are_those_of_the_ticks(self):
        with tempfile.TemporaryDirectory() as td:
            sd = _build_session_dir(
                td, '2026-04-23_14-00_Spa_Practice',
                {1: 120.0, 2: 118.0, 3: 119.0})
            s = load_compare_session(sd)
            laps, _, _ = load_with_metadata(os.path.join(sd, 'telemetry_detailed.csv'))
            times = get_lap_times(sd)
            self.assertEqual(sorted(s.clocks), [1, 2])
            self.assertEqual(list(s.curves), [channel for channel, *_ in COMPARE_CHANNELS])
            for lap in s.valid_laps:
                np.testing.assert_array_equal(s.clocks[lap], position_times(laps[lap], times[lap], PLACES))
                for channel, curves in s.curves.items():
                    np.testing.assert_array_equal(curves[lap], resample_lap(laps[lap], channel))

    def test_says_when_there_is_no_csv(self):
        with tempfile.TemporaryDirectory() as td:
            sd = os.path.join(td, 'empty_session')
            os.makedirs(sd)
            with self.assertRaises(FileNotFoundError):
                load_compare_session(sd)


class TestSessionsAreCompatible(unittest.TestCase):
    def _make(self, dirname='/tmp/x', track_key=None, track_name=None):
        return CompareSession(
            session_dir=dirname,
            label='x',
            track_key=track_key,
            track_name=track_name,
            session_type='Practice',
            car_name='FormulaVee',
        )

    def test_compatible_by_track_key(self):
        a = self._make(track_key='hockenheim_gp')
        b = self._make(track_key='hockenheim_gp')
        ok, reason = sessions_are_compatible(a, b)
        self.assertTrue(ok)
        self.assertEqual(reason, '')

    def test_compatible_by_folder_fallback(self):
        a = self._make(dirname='/race_logs/2026-04-23_14-00_Hockenheim_Practice')
        b = self._make(dirname='/race_logs/2026-04-24_09-10_Hockenheim_Race')
        ok, _ = sessions_are_compatible(a, b)
        self.assertTrue(ok)

    def test_incompatible_different_tracks(self):
        a = self._make(track_key='hockenheim_gp', track_name='Hockenheim')
        b = self._make(track_key='spa',           track_name='Spa')
        ok, reason = sessions_are_compatible(a, b)
        self.assertFalse(ok)
        self.assertIn('Verschiedene Strecken', reason)


class TestBuildSectorComparison(unittest.TestCase):
    def _make_session(self, lap_num, sectors):
        return CompareSession(
            session_dir='/tmp/x', label='x',
            track_key=None, track_name=None,
            session_type=None, car_name=None,
            lap_sectors={lap_num: sectors},
        )

    def test_delta_sign(self):
        # 21 sectors, all identical except S1: A = 4.0, B = 4.5 → delta +0.5
        a_secs = [4.0] + [3.0] * 20
        b_secs = [4.5] + [3.0] * 20
        a = self._make_session(0, a_secs)
        b = self._make_session(0, b_secs)
        rows = build_sector_comparison(a, 0, b, 0)
        self.assertEqual(len(rows), 25)                 # 21 mini + 3 main + 1 total
        s1 = rows[0]
        self.assertEqual(s1['sector'], 'S1')
        self.assertAlmostEqual(s1['a_time'], 4.0)
        self.assertAlmostEqual(s1['b_time'], 4.5)
        self.assertAlmostEqual(s1['delta'], 0.5)
        self.assertEqual(s1['faster'], 'A')

        total = rows[-1]
        self.assertEqual(total['sector'], 'Total')
        self.assertAlmostEqual(total['delta'], 0.5)

    def test_handles_missing(self):
        a_secs = [3.0] * 21
        b_secs = [3.0] * 21
        a_secs[13] = None
        a = self._make_session(0, a_secs)
        b = self._make_session(0, b_secs)
        rows = build_sector_comparison(a, 0, b, 0)

        s14 = rows[13]
        self.assertEqual(s14['sector'], 'S14')
        self.assertIsNone(s14['a_time'])
        self.assertIsNone(s14['delta'])
        self.assertIsNone(s14['faster'])

        # Main sector 2 (S8..S14) and the total both lose their A-side sum.
        m2 = next(r for r in rows if r['sector'] == 'M2')
        self.assertIsNone(m2['a_time'])
        self.assertIsNone(m2['delta'])
        total = rows[-1]
        self.assertIsNone(total['a_time'])


if __name__ == '__main__':
    unittest.main()
