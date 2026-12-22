"""Following the other cars and measuring the forecast of where they will be.

Every car here is made up, and so are the second class and the lapping: no
recorded race has them. Ten states a second, positions as the sim gives
them. All expected values are worked out by hand from the speeds written in
the test.
"""
import csv
import json

import numpy as np
import pytest

from engineer.replay import traffic as replay
from engineer.strategy.traffic import (CHANNELS, DRIVING, PIT, SECTORS, STANDING, STATES, UNSEEN,
                                       Traffic)

HZ = 10
GONE = (-1, -1., False, -1)
ON_TRACK, STALL, OFF_TRACK = 3, 1, 0
NAN = float('nan')


def at(progress, pit=False, surface=ON_TRACK):
    """What the sim reports for a car: laps, share of the lap, pit road, surface."""
    lap = int(np.floor(progress + 1e-9))
    return lap, max(progress - lap, 0.), pit, surface


def state(tick, cars, classes=None, own=0):
    laps, shares, pits, surfaces = zip(*cars)
    return {'SessionTime': tick / HZ + 5, 'SessionTick': tick, 'PlayerCarIdx': own,
            'CarIdxLapCompleted': list(laps), 'CarIdxLapDistPct': list(shares),
            'CarIdxOnPitRoad': list(pits), 'CarIdxTrackSurface': list(surfaces),
            'CarIdxClass': classes or [7] * len(cars)}


def drive(traffic, ticks, *cars, classes=None):
    """Feed the states with these ticks; each car gives its reading for a tick."""
    for tick in ticks:
        traffic.feed(state(tick, [car(tick) for car in cars], classes))
    return traffic


def steady(lap_seconds, start=0.):
    return lambda tick: at(start + tick / HZ / lap_seconds)


def feed_one(*readings, ticks=None):
    """One car, one reading per state; the progress after each of them."""
    traffic, seen = Traffic(HZ), []
    for tick, reading in zip(ticks or range(len(readings)), readings):
        traffic.feed(state(tick, [reading]))
        seen.append(float(traffic.progress[0]))
    return traffic, seen


def two_speeds(tick):
    """Laps of 60 s: the first half in 20 s, the second in 40 s."""
    laps, second = divmod(tick / HZ, 60)
    return at(laps + (second / 40 if second < 20 else .5 + (second - 20) / 80))


# --- state ---------------------------------------------------------------

def test_progress_state_class_and_age():
    traffic = Traffic(HZ)
    cars = [at(3.25), at(2.5, pit=True, surface=2), at(2.04, surface=STALL), GONE, at(1.75, surface=OFF_TRACK),
            (4, -4.6e-6, False, ON_TRACK)]
    traffic.feed(state(30, cars, classes=[7, 7, 8, 8, 7, 7], own=4))
    # The last one is on the line, where the sim gives a hair less than 0.
    assert traffic.progress == pytest.approx([3.25, 2.5, 2.04, NAN, 1.75, 4.0], abs=1e-5, nan_ok=True)
    assert traffic.state.tolist() == [DRIVING, PIT, PIT, UNSEEN, DRIVING, DRIVING]
    assert [STATES[s] for s in (DRIVING, PIT, UNSEEN, STANDING)] == ['fährt', 'Boxengasse', 'nicht sichtbar', 'steht']
    assert traffic.classes.tolist() == [7, 7, 8, 8, 7, 7]
    assert traffic.age.tolist() == [0, 0, 0, np.inf, 0, 0]
    assert (traffic.own, traffic.tick, traffic.now, traffic.time) == (4, 30, 3.0, 8.0)


def test_pace_car_is_no_car():
    # It stands in the pit exit the whole race, without a class. Class 0 is a car.
    traffic = drive(Traffic(HZ), range(3), lambda t: at(.06, surface=2), lambda t: at(.06), classes=[-1, 0])
    assert traffic.state.tolist() == [UNSEEN, DRIVING]
    assert traffic.progress == pytest.approx([NAN, .06], nan_ok=True)


def test_a_state_that_is_not_newer_is_not_taken():
    traffic, _ = feed_one(at(1.0), at(1.1), at(1.2), at(1.3), ticks=[5, 6, 6, 4])
    assert (traffic.tick, traffic.progress[0]) == (6, pytest.approx(1.1))


def test_a_car_stands_after_more_than_two_seconds_without_moving():
    # Moves until tick 5, then creeps: 0.0003 laps by tick 27. 2.0 s later it does not stand yet.
    def car(tick):
        return at(1 + .001 * tick) if tick <= 5 else at(1.005 + .0003 * (tick - 5) / 22, surface=OFF_TRACK)
    traffic = drive(Traffic(HZ), range(26), car)
    assert traffic.state[0] == DRIVING
    drive(traffic, [26], car)
    assert (traffic.state[0], traffic.ahead(0, 1)) == (STANDING, None)
    drive(traffic, [27], lambda t: at(1.0056))  # 0.0006 from where it stopped
    assert traffic.state[0] == DRIVING


def test_a_car_that_rocks_on_the_line_stands():
    # 0.9999 and 0.0001 are 0.0002 laps apart, not a lap.
    traffic = drive(Traffic(HZ), range(30), lambda t: at(1.9999 if t % 2 else 2.0001))
    assert traffic.state[0] == STANDING


def test_standing_is_remembered_while_the_car_is_out_of_sight():
    traffic = drive(Traffic(HZ), range(30), lambda t: at(1.5) if t < 10 or t == 29 else GONE)
    assert (traffic.state[0], traffic.age[0]) == (STANDING, 0)


# --- laps and the line ---------------------------------------------------

def test_no_progress_before_the_sim_counts_laps():
    # As in a recorded start: the grid is past the line, and a second into the
    # race the count goes from -1 to 0 without the line being crossed.
    _, seen = feed_one((-1, .0140, False, 3), (-1, .0143, False, 3), (0, .0144, False, 3), (0, .06, False, 3))
    assert seen == pytest.approx([NAN, NAN, .0144, .06], nan_ok=True)
    # A car that starts behind the line and crosses it.
    _, seen = feed_one((-1, .998, False, 3), (0, .001, False, 3), (0, .003, False, 3))
    assert seen == pytest.approx([NAN, .001, .003], nan_ok=True)


@pytest.mark.parametrize('readings, expected', [
    ([(3, .998), (3, .001), (3, .003), (4, .005)], [3.998, 4.001, 4.003, 4.005]),  # counted late
    ([(3, .996), (4, .998), (4, .001), (4, .003)], [3.996, 3.998, 4.001, 4.003]),  # counted early
    ([(-1, .996), (0, .998), (0, .001)], [NAN, -.002, .001]),                      # early, first lap
    ([(3, .998), (3, .001), (3, .049), (3, .051)], [3.998, 4.001, 4.049, 3.051]),  # never counted
    ([(15, .060), (14, .069)], [15.06, 14.069]),                                   # taken back
    ([(5, .97), (5, .98)], [5.97, 5.98]),                                          # first seen there
])
def test_count_and_position_disagree_at_the_line(readings, expected):
    _, seen = feed_one(*[(lap, share, False, ON_TRACK) for lap, share in readings])
    assert seen == pytest.approx(expected, nan_ok=True)


def test_the_count_wins_after_five_seconds():
    # A car stops just past the line and its lap is taken back at tick 1.
    _, seen = feed_one(at(4.01), *[(3, .01, False, 3)] * 60)
    assert seen[:51] == pytest.approx([4.01] * 51)  # the two last agreed at tick 0: up to 5.0 s
    assert seen[51:] == pytest.approx([3.01] * 10)


def test_a_tow_moves_the_car_back_and_not_on_by_a_lap():
    # Crashed at 0.58 of lap 8, then in the stall past the line, still 8 laps.
    traffic, seen = feed_one(at(8.58), at(8.58), at(8.04, pit=True, surface=STALL))
    assert seen == pytest.approx([8.58, 8.58, 8.04])
    assert traffic.state[0] == PIT


def test_out_of_sight_across_the_line():
    # Back 2.9 s later with the lap not counted yet: it is. After 5.1 s the count stands.
    _, seen = feed_one(at(3.9905), GONE, GONE, (3, .0041, False, 3), ticks=[0, 1, 2, 29])
    assert seen == pytest.approx([3.9905] * 3 + [4.0041])
    _, seen = feed_one(at(3.9905), GONE, GONE, (3, .0041, False, 3), ticks=[0, 1, 2, 51])
    assert seen[3] == pytest.approx(3.0041)


def test_a_car_vanishes_and_returns():
    # 100 s a lap, out of sight from tick 30 to 49.
    def car(tick):
        return GONE if 30 <= tick < 50 else steady(100, 2.0)(tick)
    traffic = drive(Traffic(HZ), range(45), car)
    assert (traffic.state[0], traffic.ahead(0, 1)) == (UNSEEN, None)
    assert traffic.progress[0] == pytest.approx(2.029)      # last seen at tick 29
    assert traffic.age[0] == pytest.approx(1.5)             # 44 - 29 ticks
    drive(traffic, range(45, 51), car)
    assert (traffic.state[0], traffic.age[0]) == (DRIVING, 0)
    assert traffic.progress[0] == pytest.approx(2.050)


# --- sectors -------------------------------------------------------------

def test_sector_times_are_interpolated_between_states():
    # 0.003 laps a state from 1.0: the mark 1.02 lies two thirds of a state
    # past tick 6, the mark 1.04 a third past tick 13.
    traffic = drive(Traffic(HZ), range(15), lambda t: at(1 + .003 * t))
    assert traffic.sectors[0, 1] == pytest.approx((40 / 3 - 20 / 3) / HZ)
    # Sector 0 was under way when the car was first seen.
    assert np.flatnonzero(~np.isnan(traffic.sectors[0])).tolist() == [1]


def test_several_marks_between_two_states():
    # 0.05 laps in 0.5 s: 0.2 s a sector. The marks 1.02 to 1.10 are passed.
    traffic, _ = feed_one(at(1.01), at(1.06), at(1.11), ticks=[0, 5, 10])
    assert traffic.sectors[0, 1:5] == pytest.approx([.2] * 4)
    assert np.isnan(traffic.sectors[0, [0, 5]]).all()


@pytest.mark.parametrize('spoil', ['pit', 'stall', 'stand', 'gone', 'tick'])
def test_a_spoilt_sector_has_no_time(spoil):
    # 100 s a lap, 2 s or 20 states a sector. Trouble in the middle of sector 3,
    # ticks 65 to 69; without states there, 0.6 s lie between two of them.
    def car(tick):
        if spoil == 'stand':  # 3 s on the spot
            return at(1 + (tick if tick < 65 else max(65, tick - 30)) / 1000)
        if 65 <= tick < 70 and spoil != 'tick':
            return {'pit': at(1 + tick / 1000, pit=True), 'stall': at(1 + tick / 1000, surface=STALL),
                    'gone': GONE}[spoil]
        return at(1 + tick / 1000)
    ticks = [t for t in range(141) if not (spoil == 'tick' and 65 <= t < 70)]
    times = drive(Traffic(HZ), ticks, car).sectors[0]
    assert np.isnan(times[3])
    assert times[[1, 2, 4]] == pytest.approx([2] * 3)


def test_a_sector_is_spoilt_by_its_very_first_state():
    # The mark 1.06 lies between the ticks 59 and 60; only at 60 the car is on pit road.
    traffic = drive(Traffic(HZ), range(121), lambda t: at(1.0005 + t / 1000, pit=t == 60))
    assert np.isnan(traffic.sectors[0, 3])
    assert traffic.sectors[0, [1, 4]] == pytest.approx([2, 2])


def test_a_few_lost_states_spoil_nothing():
    # From tick 64 to 69 are 0.5 s, still enough.
    traffic = drive(Traffic(HZ), [t for t in range(101) if not 65 <= t < 69], steady(100, 1.0))
    assert traffic.sectors[0, 1:4] == pytest.approx([2] * 3)


def test_a_spoilt_sector_keeps_its_former_time():
    # Lap 1 at 100 s, lap 2 at 200 s with sector 3 in the pit lane.
    def car(tick):
        progress = 1 + tick / 1000 if tick < 1000 else 2 + (tick - 1000) / 2000
        return at(progress, pit=2.065 <= progress < 2.075)
    traffic = drive(Traffic(HZ), range(1203), car)  # past 2.1
    assert traffic.sectors[0, :6] == pytest.approx([4, 4, 4, 2, 4, 2])


def test_backwards_over_a_mark_and_on_again():
    # 1.02 is first passed at tick 0.5, 1.04 at tick 4.5.
    traffic, _ = feed_one(*[at(p) for p in (1.015, 1.025, 1.015, 1.025, 1.035, 1.045)])
    assert traffic.sectors[0, 1] == pytest.approx(.4)


def test_pit_entry_and_exit():
    # 100 s a lap. On pit road from 1.95 (tick 1950) to 2.05, standing at 2.0 for 10 s.
    def car(tick):
        moved = tick if tick < 2000 else max(2000, tick - 100)
        return at(moved / 1000, pit=1950 <= moved < 2050)
    traffic = drive(Traffic(HZ), range(1950), car)
    assert (traffic.state[0], traffic.ahead(0, 1)) == (DRIVING, pytest.approx(1.959))
    drive(traffic, range(1950, 2100), car)           # has been standing for 10 s
    assert (traffic.state[0], traffic.ahead(0, 1)) == (PIT, None)
    drive(traffic, range(2100, 2150), car)
    assert traffic.state[0] == PIT
    drive(traffic, [2150], car)
    assert (traffic.state[0], traffic.ahead(0, 1)) == (DRIVING, pytest.approx(2.06))
    drive(traffic, range(2151, 3151), car)           # 3.05
    assert traffic.lap[0] == pytest.approx(110)      # past 2.0 at tick 2000, past 3.0 at 3100
    assert traffic.sectors[0] == pytest.approx([2] * SECTORS)


def test_the_last_lap_counts_whatever_happened_in_it():
    # 100 s a lap, 10 s standing in it. The line is passed at ticks 1 and 1101.
    traffic = drive(Traffic(HZ), range(1101), lambda t: at(.999 + (t if t < 500 else max(500, t - 100)) / 1000))
    assert np.isnan(traffic.lap[0])                  # 1.999: one state short of the line
    drive(traffic, [1101], lambda t: at(2.0))
    assert traffic.lap[0] == pytest.approx(110)


def test_pace_is_the_sum_of_the_sectors():
    traffic = drive(Traffic(HZ), range(600), two_speeds)
    assert np.isnan(traffic.pace(0))                 # the last sector is not finished
    drive(traffic, range(600, 650), two_speeds)
    assert traffic.pace(0) == pytest.approx(60)      # 25 x 0.8 s + 25 x 1.6 s
    assert traffic.sectors[0, [0, 24, 25, 49]] == pytest.approx([.8, .8, 1.6, 1.6])


# --- forecast ------------------------------------------------------------

def test_forecast_follows_the_speed_at_each_place():
    traffic = drive(Traffic(HZ), range(651), two_speeds)  # 65 s: lap 1, 5 s = 0.125
    # 10 s on: 0.25 further at 1/40 a second. 25 s: 15 s to 1.5, then 10 s at 1/80.
    # 60 s: one lap. 100 s: lap 2, then as far as at 45 s of a lap, 0.5 + 25/80.
    for seconds, expected in ((10, 1.375), (25, 1.625), (60, 2.125), (100, 2.8125), (0, 1.125)):
        assert traffic.ahead(0, seconds) == pytest.approx(expected), seconds


def test_no_forecast_through_a_sector_without_a_time():
    traffic = drive(Traffic(HZ), range(501), steady(100, 1.0))    # 1.5
    assert traffic.ahead(0, 1) is None                            # nothing known beyond
    drive(traffic, range(501, 1501), steady(100, 1.0))            # 2.5
    assert traffic.ahead(0, 50) == pytest.approx(3.0)
    traffic.sectors[0, 3] = np.nan                                # 3.06 to 3.08
    assert traffic.ahead(0, 55.9) == pytest.approx(3.059)
    assert traffic.ahead(0, 56.1) is None


def test_no_forecast_for_a_car_that_is_not_driving():
    # Two laps of 100 s, every sector known. Then 3 s in the pits, out of sight or on the spot.
    for then, expected in ((at(3.0, pit=True), PIT), (GONE, UNSEEN), (at(3.0), STANDING)):
        traffic = drive(Traffic(HZ), range(2001), steady(100, 1.0))
        assert traffic.ahead(0, 10) == pytest.approx(3.1)
        drive(traffic, range(2001, 2031), lambda t: then)
        assert (traffic.state[0], traffic.ahead(0, 10)) == (expected, None)


def test_no_forecast_before_laps_are_counted():
    traffic = drive(Traffic(HZ), range(5), lambda t: (-1, .5 + t / 1000, False, 3))
    assert (traffic.state[0], traffic.ahead(0, 1)) == (DRIVING, None)


def test_two_classes_made_up():
    # Made up. Class 7 laps in 60 s, class 8 in 100 s and starts 0.1 laps ahead.
    traffic = drive(Traffic(HZ), range(1801), steady(60), steady(100, .1), classes=[7, 8])
    assert traffic.classes.tolist() == [7, 8]
    assert traffic.progress == pytest.approx([3.0, 1.9])  # 180 s
    # Each by its own times: 30 s are half a lap for one, 0.3 for the other.
    assert traffic.ahead(0, 30) == pytest.approx(3.5)
    assert traffic.ahead(1, 30) == pytest.approx(2.2)
    assert (traffic.pace(0), traffic.pace(1)) == (pytest.approx(60), pytest.approx(100))


# --- gap -----------------------------------------------------------------

def test_gap_is_the_time_since_the_car_ahead_was_here():
    # Two cars with 100 s a lap, the second 0.053 laps back: 5.3 s.
    traffic = drive(Traffic(HZ), range(1301), steady(100, 1.053), steady(100, 1.0))
    assert traffic.gap(1, 0) == (0, pytest.approx(5.3))
    # The other way round the one at 2.3 is 0.947 laps ahead on the road, a lap down.
    assert traffic.gap(0, 1) == (-1, pytest.approx(94.7))


def test_gap_counts_time_and_not_distance():
    # Both drive like two_speeds, the second 10 s later. At 85 s the first is
    # at 1.5 + 5/80, the second where the first was at 75 s: 1.375.
    traffic = drive(Traffic(HZ), range(851), two_speeds,
                    lambda tick: two_speeds(tick - 100) if tick >= 100 else GONE)
    assert traffic.progress == pytest.approx([1.5625, 1.375])
    assert traffic.gap(1, 0) == (0, pytest.approx(10))


def test_gap_inside_the_sector_the_car_ahead_is_in():
    # 1.616 and 1.604: both are past the mark 1.60, 1.2 s apart.
    traffic = drive(Traffic(HZ), range(605), steady(100, 1.012), steady(100, 1.0))
    assert traffic.gap(1, 0) == (0, pytest.approx(1.2))


def test_gap_to_a_car_about_to_be_lapped_made_up():
    # Made up. After 180 s the fast one is at 3.0, the slow one at 2.08 on 100 s laps.
    both = steady(60), steady(100, .28)
    traffic = drive(Traffic(HZ), range(1801), *both)
    # On the road the slow one is 0.08 ahead, a lap down: it was at 2.0 eight seconds ago.
    assert traffic.gap(0, 1) == (-1, pytest.approx(8))
    # The fast one was at 2.08 0.92 laps of 60 s ago.
    assert traffic.gap(1, 0) == (0, pytest.approx(55.2))
    # 20 s later the slow one is at 2.28 and lapped: the fast one passed 3.28 at 196.8 s.
    drive(traffic, range(1801, 2001), *both)
    assert traffic.gap(1, 0) == (1, pytest.approx(3.2))


def test_no_gap_without_a_passage_seen():
    both = steady(100, 1.053), steady(100, 1.0)
    traffic = drive(Traffic(HZ), range(51), *both)   # the first one was never seen at 1.05
    assert traffic.gap(1, 0) is None
    traffic = drive(Traffic(HZ), range(301), *both)
    assert traffic.gap(1, 0) == (0, pytest.approx(5.3))
    for gone in (0, 1):
        traffic = drive(Traffic(HZ), range(301), *both)
        drive(traffic, [301], *[(lambda t: GONE) if i == gone else car for i, car in enumerate(both)])
        assert traffic.gap(1, 0) is None
    # The first one is out of sight from 1.17 to 1.19, so its passage of 1.18 is unknown.
    blink = lambda t: GONE if 117 <= t < 137 else both[0](t)
    traffic = drive(Traffic(HZ), range(146), blink, both[1])  # the second at 1.145: seen before
    assert traffic.gap(1, 0) == (0, pytest.approx(5.3))
    drive(traffic, range(146, 171), blink, both[1])           # at 1.17
    assert traffic.gap(1, 0) is None
    drive(traffic, range(171, 186), blink, both[1])           # at 1.185
    assert traffic.gap(1, 0) is None
    drive(traffic, range(186, 216), blink, both[1])           # at 1.215
    assert traffic.gap(1, 0) == (0, pytest.approx(5.3))


def test_gap_across_a_moment_out_of_sight_within_a_sector():
    # The first one passed 1.18 at tick 127 and 1.20 at tick 147, out of sight in between.
    blink = lambda t: GONE if 129 <= t < 135 else steady(100, 1.053)(t)
    traffic = drive(Traffic(HZ), range(186), blink, steady(100, 1.0))  # the second at 1.185
    assert traffic.gap(1, 0) == (0, pytest.approx(5.3))


def test_gap_after_a_tow_does_not_use_the_passages_before_it():
    # The first car drives to 1.5, is put back to 1.21 and drives on to 1.31.
    def towed(tick):
        return at(1 + tick / 1000) if tick <= 500 else at(1.21 + (tick - 501) / 1000)
    # The second is at 1.295; the first was there for the second time 1.5 s ago.
    traffic = drive(Traffic(HZ), range(602), towed, lambda t: at(1.0 + .295 * t / 601))
    assert traffic.gap(1, 0) == (0, pytest.approx(1.5))
    # At 1.205 it passed only before the tow.
    traffic = drive(Traffic(HZ), range(602), towed, lambda t: at(1.0 + .205 * t / 601))
    assert traffic.gap(1, 0) is None


def test_two_laps_of_passages_are_kept():
    traffic = drive(Traffic(HZ), range(0, 3003, 2), steady(100))
    assert (min(traffic.passed[0]), max(traffic.passed[0])) == (1 * SECTORS, 3 * SECTORS)


# --- no future -----------------------------------------------------------

def test_a_truncated_recording_gives_the_same_state_and_forecast():
    cars = two_speeds, steady(70, .3), lambda t: GONE if 400 < t < 500 else steady(90, .5)(t)

    def picture(traffic):
        return [traffic.progress.copy(), traffic.state.copy(), traffic.age.copy(), traffic.sectors.copy(),
                traffic.lap.copy(), [traffic.ahead(c, 30) for c in range(3)], traffic.gap(0, 1)]
    short = picture(drive(Traffic(HZ), range(1001), *cars))
    # The long one is told something else after tick 1000.
    long, kept = Traffic(HZ), None
    for tick in range(1500):
        if tick == 1001:
            kept = picture(long)
        long.feed(state(tick, [car(tick) for car in cars] if tick <= 1000
                        else [at(1.01, pit=True), at(1.02), GONE]))
    for a, b in zip(short, kept):
        np.testing.assert_array_equal(np.array(a, dtype=float), np.array(b, dtype=float))
    assert short[5][0] == pytest.approx(2 + 10 / 40)  # 100 s: 40 s into lap 1, 20 s to its end


# --- the measurement -----------------------------------------------------

def recorded(cars, ticks=2001, racing=None, own=0):
    """The channels of a recording with the given cars."""
    rows = [state(tick, [car(tick) for car in cars], own=own) for tick in range(ticks)]
    data = {name: np.array([row[name] for row in rows]) for name in CHANNELS}
    i = np.arange(ticks)
    data['SessionState'] = np.where((i >= racing[0]) & (i < racing[1]), 4, 5) if racing else np.full(ticks, 4)
    return data


def case(result, second, car, horizon):
    found, = [c for c in result['cases'] if (c['row'], c['car'], c['horizon']) == (second * HZ, car, horizon)]
    return found


def test_errors_of_the_three_methods():
    # Own car 50 s a lap, the other as in two_speeds: 60 s a lap, half of it in 20 s.
    result = replay.measure(recorded([steady(50), two_speeds]), HZ)
    found = case(result, 120, 1, 10)     # at 2.0, 10 s later really at 2.25
    assert (found['start'], found['real'], found['outcome']) == (
        pytest.approx(2.0), pytest.approx(2.25), 'frei')
    # 10/60 and 10/50 of a lap; at 1/40 a second reached after 6.667 and 8 s.
    assert found['predicted'] == pytest.approx((2 + 1 / 6, 2.2, 2.25))
    assert found['errors'] == pytest.approx((20 / 3 - 10, -2, 0), abs=1e-6)
    # At 60 s the line has been crossed only once while the car was watched.
    assert np.isnan(case(result, 60, 1, 10)['predicted'][0])


def test_the_gap_stays_only_while_the_own_car_drives():
    parked = lambda t: at(t / 400) if t < 1000 else at(2.5)
    result = replay.measure(recorded([parked, steady(50)]), HZ)
    assert case(result, 100, 1, 10)['predicted'][1] == pytest.approx(2.25)  # 10 s at 40 s a lap
    assert np.isnan(case(result, 105, 1, 10)['predicted'][1])


def test_a_car_that_slows_down_arrives_late():
    # 40 s a lap until 100 s (2.5), then 80 s.
    slower = lambda t: at(t / 400 if t <= 1000 else 2.5 + (t - 1000) / 800)
    result = replay.measure(recorded([steady(50), slower]), HZ)
    # At 95 s: 2.375, predicted 2.625. 5 s to 2.5, then 0.125 at 80 s a lap: 15 s.
    found = case(result, 95, 1, 10)
    assert found['predicted'][2] == pytest.approx(2.625)
    assert found['errors'][2] == pytest.approx(5)
    assert found['real'] == pytest.approx(2.5 + 5 / 80)
    assert (found['errors'][0], found['outcome']) == (pytest.approx(5), 'frei')


def test_what_happened_within_the_horizon():
    def car(event):  # 40 s a lap, the event from 110 s on at 2.75
        def reading(tick):
            if tick < 1100 or event == 'gone' and tick >= 1110:
                return at(tick / 400)
            return {'gone': GONE, 'pit': at(2.75, pit=True), 'stand': at(2.75)}[event]
        return reading
    result = replay.measure(recorded([steady(40), car('gone'), car('pit'), car('stand')], racing=(0, 1501)), HZ)
    assert [case(result, 100, c, 30)['outcome'] for c in range(4)] == ['frei', 'nicht sichtbar', 'Boxengasse', 'steht']
    assert [case(result, 95, c, 10)['outcome'] for c in range(4)] == ['frei'] * 4
    # 3.25 at 130 s: the one out of sight for 1 s is back by then, the one in the pits never gets there.
    assert case(result, 100, 1, 30)['errors'][2] == pytest.approx(0, abs=1e-6)
    assert np.isnan(case(result, 100, 2, 30)['errors'][2])
    # 110 s is when the first one cannot be seen.
    assert np.isnan(case(result, 100, 1, 10)['real'])
    # The last state under way is at 150 s.
    assert case(result, 120, 0, 30)['outcome'] == 'frei'
    assert case(result, 125, 0, 30)['outcome'] == 'Rennende'
    assert np.isnan(case(result, 125, 0, 30)['real'])
    # No forecast for a car that stands or is in the pits at the time.
    assert {c['car'] for c in result['cases'] if c['row'] == 1400} == {0, 1}
    assert max(c['row'] for c in result['cases']) == 1500


def test_a_stop_after_the_horizon_but_before_the_predicted_place():
    # 40 s a lap, from 98 s at 400 s a lap, from 112 s standing.
    def car(tick):
        return at(tick / 400 if tick <= 980 else 2.45 + (min(tick, 1120) - 980) / 4000)
    result = replay.measure(recorded([steady(40), car]), HZ)
    # Drives beyond 105 s, yet never reaches 2.375 + 0.25.
    found = case(result, 95, 1, 10)
    assert found['real'] == pytest.approx(2.45 + 7 / 400)
    assert found['outcome'] == 'steht'


def test_a_halt_after_the_horizon_on_the_way_to_the_predicted_place():
    # 40 s a lap; from 100 s at 400 s a lap, from 106 to 110 s standing, then as before.
    def car(tick):
        slow = 2.5 + (min(max(tick, 1000), 1060) - 1000) / 4000
        return at(min(tick, 1000) / 400 + slow - 2.5 + max(tick - 1100, 0) / 400)
    result = replay.measure(recorded([steady(40), car]), HZ)
    # 2.625 is 0.11 from 2.515: 4.4 s after 110 s instead of at 105 s.
    found = case(result, 95, 1, 10)
    assert (found['outcome'], found['errors'][2]) == ('steht', pytest.approx(9.4))


def test_the_outcome_is_what_happened_first():
    # Stands from 110 s on, is in its stall from 115 s on.
    car = lambda t: at(t / 400) if t < 1100 else at(2.75) if t < 1150 else at(2.06, pit=True, surface=STALL)
    result = replay.measure(recorded([steady(40), car]), HZ)
    assert case(result, 100, 1, 30)['outcome'] == 'steht'


def test_the_recording_ends_before_the_predicted_place():
    slower = lambda t: at(t / 400 if t <= 1000 else 2.5 + (t - 1000) / 4000)
    result = replay.measure(recorded([steady(40), slower], ticks=1201), HZ)
    assert case(result, 100, 1, 10)['outcome'] == 'nicht erreicht'


def test_forecasts_every_five_seconds_of_the_race():
    data = recorded([steady(40), steady(40, .5)], ticks=700, racing=(203, 600))
    # State 253 is lost: the forecast due then is made at 254, the next at 303.
    data = {name: np.delete(values, 253, axis=0) for name, values in data.items()}
    result = replay.measure(data, HZ)
    ticks = sorted({int(data['SessionTick'][c['row']]) for c in result['cases']})
    assert ticks == [203, 254, 303, 353, 403, 453, 503, 553]
    assert len(result['cases']) == 8 * 2 * 3


def test_a_place_between_two_states_too_far_apart_is_no_passage():
    now, way = np.arange(5.), np.array([1., 1.05, 1.2, NAN, 1.3])
    assert replay.passage(now, way, np.array([1]), 1.04) == pytest.approx(.8)
    assert np.isnan(replay.passage(now, way, np.array([2]), 1.1))   # 0.15 laps in one step
    assert np.isnan(replay.passage(now, way, np.array([4]), 1.25))  # not seen before it
    assert np.isnan(replay.passage(now, way, np.array([0]), 1.))
    assert np.isnan(replay.passage(now, way, np.array([], dtype=int), 1.4))


def test_gap_held_against_the_two_passages():
    # two_speeds and the same 10 s later: the second follows 10 s behind, and
    # the first is 50 s behind where the second was a lap before.
    later = lambda tick: two_speeds(tick - 100) if tick >= 100 else GONE
    result = replay.measure(recorded([two_speeds, later], ticks=1201), HZ)
    pairs = [(told, real) for told, real in result['gaps'] if told is not None and real == real]
    assert len(pairs) > 10
    assert {round(real, 6) for _, real in pairs} == {10.0, 50.0}
    assert all(told == pytest.approx(real, abs=1e-6) for told, real in pairs)


def test_gap_held_against_the_latest_passage():
    # The front car passes 1.04 at 0.8 s, is put back and passes it again at 3.4 s.
    progress = np.column_stack([[1., 1.05, 1.10, 1.02, 1.07], [1.04] * 5])
    (told, real), = replay.judge_gaps(np.arange(5.), progress, [(4, 1, 0, (0, .7))])
    assert (told, real) == (.7, pytest.approx(.6))


def test_the_gap_is_to_the_next_car_on_the_road():
    # 0.1 and 0.3 ahead of the first car on 100 s laps, and the third 0.8 behind the first on the road.
    result = replay.measure(recorded([steady(100), steady(100, .3), steady(100, .1)]), HZ)
    last = [round(real, 6) for _, real in result['gaps'][-3:]]
    assert last == [10, 70, 20]


def test_the_forecasts_do_not_change_with_what_follows():
    cars = [steady(50), two_speeds]
    short = replay.measure(recorded(cars, ticks=1301), HZ)
    long = replay.measure(recorded(cars, ticks=2001), HZ)
    for c in short['cases']:
        np.testing.assert_array_equal(c['predicted'], case(long, c['row'] // HZ, c['car'], c['horizon'])['predicted'])


def test_without_a_race_or_a_channel():
    data = recorded([steady(40)], ticks=20, racing=(0, 0))
    with pytest.raises(ValueError, match='kein Rennen'):
        replay.measure(data, HZ)
    del data['CarIdxClass']
    with pytest.raises(ValueError, match='fehlt CarIdxClass'):
        replay.measure(data, HZ)


def test_report_counts_and_spreads():
    def made(horizon, outcome, errors):
        return {'row': 0, 'car': 1, 'horizon': horizon, 'outcome': outcome, 'start': 1., 'real': 1.,
                'predicted': tuple(NAN if e != e else 2. for e in errors), 'errors': errors}
    cases = [made(10, 'frei', (1., 2., -.5)), made(10, 'frei', (3., -4., .1)), made(10, 'frei', (NAN, NAN, 9.)),
             made(10, 'steht', (5., 5., 12.)), made(60, 'Rennende', (NAN,) * 3)]
    text = replay.report({'cases': cases, 'gaps': [(1., 1.5), (None, 2.), (3., NAN)]})
    rows = [' '.join(line.split()) for line in text.splitlines()]
    assert '10 s frei 3 2 2 3' in rows
    assert '10 s steht 1 1 1 1' in rows
    assert '60 s Rennende 1 0 0 0' in rows
    # Sizes 1 and 3: median 2, 90 % 1 + 0.9 x 2. With their sign 2 and -4: median -1.
    assert '10 s Letzte Runde 2 2.000 2.800 3.00 +2.000' in rows
    assert '10 s Abstand bleibt 2 3.000 3.800 4.00 -1.000' in rows
    # 0.5 and 0.1 where all have one. With the 9 the median is 0.5, 90 % 0.5 + 0.8 x 8.5.
    assert '10 s Sektorprofil 2 0.300 0.460 0.50 -0.200' in rows
    assert '10 s Sektorprofil 3 0.500 7.300 9.00 +0.100' in rows
    assert '10 s steht 1 12.000 12.000 12.00 +12.000' in rows
    assert 'Fälle 3, ohne Abstand 1, verglichen 1' in rows
    assert 'Fehler in s 1 0.500 0.500 0.50 -0.500' in rows


def write(folder, sessions):
    """A recording as the app writes it, one part per session."""
    channels = folder / 'channels'
    channels.mkdir(parents=True)
    for number, data in enumerate(sessions):
        np.savez(channels / f'part_{number:05d}.npz', **data, SessionNum=np.full(len(data['SessionTick']), number))
    (channels / 'index.json').write_text(json.dumps({name: {'count': 1} for name in [*sessions[0], 'SessionNum']}))


def test_command(tmp_path, capsys):
    # Practice, then the race. The command takes 60 states a second: a lap of
    # 400 states is 6.667 s, so 10 s are 1.5 laps.
    folder, out = tmp_path / 'drive', tmp_path / 'cases.csv'
    write(folder, [recorded([steady(40), steady(40)], ticks=50), recorded([steady(40, .7), steady(40)])])
    assert replay.main([str(folder), str(out)]) == 0
    assert 'Sitzung 1, die letzte der Aufzeichnung' in capsys.readouterr().out
    with out.open(encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))
    # States 0, 300, ... 1800: 7 times, 2 cars, 3 horizons.
    assert len(rows) == 7 * 2 * 3
    found = {(r['Tick'], r['Auto'], r['Horizont_s']): r for r in rows}
    row = found['300', '1', '10']
    assert (row['Zeit_s'], row['Ausgang']) == ('35.000', 'frei')
    assert (row['Fortschritt'], row['Fortschritt_wirklich']) == ('0.750000', '2.250000')
    assert (row['Vorhersage Sektorprofil'], row['Fehler_s Sektorprofil']) == ('', '')
    row = found['1200', '1', '10']
    assert [row[f'Vorhersage {m}'] for m in replay.METHODS] == ['4.500000'] * 3
    assert [float(row[f'Fehler_s {m}']) for m in replay.METHODS] == [0, 0, 0]


def test_command_refuses(tmp_path, capsys):
    folder = tmp_path / 'drive'
    write(folder, [recorded([steady(40)], ticks=20, racing=(0, 0))])
    assert replay.main([]) == 2
    assert 'engineer.replay.traffic' in capsys.readouterr().out
    assert replay.main([str(folder), str(folder / 'cases.csv')]) == 2
    assert not (folder / 'cases.csv').exists()
    assert 'nicht in der Aufzeichnung' in capsys.readouterr().out
    assert replay.main([str(tmp_path / 'nothing')]) == 1
    assert 'Keine Kanalaufzeichnung' in capsys.readouterr().out
    assert replay.main([str(folder)]) == 1
    assert 'kein Rennen' in capsys.readouterr().out
    data = recorded([steady(40)], ticks=20)
    del data['CarIdxOnPitRoad']
    write(tmp_path / 'old', [data])
    assert replay.main([str(tmp_path / 'old')]) == 1
    assert 'fehlt CarIdxOnPitRoad' in capsys.readouterr().out
