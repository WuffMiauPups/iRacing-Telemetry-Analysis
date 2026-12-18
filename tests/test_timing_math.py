"""Tests for the timing maths: interpolated sector times, gap estimation
across the start/finish line, the pace filter, the gap trend, lap times
derived from tick data, and the logger's deferred lap time.

No PySide6 / matplotlib imports, so they stay fast.
"""

import csv
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config
from telemetry.data_logger import DataLogger, LAP_TIME_SETTLE_S
from telemetry.lap_data import (
    get_lap_times,
    get_lap_times_from_ticks,
)
from telemetry.mini_sectors import lap_time_curve
from telemetry.timing import (
    CatchCalculator,
    SectorTracker,
    TimingMonitor,
    _unwrap_est_gap,
)
from telemetry.variance_analysis import detect_brake_zones


class FakeConn:
    """Stand-in for IRacingConnection: values come from a plain dict."""

    def __init__(self, values=None, driver_info=None):
        self.values = dict(values or {})
        self.driver_info = driver_info

    def get(self, key):
        return self.values.get(key)


def _drive(tracker, lap_time, start_pct, duration, step):
    """Feed a car lapping at constant speed; returns the sample times used."""
    t = 0.0
    while t <= duration:
        tracker.update(0, (start_pct + t / lap_time) % 1.0, 0, now=1000.0 + t)
        t += step


# ---------------------------------------------------------------------------
# Sector times
# ---------------------------------------------------------------------------

class TestSectorInterpolation(unittest.TestCase):
    def test_sector_times_independent_of_polling_rate(self):
        # At constant speed the interpolation is exact, whatever the rate.
        for step in (0.1, 1.0, 1.7):
            st = SectorTracker()
            _drive(st, lap_time=90.0, start_pct=0.5, duration=200.0, step=step)
            sectors = st.get_last_lap_sectors(0)
            self.assertEqual(len(sectors), 3, f'step={step}')
            for got, want in zip(sectors, (0.333 * 90, 0.333 * 90, 0.334 * 90)):
                self.assertAlmostEqual(got, want, places=6, msg=f'step={step}')
            self.assertAlmostEqual(sum(sectors), 90.0, places=6)

    def test_partial_first_lap_is_not_reported(self):
        st = SectorTracker()
        # Join at 50 %, drive until just past the first S/F crossing.
        _drive(st, lap_time=90.0, start_pct=0.5, duration=50.0, step=1.0)
        self.assertEqual(st.get_last_lap_sectors(0), [])
        self.assertEqual(st.get_current_sectors(0), [])

    def test_current_sectors_are_indexed_by_sector(self):
        st = SectorTracker()
        # Join at 50 %, cross S/F (t=45), then the first split (t=74.97).
        _drive(st, lap_time=90.0, start_pct=0.5, duration=80.0, step=1.0)
        current = st.get_current_sectors(0)
        self.assertEqual(len(current), 1)
        self.assertAlmostEqual(current[0], 0.333 * 90, places=6)

    def test_teleport_discards_running_lap(self):
        st = SectorTracker()
        _drive(st, lap_time=90.0, start_pct=0.95, duration=20.0, step=1.0)
        # Now in sector 0 with a known start; jump straight into sector 2.
        st.update(0, 0.9, 0, now=1021.0)
        self.assertEqual(st.get_current_sectors(0), [])
        # Crossing S/F afterwards must not publish a lap.
        st.update(0, 0.02, 0, now=1030.0)
        self.assertEqual(st.get_last_lap_sectors(0), [])

    def test_long_pause_discards_running_lap(self):
        st = SectorTracker()
        st.update(0, 0.98, 0, now=0.0)
        st.update(0, 0.01, 0, now=1.0)       # crossed S/F, sector 0 timing
        st.update(0, 0.40, 0, now=1.0 + config.SECTOR_MAX_SAMPLE_GAP_S + 1)
        self.assertEqual(st.get_current_sectors(0), [])

    def test_clock_running_backwards_resets(self):
        st = SectorTracker()
        st.update(0, 0.98, 0, now=500.0)
        st.update(0, 0.01, 0, now=501.0)
        st.update(0, 0.02, 0, now=3.0)       # new session: clock restarted
        st.update(0, 0.40, 0, now=30.0)
        self.assertEqual(st.get_current_sectors(0), [])


# ---------------------------------------------------------------------------
# Gap between two cars
# ---------------------------------------------------------------------------

class TestEstGapUnwrap(unittest.TestCase):
    def test_no_shift_when_both_on_same_lap(self):
        self.assertAlmostEqual(_unwrap_est_gap(2.4, 2.0, 100.0), 2.4)

    def test_other_car_already_across_the_line(self):
        self.assertAlmostEqual(_unwrap_est_gap(1.4 - 99.0, 2.0, 100.0), 2.4)

    def test_player_already_across_the_line(self):
        # Car behind: expected gap is negative.
        self.assertAlmostEqual(_unwrap_est_gap(99.0 - 1.4, -2.0, 100.0), -2.4)

    def test_lapped_car_keeps_whole_laps(self):
        self.assertAlmostEqual(_unwrap_est_gap(2.4, 102.0, 100.0), 102.4)

    def test_missing_lap_time_leaves_value_alone(self):
        self.assertEqual(_unwrap_est_gap(-98.0, 2.0, None), -98.0)


class TestGapAcrossStartFinish(unittest.TestCase):
    DRIVERS = {'Drivers': [{'CarIdx': 0, 'CarClassEstLapTime': 100.0},
                           {'CarIdx': 1, 'CarClassEstLapTime': 100.0}]}

    def _monitor(self, laps, pcts, est):
        conn = FakeConn({
            'CarIdxLap': laps,
            'CarIdxLapDistPct': pcts,
            'CarIdxEstTime': est,
            'CarIdxLastLapTime': [100.0, 100.0],
            'CarIdxBestLapTime': [100.0, 100.0],
        }, driver_info=self.DRIVERS)
        with mock.patch.dict(os.environ, {'IRACING_GAP_MODE': 'hybrid'}):
            return TimingMonitor(conn)

    def test_gap_is_continuous_across_the_line(self):
        # The car ahead is 2.0 s up by track position and 2.4 s by EstTime,
        # before and after it crosses the line. The blend must not change.
        before = self._monitor([5, 5], [0.970, 0.990], [97.0, 99.4])
        after = self._monitor([5, 6], [0.990, 0.010], [99.0, 1.4])
        expected = 0.6 * 2.0 + 0.4 * 2.4
        self.assertAlmostEqual(before._get_gap_to_car(0, 1), expected, places=6)
        self.assertAlmostEqual(after._get_gap_to_car(0, 1), expected, places=6)

    def test_gap_behind_across_the_line(self):
        # Player (idx 1) has crossed; the car behind (idx 0) has not.
        m = self._monitor([5, 6], [0.990, 0.010], [99.0, 1.4])
        self.assertAlmostEqual(m._get_gap_to_car(1, 0), 0.6 * 2.0 + 0.4 * 2.4,
                               places=6)

    def test_filtered_pace_is_the_reference(self):
        # Last lap was a 130 s disaster; the pace estimate still says 100 s.
        m = self._monitor([5, 5], [0.50, 0.52], [0.0, 0.0])
        m.conn.values['CarIdxLastLapTime'] = [130.0, 100.0]
        m.catch_calc.record_lap(0, 4, 100.0)
        self.assertAlmostEqual(m._get_gap_to_car(0, 1), 2.0, places=6)

    def test_catch_behind_reports_gap_without_pace(self):
        conn = FakeConn({
            'PlayerCarIdx': 0,
            'CarIdxPosition': [1, 2],
            'CarIdxLap': [5, 5],
            'CarIdxLapDistPct': [0.52, 0.50],
            'CarIdxLastLapTime': [100.0, 100.0],
            'CarIdxBestLapTime': [100.0, 100.0],
        }, driver_info=self.DRIVERS)
        data = TimingMonitor(conn).get_timing_data()
        # Fresh monitor: the first sample only seeds lap numbers.
        self.assertIsNotNone(data['catch_behind'])
        self.assertAlmostEqual(data['catch_behind']['gap'], 2.0)


# ---------------------------------------------------------------------------
# Pace filter + gap trend
# ---------------------------------------------------------------------------

class TestPaceFilter(unittest.TestCase):
    def test_pit_stop_does_not_move_the_pace(self):
        cc = CatchCalculator(alpha=0.5)
        cc.record_lap(1, 1, 90.0)
        cc.record_lap(1, 2, 130.0)   # in-lap
        cc.record_lap(1, 3, 125.0)   # out-lap
        cc.record_lap(1, 4, 91.0)
        self.assertAlmostEqual(cc.get_pace(1), 90.5)

    def test_lasting_pace_change_is_adopted(self):
        cc = CatchCalculator(alpha=0.5)
        cc.record_lap(1, 1, 90.0)
        for lap in range(2, 2 + config.LAP_FILTER_MAX_REJECTS - 1):
            cc.record_lap(1, lap, 100.0)
            self.assertAlmostEqual(cc.get_pace(1), 90.0)
        cc.record_lap(1, 99, 100.0)  # one too many to be an outlier
        self.assertAlmostEqual(cc.get_pace(1), 100.0)
        cc.record_lap(1, 100, 101.0)
        self.assertAlmostEqual(cc.get_pace(1), 100.5)


class TestGapTrend(unittest.TestCase):
    def _record(self, cc, samples):
        """samples: list of (time, gap). Returns the time of the last one."""
        for t, gap in samples:
            with mock.patch('telemetry.timing.time.time', return_value=t):
                cc.record_gap(0, 1, gap)
        return samples[-1][0]

    def _trend(self, cc, now):
        with mock.patch('telemetry.timing.time.time', return_value=now):
            return cc.get_live_delta_per_second(0, 1)

    def test_recovers_closing_rate_from_noisy_gaps(self):
        cc = CatchCalculator()
        # Closing at 0.1 s/s, sampled at 10 Hz with +/-10 ms noise.
        samples = [(1000 + i * 0.1, 5.0 - 0.1 * (i * 0.1) + (0.01 if i % 2 else -0.01))
                   for i in range(100)]
        now = self._record(cc, samples)
        self.assertAlmostEqual(self._trend(cc, now), 0.1, delta=0.003)

    def test_single_outlier_is_ignored(self):
        cc = CatchCalculator()
        samples = [(1000 + i * 0.1, 5.0 - 0.1 * (i * 0.1)) for i in range(100)]
        t, gap = samples[80]
        samples[80] = (t, gap + 0.25)  # below the spike filter, off the line
        now = self._record(cc, samples)
        self.assertAlmostEqual(self._trend(cc, now), 0.1, delta=0.001)

    def test_growing_gap_is_negative(self):
        cc = CatchCalculator()
        now = self._record(cc, [(1000 + i, 3.0 + 0.05 * i) for i in range(10)])
        self.assertAlmostEqual(self._trend(cc, now), -0.05, delta=1e-6)

    def test_too_short_baseline_gives_no_trend(self):
        cc = CatchCalculator()
        now = self._record(cc, [(1000 + i * 0.1, 5.0 - 0.01 * i) for i in range(5)])
        self.assertIsNone(self._trend(cc, now))

    def test_history_spans_the_time_window_at_10hz(self):
        cc = CatchCalculator()
        now = self._record(cc, [(1000 + i * 0.1, 5.0) for i in range(600)])
        history = cc._gap_history[(0, 1)]
        self.assertGreaterEqual(history[0][0], now - config.GAP_HISTORY_WINDOW_S - 1e-9)
        self.assertGreater(history[-1][0] - history[0][0],
                           config.GAP_HISTORY_WINDOW_S - 1.0)

    def test_zero_trend_is_reported_as_zero(self):
        cc = CatchCalculator()
        now = self._record(cc, [(1000 + i, 4.0) for i in range(10)])
        with mock.patch('telemetry.timing.time.time', return_value=now):
            out = cc.calc_catch_time(4.0, 0, 1, my_pace=90.0, other_pace=90.0)
        self.assertEqual(out['live_delta_per_sec'], 0.0)


# ---------------------------------------------------------------------------
# Lap times from tick data
# ---------------------------------------------------------------------------

TICK_HEADER = ['SessionTime', 'Lap', 'LapDistPct', 'LapCurrentLapTime', 'LastLapTime']


def _lap_rows(lap, lap_time, last_before, last_after, n=100, update_at=15,
              clock_runs=True, end_pct=0.999):
    """One lap of ticks from the line to `end_pct`. LastLapTime switches
    from `last_before` to `last_after` after `update_at` ticks, like the sim
    does."""
    rows = []
    for i in range(n):
        pct = 0.001 + (end_pct - 0.001) * i / (n - 1)
        rows.append({
            'Lap': lap,
            'LapDistPct': round(pct, 5),
            'LapCurrentLapTime': pct * lap_time if clock_runs else 0.0,
            'LastLapTime': last_before if i < update_at else last_after,
        })
    return rows


def _write_ticks(path, rows, header=TICK_HEADER, hz=10):
    with open(path, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=header, extrasaction='ignore')
        writer.writeheader()
        for i, row in enumerate(rows):
            writer.writerow(dict(row, SessionTime=i / hz))


class TestLapTimesFromTicks(unittest.TestCase):
    def test_lap_time_belongs_to_the_lap_before_it_was_published(self):
        rows = (_lap_rows(0, 0.0, None, None, clock_runs=False)   # out-lap
                + _lap_rows(1, 90.0, None, None)
                + _lap_rows(2, 88.0, None, 90.0)
                + _lap_rows(3, 89.0, 90.0, 88.0)
                + _lap_rows(4, 91.0, 88.0, 89.0, n=40, end_pct=0.4))  # unfinished
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'telemetry_detailed.csv')
            _write_ticks(path, rows)
            self.assertEqual(get_lap_times_from_ticks(path),
                             {1: 90.0, 2: 88.0, 3: 89.0})

    def test_60_hz_recording(self):
        # Published 125 ticks (2.1 s) after the line.
        rows = (_lap_rows(0, 90.0, None, None, n=600)
                + _lap_rows(1, 88.0, None, 90.0, n=600, update_at=125)
                + _lap_rows(2, 89.0, 90.0, 88.0, n=300, update_at=125, end_pct=0.4))
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'telemetry_detailed.csv')
            _write_ticks(path, rows, hz=60)
            self.assertEqual(get_lap_times_from_ticks(path), {0: 90.0, 1: 88.0})

    def test_ticks_win_over_a_shifted_summary(self):
        rows = (_lap_rows(0, 90.0, None, None)
                + _lap_rows(1, 88.0, None, 90.0)
                + _lap_rows(2, 89.0, 90.0, 88.0, n=40, end_pct=0.4))
        with tempfile.TemporaryDirectory() as td:
            _write_ticks(os.path.join(td, 'telemetry_detailed.csv'), rows)
            # Old logger: each time written one row too late.
            with open(os.path.join(td, 'lap_summary.csv'), 'w', encoding='utf-8') as f:
                f.write('Lap,LapTime\n1,\n2,90.0\n')
            self.assertEqual(get_lap_times(td), {0: 90.0, 1: 88.0})

    def test_last_lap_estimated_when_recording_ends_at_the_line(self):
        rows = (_lap_rows(0, 90.0, None, None)
                + _lap_rows(1, 88.4, None, 90.0)
                + _lap_rows(2, 89.0, 90.0, 90.0, n=5, end_pct=0.005))  # stopped
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'telemetry_detailed.csv')
            _write_ticks(path, rows)
            times = get_lap_times_from_ticks(path)
            self.assertEqual(times[0], 90.0)
            self.assertAlmostEqual(times[1], 88.4, delta=0.03)

    def test_lap_the_sim_did_not_time_is_left_out(self):
        rows = (_lap_rows(0, 90.0, None, None)
                + _lap_rows(1, 150.0, None, 90.0)       # tow / reset
                + _lap_rows(2, 89.0, 90.0, None, end_pct=0.6))  # sim: no valid time
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'telemetry_detailed.csv')
            _write_ticks(path, rows)
            self.assertEqual(get_lap_times_from_ticks(path), {0: 90.0})

    def test_nearly_equal_consecutive_laps_are_not_swapped(self):
        # 6 ms apart: only the order of publication tells them apart.
        rows = (_lap_rows(0, 84.605, None, None)
                + _lap_rows(1, 84.599, None, 84.605)
                + _lap_rows(2, 85.0, 84.605, 84.599, n=40, end_pct=0.4))
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'telemetry_detailed.csv')
            _write_ticks(path, rows)
            self.assertEqual(get_lap_times_from_ticks(path),
                             {0: 84.605, 1: 84.599})

    def test_time_already_published_on_the_first_tick(self):
        rows = (_lap_rows(0, 90.3, None, None)
                + _lap_rows(1, 90.7, None, 90.3)
                + _lap_rows(2, 90.1, 90.7, 90.7, n=40, end_pct=0.4))
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'telemetry_detailed.csv')
            _write_ticks(path, rows)
            self.assertEqual(get_lap_times_from_ticks(path), {0: 90.3, 1: 90.7})

    def test_invalidated_lap_does_not_inherit_the_previous_time(self):
        # Lap 1 took about as long as lap 0, but the sim invalidated it.
        rows = (_lap_rows(0, 90.0, None, None)
                + _lap_rows(1, 90.1, None, 90.0)
                + _lap_rows(2, 91.0, 90.0, None))
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'telemetry_detailed.csv')
            _write_ticks(path, rows)
            self.assertNotIn(1, get_lap_times_from_ticks(path))

    def test_foreign_time_is_not_attributed(self):
        # LastLapTime never updated during lap 1: it still shows lap -1's time.
        rows = (_lap_rows(0, 90.0, 95.0, 95.0)
                + _lap_rows(1, 88.0, 95.0, 95.0))
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'telemetry_detailed.csv')
            _write_ticks(path, rows)
            self.assertNotIn(0, get_lap_times_from_ticks(path))

    def test_missing_columns_fall_back_to_summary(self):
        with tempfile.TemporaryDirectory() as td:
            _write_ticks(os.path.join(td, 'telemetry_detailed.csv'),
                         _lap_rows(0, 90.0, None, None),
                         header=['SessionTime', 'Lap', 'LapDistPct'])
            with open(os.path.join(td, 'lap_summary.csv'), 'w', encoding='utf-8') as f:
                f.write('Lap,LapTime\n1,90.5\n')
            self.assertIsNone(get_lap_times_from_ticks(
                os.path.join(td, 'telemetry_detailed.csv')))
            self.assertEqual(get_lap_times(td), {0: 90.5})


# ---------------------------------------------------------------------------
# Logger: lap time is written for the lap it belongs to
# ---------------------------------------------------------------------------

class TestLoggerLapTime(unittest.TestCase):
    def _summary(self, session_dir):
        with open(os.path.join(session_dir, 'lap_summary.csv'), encoding='utf-8') as f:
            return {int(r['Lap']): r['LapTime'] for r in csv.DictReader(f)}

    def _run(self, script, hz=10):
        """script: list of (CarIdxLap, CarIdxLastLapTime) per tick."""
        with tempfile.TemporaryDirectory() as td:
            conn = FakeConn({'CarIdxPosition': [3], 'Speed': 50.0, 'FuelLevel': 40.0})
            logger = DataLogger(td)
            try:
                for i, (lap, last) in enumerate(script):
                    conn.values['CarIdxLap'] = [lap]
                    conn.values['CarIdxLastLapTime'] = [last]
                    logger.log_tick(conn, 0, now=1000.0 + i / hz)
            finally:
                logger.close()
            return self._summary(td)

    def test_each_lap_gets_its_own_time(self):
        script = ([(1, -1.0)] * 20
                  + [(2, -1.0)] * 15 + [(2, 91.234)] * 20      # lap 1 published
                  + [(3, 91.234)] * 12 + [(3, 90.5)] * 20)     # lap 2 published
        self.assertEqual(self._run(script), {1: '91.234', 2: '90.5'})

    def test_time_published_on_the_lap_change_tick(self):
        script = [(1, 91.0)] * 20 + [(2, 90.2)] * 20
        self.assertEqual(self._run(script), {1: '90.2'})

    def test_invalid_lap_has_no_time(self):
        script = ([(1, 91.0)] * 20
                  + [(2, 91.0)] * 5 + [(2, -1.0)] * 20)        # sim invalidates
        self.assertEqual(self._run(script), {1: ''})

    def test_unpublished_time_is_not_replaced_by_the_stale_one(self):
        for hz in (10, 60):
            late = int((LAP_TIME_SETTLE_S + 0.5) * hz)
            script = [(1, 91.0)] * 20 + [(2, 91.0)] * late + [(2, 95.0)] * 5
            self.assertEqual(self._run(script, hz), {1: ''})

    def test_60_hz_waits_two_seconds_for_the_time(self):
        script = [(1, 91.0)] * 60 + [(2, 91.0)] * 125 + [(2, 90.4)] * 60
        self.assertEqual(self._run(script, hz=60), {1: '90.4'})

    def test_row_is_written_when_the_session_ends_early(self):
        script = [(1, 91.0)] * 20 + [(2, 91.0)] * 3            # closed at once
        self.assertEqual(self._run(script), {1: ''})


# ---------------------------------------------------------------------------
# Lap clock curve + braking zones (used by the overlay)
# ---------------------------------------------------------------------------

def _clock_ticks(lap_time, n=200, first=0.002, last=0.998, running=True):
    return [(first + (last - first) * i / (n - 1),
             {'LapCurrentLapTime': (first + (last - first) * i / (n - 1)) * lap_time
              if running else 0.0})
            for i in range(n)]


class TestLapTimeCurve(unittest.TestCase):
    def test_anchored_at_both_ends(self):
        pcts, seconds = lap_time_curve(_clock_ticks(90.0), lap_time=90.0)
        self.assertEqual((pcts[0], seconds[0]), (0.0, 0.0))
        self.assertEqual((pcts[-1], seconds[-1]), (1.0, 90.0))
        self.assertEqual(pcts, sorted(set(pcts)))

    def test_clock_that_never_ran_is_unusable(self):
        self.assertEqual(lap_time_curve(_clock_ticks(90.0, running=False)),
                         (None, None))

    def test_previous_laps_clock_at_the_start_is_dropped(self):
        ticks = _clock_ticks(90.0)
        ticks[0] = (ticks[0][0], {'LapCurrentLapTime': 91.3})  # not reset yet
        pcts, seconds = lap_time_curve(ticks, lap_time=90.0)
        self.assertEqual((pcts[0], seconds[0]), (0.0, 0.0))
        self.assertLess(max(seconds), 90.0 + 1e-9)

    def test_end_anchor_never_steps_backwards(self):
        ticks = _clock_ticks(90.0)
        last_pct = ticks[-1][0]
        ticks[-1] = (last_pct, {'LapCurrentLapTime': 90.01})   # a frame ahead
        pcts, seconds = lap_time_curve(ticks, lap_time=90.0)
        self.assertEqual(pcts[-1], 1.0)
        self.assertEqual(seconds[-1], 90.01)

    def test_partial_lap_is_not_anchored_at_the_end(self):
        pcts, _ = lap_time_curve(_clock_ticks(90.0, last=0.4), lap_time=None)
        self.assertEqual(pcts[0], 0.0)
        self.assertLess(pcts[-1], 1.0)


class TestBrakeZones(unittest.TestCase):
    @staticmethod
    def _lap(brake_spans, throttle_back):
        """brake_spans: list of (start, end) pct; throttle_back: list of pct
        where full throttle returns after each span."""
        ticks = []
        for i in range(1000):
            pct = i / 1000
            brake = 80.0 if any(a <= pct < b for a, b in brake_spans) else 0.0
            lifted = any(a <= pct < back
                         for (a, _), back in zip(brake_spans, throttle_back))
            ticks.append((pct, {'Brake': brake, 'Throttle': 0.0 if lifted else 100.0}))
        return ticks

    def test_zone_runs_from_brake_point_to_full_throttle(self):
        zones = detect_brake_zones(self._lap([(0.20, 0.23)], [0.26]))
        self.assertEqual(len(zones), 1)
        self.assertAlmostEqual(zones[0]['start'], 0.20, places=3)
        self.assertAlmostEqual(zones[0]['end'], 0.229, places=3)
        self.assertAlmostEqual(zones[0]['exit'], 0.26, places=3)

    def test_brake_dabs_in_one_corner_are_one_zone(self):
        zones = detect_brake_zones(self._lap([(0.20, 0.22), (0.225, 0.24)], [0.22, 0.27]))
        self.assertEqual(len(zones), 1)
        self.assertAlmostEqual(zones[0]['start'], 0.20, places=3)

    def test_exit_never_runs_into_the_next_zone(self):
        zones = detect_brake_zones(self._lap([(0.20, 0.23), (0.25, 0.28)], [0.40, 0.40]))
        self.assertEqual(len(zones), 2)
        self.assertLessEqual(zones[0]['exit'], zones[1]['start'])

    def test_light_brush_is_not_a_zone(self):
        ticks = [(i / 1000, {'Brake': 5.0 if 200 <= i < 230 else 0.0, 'Throttle': 100.0})
                 for i in range(1000)]
        self.assertEqual(detect_brake_zones(ticks), [])


if __name__ == '__main__':
    unittest.main()
