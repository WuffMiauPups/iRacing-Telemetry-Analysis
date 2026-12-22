"""Where a car comes back after a stop, and measuring that on a recording.

Every car here is made up, and so are the classes and the lapping. Unless a
test says otherwise a lap takes 100 s, so 0.01 laps are one second, 300 s have
been driven and the stopping car is car 0 at progress 3.30. It comes back at
0.5 of the lap, 20 s away without a stop. With a loss of 30 s that is 50 s
from now. All expected values are worked out by hand from that.
"""
import csv

import numpy as np
import pytest

from engineer.replay import rejoin as replay
from engineer.strategy.rejoin import (NO_SECTORS, NOT_COUNTED, NOT_SEEN, comeback, describe, free_gap, neighbours,
                                      next_at, passing, rejoin, through)
from engineer.strategy.traffic import DRIVING, PIT, SECTORS, STANDING, UNSEEN, Traffic
from tests.test_traffic import GONE, HZ, at, drive, recorded, steady, two_speeds, write

NAN = float('nan')
NOW = 3000       # ticks


def now_at(progress, lap=100):
    """A car that has driven evenly and is at this progress after 300 s."""
    return steady(lap, progress - 300 / lap)


def pits(progress):
    """The same, but since 290 s on pit road at this progress."""
    return lambda t: now_at(progress + .1)(t) if t < 2900 else at(progress, pit=True)


def field(*cars, classes=None, until=NOW):
    return drive(Traffic(HZ), range(until + 1), *cars, classes=classes)


def near(car, seconds):
    return car, pytest.approx(seconds, abs=1e-6)


# Passing 3.5: car 1 two seconds ago, car 2 in 35 s, car 3 in 46 s, car 4 in 105 s.
# Car 4 is a lap down and passes 2.5 in 5 s. Car 1 passes 4.5 in 98 s.
FIELD = [now_at(p) for p in (3.30, 3.52, 3.15, 3.04, 2.45)]


# --- passing a place -------------------------------------------------------

def test_time_through_sectors():
    sectors = np.arange(1., SECTORS + 1)   # sector k takes k + 1 seconds
    # 0.03 to 0.07: half of sector 1 (2 s), sector 2 (3 s), half of sector 3 (4 s).
    assert through(sectors, .03, .07) == pytest.approx(1 + 3 + 2)
    assert through(sectors, 4.031, 4.035) == pytest.approx(.2 * 2)
    assert through(sectors, .99, 1.01) == pytest.approx(25 + .5)     # sectors 49 and 0
    assert through(sectors, .5, 2.5) == pytest.approx(2 * 1275)      # 1 + ... + 50
    assert through(sectors, 1.2, 1.2) == 0
    sectors[3] = np.nan
    assert through(sectors, .03, .059) == pytest.approx(1 + .95 * 3)
    assert through(sectors, .03, .061) is None


def test_passing_is_the_inverse_of_the_forecast():
    # two_speeds laps in 60 s, the first half in 20 s. At 65 s it is at 1.125.
    traffic = drive(Traffic(HZ), range(651), two_speeds)
    for seconds, place in ((5, 1.25), (15, 1.5), (25, 1.625), (100, 2.8125)):
        assert passing(traffic, 0, place) == pytest.approx(seconds)
        assert traffic.ahead(0, seconds) == pytest.approx(place)
    # Passed: 1.11 is 0.015 x 40 s ago, in the sector it is in; 1.0 five seconds ago; 0.51 at 20.8 s.
    assert passing(traffic, 0, 1.11) == pytest.approx(-.6)
    assert passing(traffic, 0, 1.0) == pytest.approx(-5)
    assert passing(traffic, 0, .51) == pytest.approx(20.8 - 65)
    assert passing(traffic, 0, traffic.progress[0]) == pytest.approx(0)


def test_passing_that_was_not_seen():
    traffic = drive(Traffic(HZ), range(501), steady(100, 1.05))      # now at 1.55
    assert passing(traffic, 0, 1.0) is None
    assert passing(traffic, 0, 1.6) is None                          # no clean time beyond
    # Out of sight from 1.17 to 1.19: 1.18 was passed unseen, so 1.17 and 1.185 are not known.
    blink = lambda t: GONE if 120 <= t < 140 else steady(100, 1.05)(t)
    traffic = drive(Traffic(HZ), range(301), blink)
    assert passing(traffic, 0, 1.17) is None
    assert passing(traffic, 0, 1.185) is None
    assert passing(traffic, 0, 1.21) == pytest.approx(16 - 30)


def test_passing_in_the_last_sector_before_a_car_vanished():
    # Last seen at 1.15, tick 100, five seconds before now. It passed 1.145 half a second before that.
    traffic = drive(Traffic(HZ), range(151), lambda t: steady(100, 1.05)(t) if t <= 100 else GONE)
    assert passing(traffic, 0, 1.145) == pytest.approx(-5.5)


@pytest.mark.parametrize('here, share, place', [(3.30, .5, 3.5), (3.30, .2, 4.2), (3.25, .25, 4.25)])
def test_the_place_is_always_ahead(here, share, place):
    traffic = Traffic(HZ)
    traffic.progress = np.array([here])
    assert next_at(traffic, 0, share) == pytest.approx(place)


def test_neighbours():
    passings = [(4, 10.), (5, 30.), (6, 12.), (7, 31.), (8, 20.)]
    assert neighbours(passings, 20.) == ((8, 0.), (5, 10.))          # at the same moment: ahead
    assert neighbours(passings, 19.) == ((6, 7.), (8, 1.))
    assert neighbours(passings, 9.) == (None, (4, 1.))
    assert neighbours(passings, 32.) == ((7, 1.), None)
    assert neighbours([], 0.) == (None, None)


# --- the return ------------------------------------------------------------

def test_rank_and_gaps_on_the_road_and_by_rank():
    traffic = field(*FIELD)
    assert traffic.progress == pytest.approx([3.30, 3.52, 3.15, 3.04, 2.45])
    found = comeback(traffic, 0, 3.5, 30)
    assert (found['car'], found['place'], found['loss'], found['seconds']) == (0, 3.5, 30, pytest.approx(50))
    assert found['all'] == {'rank': (4, 4), 'gaps': (near(3, 4), near(4, 55))}
    assert found['road'] == (near(3, 4), near(1, 48))                # car 1 comes round again
    assert (found['free'], found['unknown'], found['unclear']) == (0, {}, [])
    # Without any loss it is behind car 1 alone and 15 s before car 2; car 4 passed 5 s from now.
    found = comeback(traffic, 0, 3.5, 0)
    assert found['all'] == {'rank': (2, 2), 'gaps': (near(1, 22), near(2, 15))}
    assert found['road'] == (near(4, 15), near(2, 15))


def test_last_of_all_and_first_of_all():
    traffic = field(*FIELD)
    # Car 4 at 2.5 in 5 + 200 s. Car 3 was there 54 s ago, the nearest of the others.
    found = comeback(traffic, 4, 2.5, 200)
    assert found['all'] == {'rank': (5, 5), 'gaps': (near(3, 259), None)}
    # Car 1 at 3.6 in 8 s, nobody before it. Car 0 comes 22 s after that.
    assert comeback(traffic, 1, 3.6, 0)['all'] == {'rank': (1, 1), 'gaps': (None, near(0, 22))}


def test_a_lapped_car_between_the_gaps():
    # Car 1 is a lap and 3 s back: on the road it comes 3 s after the return, for the rank 103 s.
    # Car 2 is at 3.10 and 10 s ahead.
    traffic = field(now_at(3.30), now_at(1.97), now_at(3.10))
    found = comeback(traffic, 0, 3.5, 30)
    assert found['road'] == (near(2, 10), near(1, 3))
    assert found['all'] == {'rank': (2, 2), 'gaps': (near(2, 10), near(1, 103))}
    # The other way round: the stopping car is lapped by car 1, which passes 4.5 one second before it.
    traffic = field(now_at(3.30), now_at(4.01))
    found = comeback(traffic, 0, 3.5, 30)
    assert found['road'] == (near(1, 1), near(1, 99))
    assert found['all'] == {'rank': (2, 2), 'gaps': (near(1, 101), None)}


def test_two_classes():
    # Car 1 of the other class has laps of 200 s: at 3.40, passes 3.5 in 20 s. Car 2 (own class) at
    # 3.10 in 40 s, car 3 (other) at 3.20 in 60 s, car 4 (own class) at 2.80 in 70 s.
    traffic = field(now_at(3.30), now_at(3.40, 200), now_at(3.10), now_at(3.20, 200), now_at(2.80),
                    classes=[7, 8, 7, 8, 7])
    found = comeback(traffic, 0, 3.5, 30)
    assert found['all'] == {'rank': (3, 3), 'gaps': (near(2, 10), near(3, 10))}
    assert found['class'] == {'rank': (2, 2), 'gaps': (near(2, 10), near(4, 20))}
    assert found['road'] == (near(2, 10), near(3, 10))
    found = comeback(traffic, 0, 3.5, 15)                            # 35 s: car 2 not yet there
    assert found['all'] == {'rank': (2, 2), 'gaps': (near(1, 15), near(2, 5))}
    assert found['class'] == {'rank': (1, 1), 'gaps': (None, near(2, 5))}
    # For car 1, back after 20 + 45 s, only car 3 is in its class. Car 0 passes in 20 s.
    found = comeback(traffic, 1, 3.5, 45)
    assert found['all'] == {'rank': (4, 4), 'gaps': (near(3, 5), near(4, 5))}
    assert found['class'] == {'rank': (2, 2), 'gaps': (near(3, 5), None)}


def test_every_car_at_its_own_speed_through_each_part_of_the_lap():
    # Car 1 drives two_speeds with laps of 60 s: at 300 s it is at 5.0, at 5.5 in 20 s and at 6.5
    # in 80 s. Car 0 is at 4.95 and back at 5.5 after 55 + 24 = 79 s.
    found = comeback(field(now_at(4.95), two_speeds), 0, 5.5, 24)
    assert found['road'] == (near(1, 59), near(1, 1))
    assert found['all']['gaps'] == (near(1, 59), None)


# --- cars without a forecast -----------------------------------------------

def test_a_car_without_a_forecast_is_named_and_the_rank_a_range():
    # Car 1 is ahead for sure, 10 s. Car 2 is on pit road at 3.20: 30 s from the place, it may be
    # ahead. Car 3 does the same at 2.95: 55 s away, it cannot be.
    traffic = field(now_at(3.30), now_at(3.10), pits(3.20), pits(2.95))
    assert traffic.state.tolist() == [DRIVING, DRIVING, PIT, PIT]
    found = comeback(traffic, 0, 3.5, 30)
    assert found['all'] == {'rank': (2, 3), 'gaps': (near(1, 10), None)}
    assert found['class']['rank'] == (2, 3)
    assert found['unknown'] == {2: 'Boxengasse', 3: 'Boxengasse'}
    assert found['unclear'] == [2]
    assert found['road'] == (near(1, 10), near(1, 90))               # neither of them
    assert comeback(traffic, 0, 3.5, 34.9)['unclear'] == [2]         # 54.9 s
    assert comeback(traffic, 0, 3.5, 35.1)['unclear'] == [2, 3]


def test_the_range_of_the_class_holds_only_the_class():
    traffic = field(now_at(3.30), pits(3.20), pits(3.20), classes=[7, 8, 7])
    found = comeback(traffic, 0, 3.5, 30)
    assert (found['all']['rank'], found['class']['rank']) == ((1, 3), (1, 2))


@pytest.mark.parametrize('last, unclear', [(2.852, [1]), (2.84, [])])
def test_a_car_out_of_sight_may_have_driven_on(last, unclear):
    # Last seen 15 s ago, so 50 + 15 s have passed by then. From 2.852 it is 64.8 s, from 2.84 66 s.
    gone = lambda t: at(last - 2.85 + t / 1000) if t <= 2850 else GONE
    traffic = field(now_at(3.30), gone)
    assert (traffic.progress[1], traffic.age[1]) == (pytest.approx(last), pytest.approx(15))
    found = comeback(traffic, 0, 3.5, 30)
    assert (found['unclear'], found['unknown']) == (unclear, {1: 'nicht sichtbar'})
    assert found['all']['rank'] == (1, 1 + len(unclear))


def test_the_fastest_sectors_of_any_car_decide_what_is_possible():
    # Car 1 on pit road at 2.95, 55 s away at its own speed. Car 2 has laps of 50 s: 27.5 s for that.
    traffic = field(now_at(3.30), pits(2.95), now_at(8.0, 50))
    assert comeback(traffic, 0, 3.5, 7.4)['unclear'] == []           # 27.4 s
    assert comeback(traffic, 0, 3.5, 7.6)['unclear'] == [1]


def test_a_car_that_stands_past_the_place_is_ahead_but_not_on_the_road():
    # It reached 3.60 at 260 s and stands there. It passed 3.5 ten seconds before that, 50 s before now.
    traffic = field(now_at(3.30), lambda t: at(min(1. + t / 1000, 3.6)))
    assert traffic.state[1] == STANDING
    found = comeback(traffic, 0, 3.5, 30)
    assert found['all'] == {'rank': (2, 2), 'gaps': (near(1, 100), None)}
    assert found['road'] == (None, None)
    assert (found['unknown'], found['unclear']) == ({1: 'steht'}, [])


def test_a_missing_sector_on_the_way():
    traffic = field(*FIELD)
    traffic.sectors[2, 20] = np.nan                                  # 0.40 to 0.42, car 2 is at 3.15
    found = comeback(traffic, 0, 3.5, 30)
    assert (found['unknown'], found['unclear']) == ({2: NO_SECTORS}, [2])
    assert found['all'] == {'rank': (3, 4), 'gaps': (near(3, 4), near(4, 55))}
    # Beyond the place it does not touch the rank, only who comes next on the road.
    traffic = field(now_at(3.30), now_at(3.15))
    traffic.sectors[1, 30] = np.nan
    found = comeback(traffic, 0, 3.5, 30)
    assert (found['unknown'], found['unclear']) == ({1: NO_SECTORS}, [])
    assert (found['all']['rank'], found['road']) == ((2, 2), (near(1, 15), None))


def test_a_sector_nobody_has_a_time_for():
    traffic = field(now_at(3.30), lambda t: at(min(t / 1000, 1.)))   # stands 2.5 laps back
    assert comeback(traffic, 0, 3.5, 30)['unclear'] == []
    traffic.sectors[:, 45] = np.nan                                  # then nothing can be ruled out
    assert comeback(traffic, 0, 3.5, 30)['unclear'] == [1]


def test_laps_not_counted_yet():
    traffic = field(now_at(3.30), lambda t: (-1, .5 + t / 1e4, False, 3))
    found = comeback(traffic, 0, 3.5, 30)
    assert (found['unknown'], found['unclear'], found['all']['rank']) == ({1: NOT_COUNTED}, [1], (1, 2))
    traffic = field(now_at(3.30), lambda t: (-1, .5, True, 3))       # waits in the pit lane
    assert comeback(traffic, 0, 3.5, 30)['unknown'] == {1: 'Boxengasse'}


def test_the_last_passing_was_not_seen():
    # Car 1 is at 3.90, but nobody saw it at 3.5; it is there again in 60 s.
    traffic = field(now_at(3.30), now_at(3.90))
    traffic.passed[1].clear()
    found = comeback(traffic, 0, 3.5, 30)
    assert (found['unknown'], found['all']) == ({1: NOT_SEEN}, {'rank': (2, 2), 'gaps': (None, None)})
    assert found['road'] == (None, near(1, 10))
    # After 60 s that does not matter any more.
    found = comeback(traffic, 0, 3.5, 45)
    assert (found['unknown'], found['road']) == ({}, (near(1, 5), near(1, 95)))


def test_a_slot_that_was_never_seen_is_no_car():
    found = comeback(field(*FIELD, lambda t: GONE), 0, 3.5, 30)
    assert (found['unknown'], found['all']['rank']) == ({}, (4, 4))


def test_no_forecast_for_the_car_itself():
    assert comeback(field(now_at(3.30), until=500), 0, 1.5, 30) is None     # at 0.8: sectors missing
    gone = lambda t: now_at(3.30)(t) if t < 2990 else GONE
    assert comeback(field(gone), 0, 3.5, 30) is None
    uncounted = lambda t: (-1, .3, False, 3)
    assert comeback(field(uncounted), 0, 3.5, 30) is None
    assert 'Keine Vorhersage' in describe(None)


def test_from_the_pit_entry():
    # The state of the stopping car is pit lane by then; its times through the sectors are known.
    car = lambda t: now_at(3.30)(t) if t < NOW else at(3.30, pit=True)
    traffic = field(car, *FIELD[1:])
    assert traffic.state[0] == PIT
    assert comeback(traffic, 0, 3.5, 30)['all']['rank'] == (4, 4)


# --- the free gap ----------------------------------------------------------

def test_a_free_gap_after_some_delay():
    # Car 3 passes 4 s before the return, the next car 48 s after it.
    traffic = field(*FIELD)
    assert comeback(traffic, 0, 3.5, 30, clear=3.9)['free'] == 0
    assert comeback(traffic, 0, 3.5, 30, clear=4.9)['free'] == 1.0
    assert comeback(traffic, 0, 3.5, 30, clear=4.6, step=.25)['free'] == .75
    # 24.9 s to both: after 46 + 24.9 = 70.9 s, 21 s more, and before 98 - 24.9 s.
    assert comeback(traffic, 0, 3.5, 30, clear=24.9)['free'] == 21.0
    assert comeback(traffic, 0, 3.5, 30, clear=24.9, limit=21)['free'] == 21.0
    assert comeback(traffic, 0, 3.5, 30, clear=24.9, limit=20.9)['free'] is None
    # 27 s to both do not fit between 46 and 98 s, nor between 105 and 135 s.
    assert comeback(traffic, 0, 3.5, 30, clear=27, limit=90)['free'] is None


def test_a_free_gap_after_the_next_cars_have_passed():
    # 3 s to both: no gap between 3, 5 and 8 s, so 3 s after the third, 10 s from 1 s.
    passings = [(1, 3.), (2, 5.), (3, 8.), (4, 20.)]
    assert free_gap(passings, 1, clear=3, limit=15, step=1) == 10
    assert free_gap(passings, 1, clear=3, limit=9, step=1) is None
    assert free_gap(passings, 1, clear=1, limit=9, step=1) == 0
    assert free_gap(passings, 21, clear=1, limit=9, step=1) == 0     # nobody behind
    assert free_gap([], 1) == 0


def test_a_car_that_passes_twice_within_the_delay():
    # Car 1 passes in 35, 135 and 235 s: 49 s to both fit in from 84 s on, 51 s never.
    traffic = field(now_at(3.30), now_at(3.15))
    assert comeback(traffic, 0, 3.5, 30, clear=49, limit=140)['free'] in (34.0, 34.5)
    assert comeback(traffic, 0, 3.5, 30, clear=51, limit=140)['free'] is None


# --- the uncertainty -------------------------------------------------------

def test_the_loss_with_its_uncertainty():
    low, middle, high = rejoin(field(*FIELD), 0, .5, 24.9, 10)
    assert [f['loss'] for f in (low, middle, high)] == pytest.approx([14.9, 24.9, 34.9])
    assert [f['seconds'] for f in (low, middle, high)] == pytest.approx([34.9, 44.9, 54.9])
    assert low['all'] == {'rank': (2, 2), 'gaps': (near(1, 36.9), near(2, .1))}
    assert middle['all'] == {'rank': (3, 3), 'gaps': (near(2, 9.9), near(3, 1.1))}
    assert high['all'] == {'rank': (4, 4), 'gaps': (near(3, 8.9), near(4, 50.1))}
    # 2 s clear: 48 s is the first after car 3 at 46 s. From 34.9 s: 2 s after car 2 at 35 s is 37.4.
    assert [f['free'] for f in (low, middle, high)] == [2.5, 3.5, 0]
    assert middle['place'] == 3.5


def test_no_loss_below_zero():
    traffic = field(*FIELD)
    assert [f['loss'] for f in rejoin(traffic, 0, .5, 5, 8)] == [0, 5, 13]
    assert [f['loss'] for f in rejoin(traffic, 0, .5, 0)] == [0, 0, 0]
    for loss, uncertainty in ((-1, 0), (NAN, 0), (np.inf, 0), (5, -1), (5, NAN)):
        with pytest.raises(ValueError, match='Zahlen ab 0'):
            rejoin(traffic, 0, .5, loss, uncertainty)


def test_the_search_is_passed_on():
    assert [f['free'] for f in rejoin(field(*FIELD), 0, .5, 30, clear=4.9)] == [1.0] * 3


# --- no future, and the text -----------------------------------------------

def test_a_truncated_recording_gives_the_same_forecast():
    short, long, told = field(*FIELD), Traffic(HZ), None
    for tick in range(NOW + 300):
        if tick == NOW + 1:
            told = rejoin(long, 0, .5, 24.9, 10)
        # The long one is told something else after that.
        drive(long, [tick], *(FIELD if tick <= NOW else [lambda t: at(1.01, pit=True)] * 5))
    assert told == rejoin(short, 0, .5, 24.9, 10)
    assert told[1]['all']['rank'] == (3, 3)


def test_text():
    traffic = field(now_at(3.30), now_at(3.10), pits(3.20), classes=[7, 8, 7])
    assert describe(comeback(traffic, 0, 3.5, 30, clear=10.9)).splitlines() == [
        'Verlust 30.0 s: in 50.0 s bei Fortschritt 3.500',
        '  Platz 2 bis 3 nach Fortschritt: vorn Auto 1 10.0 s, hinten niemand bekannt',
        '  Klasse: Platz 1 bis 2: vorn niemand bekannt, hinten niemand bekannt',
        '  Auf der Strecke: vorn Auto 1 10.0 s, hinten Auto 1 90.0 s',
        '  Freie Lücke (10.9 s nach vorn und hinten): nach 1 s mehr',
        '  Ohne Vorhersage, fehlen auf der Strecke: Auto 2 (Boxengasse)',
        '  Platz deshalb offen um: Auto 2',
        '  Angenommen: die anderen fahren durch. Ihre Stopps sind nicht vorhergesehen.']
    text = describe(comeback(field(*FIELD), 0, 3.5, 30, clear=27))
    assert 'keine bis 30 s mehr' in text
    assert 'Ohne Vorhersage' not in text and 'offen um' not in text
    assert '  Platz 4 nach Fortschritt: vorn Auto 3 4.0 s, hinten Auto 4 55.0 s' in text.splitlines()


# --- the measurement: what really happened ---------------------------------

def run_of(*ways, state=None, classes=None):
    """A recording of a few rows, one second apart, given as progress per car."""
    progress = np.array(ways, dtype=float)
    return {'progress': progress, 'state': np.full(progress.shape, DRIVING) if state is None else np.array(state),
            'now': np.arange(progress.shape[1], dtype=float), 'classes': np.array(classes or [7] * len(ways)),
            'end': progress.shape[1] - 1}


def test_recorded_passings():
    # 0.04 a second: 1.5 is passed at 2.5 s.
    run = run_of([1.40, 1.44, 1.48, 1.52, 1.56])
    assert replay.crossings(run, 0, 1.5) == [(pytest.approx(2.5), pytest.approx(2.5), True)]
    # The same place asked for a lap earlier and later is passed, on another lap.
    assert [mine for _, _, mine in replay.crossings(run, 0, .5)] == [False]
    assert [mine for _, _, mine in replay.crossings(run, 0, 2.5)] == [False]
    assert replay.crossings(run, 0, 1.6) == []
    # Put back before the place and past it again: twice.
    run = run_of([1.48, 1.52, 1.46, 1.54])
    assert [early for early, _, _ in replay.crossings(run, 0, 1.5)] == pytest.approx([.5, 2.5])
    # The return is the first one after the decision.
    assert [replay.arrival(run, 0, 1.5, row) for row in (0, 1, 3)] == pytest.approx([.5, 2.5, NAN], nan_ok=True)
    # Put past it in sight: no passing. After the race: none either.
    assert replay.crossings(run_of([1.3, 1.42]), 0, 1.4) == []
    run = run_of([1.40, 1.44, 1.48, 1.52])
    run['end'] = 2
    assert replay.crossings(run, 0, 1.5) == []


def test_a_passing_out_of_sight_is_a_span():
    # Last seen at 1 s, seen again at 4 s, whatever the distance.
    run = run_of([1.40, 1.44, 1.44, 1.44, 1.70, 1.74], state=[[DRIVING, DRIVING, UNSEEN, UNSEEN, DRIVING, DRIVING]])
    assert replay.crossings(run, 0, 1.5) == [(1., 4., True)]


def test_a_side_is_open_where_a_hidden_passing_may_be_nearer():
    def sides(*vague):
        return ['offen' if gap[0] is None else gap
                for gap in replay.real_gaps([(1, 10., 10.), (2, 30., 30.), *vague], 20.)]
    assert sides() == [(1, 10.), (2, 10.)]
    assert sides((3, 5., 9.), (4, 31., 40.)) == [(1, 10.), (2, 10.)]
    assert sides((3, 5., 11.)) == ['offen', (2, 10.)]
    assert sides((3, 29., 35.)) == [(1, 10.), 'offen']
    assert sides((3, 19., 21.)) == ['offen', 'offen']
    ahead, behind = replay.real_gaps([(3, 5., 9.)], 20.)             # nobody seen on either side
    assert ahead[0] is None and np.isnan(ahead[1]) and behind is None


def test_the_recorded_rank_and_gaps():
    # 0.04 a second. Car 0 would be at 1.5 at 3.0 s. Car 1 passed it at 0.9 s, car 2 at 2.1 s but is in
    # the pit lane at 3 s, car 3 (other class) passes at 4.6 s, car 4 is a lap down and passes at 3.9 s.
    seconds = np.arange(8)
    ways = [np.full(8, 1.2), *(1.5 + .04 * (seconds - t) for t in (.9, 2.1, 4.6)), .5 + .04 * (seconds - 3.9)]
    state = np.full((5, 8), DRIVING)
    state[2, 3:] = PIT
    run = run_of(*ways, state=state, classes=[7, 7, 7, 8, 7])
    passes = {o: replay.crossings(run, o, 1.5) for o in range(1, 5)}
    real = replay.truth(run, 0, 1.5, passes, 3.)
    assert real['row'] == 3
    assert real['road'] == (near(1, 2.1), near(4, .9))
    assert real['all'] == {'rank': 3, 'gaps': (near(2, .9), near(3, 1.6))}
    assert real['class'] == {'rank': 3, 'gaps': (near(2, .9), None)}
    assert real['free'] == 4.0                                       # 2 s after car 3 is 6.6 s
    # Out of sight: not on the road, but the rank stays. Standing on the track: there.
    for how, ahead in ((UNSEEN, near(1, 2.1)), (STANDING, near(2, .9))):
        run['state'][2, 3:] = how
        again = replay.truth(run, 0, 1.5, passes, 3.)
        assert (again['road'][0], again['all']['rank']) == (ahead, 3)
    # With car 1 in the other class only car 2 is ahead in the own one.
    run['classes'] = np.array([7, 8, 7, 8, 7])
    real = replay.truth(run, 0, 1.5, passes, 3.)
    assert (real['all']['rank'], real['class']['rank']) == (3, 2)


def test_errors_need_both_sides_and_one_rank():
    found = {'road': ((1, 5.), (2, 7.)), 'all': {'rank': (3, 3), 'gaps': ((1, 5.), None)}, 'class': {'rank': (1, 2)}}
    real = {'road': ((4, 3.), (None, NAN)), 'all': {'rank': 5, 'gaps': (None, (3, 2.))}, 'class': {'rank': 1}}
    np.testing.assert_array_equal(replay.errors(found, real), [2, NAN, NAN, NAN, -2, NAN])


# --- the measurement: a whole recording ------------------------------------

def stopping(tick):
    """Laps of 40 s from 0.5 on. On pit road from 2.95 (98 s) to 3.05, where it
    stands at 3.0 from 100 to 110 s. Off at 112 s, at 3.15 at 116 s."""
    moved = tick if tick < 1000 else max(1000, tick - 100)
    return at(.5 + moved / 400, pit=980 <= moved < 1020)


def test_a_real_stop():
    # Laps of 40 s. 3.15 is passed by car 1 at 112 s and by car 2 at 118 s. Car 3 would pass it at
    # 110 s, but is gone from 105 s on.
    cars = [stopping, steady(40, .35), steady(40, .20), lambda t: steady(40, .40)(t) if t < 1050 else GONE]
    result = replay.measure(recorded(cars, ticks=1801), HZ)
    stop, = result['stops']
    assert (stop['car'], stop['row'], stop['out']) == (0, 980, 1120)
    assert (stop['place'], stop['way']) == (pytest.approx(3.15), pytest.approx(.2))
    assert stop['loss'] == pytest.approx(10)                         # 18 s instead of 0.2 x 40 s
    assert stop['real']['all'] == {'rank': 2, 'gaps': (near(1, 4), near(2, 2))}
    assert stop['halted'] == [3]
    # At the entry nobody knew that car 3 would vanish: it counts as ahead.
    assert stop['after']['all'] == {'rank': (3, 3), 'gaps': (near(1, 4), near(2, 2))}
    assert [f['loss'] for f in stop['before']] == [20, 28, 36]
    assert stop['before'][1]['seconds'] == pytest.approx(36)
    assert [f['loss'] for f in stop['reference']] == [pytest.approx(10), 28]
    text = replay.report(result, np.arange(1801)).replace('-0.00', '+0.00')
    assert 'Auto 0: Einfahrt Tick 980, Ausfahrt Tick 1120, zurück bei Fortschritt 3.150, 0.200 Runden' in text
    assert 'Gemessener Verlust 10.00 s' in text
    assert 'Wirklich: Platz 2, Klasse 2; auf der Strecke vorn Auto 1 4.00 s, hinten Auto 2 2.00 s' in text
    assert '(nicht vorhersehbar): Auto 3.' in text
    assert 'EINZELFALL' in text and 'RÜCKSCHAU' in text and 'SIMULATION' in text
    assert ('Fehler (Vorhersage minus wirklich): Strecke vorn +0.00 s, Strecke hinten +0.00 s, Rang vorn +0.00 s, '
            'Rang hinten +0.00 s, Platz +1, Platz Klasse +1') in text


@pytest.mark.parametrize('spoil', ['second stop', 'stop before', 'never back', 'first lap', 'from the garage'])
def test_what_is_no_stop_in_the_middle_of_driving(spoil):
    def car(tick):
        lap, share, pit, surface = stopping(tick)
        if spoil == 'from the garage' and 970 <= tick < 980:
            return GONE
        # 3.5 on the lap after the stop, 2.5 on the one before it.
        pit |= spoil == 'second stop' and 1300 <= tick < 1320 or spoil == 'stop before' and 800 <= tick < 820
        return lap, share, pit, surface
    start = 620 if spoil == 'first lap' else 0                       # first seen at 2.05
    data = recorded([car, steady(40)], ticks=1400 if spoil == 'never back' else 1801)
    data = {name: values[start:] for name, values in data.items()}
    assert (980 - start) not in [stop['row'] for stop in replay.measure(data, HZ)['stops']]


def test_a_stop_without_a_forecast_is_said():
    # Car 0 is first seen at 1.95. By 2.95 the only sector without a clean time is the one it is in.
    data = {name: values[580:] for name, values in recorded([stopping, steady(40)], ticks=1801).items()}
    result = replay.measure(data, HZ)
    stop, = result['stops']
    assert (stop['car'], stop['row']) == (0, 400) and 'real' not in stop
    assert 'Keine Vorhersage oder die Rückkehr ist nicht aufgezeichnet.' in replay.report(result, data['SessionTick'])


def test_the_reference_moves_everybody_like_the_stopping_car():
    # Car 1 has laps of 50 s and is at 3.10: 0.4 from the place, 20 s for itself, 40 s at the
    # speed of car 0. Car 2 is at 3.52 with laps of 200 s: it passed 3.5 four seconds ago, at the
    # speed of car 0 two.
    traffic = field(now_at(3.30), now_at(3.10, 50), now_at(3.52, 200))
    own = comeback(traffic, 0, 3.5, 30)
    reference = comeback(traffic, 0, 3.5, 30, when=replay.as_now(traffic, 0))
    assert own['all'] == {'rank': (3, 3), 'gaps': (near(1, 30), None)}
    assert reference['all'] == {'rank': (3, 3), 'gaps': (near(1, 10), None)}
    assert own['road'] == (near(1, 30), near(1, 20))                 # 4.5 in 70 s
    assert reference['road'] == (near(1, 10), near(2, 48))           # 4.5 in 98 s
    assert passing(traffic, 2, 3.5) == pytest.approx(-4)
    assert replay.as_now(traffic, 0)(traffic, 2, 3.5) == pytest.approx(-2)


def imagined(result, second, car, loss):
    found, = [c for c in result['cases'] if (c['row'], c['car'], c['loss']) == (second * HZ, car, loss)]
    return found


def test_imagined_stops():
    # All with laps of 40 s: 0.178 laps are 7.12 s. Car 1 is 6 s behind car 0, car 2 is 20 s
    # behind it, gone from 100 s on. From 130 s on car 1 does 80 s a lap.
    def slower(tick):
        return at(.35 + min(tick, 1300) / 400 + max(tick - 1300, 0) / 800)
    cars = [steady(40, .5), slower, lambda t: steady(40)(t) if t < 1000 else GONE]
    result = replay.measure(recorded(cars, ticks=2001, racing=(0, 1801)), HZ)
    assert sorted({c['row'] for c in result['cases']}) == [300 * k for k in range(7)]
    assert {c['loss'] for c in result['cases']} == {20, 28, 40}
    # 60 s: back after 7.12 + 28 s. Car 1 passed the place 22 s before, car 2 eight.
    case = imagined(result, 60, 0, 28)
    assert (case['outcome'], case['found'][0]['seconds']) == ('frei', pytest.approx(35.12))
    assert case['real']['all'] == {'rank': 3, 'gaps': (near(2, 8), None)}
    assert case['errors'][0][:3] == pytest.approx([0, 0, 0], abs=1e-6)
    assert np.isnan(case['errors'][0][3]) and case['errors'][0][4:] == [0, 0]
    # With 40 s it is back at 107.12 s, when car 2 is gone; it has passed the place.
    case = imagined(result, 60, 0, 40)
    assert (case['outcome'], case['real']['all']['rank']) == ('hielt/verschwand', 3)
    # 120 s: car 1 is at 3.35, the place 3.678 is 0.328 away. 10 s to 3.6, then 0.078 x 80 = 6.24 s
    # instead of 3.12. The car is back after 27.12 s: 10.88 s instead of 14 s behind it.
    case = imagined(result, 120, 0, 20)
    assert case['outcome'] == 'frei'
    assert (case['found'][0]['road'][0], case['real']['road'][0]) == (near(1, 14), near(1, 10.88))
    assert case['errors'][0][0] == pytest.approx(3.12)
    # The race ends with the state at 180 s: the one at 150 s is back after 177.12, 185.12 and 197.12 s.
    assert [imagined(result, 150, 0, loss)['outcome'] for loss in (20, 28, 40)] == ['frei', 'Rennende', 'Rennende']
    assert imagined(result, 30, 0, 20)['outcome'] == 'ohne eigene Vorhersage'


def test_errors_of_forecast_and_reference():
    # At 120 s car 0 with laps of 40 s is at 3.5 and back at 3.678 after 7.12 + 28 = 35.12 s. Car 1
    # drives two_speeds and is at 2.0: 0.678 further it is after 20 + 0.178 x 80 = 34.24 s, at the
    # speed of car 0 after 27.12 s.
    result = replay.measure(recorded([steady(40, .5), two_speeds], ticks=1801), HZ)
    case = imagined(result, 120, 0, 28)
    assert case['real']['road'][0] == near(1, .88)
    assert [f['road'][0] for f in case['found']] == [near(1, .88), near(1, 8)]
    assert [e[0] for e in case['errors']] == pytest.approx([0, 7.12], abs=1e-6)


def test_imagined_stops_only_while_the_race_is_under_way():
    result = replay.measure(recorded([steady(40), steady(40, .5)], ticks=1801, racing=(650, 1500)), HZ)
    assert sorted({c['row'] for c in result['cases']}) == [650, 950, 1250]


def test_the_imagined_car_has_to_drive_itself():
    # Car 0 is in the pit lane from 62 s on, for good; its return would be 7.12 + 20 s from 60 s.
    cars = [lambda t: steady(40, .5)(t) if t < 620 else at(2.05, pit=True), steady(40)]
    result = replay.measure(recorded(cars, ticks=1201), HZ)
    assert imagined(result, 60, 0, 20)['outcome'] == 'Auto fuhr nicht durch'
    assert imagined(result, 60, 1, 20)['outcome'] == 'hielt/verschwand'  # for the other one it stopped


def test_a_halt_of_the_imagined_car_on_the_way():
    # It stands from 62 to 66 s and is at the place 4 s later than otherwise, or stops after it at 70 s.
    def halting(begin):
        return lambda t: at(.5 + (t if t < begin else max(begin, t - 40)) / 400)
    for begin, outcome in ((620, 'Auto fuhr nicht durch'), (700, 'frei')):
        result = replay.measure(recorded([halting(begin), steady(40)], ticks=1201), HZ)
        assert imagined(result, 60, 0, 20)['outcome'] == outcome


def test_a_car_that_comes_back_in_between():
    # Car 1 is out of sight from 55 to 65 s.
    cars = [steady(40, .5), lambda t: GONE if 550 <= t < 650 else steady(40)(t)]
    result = replay.measure(recorded(cars, ticks=1201), HZ)
    case = imagined(result, 60, 0, 20)
    assert (case['outcome'], list(case['found'][0]['unknown'])) == ('kam dazu', [1])


def test_the_forecasts_do_not_change_with_what_follows():
    cars = [stopping, steady(40, .35), two_speeds]
    short = replay.measure(recorded(cars, ticks=1001), HZ)
    long = replay.measure(recorded(cars, ticks=1801), HZ)
    assert len(short['cases']) > 10
    for a, b in zip(short['cases'], long['cases']):
        assert (a['row'], a['car'], a['loss'], a['found']) == (b['row'], b['car'], b['loss'], b['found'])


def test_without_a_race_or_a_channel():
    data = recorded([steady(40)], ticks=20, racing=(0, 0))
    with pytest.raises(ValueError, match='kein Rennen'):
        replay.measure(data, HZ)
    del data['CarIdxClass']
    with pytest.raises(ValueError, match='fehlt CarIdxClass'):
        replay.measure(data, HZ)


def test_report_counts_and_spreads():
    def made(loss, outcome, *errors, unknown=(), unclear=()):
        found = {'unknown': dict.fromkeys(unknown, 'steht'), 'unclear': list(unclear)}
        return {'row': 0, 'car': 1, 'loss': loss, 'outcome': outcome, 'real': None,
                'found': (None, None) if outcome == 'ohne eigene Vorhersage' else (found, found),
                **({'errors': errors} if errors else {})}

    def one(first, rank=NAN, mates=NAN):
        return [first, NAN, NAN, NAN, rank, mates]
    cases = [made(20., 'frei', one(1., 0., 1.), one(-2., 1., 1.), unknown=[4]),
             made(20., 'frei', one(-3., 0., 0.), one(4., -2., 0.), unknown=[4], unclear=[4]),
             made(20., 'frei', one(9.), one(NAN)), made(20., 'frei', one(NAN), one(9.)),
             made(40., 'hielt/verschwand', one(5.), one(7.)), made(40., 'Rennende', unknown=[3]),
             made(28., 'ohne eigene Vorhersage')]
    text = replay.report({'run': {}, 'stops': [], 'cases': cases}, [])
    rows = [' '.join(line.split()) for line in text.splitlines()]
    assert 'Keiner in dieser Aufzeichnung.' in rows
    assert 'EINZELFALL' not in text
    assert '20 s frei 4 2 = 50% 1 = 25%' in rows
    assert '40 s Rennende 1 1 = 100% 0 = 0%' in rows
    assert '28 s ohne eigene Vorhersage 1 – –' in rows
    # Sizes 1 and 3: median 2, 90 % 1 + 0.9 x 2. 2 and 4: 3 and 3.8. Only where both have one.
    assert rows[rows.index('Strecke vorn') + 2:][:2] == ['20 s frei 2 2.00 2.80 3.00 3.80',
                                                         '40 s hielt/verschwand 1 5.00 5.00 7.00 7.00']
    assert rows[rows.index('Platz') + 2] == '20 s frei 2 0.00 0.00 1.50 1.90'
    assert rows[rows.index('Platz Klasse') + 2] == '20 s frei 2 0.50 0.90 0.50 0.90'
    assert 'Eine Trefferquote gibt es für gedachte Stopps nicht' in text


def test_command(tmp_path, capsys):
    # The command takes 60 states a second: a lap of 400 states is 6.667 s, so 1800 states are 4.5 laps.
    folder, out = tmp_path / 'drive', tmp_path / 'cases.csv'
    write(folder, [recorded([steady(40)] * 2, ticks=50), recorded([steady(40, .5), steady(40)], ticks=5401)])
    assert replay.main([str(folder), str(out)]) == 0
    text = capsys.readouterr().out
    assert 'Sitzung 1, die letzte der Aufzeichnung' in text
    assert 'Keiner in dieser Aufzeichnung' in text
    with out.open(encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 4 * 2 * 3                                    # states 0, 1800, 3600, 5400
    assert {r['Simulation'] for r in rows} == {'gedachter Stopp'}
    row, = [r for r in rows if (r['Tick'], r['Auto'], r['Verlust_s']) == ('1800', '0', '20')]
    assert (row['Ausgang'], row['Zeit_s']) == ('frei', '185.000')
    # 20 s are 3 laps. Car 1 is half a lap or 3.333 s back: it has passed the place 16.667 s before
    # and then twice again, so on the road it was there 3.333 s before and is again 3.333 s later.
    assert (row['Platz'], row['Platz bis'], row['Platz wirklich']) == ('2', '2', '2')
    assert (row['Rang vorn Auto'], row['Rang vorn s'], row['Rang vorn s wirklich']) == ('1', '16.667', '16.667')
    assert (row['Strecke hinten s'], row['Strecke hinten s wirklich']) == ('3.333', '3.333')
    assert (row['Rang hinten Auto'], row['Rang hinten s wirklich']) == ('', '')
    assert [abs(float(row[f'Fehler {m} Strecke vorn'])) for m in replay.METHODS] == [0, 0]
    assert rows[0]['Ausgang'] == 'ohne eigene Vorhersage' and not rows[0]['Platz']
    assert rows[-1]['Ausgang'] == 'Rennende' and not rows[-1]['Platz wirklich']


def test_command_refuses(tmp_path, capsys):
    folder = tmp_path / 'drive'
    write(folder, [recorded([steady(40)], ticks=20, racing=(0, 0))])
    assert replay.main([]) == 2
    assert 'engineer.replay.rejoin' in capsys.readouterr().out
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
