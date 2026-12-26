"""The report on a drive: where its corners are, what they cost and what it says about them. All laps are made up."""
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from telemetry.race_report import (Corner, Pass, Report, corner_name, corner_words, costly, measure, report,
                                   steady_words, straight_words)

LENGTH = 4000  # m


# Parts of a lap: from, to (in metres), km/h, throttle and brake in %.
def flat(first, last, speed):
    return [(first, last, speed, 100, 0)]


def lifted(first, last, speed):
    return [(first, last, speed, 50, 0)]


def braked(first, last, speed):
    """On the brakes for the first half of the corner."""
    middle = (first + last) // 2
    return [(first, middle, speed, 0, 80), (middle, last, speed, 0, 0)]


def lap(*parts):
    """Ticks and time of a lap at 60 Hz, at full throttle and 180 km/h but for these parts."""
    speed, gas, brake = np.full(LENGTH + 1, 180.), np.full(LENGTH + 1, 100.), np.zeros(LENGTH + 1)
    for first, last, *values in sum(parts, []):
        for channel, value in zip((speed, gas, brake), values):
            channel[first:last] = value
    clock = np.r_[0, np.cumsum(3.6 / speed[:-1])]
    seconds = np.arange(1, clock[-1] * 60) / 60
    metres = np.interp(seconds, clock, np.arange(LENGTH + 1))
    ticks = [(metre / LENGTH, {"LapCurrentLapTime": second, "Speed_kmh": speed[int(metre)],
                               "Throttle": gas[int(metre)], "Brake": brake[int(metre)]})
             for metre, second in zip(metres, seconds)]
    return ticks, float(clock[-1])


def drive(*laps):
    return report({number: measure(*one) for number, one in enumerate(laps, 1)})


def said(result, corner=0):
    corner = result.corners[corner]
    return corner_words(corner, f"R{corner.lap}")


class Losses(unittest.TestCase):
    def test_a_corner_costs_the_usual_time_against_the_fastest_pass(self):
        # 200 m take 7.2 s at 100 km/h, 7.5 s at 96 and 8 s at 90.
        result = drive(*(lap(braked(1000, 1200, first), braked(3000, 3200, second))
                         for first, second in ((90, 90), (100, 96), (90, 90), (90, 96))))
        self.assertEqual(len(result.corners), 2)
        for corner, loss, fastest in zip(result.corners, (8 - 7.2, 7.75 - 7.5), (2, 2)):
            self.assertAlmostEqual(corner.loss, loss, delta=.02)
            self.assertEqual(corner.lap, fastest)
        self.assertAlmostEqual(result.straights, 0, delta=.02)

    def test_the_three_corners_that_cost_most_are_told_the_worst_first(self):
        places = (500, 1200, 1900, 2600, 3300)
        usual = (98, 80, 95, 60, 90)  # the fastest pass is at 100 km/h everywhere
        laps = [lap(*(braked(a, a + 100, 100 if n == i else v) for i, (a, v) in enumerate(zip(places, usual))))
                for n in range(5)]
        told = costly(drive(*laps))
        self.assertEqual([round(corner.start * LENGTH, -2) for corner in told], [2600, 1200, 3300])
        self.assertEqual([corner.lap for corner in told], [4, 2, 5])

    def test_one_lap_with_a_mistake_changes_nothing(self):
        clean = [lap(braked(1000, 1200, speed)) for speed in (100, 90, 90, 90, 90)]
        mistake = clean[:4] + [lap(braked(1000, 1200, 60))]  # four seconds slower
        for laps in (clean, mistake):
            result = drive(*laps)
            self.assertEqual(result.laps, 5)
            self.assertAlmostEqual(result.corners[0].loss, .8, delta=.02)

    def test_laps_far_off_the_pace_do_not_count(self):
        laps = [lap(braked(1000, 1200, speed)) for speed in (100, 95, 95, 30, 25)]
        result = drive(*laps)
        self.assertEqual(result.laps, 3)
        self.assertAlmostEqual(result.corners[0].usual.speed, 95, delta=.5)
        self.assertIsNone(drive(*laps[1:]))

    def test_there_is_no_report_on_two_laps(self):
        one = lap(braked(1000, 1200, 90))
        self.assertIsNone(report({}))
        self.assertIsNone(drive(one, one))
        self.assertIsNotNone(drive(one, one, one))

    def test_a_lap_without_a_whole_clock_is_left_out(self):
        ticks, seconds = lap(braked(1000, 1200, 90))
        self.assertIsNone(measure(ticks, None))
        self.assertIsNone(measure(ticks + [(1.0, dict(ticks[-1][1], LapCurrentLapTime=seconds))], None))
        self.assertIsNone(measure(ticks[600:], seconds))
        self.assertIsNone(measure([(x, {"LapCurrentLapTime": tick["LapCurrentLapTime"]}) for x, tick in ticks], seconds))
        self.assertAlmostEqual(measure(ticks, seconds).length, LENGTH, delta=5)
        self.assertEqual(drive((ticks, None), *[(ticks, seconds)] * 3).laps, 3)

    def test_time_lost_on_a_straight_is_no_corner(self):
        # In a slipstream 1000 m take 18 s at 200 km/h instead of 20 s.
        result = drive(lap(braked(1000, 1200, 90), flat(2000, 3000, 200)), *[lap(braked(1000, 1200, 90))] * 3)
        self.assertEqual(costly(result), [])
        self.assertAlmostEqual(result.straights, 2, delta=.02)

    def test_a_pass_that_spoils_the_exit_is_not_the_fastest(self):
        quick_in = lap(braked(1000, 1200, 100), flat(1200, 1300, 100))  # 7.2 and 3.6 s
        clean = lap(braked(1000, 1200, 95), flat(1200, 1300, 170))      # 7.6 and 2.1 s
        usual = lap(braked(1000, 1200, 90), flat(1200, 1300, 160))      # 8.0 and 2.3 s
        result = drive(quick_in, clean, usual, usual, usual)
        self.assertEqual(result.corners[0].lap, 2)
        self.assertAlmostEqual(result.corners[0].loss, .55, delta=.03)


class Places(unittest.TestCase):
    def test_a_corner_can_be_taken_without_the_brake(self):
        result = drive(*(lap(lifted(1000, 1200, speed)) for speed in (150, 140, 140)))
        self.assertEqual(len(result.corners), 1)
        self.assertIsNone(result.corners[0].usual.brake)
        self.assertAlmostEqual(result.corners[0].usual.lift, 1000, delta=3)
        self.assertAlmostEqual(result.corners[0].usual.power, 1200, delta=3)

    def test_a_foot_that_wavers_is_no_second_corner(self):
        wavering = [(1200, 1400, 180, 92, 0), (2000, 2300, 180, 92, 0), (3000, 3015, 180, 0, 0)]
        result = drive(*[lap([(1000, 1190, 90, 0, 60), (1190, 1200, 90, 96, 0)], wavering)] * 3)
        self.assertEqual(len(result.corners), 1)
        self.assertAlmostEqual(result.corners[0].usual.power, 1190, delta=3)

    def test_neighbours_share_no_time(self):
        result = drive(*[lap(braked(1000, 1200, 90), braked(1240, 1400, 90))] * 3)
        first, second = result.corners
        self.assertLessEqual(first.end, second.start)

    def test_full_throttle_between_two_close_corners(self):
        usual = lap(braked(1000, 1200, 90), braked(1260, 1400, 90))
        early = lap(braked(1000, 1150, 90), braked(1212, 1400, 90))  # they are off it again while the fastest is not on it yet
        late = lap(braked(1000, 1225, 120), braked(1260, 1400, 90))
        never = lap(braked(1000, 1260, 120), braked(1260, 1400, 90))
        first, second = drive(*[usual] * 5, *[early] * 3, late).corners
        self.assertAlmostEqual(second.start * LENGTH, 1212, delta=2)
        self.assertAlmostEqual(first.fastest.power, 1225, delta=2)
        result = drive(*[usual] * 5, *[early] * 3, never)
        self.assertIsNone(result.corners[0].fastest.power)
        self.assertEqual(said(result), "In R9 warst du hier am schnellsten: Mindesttempo 120 statt 90 km/h. Bremspunkt wie sonst.")

    def test_of_two_times_on_the_brakes_the_harder_one_counts(self):
        def chicane(dab, hard, speed):
            return lap([(1000, 1000 + dab, 120, 0, 20), (1000 + dab, hard, 120, 0, 0), (hard, 1220, 80, 0, 90),
                        (1220, 1300, speed, 0, 0)])
        result = drive(chicane(40, 1160, 90), chicane(40, 1150, 80), chicane(0, 1150, 80), chicane(40, 1150, 80))
        self.assertAlmostEqual(result.corners[0].usual.brake, 1150, delta=2)
        self.assertAlmostEqual(result.corners[0].fastest.brake, 1160, delta=2)

    def test_a_corner_across_the_line_has_no_beginning_or_no_end(self):
        result = drive(*(lap(braked(0, 100, speed), braked(3900, LENGTH + 1, speed)) for speed in (100, 90, 90)))
        first, last = result.corners
        self.assertEqual((first.usual.lift, first.usual.brake, first.spread), (0, 0, None))
        self.assertIsNone(last.usual.power)
        self.assertEqual(said(result), "In R1 warst du hier am schnellsten: Mindesttempo 100 statt 90 km/h. Vollgas wie sonst.")
        self.assertEqual(said(result, 1),
                         "In R1 warst du hier am schnellsten: Mindesttempo 100 statt 90 km/h. Bremspunkt wie sonst.")

    def test_always_or_hardly_ever_at_full_throttle_there_are_no_corners(self):
        for one in (lap(), lap(lifted(0, LENGTH + 1, 150)), lap(lifted(100, 2600, 150), braked(3000, 3200, 90))):
            result = drive(one, one, one)
            self.assertEqual((result.laps, result.corners), (3, []))
            self.assertAlmostEqual(result.typical, one[1])


class Words(unittest.TestCase):
    def test_what_the_fastest_pass_did_differently(self):
        usual = lap(braked(1000, 1200, 90))
        better = lap([(1020, 1100, 100, 0, 80), (1100, 1190, 100, 0, 0)])
        result = drive(usual, better, usual, usual)
        fastest, normal = result.corners[0].fastest, result.corners[0].usual
        self.assertAlmostEqual(fastest.brake - normal.brake, 20, delta=1)
        self.assertAlmostEqual(fastest.power - normal.power, -10, delta=1)
        self.assertRegex(said(result), "^In R2 warst du hier am schnellsten: (19|20|21) m später gebremst, "
                                       "Mindesttempo 100 statt 90 km/h und (9|10|11) m früher wieder Vollgas[.]$")

    def test_each_way_to_take_a_corner(self):
        usual = Pass(1000, 1000, 90, 1200)
        light = Pass(1000, None, 150, 1200)
        for fastest, normal, gained, words in (
                (Pass(1000, 1000, 91.1, 1200), usual, (.1, .1),
                 ": Mindesttempo 91 statt 90 km/h. Bremspunkt und Vollgas wie sonst."),
                (Pass(1000, 1003, 100.4, 1204), usual, (.1, .1),
                 ": Mindesttempo 100 statt 90 km/h. Bremspunkt und Vollgas wie sonst."),
                (Pass(985, 985, 100, 1200), usual, (.1, .1),
                 ": 15 m früher gebremst und Mindesttempo 100 statt 90 km/h. Vollgas wie sonst."),
                (Pass(1000, None, 120, 1200), usual, (.1, .1),
                 ": nur gelupft statt gebremst und Mindesttempo 120 statt 90 km/h. Vollgas wie sonst."),
                (Pass(None, None, 180, None), usual, (.1, .1),
                 ": ohne vom Gas zu gehen und Mindesttempo 180 statt 90 km/h."),
                (Pass(None, None, 180, None), light, (.1, .1),
                 ": ohne vom Gas zu gehen und Mindesttempo 180 statt 150 km/h."),
                # It began before the line, or did not end before the next corner.
                (Pass(0, 0, 100, None), Pass(0, 4, 90, 100), (.1, .1), ": Mindesttempo 100 statt 90 km/h."),
                (Pass(1010, None, 150, 1190), light, (.1, .1),
                 ": 10 m später gelupft und 10 m früher wieder Vollgas. Mindesttempo wie sonst."),
                (Pass(1000, 1010, 155, 1200), light, (.1, .1),
                 ": gebremst statt nur gelupft und Mindesttempo 155 statt 150 km/h. Vollgas wie sonst."),
                # Nothing of this explains the time: it says where it was gained.
                (Pass(1000, 1000, 90, 1200), usual, (.09, .01),
                 ", vor allem am Eingang. Bremspunkt, Mindesttempo und Vollgas wie sonst."),
                (Pass(1000, 1000, 86, 1200), usual, (.01, .09),
                 ", vor allem am Ausgang: Mindesttempo 86 statt 90 km/h. Bremspunkt und Vollgas wie sonst."),
                (Pass(990, 990, 90, 1210), usual, (.05, .05),
                 ", am Eingang wie am Ausgang: 10 m früher gebremst und 10 m später wieder Vollgas. Mindesttempo wie sonst.")):
            self.assertEqual(corner_words(Corner(.2, .3, .1, 7, fastest, normal, gained, 1), "R7"),
                             "In R7 warst du hier am schnellsten" + words)

    def test_corners_are_named_like_the_braking_zones_of_the_chart(self):
        zones = [.1, .25, .3, .35, .8]
        for start, end, name in ((.05, .15, "Bremszone 1"), (.5, .54, "Kurve bei 52 %"),
                                 (.22, .32, "Bremszone 2 und 3"), (.22, .4, "Bremszone 2 bis 4")):
            self.assertEqual(corner_name(Corner(start, end, 0, 1, None, None, None, None), zones), name)

    def test_one_sentence_on_how_alike_the_laps_were(self):
        steady = Corner(.2, .3, .1, 1, None, None, None, 2)
        wild = Corner(.5, .6, .1, 1, None, None, None, 12.5)
        light = Corner(.7, .8, .1, 1, None, None, None, None)
        self.assertEqual(steady_words(Report(9, 96.2144, .171, [steady, wild, light], .6), [.25, .55]),
                         "Die Hälfte deiner Runden lag höchstens 0,17 s neben der typischen 1:36,214, "
                         "dein Bremspunkt schwankt am meisten in Bremszone 2, um ± 12 m.")
        self.assertEqual(steady_words(Report(9, 96.2144, .171, [light], .6), []),
                         "Die Hälfte deiner Runden lag höchstens 0,17 s neben der typischen 1:36,214.")

    def test_steadiness_is_the_middle_distance_from_the_middle(self):
        # The braking points are 0, 4, 4, 8 and 40 m behind the first, the middle one 4 m.
        result = drive(*(lap(braked(1000 + late, 1200, 90)) for late in (0, 4, 4, 8, 40)))
        self.assertAlmostEqual(result.corners[0].spread, 4, delta=1.1)
        times = sorted(lap(braked(1000 + late, 1200, 90))[1] for late in (0, 4, 4, 8, 40))
        self.assertAlmostEqual(result.typical, times[2])
        self.assertAlmostEqual(result.spread, sorted(abs(time - times[2]) for time in times)[2])

    def test_the_straights_come_with_the_slipstream(self):
        self.assertEqual(straight_words(Report(9, 96, .1, [], .617)),
                         "Dort verlierst du zusammen 0,62 s je Runde, oft nur, weil die schnellste Runde Windschatten hatte.")


if __name__ == "__main__":
    unittest.main()
