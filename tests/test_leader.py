"""The leader's finish in made-up races: the own car of test_fuel_replay with others around it."""
import numpy as np
import pytest

from engineer.strategy.leader import CHANNELS, Leader
from tests.test_fuel_advice import fed
from tests.test_fuel_live import LAYOUT, ticks
from tests.test_fuel_replay import HZ, recording

CARS = 4
WITH_CARS = {**LAYOUT, 'PlayerCarIdx': ('i', 1), 'CarIdxPosition': ('i', CARS), 'CarIdxLapDistPct': ('f', CARS),
             'CarIdxOnPitRoad': ('?', CARS), 'CarIdxLapCompleted': ('i', CARS)}


def race(ahead, lap=200, first=2, own=0):
    """Car 2 leads and crosses the line every `lap` samples, `ahead` samples before the own line at 250."""
    data = recording()
    count = len(data['SessionTick'])
    share = np.full((count, CARS), -1.0)
    share[:, 2] = (np.arange(count) - (250 - ahead)) % lap / lap
    share[:, 1] = (np.arange(count) - 137) % 190 / 190
    share[:, own] = data['LapDistPct']
    # The own car is over the line at 50, 250, 450 and so on, the leader as often.
    completed = np.zeros((count, CARS), int)
    completed[:, own] = (np.arange(count) - 50) // 200
    completed[:, 2] = (np.arange(count) - (250 - ahead)) // lap + 1
    completed[:, 1] = (np.arange(count) - 137) // 190
    position = np.zeros((count, CARS), int)
    position[:, [2, 0, 1]] = 1, 2, 3
    if first != 2:
        position[:, [2, first]] = 2, 1
    return {**data, 'PlayerCarIdx': np.full(count, own), 'CarIdxPosition': position, 'CarIdxLapDistPct': share,
            'CarIdxOnPitRoad': np.zeros((count, CARS), bool), 'CarIdxLapCompleted': completed}


def advice(data, upto=250, layout=WITH_CARS, tank=30.0, refuel=True):
    return fed(data, upto=upto, layout=layout).advice(upto / HZ, tank, 0.0, refuel)


def finish(data, upto, remaining, limit=32767):
    leader = Leader(HZ)
    for n, tick in ticks(data, WITH_CARS):
        if n > upto:
            break
        leader.feed(tick)
    found = leader.finish(remaining, limit)
    return found and found[1]


@pytest.mark.parametrize('ahead, laps, longer', [
    # Second line of the own car: 115 s on the clock, 20 s a lap, so six laps end 5 s after it has
    # run out. A leader 4 s ahead is over the line by then, one 6 s ahead has a lap to go.
    (40, 6, False), (60, 7, True), (190, 7, True)])
def test_a_leader_who_comes_over_the_line_before_the_clock_runs_out_makes_it_a_lap_more(ahead, laps, longer):
    found = advice(race(ahead), upto=450)
    assert (found['lap'], found['laps_left'], found['leader']) == (2, laps, longer)
    # 26 l in the tank, 2 l a lap.
    assert found['plan']['rest'] == pytest.approx(26.0 - 2 * laps, abs=1e-4)
    assert found['extra']['rest'] == pytest.approx(24.0 - 2 * laps, abs=1e-4)


def test_a_leader_who_is_overtaken_makes_no_lap_more():
    # 2 s ahead with laps of 22 s: he ends the lap the own car has ended 10 s before. By then the own car
    # leads, and the race is over with its own line.
    data = race(20, lap=220)
    data['CarIdxLapDistPct'][:, 2] = (np.arange(len(data['SessionTick'])) - 430) % 220 / 220
    data['CarIdxLapCompleted'][:, 2] = (np.arange(len(data['SessionTick'])) - 430) // 220 + 2
    assert finish(data, 450, 115.0) == pytest.approx(130.0)
    found = advice(data, upto=450)
    assert (found['laps_left'], found['leader']) == (6, False)
    # A lap further on he has lapped the own car. It is over the line before him, and has a lap to go.
    data['CarIdxLapCompleted'][:, 2] += 1
    found = advice(data, upto=450)
    assert (found['laps_left'], found['leader']) == (7, True)


def test_a_leader_a_lap_ahead_who_is_in_first_ends_the_race():
    # He is over the line after 116 s, once the clock has run out, and the own car after 120 s.
    data = race(40)
    data['CarIdxLapCompleted'][:, 2] += 1
    found = advice(data, upto=450)
    assert (found['laps_left'], found['leader']) == (6, False)


def test_the_leader_ends_a_race_over_laps_with_the_last_of_them():
    # 6 s ahead with 20 s a lap: his fourth lap from now ends in 74 s, his second in 34 s.
    assert finish(race(60), 450, 604800.0, 4) == pytest.approx(74.0)
    assert finish(race(60), 450, 30.0, 4) == pytest.approx(34.0)


@pytest.mark.parametrize('lap, laps, longer', [(200, 6, False), (220, 7, True)])
def test_a_lapped_car_that_gets_past_the_leader_has_a_lap_more_to_go(lap, laps, longer):
    # The leader is a lap and 2 s ahead with six laps to go, the own car drives six in 120 s. With 20 s a lap
    # his take 118 s, and he ends the race before that. With 22 s they take 130 s: the own car is past him by then.
    data, count = race(20, lap=lap), np.arange(1800)
    data['CarIdxLapDistPct'][:, 2] = (count - 430) % lap / lap
    data['CarIdxLapCompleted'][:, 2] = (count - 430) // lap + 3
    data['SessionTimeRemain'][:], data['SessionLapsRemainEx'][:] = 604800, 6
    found = advice(data, upto=450)
    assert (found['laps_left'], found['leader']) == (laps, longer)


def test_the_leader_is_taken_from_the_line_the_forecast_is_from():
    # Up to the next own line nothing changes, though the leader crosses it on the way.
    for upto in (451, 595, 649):
        assert advice(race(60), upto=upto)['laps_left'] == 7


def test_the_leaders_own_pace_counts():
    # Over the line 12 s ago and 19 s a lap: again in 7, 26, ... 102 and 121 s.
    assert finish(race(120, lap=190), 440, 116.0) == pytest.approx(121.0)
    assert finish(race(120, lap=190), 440, 101.0) == pytest.approx(102.0)


def test_the_pace_is_the_fastest_of_the_last_three_laps():
    data, lines = race(60), [10, 200, 420, 640, 860]  # 19 s, then 22 s three times
    data['CarIdxLapDistPct'][:10, 2] = .95
    for start, end in zip(lines, lines[1:]):
        data['CarIdxLapDistPct'][start:end, 2] = np.arange(end - start) / (end - start)
    data['CarIdxLapDistPct'][860:, 2] = 0.0
    assert finish(data, 640, 90.0) == pytest.approx(5 * 19.0)
    assert finish(data, 860, 90.0) == pytest.approx(5 * 22.0)


def test_the_own_car_in_the_lead_waits_for_nobody():
    assert finish(race(60, first=0), 450, 115.0) is None
    assert finish(race(60), 450, 115.0) == pytest.approx(134.0)


def test_without_the_leader_the_laps_are_those_of_the_own_car():
    own = advice(recording(), upto=450, layout=LAYOUT)
    assert (own['laps_left'], own['leader']) == (6, False)
    lost = race(60)
    lost['CarIdxPosition'][:] = 0                 # no positions yet
    two = race(60)
    two['CarIdxPosition'][:, 3] = 1               # two cars said to lead
    hidden, pit, leading = race(60), race(60), race(60, first=0)
    hidden['CarIdxLapDistPct'][420, 2] = -1       # out of sight since its last line at 390
    pit['CarIdxOnPitRoad'][420, 2] = True
    for data in (lost, two, hidden, pit, leading):
        found = advice(data, upto=450)
        assert found == own


def test_a_lap_through_the_pits_or_out_of_sight_is_no_pace():
    for name, value in (('CarIdxOnPitRoad', True), ('CarIdxLapDistPct', -1)):
        data = race(60)
        data[name][300, 2] = value                # in its only whole lap, from 190 to 390
        assert finish(data, 450, 115.0) is None
        assert finish(data, 650, 95.0) == pytest.approx(114.0)  # the next lap counts: 95 + 6 s are five laps and a bit


def test_a_new_leader_counts_from_the_next_line():
    data = race(60)
    data['CarIdxPosition'][500:, [1, 2]] = 1, 2
    # Car 1 takes 19 s a lap and was last over the line 13.3 s ago.
    assert finish(data, 650, 95.0) == pytest.approx(6 * 19.0 - 13.3)


def test_a_stop_to_come_keeps_the_laps_of_the_own_car():
    # 4 l in the tank for six laps. Where filling up is allowed there is a stop to come, and when the
    # leader makes one is not known.
    data = race(60)
    data['FuelLevel'] = data['FuelLevel'] - np.float32(22)
    assert (advice(data, 450)['laps_left'], advice(data, 450)['leader']) == (6, False)
    for tank, refuel, laps in ((30.0, None, 6), (None, True, 6), (30.0, False, 7)):  # there may be one; there is none
        found = advice(data, 450, tank=tank, refuel=refuel)
        assert (found['laps_left'], found['leader']) == (laps, laps == 7)


def test_a_reserve_the_fuel_does_not_leave_means_a_stop_to_come():
    # 12.5 l in the tank for six laps of 2 l each.
    data = race(60)
    data['FuelLevel'] = data['FuelLevel'] - np.float32(13.5)
    for reserve, refuel, laps in ((0.0, True, 7), (1.0, True, 6), (1.0, None, 6), (1.0, False, 7)):
        found = fed(data, upto=450, layout=WITH_CARS).advice(45.0, 30.0, reserve, refuel)
        assert (found['laps_left'], found['leader']) == (laps, laps == 7)


def test_a_line_crossed_on_pit_road_keeps_the_laps_of_the_own_car():
    # How long the stop still takes that is being made there is not known.
    data = race(60)
    data['OnPitRoad'][440:460] = True
    assert (advice(data, 450)['laps_left'], advice(data, 450)['leader']) == (6, False)
    # The lap out of the pits ends on the track.
    assert (advice(data, 650)['laps_left'], advice(data, 650)['leader']) == (6, True)


@pytest.mark.parametrize('below', [[-.00002], np.linspace(-.0034, -.0004, 10)])
def test_a_position_a_little_below_zero_is_behind_the_line(below):
    # The sim gives such a position to some cars right behind the line: mostly for one tick, in the pit
    # lane of a short oval for up to eleven.
    data = race(60)
    for line in (190, 390, 590):
        data['CarIdxLapDistPct'][line:line + len(below), 2] = below
    assert finish(data, 450, 115.0) == pytest.approx(134.0)
    assert finish(data, 650, 95.0) == pytest.approx(114.0)
    data['CarIdxLapDistPct'][390, 2] = -1         # that is out of sight
    assert finish(data, 450, 115.0) is None


def test_out_of_sight_for_a_tick_right_before_the_line_is_no_crossing():
    data = race(60)
    data['CarIdxLapDistPct'][385, 2] = -1
    assert finish(data, 450, 115.0) is None       # there was no whole lap before
    assert finish(data, 650, 95.0) == pytest.approx(114.0)


def without(data, start, end):
    keep = np.ones(len(data['SessionTick']), bool)
    keep[start:end] = False
    return {name: values[keep] for name, values in data.items()}


def test_missing_ticks_give_no_crossing():
    # The leader is over the line at 190, 390, 590 and 790. The first gap is of half a second, the
    # second of more than half a lap: behind it the car is where it might have been without the line.
    for start, end in ((388, 393), (300, 420)):
        data, gone = without(race(60), start, end), end - start
        assert finish(data, 445 - gone, 115.0) is None   # there was no whole lap before
        assert finish(data, 640 - gone, 95.0) is None    # nor is the one from the unseen line to 590 known
        assert finish(data, 840 - gone, 75.0) == pytest.approx(95.0)
    # Where the ticks count from the beginning again there is no lap either, but the one from 190 to 390 was.
    data = race(60)
    data['SessionTick'][450:] -= 3000
    assert finish(data, 580, 100.0) is None
    assert finish(data, 640, 95.0) == pytest.approx(115.0)
    # Half a second away from the line changes nothing, two seconds make the lap unknown.
    assert finish(without(race(60), 300, 305), 445, 115.0) == pytest.approx(134.0)
    assert finish(without(race(60), 300, 320), 430, 115.0) is None


def test_rolling_back_over_the_line_is_no_lap():
    data = race(60)
    data['CarIdxLapDistPct'][395:400, 2] = .99    # back behind the line it crossed at 390
    assert finish(data, 450, 115.0) == pytest.approx(134.0)


def test_a_race_started_again_forgets_the_laps_of_the_one_before():
    data = race(60)
    data['SessionState'][460:470] = 2             # after its whole lap from 190 to 390
    found = fed(data, upto=640, layout=WITH_CARS)
    assert found.leader.finish(100.0, 32767) is None     # over the line once since, at 590


def test_a_race_started_again_before_the_own_car_was_on_track():
    data = race(60)
    data['SessionState'][460:470] = 2
    data['IsOnTrack'] = np.zeros(len(data['SessionTick']), bool)
    assert fed(data, upto=450, layout=WITH_CARS).leader.finish(115.0, 32767) == (7, pytest.approx(134.0))
    assert fed(data, upto=640, layout=WITH_CARS).leader.finish(100.0, 32767) is None


def test_fuel_for_all_laps_but_the_one_of_the_leader():
    # 13 l at the second line, 2 l a lap: enough for six laps, not for seven.
    data = race(60)
    data['FuelLevel'] = data['FuelLevel'] - np.float32(13)
    found = fed(data, upto=450, layout=WITH_CARS).advice(45.0, 30.0, 0.0, True, (15.0, 1.0))
    assert (found['laps_left'], found['leader'], found['plan']['stops'], found['stop_time']) == (7, True, 1, None)


def test_a_new_session_starts_with_no_leader():
    data = race(60)
    data['SessionNum'][460:] = 1
    found = fed(data, upto=640, layout=WITH_CARS)
    # Since then the leader was over the line once, at 590.
    assert found.leader.finish(100.0, 32767) is None
