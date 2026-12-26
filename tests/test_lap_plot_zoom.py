"""Tests for the zoom behaviour of the lap overlay plot.

These need PySide6 and run on Qt's offscreen platform; they are skipped
when PySide6 is not installed.
"""

import csv
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

try:
    from PySide6.QtWidgets import QApplication
    from gui.lap_plot_widget import (
        LapPlotWidget, MIN_ZOOM_WIDTH, X_FULL, ZONE_LEAD, ZONE_TAIL,
    )
    from telemetry import drive
    HAVE_QT = True
except ImportError:  # pragma: no cover - depends on the environment
    HAVE_QT = False


HEADER = ['SessionTime', 'Lap', 'LapDistPct', 'Speed_kmh', 'Throttle', 'Brake',
          'Gear', 'SteeringWheelAngle', 'SteeringWheelTorque',
          'LapCurrentLapTime', 'LastLapTime']

# Two corners: braking from 20-23 % and 60-62 % of the lap.
CORNERS = ((0.20, 0.23, 0.26), (0.60, 0.62, 0.66))


def _write_session(session_dir, lap_times):
    """Laps of 400 ticks each. Speed is 200 km/h on the straights and dips
    to 80 km/h in the corners; slower laps are slower everywhere."""
    rows = []
    t = 0.0
    previous_time = ''
    for lap, lap_time in enumerate(lap_times):
        n = 400
        for i in range(n):
            pct = 0.001 + 0.998 * i / (n - 1)
            corner = next((c for c in CORNERS if c[0] <= pct < c[2]), None)
            braking = corner is not None and pct < corner[1]
            rows.append({
                'SessionTime': round(t, 3),
                'Lap': lap,
                'LapDistPct': round(pct, 5),
                'Speed_kmh': (80.0 if corner else 200.0) * lap_times[0] / lap_time,
                'Throttle': 0.0 if corner else 1.0,
                'Brake': 0.8 if braking else 0.0,
                'Gear': 2 if corner else 5,
                'SteeringWheelAngle': 1.0 if corner else 0.0,
                'SteeringWheelTorque': 5.0,
                'LapCurrentLapTime': pct * lap_time,
                'LastLapTime': previous_time,
            })
            t += lap_time / n
        previous_time = lap_time
    # A few ticks of the next lap so the last lap's time gets published.
    for i in range(40):
        rows.append({'SessionTime': round(t + i * 0.1, 3), 'Lap': len(lap_times),
                     'LapDistPct': 0.001 + i * 0.001, 'Speed_kmh': 200.0,
                     'Throttle': 1.0, 'Brake': 0.0, 'Gear': 5,
                     'SteeringWheelAngle': 0.0, 'SteeringWheelTorque': 5.0,
                     'LapCurrentLapTime': i * 0.1, 'LastLapTime': previous_time})
    with open(os.path.join(session_dir, 'telemetry_detailed.csv'), 'w',
              encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=HEADER)
        writer.writeheader()
        writer.writerows(rows)


@unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
class TestLapPlotZoom(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        _write_session(cls.tmp.name, [90.0, 88.0, 92.0])
        cls.drive = drive.own(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.widget = LapPlotWidget()
        self.widget.resize(1200, 800)
        self.widget.show_drive(self.drive)

    def tearDown(self):
        self.widget.deleteLater()

    def _ylim(self, channel):
        self.widget.canvas.draw()
        lo, hi = self.widget._axes[channel].get_ylim()
        return min(lo, hi), max(lo, hi)

    def test_best_lap_uses_corrected_lap_times(self):
        self.assertEqual(self.drive.best, 1)
        self.assertEqual(self.drive.times, {0: 90.0, 1: 88.0, 2: 92.0})

    def test_starts_on_the_whole_lap(self):
        self.assertEqual(self.widget.x_range(), X_FULL)

    def test_braking_zones_are_offered(self):
        self.assertEqual(self.widget.zone_count(), 2)
        self.assertEqual(self.widget.zone_combo.count(), 3)

    def test_zone_zoom_frames_the_corner(self):
        self.widget.zoom_to_zone(0)
        x0, x1 = self.widget.x_range()
        self.assertAlmostEqual(x0, 20.0 - ZONE_LEAD, delta=0.3)
        self.assertAlmostEqual(x1, 26.0 + ZONE_TAIL, delta=0.3)
        self.assertEqual(self.widget.zone_combo.currentIndex(), 1)

    def test_y_axes_stretch_to_the_visible_data(self):
        full_lo, full_hi = self._ylim('Speed_kmh')
        # A stretch of straight: every lap is flat there.
        self.widget.set_x_range(40.0, 50.0)
        lo, hi = self._ylim('Speed_kmh')
        self.assertLess(hi - lo, (full_hi - full_lo) * 0.2)
        self.assertLessEqual(lo, 200.0 * 90.0 / 92.0)   # slowest lap fits
        self.assertGreaterEqual(hi, 200.0 * 90.0 / 88.0)  # fastest lap fits

    def test_hidden_laps_do_not_hold_the_axis_open(self):
        self.widget.set_x_range(40.0, 50.0)
        _, hi_all = self._ylim('Speed_kmh')
        self.widget.set_lap_visible(1, False)   # the fastest lap
        _, hi_without = self._ylim('Speed_kmh')
        self.assertLess(hi_without, hi_all)

    def test_delta_is_in_real_seconds(self):
        self.widget.canvas.draw()
        ax = self.widget._axes['_delta']
        by_label = {line.get_label(): data for line, _, data
                    in self.widget._plot_data[ax]}
        slow = next(v for k, v in by_label.items() if k.startswith('R2'))
        # Lap 2 is 4 s slower than the best lap over the whole lap.
        self.assertAlmostEqual(float(slow[-1]), 4.0, delta=0.01)
        self.assertAlmostEqual(float(slow[len(slow) // 2]), 2.0, delta=0.02)

    def test_window_stays_inside_the_lap_and_keeps_its_width(self):
        self.widget.set_x_range(95.0, 115.0)
        x0, x1 = self.widget.x_range()
        self.assertAlmostEqual(x1, X_FULL[1])
        self.assertAlmostEqual(x1 - x0, 20.0)

    def test_zoom_has_a_minimum_width(self):
        self.widget.set_x_range(50.0, 50.0)
        x0, x1 = self.widget.x_range()
        self.assertAlmostEqual(x1 - x0, MIN_ZOOM_WIDTH)

    def test_wheel_zoom_keeps_the_point_under_the_cursor(self):
        self.widget.set_x_range(20.0, 40.0)
        self.widget.zoom_at(25.0, 0.5)
        x0, x1 = self.widget.x_range()
        self.assertAlmostEqual(x1 - x0, 10.0)
        self.assertAlmostEqual((25.0 - x0) / (x1 - x0), 0.25)

    def test_the_wheel_turns_faster_than_pictures_come(self):
        self.widget.canvas.draw()
        ax = self.widget._first_ax
        event = SimpleNamespace(inaxes=ax, x=ax.bbox.x0 + ax.bbox.width / 4, button='up')
        for _ in range(3):
            self.widget._on_scroll(event)
        x0, x1 = self.widget.x_range()
        self.assertAlmostEqual(x1 - x0, 100 * .8 ** 3)
        self.assertAlmostEqual((25.0 - x0) / (x1 - x0), 0.25)
        self.widget.canvas.draw()
        self.assertEqual(ax.get_xlim(), (x0, x1))

    def test_what_is_asked_for_before_the_charts_are_there(self):
        self.widget.set_lap_visible(1, False)   # the fastest lap
        self.widget.set_x_range(40.0, 50.0)
        lo, hi = self._ylim('Speed_kmh')
        self.assertEqual(self.widget._first_ax.get_xlim(), (40.0, 50.0))
        self.assertLess(hi, 200.0 * 90.0 / 88.0)
        self.assertFalse(any(line.get_visible() for line in self.widget._lines_by_lap[1]))

    def test_stepping_through_zones_wraps_around(self):
        self.widget.step_zone(+1)
        self.assertEqual(self.widget.zone_combo.currentIndex(), 1)
        self.widget.step_zone(+1)
        self.assertEqual(self.widget.zone_combo.currentIndex(), 2)
        self.widget.step_zone(+1)
        self.assertEqual(self.widget.zone_combo.currentIndex(), 1)
        self.widget.step_zone(-1)
        self.assertEqual(self.widget.zone_combo.currentIndex(), 2)

    def test_reset_returns_to_the_whole_lap(self):
        self.widget.zoom_to_zone(1)
        self.widget.reset_zoom()
        self.assertEqual(self.widget.x_range(), X_FULL)
        self.assertEqual(self.widget.zone_combo.currentIndex(), 0)


if __name__ == '__main__':
    unittest.main()
