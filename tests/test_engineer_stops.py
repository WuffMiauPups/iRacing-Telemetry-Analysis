"""When the others stop and how likely the return is free: the rules one by one, and the tables read from race results."""
from types import SimpleNamespace

import numpy as np
import pytest

from engineer.replay import field_stops
from engineer.strategy import stops as module
from engineer.strategy.calls import Engineer
from engineer.strategy.stops import FURTHER, GONE, REST, SHARE, Passages, Stops, complete, finish, near, rate
from engineer.strategy.traffic import DRIVING, PIT, SECTORS, STANDING, UNSEEN

LAP = 100.


def field(place, state=None, now=1000., lap=LAP, classes=None):
    size = len(place)
    state = np.full(size, DRIVING) if state is None else np.array(state)
    return SimpleNamespace(now=now, hz=60, own=0, classes=np.ones(size, int) if classes is None else np.array(classes), state=state,
                           progress=np.array(place, float), sectors=np.full((size, SECTORS), lap / SECTORS),
                           age=np.zeros(size), passed=[{} for _ in range(size)])


def blind(t, ranked=None):
    return SimpleNamespace(last={i: (t.now, t.progress[i], 1, True) for i in range(len(t.state)) if t.state[i] != UNSEEN},
                           ranked=set(range(len(t.state))) if ranked is None else set(ranked))


def outlook(t, visits=None, events=(), reach=5.2, laps=20, moment=60., stops=None, seen=None, **more):
    """The own car is on the back straight of lap 5, which is the last one with fuel, and back at .07 after `moment` seconds."""
    stops = stops or Stops(.9, [.07])
    stops.begun = stops.begun or 0.
    return stops.outlook(t, seen or blind(t), visits or {}, list(events), [(.07, moment)], reach, {i: laps for i in range(len(t.state))}, [30.], **more)


def test_the_later_the_more_of_those_still_out_come_in():
    assert [rate(lap, 0, 5, 20) for lap in (5, 4, 3)] == list(SHARE[:3])
    assert rate(6, 0, 5, 20) == SHARE[0]  # further than thought: any lap now
    assert rate(3, 0, 40, 60) == SHARE[-1]
    assert rate(8, 5, 5, 20) == SHARE[2]  # the tank was filled at the end of lap 5


def test_a_car_whose_fuel_lasts_hardly_ever_stops():
    assert rate(5, 0, 5, 5) == rate(3, 0, 12, 12) == REST
    assert rate(9, 5, 5, 10) == REST


def test_a_car_expected_two_seconds_away_is_near_half_the_time():
    assert near(0., .1) == pytest.approx(1.)
    assert near(2., .5) == pytest.approx(.5, abs=.01) == near(-2., .5)
    assert near(9., 1.) < 1e-9


def test_the_first_car_ends_the_race_for_all():
    t = field([10.5, 10.9, 9.2])
    assert finish(t, 250.) == {0: 14, 1: 14, 2: 13}  # car 1 is on lap 14 when the clock runs out
    assert finish(t, 250., 60.) == {0: 13, 1: 13, 2: 12}  # with a stop of the first car to come
    assert finish(t, None) == {} and finish(t, None, limit=3) == {0: 13, 1: 13, 2: 12}
    assert finish(t, 250., limit=1) == {0: 11, 1: 11, 2: 10}
    # Nobody drives more laps than the first car, not even a much faster one behind it.
    t.sectors[0] = 60. / SECTORS
    assert finish(t, 250.)[0] == 14
    # Out of the pits the last lap was slow, the usual one says more.
    t.sectors[1] = 140. / SECTORS
    assert finish(t, 250.)[1] == 13 and finish(t, 250., usual={1: 100.})[1] == 14


def test_the_first_car_out_of_sight_does_not_end_the_race():
    t = field([10.5, 14.])
    t.state[1] = UNSEEN
    assert finish(t, 240.)[0] == 13


def test_a_missing_sector_is_filled_by_the_class():
    t = field([1., 1., 1., 1.], classes=[1, 1, 1, 2])
    t.sectors[:, 7] = [np.nan, 2.2, 2.4, 9.]
    t.sectors[3, 8] = np.nan  # nobody else of its class
    filled = complete(t)
    assert filled.sectors[0, 7] == pytest.approx(2.3) and np.isnan(filled.sectors[3, 8])
    assert np.isnan(t.sectors[0, 7])  # what was measured stays as it is


def test_passages_do_not_mind_a_lost_tick():
    passages = Passages([.07])
    for now, place in ((10., 2.065), (10.5, 2.07), (11., 2.075), (111., 3.0749), (111.5, 3.0799)):
        t = field([place, 5.], now=now)  # a new object each time, as after a lost tick
        passages.feed(t)
    assert passages.times[0, .07] == {2: pytest.approx(10.5)}
    # Out of sight in between: nobody knows when it was there.
    passages = Passages([.07])
    passages.feed(field([2.065], now=10.))
    passages.feed(field([2.065], state=[UNSEEN], now=10.5))
    passages.feed(field([2.075], now=11.))
    assert not passages.times


def test_the_field_shows_how_far_it_gets():
    stops, laps = Stops(.9, [.07]), {car: 30 for car in range(1, 11)}
    assert stops.further([], 0, 10, laps) == pytest.approx(FURTHER)
    # Lap 10 is the last one with fuel by the own use. All of them drive on: they get further.
    events = [dict(car=car, lap=lap, entry=False) for car in laps for lap in range(1, 11)]
    weights = stops.further(events, 0, 10, laps)
    assert weights[0] < .001 and sum(weights) == pytest.approx(1.)
    # All come in on lap 9: that is one before the last for most, so they get no further than the own car.
    events = [dict(car=car, lap=lap, entry=lap == 9) for car in laps for lap in range(1, 10)]
    assert max(stops.further(events, 0, 10, laps)) == stops.further(events, 0, 10, laps)[0]


def test_stops_seen_in_this_race_correct_the_expected_loss():
    stops = Stops(.9, [.07])
    assert stops.shift(30.) == 0.
    stops.costs = {(1, 5): 33., (2, 5): 34., (3, 5): 35.}
    assert stops.shift(30.) == pytest.approx(2.)  # three count as much as the expectation
    stops.costs[4, 5] = 52.  # four new tyres
    assert stops.shift(30.) == pytest.approx(2.)


def seen(cost, stood, doubt=(3., 0.), whole=True):
    """Stops with what they cost and how long the cars stood."""
    stops = Stops(.9, [.07], doubt=doubt)
    stops.costs = {(car, 5): seconds for car, seconds in enumerate(cost, 1)}
    stops.stood.update({(car, 5): seconds for car, seconds in enumerate(stood, 1)})
    stops.whole = set(stops.costs) if whole else set()
    return stops


def test_the_others_show_what_the_way_through_the_pits_costs():
    # Thought were 20 s for the way and 8 s of service. They took 5 s longer than that on the way, 1.5 s of them as always.
    way, expected = 20., 20. + module.SLOWER + 8.
    more, left = seen([33., 33., 33.], [8.] * 3).lean(way, expected)
    assert 2.6 < more < 3.5 and left < 1.5
    alone, open_ = seen([33.], [8.]).lean(way, expected)
    assert 1.5 < alone < more and left < open_ < 3.
    # New tyres and repairs are standing, not the way.
    assert seen([33., 33., 53.], [8., 8., 28.]).lean(way, expected) == (pytest.approx(more), pytest.approx(left))
    assert seen([], []).lean(way, expected) == (0., 3.)
    # Where the way was measured there is nothing to learn.
    assert seen([33.] * 9, [8.] * 9, doubt=(0., 0.)).lean(way, expected) == (0., 0.)


def test_the_others_show_how_long_the_service_takes():
    way, expected = 20., 20. + module.SLOWER + 8.
    more, left = seen([way + module.SLOWER + 14.] * 4, [14.] * 4, doubt=(0., 4.)).lean(way, expected)
    assert 4. < more < 6. and left < 2.5
    # Two may have had something to repair.
    assert seen([way + module.SLOWER + 14.] * 2, [14.] * 2, doubt=(0., 4.)).lean(way, expected) == (0., 4.)


def test_stops_out_of_sight_show_only_what_they_cost_altogether():
    way, expected = 20., 20. + module.SLOWER + 8.
    more, left = seen([expected + 5.] * 3, [0.] * 3, doubt=(3., 4.), whole=False).lean(way, expected)
    assert 3. < more < 5. and left < 3.
    assert seen([expected + 5.] * 2, [0.] * 2, doubt=(3., 4.), whole=False).lean(way, expected) == (0., 5.)


def test_new_tyres_and_repairs_of_the_others_teach_nothing():
    # Most of them took new tyres, which is no reason to expect 21 more seconds for the own stop.
    way, expected = 20., 20. + module.SLOWER + 8.
    for doubt in ((3., 0.), (0., 4.), (3., 4.)):
        for whole in (True, False):
            tyres = seen([expected + 21.] * 5, [29.] * 5, doubt=doubt, whole=whole)
            assert abs(tyres.lean(way, expected)[0]) < .01
            fuel = seen([expected] * 3 + [expected + 21.] * 5, [8.] * 3 + [29.] * 5, doubt=doubt, whole=whole)
            assert abs(fuel.lean(way, expected)[0]) < .01


def test_a_loss_nobody_measured_makes_a_clear_road_less_sure():
    # It needs no stop and will be 6 seconds away if the loss is right.
    t = field([4.73, 5.07 - .54])
    sure, unsure = (outlook(t, laps=5, doubt=doubt)['chance'] for doubt in (0., 5.))
    assert sure > .95 and .6 < unsure < .9
    # A car that comes in, too, loses the same, whatever that is.
    t = field([4.73, 4.73 + .04])
    both = [outlook(t, doubt=doubt)['close'][0][:3] for doubt in (0., 5.)]
    assert both[0] == (pytest.approx(both[1][0], abs=.05), 1, True)


def test_nobody_knows_when_a_car_of_another_class_stops():
    t = field([4.73, 4.77, 4.77], classes=[1, 1, 2])
    found = outlook(t)
    assert found['due'] == [1]
    chances = {car: chance for chance, car, _, _ in found['close']}
    assert .05 < chances[2] < .3 * chances[1]


def test_what_a_stop_cost_is_told_from_the_own_laps_of_the_car():
    stops, visits = Stops(.9, [.07]), {1: [(4, 0)]}
    for now in np.arange(170., 480., .5):
        # It takes 27 seconds past the pits instead of the 17 its sectors say, and 30 more on lap 4.
        laps, rest = divmod(now, 110.)
        stop = now >= 420.
        at = laps + (rest / 100. if rest < 90. else .9 + (rest - 90.) / 20. * .1) if not stop else 3.9 + (now - 420.) / 60. * .2
        stops.feed(field([0., at], now=now), visits if stop else {})
    assert stops.costs == {(1, 4): pytest.approx(51. - 27., abs=1.)} and stops.whole == {(1, 4)}


def test_what_a_stop_cost_is_measured_on_the_road():
    stops, visits = Stops(.9, [.07]), {1: [(3, 0)]}
    for now in np.arange(270., 360., .5):
        # 30 seconds stood between the entry and the way out.
        place = min(now / LAP, 2.99) if now < 329. else (now - 30.) / LAP
        stops.feed(field([0., place], now=now), visits if now > 299. else {})
    assert stops.costs == {(1, 3): pytest.approx(30., abs=.6)} and stops.whole == {(1, 3)}
    assert stops.stood == {}  # stopped on the road, not in the pits


def test_how_long_a_car_stood_in_the_pits_and_whether_it_was_in_sight():
    for out_of_sight in (False, True):
        stops = Stops(.9, [.07])
        for now in np.arange(270., 360., .5):
            place = min(now / LAP, 2.99) if now < 329. else (now - 30.) / LAP
            gone = out_of_sight and 300. <= now < 310.
            stops.feed(field([0., place], [DRIVING, UNSEEN if gone else PIT if place > 2.98 and now < 335. else DRIVING], now=now),
                       {1: [(3, 0)]} if now > 299. else {})
        assert stops.costs == {(1, 3): pytest.approx(30., abs=.6)}
        assert stops.stood[1, 3] == pytest.approx(30. - 10.5 * out_of_sight, abs=.6)
        assert stops.whole == (set() if out_of_sight else {(1, 3)})


def test_a_lone_car_far_away_leaves_the_return_free():
    assert outlook(field([4.73, 4.0]))['chance'] > .95


def test_a_car_that_needs_no_stop_is_where_it_was():
    # Back at .07 in 60 seconds: 5.07 is 34 seconds away for the own car without the stop.
    t = field([4.73, 5.07 - .60])
    found = outlook(t, laps=5)
    chance, car, stops, seconds = found['close'][0]
    assert found['chance'] < .1 and (car, stops) == (1, False) and abs(seconds) < .01
    assert found['due'] == []


def test_a_car_that_has_to_stop_too_will_not_be_there():
    # The same car, but this is the last lap it can reach, too.
    t = field([4.73, 5.07 - .60])
    found = outlook(t, reach=5.2, laps=20)
    assert found['due'] == [1] and found['chance'] > .6


def test_a_full_field_on_the_same_fuel_comes_back_together():
    t = field([4.73] + [4.73 + gap / LAP for gap in (-5., -4., -3., 3., 4., 5.)])
    assert outlook(t)['chance'] < .5 < outlook(t, laps=5)['chance']


def test_a_car_in_the_pits_comes_out_after_the_rest_of_its_stop():
    # It is in for 5 of its 30 seconds. Without the stop it needs 8.76 to .07, so 34 of them are left.
    t = field([4.73, 4.99], state=[DRIVING, PIT])
    stops = Stops(.9, [.07])
    stops.drove = {1: t.now - 5.}
    assert outlook(t, {1: [(5, (t.now - 5.) * 60)]}, moment=33.8, stops=stops)['chance'] < .5
    stops = Stops(.9, [.07])
    stops.drove = {1: t.now - 5.}
    assert outlook(t, {1: [(5, (t.now - 5.) * 60)]}, moment=70., stops=stops)['chance'] > .95


def test_parked_cars_do_not_count():
    for state in (PIT, STANDING):
        t = field([4.73, 5.07 - .60], state=[DRIVING, state])
        stops = Stops(.9, [.07])
        stops.drove = {1: t.now - GONE - 1.}
        found = outlook(t, laps=5, stops=stops)
        assert (found['chance'], found['hidden']) == (1., [])


def lost(road=True, ago=20.):
    """Car 1 went out of sight so long ago, on the road or in the pits."""
    t = field([4.73, 3.2], state=[DRIVING, UNSEEN])
    seen = blind(t)
    seen.last[1] = (t.now - ago, 3.2, 1, road)
    return t, seen


def test_a_car_out_of_sight_is_hidden_until_it_must_be_out_of_the_race():
    stops = Stops(.9, [.07])
    for ago, hidden in ((20., {1}), (GONE - 1., {1}), (GONE + 1., set())):
        t, seen = lost(ago=ago)
        assert stops.hidden(t, seen) == hidden and stops.gone(t, seen) == {1} - hidden
    # Out of sight for a moment it is taken to have driven on.
    t, seen = lost(ago=5.)
    assert stops.hidden(t, seen) == stops.gone(t, seen) == set()
    # It went away from the pits: retired.
    t, seen = lost(road=False)
    assert stops.hidden(t, seen) == set() and stops.gone(t, seen) == {1}


def test_with_cars_coming_back_nobody_is_taken_to_be_out():
    # The sim sends some of the cars only: another one was just back on the road after a while.
    stops = Stops(.9, [.07])
    for now in (900., 910., 920., 930.):
        there = now in (900., 930.)
        stops.feed(field([now / LAP, 3.2, 3.5], state=[DRIVING, DRIVING, DRIVING if there else UNSEEN], now=now), {})
        assert stops.returned == (930. if now == 930. else None)
    for road in (True, False):
        t, seen = lost(road=road, ago=GONE + 50.)
        assert stops.hidden(t, seen) == {1}


def test_he_still_knows_who_was_out_of_sight_when_pit_road_is_found():
    engineer = Engineer(dict(enter=.98, entry=.9, points=dict(B=dict(share=.07)), doubt=(3., 0.)), str)
    for now in (900., 910., 920., 930.):
        there = now in (900., 930.)
        engineer.stops.feed(field([now / LAP, 3.2], state=[DRIVING, DRIVING if there else UNSEEN], now=now), {})
    engineer.stops.costs[1, 5] = 30.
    engineer.base(dict(enter=.96, entry=.88, points=dict(B=dict(share=.05)), doubt=(1., 0.)))
    stops = engineer.stops
    assert (stops.gate, stops.enter, stops.share, stops.doubt) == (.96, .88, .05, (1., 0.))
    assert stops.returned == 930. and stops.costs == {}  # what was measured from another place is worth nothing


def test_a_pause_in_the_data_makes_no_car_come_back():
    stops = Stops(.9, [.07])
    for now in (900., 1000.):
        stops.feed(field([4., 3.5], now=now), {})
    assert stops.returned is None


def test_a_car_with_a_place_that_was_never_in_sight_stays_hidden():
    t = field([4.73, np.nan], state=[DRIVING, UNSEEN], now=5000.)
    stops = Stops(.9, [.07])
    assert stops.hidden(t, blind(t)) == {1} and stops.gone(t, blind(t)) == set()
    assert stops.hidden(t, blind(t, ranked=[0])) == set()


# The tables of field_stops.

def car(stop, start=0., pace=100., laps=20, loss=30., gap=None):
    """A lap chart as race() makes it: {lap: (time at the line, lap time, events)}, with a stop at the end of a lap."""
    out, at = {0: (start, 0., set())}, start
    for lap in range(1, laps + 1):
        took = pace + (loss - 25. if lap == stop else 25. if stop and lap == stop + 1 else 0.)
        at += took
        out[lap] = (at, took, {'pitted'} if stop and lap in (stop, stop + 1) else set())
    return out


def test_the_lap_out_of_the_pits_is_no_second_stop():
    assert field_stops.visits(car(8)) == [8] and field_stops.visits(car(None)) == []
    twice = car(8)
    twice[15][2].add('pitted')
    assert field_stops.visits(twice) == [8, 15]
    assert field_stops.single(car(8)) == 8 and field_stops.single(twice) is None
    assert field_stops.single(car(2)) is None  # that early it is damage
    assert field_stops.cost(car(8), 8) == pytest.approx(30.)


def week(stops, **more):
    return dict(track=1, name='x', laps=20, group=(1, 1, 1), cars=[car(stop, start=i * 5., **more) for i, stop in enumerate(stops)])


def test_the_share_that_comes_in_is_counted_over_those_still_out():
    weeks = field_stops.groups([week([10] * 10 + [9] * 30 + [8] * 10), week([9] * 20)])
    assert [last for last, _ in weeks.values()] == [10]
    table = field_stops.shares(weeks)
    assert table[0] == (1., 10) and table[1] == (50 / 60, 60) and table[2] == (10 / 70, 70) and table[3] == (0., 70)
    assert field_stops.groups([week([9] * 20)]) == {}  # too few to tell the last lap


def test_who_was_held_up_and_ahead_afterwards():
    def pair(mine, his):
        return dict(week([]), cars=[car(mine, start=.5), car(his, start=0.)])
    weeks = {(1, 1, 1): (10, [pair(8, 9), pair(9, 8), pair(8, 8)])}
    assert field_stops.held_up(weeks) == {'first': (0., 1), 'later': (0., 1), 'same lap': (0., 1)}
    quick = pair(9, 8)
    quick['cars'][0] = car(9, start=.5, loss=28.)
    assert field_stops.held_up({(1, 1, 1): (10, [quick])}) == {'later': (1., 1)}


def test_the_forecast_is_checked_against_the_line_after_the_lap_out():
    # A field in step, five seconds apart, all on the last lap or the one before: free for all by 5 seconds.
    weeks = {(1, 1, 1): (10, [week([9, 10] * 6)])}
    rows = field_stops.check(weeks)
    assert len(rows) == 12 and all(0 <= chance <= 1 for chance, _ in rows)
    assert module.SHARE[0] > .9 and sum(module.FURTHER) == pytest.approx(1.)
