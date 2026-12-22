"""Plans A, B and C: feasible, no more stops than needed, and held to their uncertainty.

Every case here is made up, nothing of it was driven. The expected values are
worked out by hand in the comments, or come from driven(), which takes the
tank around lap by lap for every set of stop laps and knows none of the
formulas of the module.
"""
import itertools
import random
from dataclasses import replace

import pytest

from engineer.strategy.plans import (PARALLEL, SERIAL, UNKNOWN, Race, Value, check_stops, evaluate, find_service,
                                     fresh_tyres, main, predict_standing, predict_stop, replan, service_parts,
                                     surely_faster, variants)

# 20 l, 3 l a lap, 12 laps, 30 l tank, 1.5 l reserve: one stop. Laps of 90 s,
# 25 s for driving through, 2.5 l/s, a litre saved per lap costs 2 s a lap.
ONE = Race(fuel=20, per_lap=3, laps_left=12, capacity=30, reserve=1.5, refuel=True, limit=2,
           lap_time=90, drive=25, rate=2.5, price=2, service=PARALLEL)


def near(value, off=1e-9):
    return pytest.approx(value, abs=off)


def test_no_stop_is_a_plan_a():
    # 40 l for 12 laps at 3 l leave 4 l. 12 * 90 s.
    found = variants(replace(ONE, fuel=40))
    a = found['A']
    assert (a['stops'], a['laps'], a['litres'], a['window'], a['why']) == (0, (), (), None, None)
    assert (a['left'], a['time'], a['low'], a['high']) == (near(4), near(1080), near(1080), near(1080))
    assert (found['B'], found['C']) == (None, None)
    assert found['reasons'] == {'B': 'reicht ohne Sparen', 'C': 'reicht ohne Sparen'}
    # It needs no rule, no tank size and no pit times.
    assert variants(Race(40, 3, 12, reserve=1.5, lap_time=90))['A']['time'] == near(1080)


def test_one_stop():
    found = variants(ONE)
    # A: after lap 6 there are 2 l left, 6 laps and the reserve need 19.5 l:
    # 17.5 l, 7 s. 12 * 90 + 25 + 7 = 1112.
    a = found['A']
    assert (a['stops'], a['laps'], a['window'], a['litres']) == (1, (6,), (3, 6), (near(17.5),))
    assert (a['per_lap'], a['saved'], a['left'], a['time']) == (near(3), 0, near(1.5), near(1112))
    assert (a['gain'], a['better'], a['robust']) == (None, False, None)
    # B: a seventh lap before the stop takes 18.5 / 7 = 2.643 l a lap. Lap 2
    # takes ten laps on a full tank, 2.85 l a lap, so 0.15 l less are enough.
    # After lap 2 there are 14.3 l, 28.5 + 1.5 are needed: 15.7 l, 6.28 s.
    # 0.15 l cost 0.3 s a lap, 3.6 s: 1080 + 3.6 + 25 + 6.28 = 1114.88.
    b = found['B']
    assert (b['stops'], b['laps'], b['window'], b['litres']) == (1, (2,), (2, 6), (near(15.7),))
    assert (b['saved'], b['per_lap'], b['why']) == (near(0.15), near(2.85), 'Stoppfenster')
    assert (b['time'], b['gain'], b['better']) == (near(1114.88), near(-2.88), False)
    # C: 18.5 l for 12 laps, 1.4583 l less, 35 s: 1115, 3 s more than A. With
    # nothing uncertain that is slower for sure, so C is not shown.
    assert found['C'] is None
    assert found['reasons'] == {'C': 'nicht schneller als ein Plan mit weniger Sparen'}
    # At 1 s a litre it is 17.5 s: 1097.5, 14.5 s less than A.
    c = variants(replace(ONE, price=1))['C']
    assert (c['stops'], c['laps'], c['litres'], c['window'], c['why']) == (0, (), (), None, 'ein Stopp weniger')
    assert (c['saved'], c['left'], c['time']) == (near(3 - 18.5 / 12), near(1.5), near(1097.5))
    assert (c['gain'], c['better']) == (near(14.5), True)


def test_a_later_stop_where_that_takes_less_saving():
    # 20.5 l and 11 laps: 19 / 3 = 6.33 laps, window 2 to 6. Lap 7 takes 19 / 7
    # = 2.714 l a lap, lap 1 takes 28.5 / 10 = 2.85 l: lap 1 asks less.
    assert variants(replace(ONE, fuel=20.5, laps_left=11))['B']['laps'] == (1,)
    # 22 l: 20.5 / 7 = 2.929 l, 0.071 l less, and now that is the smaller one.
    b = variants(replace(ONE, fuel=22, laps_left=11))['B']
    assert (b['laps'], b['window'], b['saved']) == ((7,), (2, 7), near(3 - 20.5 / 7))
    # After lap 7 the reserve is left: 4 laps at 2.929 l.
    assert b['litres'] == (near(4 * 20.5 / 7),)


def test_several_stops():
    # 20 laps: 6 + 9 are not enough, two stops, the first in lap 2 to 6. After
    # lap 6 there are 14 laps left, 7 and 7. 2 l in the tank, 22.5 wanted:
    # 20.5 l; then 21 l. Together 41.5 l, 16.6 s. 1800 + 50 + 16.6.
    race = replace(ONE, laps_left=20, price=1)
    found = variants(race)
    a = found['A']
    assert (a['stops'], a['laps'], a['window']) == (2, (6, 13), (2, 6))
    assert a['litres'] == (near(20.5), near(21)) and a['time'] == near(1866.6)
    # C: one stop after 8 laps on 18.5 l, 2.3125 l a lap, 0.6875 l less. Then
    # 12 laps, 27.75 l, 11.1 s. Saving costs 13.75 s: 1800 + 13.75 + 25 + 11.1.
    c = found['C']
    assert (c['stops'], c['laps'], c['litres'], c['window']) == (1, (8,), (near(27.75),), (8, 8))
    assert (c['saved'], c['time'], c['gain']) == (near(0.6875), near(1849.85), near(16.75))
    # 30 laps: three stops. 24 laps after lap 6 are 8 + 8 + 8.
    three = variants(replace(race, laps_left=30))['A']
    assert (three['stops'], three['laps']) == (3, (6, 14, 22))
    assert three['litres'] == (near(23.5), near(24), near(24))
    # 29 laps: 23 after lap 6 are 8 + 8 + 7, the long ones first.
    assert variants(replace(race, laps_left=29))['A']['laps'] == (6, 14, 22)
    assert variants(replace(race, laps_left=29))['A']['litres'][-1] == near(21)


def test_one_lap_more():
    # The 13th lap puts 3 l more in, 1.2 s, and takes its 90 s.
    more, now = (variants(replace(ONE, laps_left=laps))['A'] for laps in (13, 12))
    assert more['litres'][0] - now['litres'][0] == near(3)
    assert more['time'] - now['time'] == near(91.2)
    # 18 l are 6 laps without a reserve; the seventh needs a stop.
    bare = replace(ONE, fuel=18, reserve=0)
    assert [variants(replace(bare, laps_left=laps))['A']['stops'] for laps in (6, 7)] == [0, 1]


def test_refuelling_and_tyres_at_the_same_time_count_once():
    # The 17.5 l take 7 s.
    times = {tyres: variants(replace(ONE, tyre_time=tyres))['A']['time'] for tyres in (0, 5, 7, 20)}
    assert times == {0: near(1112), 5: near(1112), 7: near(1112), 20: near(1125)}
    # Two stops of 20.5 l and 21 l, 8.2 s and 8.4 s: with 8.3 s of tyres 16.7 s.
    assert variants(replace(ONE, laps_left=20, tyre_time=8.3))['A']['time'] == near(1866.7)


def test_saving_until_the_tyres_take_as_long_as_the_refuelling():
    # 6.8 s of tyres are 17 l at 2.5 l/s. A puts in 17.5 l. 12 laps on 18.5 +
    # 17 l are 2.9583 l a lap, 0.0417 l less: less than the 0.15 l for lap 2.
    # At 0.1 s a litre: 0.05 s of saving for 0.2 s of refuelling.
    race = replace(ONE, tyre_time=6.8, price=0.1)
    b = variants(race)['B']
    assert (b['why'], b['laps'], b['window'], b['litres']) == ('kürzeres Tanken', (6,), (3, 6), (near(17),))
    assert (b['saved'], b['time'], b['gain']) == (near(0.5 / 12), near(1111.85), near(0.15))
    # A litre less in the tank is 0.4 s. At 0.4 s a litre the saving costs the
    # same 0.2 s and B would only ask more of the driver; B saves for lap 2.
    for price in (0.4, 2):
        assert variants(replace(race, price=price))['B']['laps'] == (2,)
    # Without a price nobody knows, and B is shown without a time.
    b = variants(replace(race, price=None))['B']
    assert (b['why'], b['time'], b['gain']) == ('kürzeres Tanken', None, None)
    # Tyres that take 7 s or more leave nothing to gain at the pump.
    assert variants(replace(race, tyre_time=7))['B']['why'] == 'Stoppfenster'
    # Two stops, 20.5 l and 21 l, 8.36 s of tyres are 20.9 l: the second stop
    # sets 20.9 / 7 = 2.9857 l a lap, the first one 39.4 / 13 = 3.03 l.
    b = variants(replace(race, laps_left=20, tyre_time=8.36))['B']
    assert (b['laps'], b['saved']) == ((6, 13), near(0.1 / 7)) and b['litres'][1] == near(20.9)
    # 8 s are 20 l: 20 / 7 = 2.857 l, the first stop 38.5 / 13 = 2.96 l. A stop
    # in lap 1 leaves two stints of up to 10 laps: 2.85 l, a little more saving.
    b = variants(replace(race, laps_left=20, tyre_time=8))['B']
    assert (b['why'], b['saved']) == ('kürzeres Tanken', near(1 / 7))
    # 8 laps, 20 l: 6 + 2 laps. 5.5 l go in, 2.2 s. With 2 s of tyres 5 l:
    # 23.5 l for 8 laps.
    b = variants(replace(race, laps_left=8, tyre_time=2))['B']
    assert (b['laps'], b['saved'], b['litres']) == ((6,), near(0.5 / 8), (near(5),))


def test_without_a_price_there_is_no_time_and_no_advantage():
    found = variants(replace(ONE, price=None))
    assert found['A']['time'] == near(1112)
    for name, saved in (('B', 0.15), ('C', 3 - 18.5 / 12)):
        result = found[name]
        assert (result['saved'], result['time'], result['low'], result['high']) == (near(saved), None, None, None)
        assert (result['gain'], result['better']) == (None, False)
    assert found['B']['litres'] == (near(15.7),)
    # Missing pit times leave plans with stops without a time, others not.
    for gone in ('drive', 'rate', 'tyre_time'):
        found = variants(replace(ONE, price=1, **{gone: None}))
        assert (found['A']['time'], found['C']['time'], found['C']['gain']) == (None, near(1097.5), None)
    assert variants(replace(ONE, lap_time=None))['A']['time'] is None
    assert variants(replace(ONE, rate=0))['A']['time'] is None
    assert variants(replace(ONE, rate=Value(1, 1)))['A']['time'] is None
    assert variants(replace(ONE, price=float('nan')))['B']['time'] is None


def test_the_driver_cannot_save_more_than_the_limit():
    # B asks 0.15 l, C 1.4583 l.
    found = variants(replace(ONE, limit=0.15, price=1))
    assert found['B']['saved'] == near(0.15)
    assert found['reasons'] == {'C': 'über dem Sparpotenzial, nötig 1,458 l je Runde'}
    found = variants(replace(ONE, limit=0.149))
    assert (found['B'], found['reasons']['B']) == (None, 'über dem Sparpotenzial, nötig 0,150 l je Runde')
    assert variants(replace(ONE, limit=0))['B'] is None
    found = variants(replace(ONE, limit=None))
    assert found['A'] and found['reasons'] == {'B': 'Sparpotenzial unbekannt, nötig 0,150 l je Runde',
                                              'C': 'Sparpotenzial unbekannt, nötig 1,458 l je Runde'}


def test_no_plan_b_where_its_saving_takes_a_stop_off():
    # 21 l for 10 laps at 2 l with 2 l reserve: the stop is free from lap 1 to
    # 9. Only a tenth lap is more, and that is the finish: plan C.
    found = variants(Race(21, 2, 10, 40, 2, True, limit=1))
    assert found['A']['window'] == (1, 9) and found['C']['saved'] == near(0.1)
    assert (found['B'], found['reasons']['B']) == (None, 'die nötige Ersparnis spart schon einen Stopp')


def test_refuelling_forbidden_or_unclear():
    for refuel, why in ((False, 'Betankung verboten'), (None, 'Reglement ungeklärt')):
        found = variants(replace(ONE, refuel=refuel))
        assert (found['A'], found['B']) == (None, None)
        assert found['reasons'] == {'A': why, 'B': why}
        # Saving to the finish needs no rule. 1080 + 35 s, nothing to compare with.
        c = found['C']
        assert (c['stops'], c['why'], c['time'], c['gain']) == (0, 'ohne Stopp ins Ziel', near(1115), None)
        assert variants(replace(ONE, refuel=refuel, fuel=40))['A']['stops'] == 0
        assert evaluate(replace(ONE, refuel=refuel), (6,)) == (None, why)
    found = variants(replace(ONE, capacity=None))
    assert found['reasons'] == {'A': 'Tankvolumen fehlt', 'B': 'Tankvolumen fehlt'}
    assert evaluate(replace(ONE, capacity=None), (6,)) == (None, 'Tankvolumen fehlt')


def test_empty_tank_reserve_and_missing_data():
    for change, why in ((dict(fuel=0), 'Tank leer'), (dict(fuel=None), 'Daten fehlen'), (dict(per_lap=0), 'Daten fehlen'),
                        (dict(fuel=float('nan')), 'Daten fehlen'), (dict(laps_left=0), 'Daten fehlen')):
        race = replace(ONE, **change)
        assert variants(race) == {'A': None, 'B': None, 'C': None, 'reasons': dict.fromkeys('ABC', why)}
        assert evaluate(race, ()) == (None, why)
        assert replan(race, (6,)) == (None, True, why)
    # 1.5 l in the tank are the reserve itself: nothing to drive on.
    found = variants(replace(ONE, fuel=1.5))
    assert found['reasons'] == {'A': 'kein Stopp hält die Reserve', 'B': 'Tank unter der Reserve', 'C': 'Tank unter der Reserve'}


def test_saving_can_make_the_first_stop_possible():
    # 4 l with 1.5 l reserve do not last a lap of 3 l. At 2.5 l a lap they do:
    # a stop at lap 1 and 4 laps after it, 10 + 1.5 l wanted, 1.5 l there.
    found = variants(replace(ONE, fuel=4, laps_left=5, limit=1))
    b = found['B']
    assert (found['A'], found['reasons']['A']) == (None, 'kein Stopp hält die Reserve')
    assert (b['stops'], b['laps'], b['window'], b['saved']) == (1, (1,), (1, 1), near(0.5))
    assert b['litres'] == (near(10),) and b['why'] == 'Stopp erst so möglich' and b['gain'] is None
    # All the way on 2.5 l are 0.5 l a lap, 2.5 l less.
    assert found['reasons']['C'] == 'über dem Sparpotenzial, nötig 2,500 l je Runde'
    # A 4 l tank sets 2.5 l a lap too, with any amount in it.
    assert variants(replace(ONE, fuel=20, capacity=4, laps_left=8))['B']['saved'] == near(0.5)
    # A tank no larger than the reserve allows no stop at any consumption.
    found = variants(replace(ONE, capacity=1.5))
    assert (found['B'], found['reasons']['B']) == (None, 'kein Stopp hält die Reserve')


def test_the_range_is_made_of_both_ends():
    race = replace(ONE, lap_time=Value(90, 0.1), drive=Value(25, 1), rate=Value(2.5, 0.5), price=Value(1, 0.2))
    a = variants(race)['A']
    # 12 * 89.9 + 24 + 17.5 / 3 and 12 * 90.1 + 26 + 17.5 / 2.
    assert (a['low'], a['time'], a['high']) == (near(1102.8 + 17.5 / 3), near(1112), near(1115.95))
    # C: 17.5 s of saving at 1 s, 14 s at 0.8 and 21 s at 1.2.
    c = variants(race)['C']
    assert (c['low'], c['time'], c['high']) == (near(1092.8), near(1097.5), near(1102.2))
    assert (c['gain'], c['better']) == (near(14.5), True)
    # Tyres of 8 s +- 2: 6 s at best, less than the 7 s of 17.5 l at 2.5 l/s.
    a = variants(replace(ONE, tyre_time=Value(8, 2)))['A']
    assert (a['low'], a['time'], a['high']) == (near(1112), near(1113), near(1115))
    # 0.1 l a lap are 1.2 l, 0.3 l in the tank on top: 1.5 l, 0.6 s.
    a = variants(replace(ONE, fuel=Value(20, 0.3), per_lap=Value(3, 0.1)))['A']
    assert (a['low'], a['time'], a['high']) == (near(1111.4), near(1112), near(1112.6))
    # Two stops: the 2.0 l of 20 laps and 0.5 l go in at the last one only,
    # 1 s; 8.3 s of tyres hide 0.1 s of it on the way up and most on the way down.
    a = variants(replace(ONE, laps_left=20, fuel=Value(20, 0.5), per_lap=Value(3, 0.1), tyre_time=8.3))['A']
    assert (a['low'], a['time'], a['high']) == (near(1866.6), near(1866.7), near(1867.7))
    # Less than nothing cannot go in: 1 l more or less on the last 0.5 l.
    a = variants(Race(Value(21, 1), 2, 10, 40, 1.5, True, lap_time=90, drive=25, rate=1))['A']
    assert (a['litres'], a['low'], a['high']) == ((near(0.5),), near(925), near(926.5))


def test_whether_the_stop_laps_hold_at_the_highest_consumption():
    # 6 laps on 18.5 l: up to 3.083 l a lap. 6 laps on 28.5 l are no limit.
    assert variants(replace(ONE, per_lap=Value(3, 0.08)))['A']['robust'] is True
    assert variants(replace(ONE, per_lap=Value(3, 0.09)))['A']['robust'] is False
    assert variants(replace(ONE, fuel=Value(20, 0.5)))['A']['robust'] is True
    assert variants(replace(ONE, fuel=Value(20, 0.6)))['A']['robust'] is False
    # C saves what the highest consumption asks for: 3.01 - 18.5 / 12 l.
    c = variants(replace(ONE, per_lap=Value(3, 0.01), price=1))['C']
    assert (c['robust'], c['saved']) == (True, near(3.01 - 18.5 / 12))


def test_the_saving_is_enough_at_the_highest_consumption():
    # 19.7 l and 3.1 l a lap at worst. Without a stop 18.2 / 12 = 1.5167 l a
    # lap, 1.5833 l less than 3.1. With the 3 l expected that is 1.4167 l a lap
    # and 3 l at the finish: the reserve, 0.3 l and 12 * 0.1 l.
    race = replace(ONE, fuel=Value(20, 0.3), per_lap=Value(3, 0.1), price=1)
    found = variants(race)
    c = found['C']
    assert (c['stops'], c['saved'], c['per_lap'], c['left']) == (0, near(3.1 - 18.2 / 12), near(18.2 / 12 - 0.1), near(3))
    assert (c['time'], c['robust']) == (near(1099), True)
    # B: lap 2 takes 28.5 / 10 = 2.85 l a lap at worst, 0.25 l less. Expected
    # are 2.75 l: 14.5 l after lap 2, 29 l wanted, 14.5 l in 5.8 s. 3 s of saving.
    b = found['B']
    assert (b['laps'], b['window'], b['saved'], b['litres']) == ((2,), (2, 6), near(0.25), (near(14.5),))
    assert (b['time'], b['robust']) == (near(1113.8), True)
    # A is as it was, the window by the expected values.
    assert (found['A']['saved'], found['A']['window'], found['A']['robust']) == (0, (3, 6), False)
    # The limit is held against the larger saving: 0.15 l and 1.4583 l would do
    # for the expected values.
    found = variants(replace(race, limit=0.24))
    assert found['reasons'] == {'B': 'über dem Sparpotenzial, nötig 0,250 l je Runde',
                                'C': 'über dem Sparpotenzial, nötig 1,583 l je Runde'}


def test_a_later_stop_at_the_lowest_level():
    # 11 laps, 22 l +- 0.5 l: lap 7 on 20 l takes 2.857 l a lap. Lap 1 takes
    # 2.85 l. 21.5 l would do 7 laps with the 2.929 l of 22 l no more.
    b = variants(replace(ONE, fuel=Value(22, 0.5), laps_left=11))['B']
    assert (b['laps'], b['saved'], b['robust']) == ((7,), near(3 - 20 / 7), True)
    # With more off, lap 1 is the cheaper one; 18 l then last 6 laps.
    b = variants(replace(ONE, fuel=Value(22, 2.5), laps_left=11))['B']
    assert (b['laps'], b['window'], b['saved']) == ((1,), (1, 6), near(0.15))
    # 15 laps: the stop is in lap 6 only. Lap 5 leaves 10 laps on a full tank,
    # 2.85 l a lap, but 15 l at worst do 5 laps on 13.5 / 5 = 2.7 l.
    b = variants(replace(ONE, fuel=Value(20, 5), laps_left=15))['B']
    assert (b['laps'], b['window'], b['saved'], b['robust']) == ((5,), (5, 5), near(0.3), True)
    # 5 l +- 0.5 l, 8 laps, a 22.5 l tank, no reserve: 7 laps on a full one,
    # so lap 1 only. Two laps take 2.25 l, set by the tank at its lowest.
    b = variants(Race(Value(5, 0.5), 3, 8, 22.5, 0, True, limit=3))['B']
    assert (b['laps'], b['saved'], b['litres']) == ((2,), near(0.75), (near(13),))


def test_one_stop_less_than_plan_a_even_if_the_worst_case_needs_more():
    # 27 laps: 6 + 9 + 9 are three laps short, A makes three stops. At 3.3 l a
    # lap it is 5 laps and 8 a tank, 22 / 8 again three. C has to come down to
    # two: 7 + 10 + 10 laps on 18.5 and 28.5 l take 2.643 l, 0.657 l less.
    found = variants(replace(ONE, laps_left=27, per_lap=Value(3, 0.3), price=1))
    assert (found['A']['stops'], found['C']['stops'], found['C']['laps']) == (3, 2, (7, 17))
    assert (found['C']['saved'], found['C']['robust']) == (near(3.3 - 18.5 / 7), True)
    # 24 laps are 6 + 9 + 9 with two stops, three at 3.3 l. One stop: 9 + 15
    # laps on 18.5 and 28.5 l, 1.9 l.
    found = variants(replace(ONE, laps_left=24, per_lap=Value(3, 0.3), price=1))
    assert (found['A']['stops'], found['C']['stops'], found['C']['laps'], found['C']['saved']) == (2, 1, (9,), near(1.4))
    # 4.6 l and 1.5 l reserve are a lap of 3 l, three of them need two stops
    # with a tank for one. At 3.2 l the first stop is out of reach. From 3.1 l
    # on it is not, and 2 + 1 or 1 + 2 laps need 1.55 l for a single stop.
    found = variants(Race(4.6, Value(3, 0.2), 3, 4.6, 1.5, True, limit=3))
    assert (found['A']['stops'], found['C']['stops'], found['C']['saved']) == (2, 1, near(3.2 - 1.55))
    # A 4 l tank does a lap of 2.4 l, not one of 2.6 l. 20 l in it all the same:
    # 7 + 1 + 1 laps. A stop in lap 8 takes 18.5 / 8 = 2.3125 l a lap.
    found = variants(Race(20, Value(2.4, 0.2), 9, 4, 1.5, True, limit=3))
    assert (found['A']['stops'], found['C']['laps'], found['C']['saved']) == (2, (8,), near(2.6 - 18.5 / 8))


def test_without_half_widths_nothing_is_added():
    for laps in (11, 12, 20, 29):
        race = replace(ONE, laps_left=laps, price=1, tyre_time=8)
        plain, exact = variants(race), variants(replace(race, fuel=Value(20, 0), per_lap=Value(3, 0)))
        assert plain == exact and plain['C']['robust'] is None
    # 29 laps, two stops instead of three: 7 + 11 + 11 laps.
    assert plain['C']['saved'] == near(3 - 28.5 / 11)
    # Where a lap later and a lap earlier ask for the same 3.7 l (25.9 / 7 and
    # 37 / 10), B stops later, also when the two differ in the last digit.
    assert variants(Race(26.9, 3.9, 22, 38, 1, True, limit=6))['B']['laps'] == (7, 15)
    # 20 l at 8 s of tyres for 10 laps and lap 7 both ask for 2 l a lap: the tyres.
    tie = variants(Race(14.5, 2.3, 17, 47.7, 0.5, True, limit=3, rate=2.5, tyre_time=8, service=PARALLEL))['B']
    assert (tie['why'], tie['laps'], tie['saved']) == ('kürzeres Tanken', (6,), near(0.3))


def test_no_saving_against_a_tank_that_may_be_at_the_reserve():
    found = variants(replace(ONE, fuel=Value(5, 3.5)))
    why = 'Tank am unteren Ende der Unsicherheit nicht über der Reserve'
    assert found['A'] and found['reasons'] == {'B': why, 'C': why}
    assert variants(replace(ONE, fuel=Value(5, 3.4)))['reasons'].get('C') != why
    # 2 l of 1 l a lap cannot be saved, whatever the limit says.
    found = variants(Race(3, Value(1, 0.9), 10, 30, 0, True, limit=5))
    assert found['reasons']['C'] == 'über dem Sparpotenzial, nötig 1,600 l je Runde'
    # One lap, 1 l in the tank and 1.1 l +- 1 l to drive it: no stop to aim at.
    found = variants(Race(1, Value(1.1, 1), 1, 30, 0, True, limit=5))
    assert found['reasons'] == {'A': 'kein Stopp hält die Reserve', 'B': 'die nötige Ersparnis spart schon einen Stopp',
                                'C': 'über dem Sparpotenzial, nötig 1,100 l je Runde'}


def test_a_slower_plan_stays_while_it_may_be_faster():
    # C takes 1115 s, A 1112 s. With 1.5 s either way for driving through, A
    # ends at 1113.5 s, still below C. With 3 s the ranges touch at 1115 s,
    # where C is no faster either, and beyond that C may be.
    for half, shown in ((1.5, False), (3, False), (3.1, True)):
        found = variants(replace(ONE, drive=Value(25, half)))
        assert bool(found['C']) is shown, half
    assert (found['C']['gain'], found['C']['better']) == (near(-3), False)


def test_a_plan_as_given():
    plan, reason = evaluate(ONE, (4,))
    # After lap 4 there are 8 l, 8 laps and the reserve need 25.5 l.
    assert (plan['litres'], plan['time'], reason) == ((near(17.5),), near(1112), None)
    # A stop too many takes nothing in and costs its 25 s.
    plan, reason = evaluate(ONE, (1, 6))
    assert plan['litres'] == (0, near(17.5)) and plan['time'] == near(1137)
    assert evaluate(ONE, (7,)) == (None, 'Reserve reicht nicht bis zum Stopp')
    assert evaluate(ONE, (2,)) == (None, 'Stint zu lang für den Tank')
    assert evaluate(ONE, ()) == (None, 'Reserve reicht nicht bis ins Ziel')
    for laps in ((0,), (-1,), (12,), (6, 6), (6, 5)):
        assert evaluate(ONE, laps) == (None, 'Stopprunde nicht mehr möglich')
    assert evaluate(ONE, (6,), 2.5) == (None, 'über dem Sparpotenzial, nötig 2,500 l je Runde')


def test_replanning_keeps_at_equality_and_changes_one_step_beyond():
    # One stop at lap 6 takes 1112 s, C 1080 + 17.5 s * price. With the price
    # at 1.5 +- 0.1 C takes 1106.25 +- 1.75 s and ends at 1108 s. The plan
    # driven begins at 1112 s less the half width for driving through.
    race = replace(ONE, price=Value(1.5, 0.1))
    for half, changed in ((4.1, False), (4.0, False), (3.99, True), (0, True)):
        plan, switched, why = replan(replace(race, drive=Value(25, half)), (6,))
        assert switched is changed, half
        assert plan['laps'] == (() if changed else (6,)), half
    assert why == 'schneller um mehr als die Unsicherheit beider Pläne'
    assert replan(replace(race, drive=Value(25, 4)), (6,))[2] == 'kein Vorteil über der Unsicherheit'
    # Two equal plans: A stops at lap 6, driven is lap 4. Nothing changes.
    plan, switched, _ = replan(replace(ONE, limit=0), (4,))
    assert (plan['laps'], switched) == ((4,), False)
    # A slower one is no reason either: C takes 1115 s, and the way back does.
    assert replan(ONE, (6,))[:2] == (evaluate(ONE, (6,))[0], False)
    plan, switched, _ = replan(ONE, (), 3 - 18.5 / 12)
    assert (plan['laps'], switched) == ((6,), True)
    # Both A and C beat a stop too many, 1137 s; the faster of them is taken.
    plan, switched, _ = replan(replace(ONE, price=1), (1, 6))
    assert (plan['stops'], switched) == (0, True)
    assert replan(ONE, (1, 6))[0]['laps'] == (6,)


def test_replanning_without_a_time_or_a_plan_that_can_be_driven():
    # No price: nothing beats the plan driven, whatever C would do.
    plan, switched, why = replan(replace(ONE, price=None), (4,))
    assert (plan['laps'], switched, why) == ((4,), False, 'kein Vorteil über der Unsicherheit')
    plan, switched, why = replan(replace(ONE, price=None), (2,), 0.15)
    assert (plan['laps'], switched, why) == ((2,), False, 'Zeit unbekannt')
    # Lap 7 is out of reach: plan A, or C where C is faster for sure.
    reason = 'Reserve reicht nicht bis zum Stopp'
    plan, switched, why = replan(ONE, (7,))
    assert (plan['laps'], switched, why) == ((6,), True, reason)
    plan, switched, why = replan(replace(ONE, price=1), (7,))
    assert (plan['laps'], switched, why) == ((), True, reason)
    # Nothing can be driven: no plan, and why.
    assert replan(replace(ONE, limit=0, refuel=False), (6,)) == (None, True, 'Betankung verboten')
    assert surely_faster(dict(time=None, low=None, high=None), dict(time=1, low=1, high=1)) is False


def test_fresh_tyres_count_by_net_time():
    # 20 l at 2.5 l/s are 8 s; tyres of 12 s keep the car 4 s longer. 0.3 s a
    # lap over 20 laps are 6 s: 2 s net.
    now = fresh_tyres(40, 20, 12, 0.3, litres=20, rate=2.5, service=PARALLEL)
    assert (now['net'], now['better'], now['note']) == (near(2), True, None)
    # Tyres that are done before the refuelling cost nothing.
    assert fresh_tyres(40, 20, 6, 0.3, litres=20, rate=2.5, service=PARALLEL)['net'] == near(6)
    # A stop of its own costs 25 + 12 s.
    own = fresh_tyres(40, 20, 12, 0.3, drive=25)
    assert (own['net'], own['better']) == (near(-31), False)
    # 0.3 +- 0.1 s, 12 +- 1 s, 2.5 +- 0.5 l/s: at worst 4 s less 13 - 20 / 3,
    # at best 8 s less 11 - 10.
    wide = fresh_tyres(40, 20, Value(12, 1), Value(0.3, 0.1), litres=20, rate=Value(2.5, 0.5), service=PARALLEL)
    assert (wide['low'], wide['net'], wide['high']) == (near(4 - 13 + 20 / 3), near(2), near(7))
    assert wide['better'] is False
    # 200 laps: 40 s less 27 + 13 at worst, 80 s less 23 + 11 at best.
    wide = fresh_tyres(40, 200, Value(12, 1), Value(0.3, 0.1), drive=Value(25, 2))
    assert (wide['low'], wide['high'], wide['better']) == (near(0), near(46), False)
    # Not before 30 minutes, and no advantage without a measurement.
    assert fresh_tyres(29.9, 20, 12, 0.3, litres=20, rate=2.5, service=PARALLEL) == {
        'net': None, 'low': None, 'high': None, 'better': False, 'note': 'Reifen jünger als 30 Minuten'}
    assert fresh_tyres(30, 20, 12, 0.3, litres=20, rate=2.5, service=PARALLEL)['net'] == near(2)
    none = fresh_tyres(40, 20, 12, None, litres=20, rate=2.5, service=PARALLEL)
    assert (none['net'], none['better'], none['note']) == (None, False, 'Gewinn frischer Reifen nicht gemessen')
    for missing in (dict(litres=20), dict(litres=20, rate=0), dict(rate=2.5)):
        assert fresh_tyres(40, 20, 12, 0.3, **missing)['note'] == 'Boxenzeiten fehlen'
    assert fresh_tyres(40, 20, None, 0.3, drive=25)['note'] == 'Boxenzeiten fehlen'


def test_a_stop_from_the_parts_of_the_others():
    others = [dict(drive=24, rate=2.0, tyre_time=None), dict(drive=26, rate=2.5, tyre_time=11),
              dict(drive=31, rate=None, tyre_time=15)]
    # Medians 26 s, 2.25 l/s, 13 s. 45 l: 20 s, longer than the tyres: 46 s.
    # At best 24 + 45 / 2.5, at worst 31 + 45 / 2.
    both = predict_stop(45, True, others, PARALLEL)
    assert (both['loss'], both['low'], both['high']) == (near(46), near(42), near(53.5))
    assert (both['count'], both['note']) == (3, None)
    # 9 l: 4 s, the tyres take longer. 24 + 11 and 31 + 15.
    assert [predict_stop(9, True, others, PARALLEL)[key] for key in ('loss', 'low', 'high')] == [near(39), near(35), near(46)]
    # No tyres asked for, or no fuel.
    assert predict_stop(9, False, others, PARALLEL)['loss'] == near(30)
    assert predict_stop(0, True, others, PARALLEL)['loss'] == near(39)
    bare = predict_stop(0, False, others, PARALLEL)
    assert (bare['loss'], bare['low'], bare['high']) == (near(26), near(24), near(31))
    # One value only says nothing about its spread.
    single = 'Einzelwert, Streuung unbekannt'
    assert predict_stop(9, False, others[:1], PARALLEL)['note'] == single
    assert predict_stop(9, True, others[:2], PARALLEL)['note'] == single
    assert predict_stop(9, False, others[1:], PARALLEL)['note'] == single
    assert predict_stop(0, False, others[1:], PARALLEL)['note'] is None


def test_no_prediction_where_the_others_do_not_tell():
    assert predict_stop(9, False, [])['note'] == 'kein anderer Stopp mit Durchfahrt'
    assert predict_stop(9, False, [dict(drive=24)])['note'] == 'kein anderer Stopp mit Tankgeschwindigkeit'
    assert predict_stop(0, True, [dict(drive=24)])['note'] == 'kein anderer Stopp mit Reifenzeit'
    for litres, tyres in ((None, True), (9, None)):
        result = predict_stop(litres, tyres, [dict(drive=24, rate=2, tyre_time=9)])
        assert (result['loss'], result['note']) == (None, 'Liter oder Reifenwunsch unbekannt')


def test_every_stop_from_all_the_others():
    stops = [dict(drive=24, rate=2.0, tyre_time=None, litres=20, tyres=False, loss=34.5),
             dict(drive=26, rate=2.5, tyre_time=12, litres=25, tyres=True, loss=38),
             dict(drive=28, rate=2.5, tyre_time=None, litres=45, tyres=False, loss=46)]
    results = check_stops(stops, PARALLEL)
    # First: 27 + 20 / 2.5 = 35. Second: nobody else changed tyres. Third:
    # 25 + 45 / 2.25 = 45.
    assert [result['loss'] for result in results] == [near(35), None, near(45)]
    assert [result['error'] for result in results] == [near(0.5), None, near(-1)]
    assert results[1]['note'] == 'kein anderer Stopp mit Reifenzeit'
    # Without a measured loss the stop is predicted all the same, and tells
    # the others its rate only: the first one has 28 + 20 / 2.5 = 36 s.
    stops[1].update(loss=None, drive=None, tyres=[])
    results = check_stops(stops, PARALLEL)
    # Second: 26 + 25 / 2.25.
    assert (results[1]['loss'], results[1]['error']) == (near(26 + 25 / 2.25), None)
    assert (results[0]['loss'], results[0]['error'], results[0]['count']) == (near(36), near(1.5), 1)


# --- refuelling and tyres at the same time, one after the other, or not known ---

# As ONE with 10 s of tyres and 1 s without service. A puts in 17.5 l, 7 s.
TYRES = replace(ONE, tyre_time=10, base=1)


def test_the_service_decides_how_long_a_stop_takes():
    # 1080 + 25 + 1 s, and 10 s or 7 + 10 s.
    a = variants(TYRES)['A']
    assert (a['low'], a['time'], a['high']) == (near(1116), near(1116), near(1116))
    a = variants(replace(TYRES, service=SERIAL))['A']
    assert (a['low'], a['time'], a['high']) == (near(1123), near(1123), near(1123))
    # Not known: from the one to the other. That is what a race starts with.
    assert Race(20, 3, 12).service == UNKNOWN
    a = variants(replace(TYRES, service=UNKNOWN))['A']
    assert (a['low'], a['time'], a['high']) == (near(1116), near(1119.5), near(1123))
    # Without tyres the car stands 7 s in any case.
    for service in (PARALLEL, SERIAL, UNKNOWN):
        a = variants(replace(ONE, service=service))['A']
        assert (a['low'], a['time'], a['high']) == (near(1112), near(1112), near(1112))


def test_the_time_without_service():
    a = variants(replace(ONE, base=Value(1.5, 0.5)))['A']
    assert (a['low'], a['time'], a['high']) == (near(1113), near(1113.5), near(1114))
    # Two stops, two times.
    assert variants(replace(ONE, laps_left=20, base=1))['A']['time'] == near(1868.6)
    assert variants(replace(ONE, base=None))['A']['time'] is None


def test_less_than_nothing_does_not_shorten_the_tyre_change():
    # 0.5 l +- 1 l at 1 l/s and 5 s of tyres, one after the other.
    a = variants(Race(Value(21, 1), 2, 10, 40, 1.5, True, lap_time=90, drive=25, rate=1, tyre_time=5, service=SERIAL))['A']
    assert (a['low'], a['time'], a['high']) == (near(930), near(930.5), near(931.5))


def test_an_advantage_has_to_hold_for_both_rules():
    # C takes 1080 + 17.5 * 2.2 = 1118.5 s: 2.5 s more than A with the service
    # at the same time, 4.5 s less with one after the other.
    race = replace(TYRES, price=2.2)
    assert variants(race)['C'] is None
    c = variants(replace(race, service=SERIAL))['C']
    assert (c['gain'], c['better']) == (near(4.5), True)
    unclear = replace(race, service=UNKNOWN)
    c = variants(unclear)['C']
    assert (c['time'], c['gain'], c['better']) == (near(1118.5), None, False)
    assert [replan(replace(race, service=service), (6,))[1] for service in (PARALLEL, SERIAL, UNKNOWN)] == [False, True, False]
    # At 1 s a litre C takes 1097.5 s, 18.5 s or 25.5 s less: at least 18.5 s.
    c = variants(replace(unclear, price=1))['C']
    assert (c['gain'], c['better']) == (near(18.5), True)
    # With 36 s of saving C takes the 1116 s of A with both at the same time.
    for seconds, changed in ((36, False), (35.9, True)):
        assert replan(replace(unclear, price=seconds / 17.5), (6,))[1] is changed
    # With 43 s it takes the 1123 s of the other rule: no faster in any case.
    for seconds, shown in ((42.9, True), (43, False)):
        assert bool(variants(replace(unclear, price=seconds / 17.5))['C']) is shown
    # B stops in lap 2 for 15.7 l, 6.28 s, and saves for 1.8 s: slower by 1.8 s
    # or by 1.08 s. Both say slower, by 1.08 s at least.
    assert variants(replace(unclear, price=1))['B']['gain'] == near(-1.08)


def test_the_tyre_change_is_an_aim_only_where_it_hides_the_refuelling():
    # One after the other every litre less shortens the stop.
    race = replace(ONE, tyre_time=6.8, price=0.1)
    assert [variants(replace(race, service=service))['B']['why'] for service in (PARALLEL, SERIAL, UNKNOWN)] == [
        'kürzeres Tanken', 'Stoppfenster', 'Stoppfenster']


def test_no_change_to_a_plan_that_fails_at_the_highest_consumption():
    # C saves for the highest consumption as well and is taken: 1080 + 12 *
    # 1.4683 s instead of 1112 s.
    race = replace(ONE, price=1, per_lap=Value(3, 0.01))
    plan, switched, _ = replan(race, (6,))
    assert (plan['stops'], plan['time'], switched) == (0, near(1080 + 12 * (3.01 - 18.5 / 12)), True)
    # A stop too many, in lap 1, takes 1137 s, A 1112 s. But A stops after 6
    # laps, and at 3.09 l a lap the tank is below the reserve then.
    race = replace(ONE, limit=0, per_lap=Value(3, 0.09))
    plan, switched, why = replan(race, (1, 5))
    assert (plan['laps'], switched, why) == ((1, 5), False, 'der schnellere Plan geht beim höchsten Verbrauch nicht auf')
    plan, switched, _ = replan(replace(race, per_lap=Value(3, 0.08)), (1, 5))
    assert (plan['laps'], switched) == ((6,), True)
    # Where the plan driven is out of reach A is taken all the same, and says so.
    plan, switched, _ = replan(race, (7,))
    assert (plan['laps'], plan['robust'], switched) == ((6,), False, True)


def test_fresh_tyres_one_after_the_other():
    # Nothing hides the 12 s of tyres: 6 s of gain less 12 s.
    late = fresh_tyres(40, 20, 12, 0.3, litres=20, rate=2.5, service=SERIAL)
    assert (late['net'], late['better']) == (near(-6), False)
    # Not known: between that and the 2 s net of both at the same time.
    open_ = fresh_tyres(40, 20, 12, 0.3, litres=20, rate=2.5)
    assert (open_['low'], open_['net'], open_['high'], open_['better']) == (near(-6), near(-2), near(2), False)
    # 60 laps bring 18 s: 14 s or 6 s net, a gain by both rules.
    assert fresh_tyres(40, 60, 12, 0.3, litres=20, rate=2.5)['better'] is True
    # A stop of its own stands 1 s longer.
    assert fresh_tyres(40, 20, 12, 0.3, drive=25, base=1)['net'] == near(-32)
    assert fresh_tyres(40, 20, 12, 0.3, drive=25, base=None)['note'] == 'Boxenzeiten fehlen'


def test_a_stop_from_the_others_by_both_rules():
    others = [dict(drive=24, rate=2.0, tyre_time=None, base=1), dict(drive=26, rate=2.5, tyre_time=11, base=2),
              dict(drive=31, rate=None, tyre_time=15, base=4)]
    # Medians 26, 2 and 13 s, 45 l in 20 s: 26 + 2 + 33. Best 24 + 1 + 18 + 11,
    # worst 31 + 4 + 22.5 + 15.
    both = predict_stop(45, True, others, SERIAL)
    assert (both['loss'], both['low'], both['high']) == (near(61), near(54), near(72.5))
    # Not known: the middle of 48 and 61 s, the best of one, the worst of the other.
    both = predict_stop(45, True, others)
    assert (both['loss'], both['low'], both['high']) == (near(54.5), near(43), near(72.5))
    stops = [dict(other, litres=45, tyres=True, loss=60) for other in others]
    # The first from the others: 28.5 + 3 + 18 + 13 = 62.5.
    assert check_stops(stops, SERIAL)[0]['error'] == near(2.5)


def stop(fuel_seconds, tyres, standing, base=1, **more):
    return dict(fuel_seconds=fuel_seconds, tyres=tyres, standing=standing, service=standing - base, **more)


def test_the_service_is_found_from_measured_stops():
    # 10 s of refuelling alone, 20 s of tyres, 1 s without service.
    fuel, tyres = stop(10, [], 11), stop(None, ['LF'], 21)
    assert find_service([fuel, stop(10, True, 31), stop(4, True, 25)]) == (SERIAL, None)
    assert find_service([fuel, tyres, stop(10, True, 31)]) == (SERIAL, None)
    assert find_service([fuel, tyres, stop(10, True, 21)]) == (PARALLEL, None)
    # Two stops with tyres, one of them with 4 s of refuelling, both 21 s: one
    # after the other asks 18 to 22 s and 14 to 18 s of tyres. 18 s do both.
    both = 'beide Regeln treffen alle Stopps auf 2 s'
    assert find_service([tyres, stop(4, True, 21)]) == (UNKNOWN, both)
    assert find_service([tyres, stop(4.1, True, 21)]) == (PARALLEL, None)
    # 25 s fit one after the other; at the same time 18 to 22 and 22 to 26 s.
    assert find_service([tyres, stop(4, True, 25)]) == (UNKNOWN, both)
    assert find_service([tyres, stop(4.1, True, 25.1)]) == (SERIAL, None)
    # One stop with both says nothing about the tyres alone.
    assert find_service([fuel, stop(10, True, 31)]) == (UNKNOWN, both)


def test_the_service_stays_unknown_without_the_stops_that_tell():
    fuel, tyres, both = stop(10, [], 11), stop(0, True, 21), stop(10, True, 31)
    none, neither = 'kein Stopp mit Tanken und Reifen', 'keine Regel trifft alle Stopps auf 2 s'
    assert find_service([]) == find_service([fuel, tyres]) == (UNKNOWN, none)
    assert find_service([both, both]) == (UNKNOWN, 'kein Stopp mit nur Tanken oder nur Reifen')
    # A stop with nothing done is none of them.
    assert find_service([both, stop(0, [], 5)])[1] == 'kein Stopp mit nur Tanken oder nur Reifen'
    assert find_service([fuel, tyres, stop(10, True, 60)]) == (UNKNOWN, neither)
    # The refuelling alone has to fit as well: 1 + 10 s, 2 s off and 2.1 s off.
    assert find_service([tyres, both, stop(10, [], 13)])[0] == SERIAL
    assert find_service([tyres, both, stop(10, [], 13.1)]) == (UNKNOWN, neither)
    # Tyres cannot take less than nothing: 8 s stood, 1 + 10 s without them.
    assert find_service([fuel, stop(10, True, 8)]) == (UNKNOWN, neither)
    # Repairs, and stops that do not tell, are left out.
    for useless in (stop(10, True, 31, repair=5), stop(10, True, 31, optional_repair=5), stop(10, None, 31),
                    dict(both, service=None), dict(both, standing=None)):
        assert find_service([fuel, tyres, useless]) == (UNKNOWN, none)
        assert find_service([fuel, tyres, both, dict(useless, standing=useless['standing'] and 99)])[0] == SERIAL


def test_measured_stops_of_two_cars():
    # A GT3 car: refuelling, tyres, standing and service in seconds, measured.
    # Without service 0.2 to 2 s, in the middle 1.1. One after the other leaves
    # 23.1, 22.8, 22.0 and 21.0 s of tyres. At the same time 4.6 s of refuelling
    # give 27.7 s and so at most 28.6 s of tyres, 45.3 s are out of reach.
    car = [dict(fuel_seconds=f, tyres=t, standing=s, service=on) for f, t, s, on in (
        (12.333, False, 13.75, 13.567), (21.133, True, 45.333, 43.417), (15.417, True, 39.283, 37.333),
        (4.633, True, 27.717, 26.617), (24.483, True, 46.583, 46.033))]
    assert find_service(car) == (SERIAL, None)
    # A formula car: 2.8 s of refuelling are too little to tell.
    car = [dict(fuel_seconds=f, tyres=True, standing=s, service=on) for f, s, on in (
        (0, 6.533, 5.733), (0, 6.683, 5.85), (0, 6.633, 6.367), (0, 5.917, 5.7), (2.817, 7.567, 6.633))]
    assert find_service(car) == (UNKNOWN, 'beide Regeln treffen alle Stopps auf 2 s')


def test_the_parts_of_the_standing_time():
    stops = [stop(10, [], 11, 1), stop(10, True, 32, 2), stop(4, True, 27, 4)]
    # Without service 1, 2 and 4 s: 2, at most 2 off. Less the refuelling that
    # leaves 20 and 21 s of tyres; at the same time 30 and 25 s.
    assert service_parts(stops, SERIAL) == (Value(2, 2), Value(near(20.5), near(0.5)))
    assert service_parts(stops, PARALLEL) == (Value(2, 2), Value(near(27.5), near(2.5)))
    # 13 s stood with 10 s of refuelling: the tyres may have taken any time up to that.
    hidden = [stop(10, True, 13, 1)]
    assert service_parts(hidden, PARALLEL) == (Value(1, 0), None)
    assert service_parts(hidden, SERIAL)[1] == Value(near(2), 0)
    assert service_parts([stop(10, True, 13.1, 1)], PARALLEL)[1] == Value(near(12.1), 0)
    assert service_parts([stop(0, True, 2, 1)], PARALLEL)[1] == Value(near(1), 0)
    assert service_parts([], SERIAL) == (None, None)


def test_the_standing_time_from_the_other_stops():
    others = [stop(10, [], 11), stop(10, True, 31)]
    # 1 s and 20 s of tyres, or 30 s where both go on at the same time.
    assert predict_standing(5, True, others, SERIAL) == near(26)
    assert predict_standing(5, True, others, PARALLEL) == near(31)
    assert predict_standing(40, True, others, PARALLEL) == near(41)
    assert predict_standing(5, [], others, SERIAL) == near(6)
    assert predict_standing(None, True, others, SERIAL) == near(21)
    assert predict_standing(5, True, others[:1], SERIAL) is None
    assert predict_standing(5, False, others[:1], SERIAL) == near(6)
    assert predict_standing(5, False, [], SERIAL) is None


# --- against a model of its own -------------------------------------------

def driven(fuel, per_lap, laps, capacity, reserve, stops):
    """Whether the tank holds the reserve at every stop and at the finish when
    it is filled to the brim at each of `stops`; lap by lap."""
    tank = fuel
    for lap in range(1, laps + 1):
        tank -= per_lap
        if (lap in stops or lap == laps) and tank < reserve - 1e-7:
            return False
        if lap in stops:
            tank = capacity
    return True


def tried(fuel, per_lap, laps, capacity, reserve, refuel):
    """(fewest stops up to four, the laps its first stop can be in), or None."""
    for count in range(min(5, laps) if refuel is True else 1):
        first = {stops[0] if stops else None for stops in itertools.combinations(range(1, laps), count)
                 if driven(fuel, per_lap, laps, capacity, reserve, stops)}
        if first:
            return count, first
    return None


def mid(value):
    return value[0] if isinstance(value, tuple) else value


def off(value):
    return value[1] if isinstance(value, tuple) else 0


def check_tank(race, result):
    """Drives the plan with the litres it gives."""
    tank, adds = mid(race.fuel), dict(zip(result['laps'], result['litres']))
    assert len(adds) == len(result['litres']) == result['stops']
    for lap in range(1, race.laps_left + 1):
        tank -= result['per_lap']
        if lap in adds:
            assert tank >= race.reserve - 1e-5 and adds[lap] > 0, race
            tank += adds.pop(lap)
            assert tank <= race.capacity + 1e-5, race
    assert not adds and tank >= race.reserve - 1e-5 and tank == near(result['left'], 1e-5), race


def clocked(race, result, at_once, side=0):
    """Seconds to the finish, lap by lap, with the crew doing both at once or
    not; `side` takes the good (-1) or bad (1) end of every input."""
    def take(name, sign=1):
        value = getattr(race, name)
        return value[0] + sign * side * value[1] if isinstance(value, tuple) else value

    clock, adds = 0.0, dict(zip(result['laps'], result['litres']))
    for lap in range(1, race.laps_left + 1):
        clock += take('lap_time')
        if result['saved']:
            clock += take('price') * result['saved']
        if lap in adds:
            clock += take('drive') + take('base')
            litres = adds[lap]
            if lap == max(adds):
                litres = max(0, litres + side * (race.laps_left * off(race.per_lap) + off(race.fuel)))
            pump, change = litres / take('rate', -1), take('tyre_time')
            clock += change if at_once and change > pump else pump if at_once else pump + change
    return clock


def check_time(race, result):
    """The times by the rules that may hold; returns (low, time, high) of each."""
    if result['saved'] and race.price is None:
        assert (result['time'], result['gain'], result['better']) == (None, None, False), race
        return None
    ways = [at_once for at_once in (True, False) if race.service != (SERIAL if at_once else PARALLEL)]
    each = [[clocked(race, result, at_once, side) for side in (-1, 0, 1)] for at_once in ways]
    assert result['low'] == near(min(times[0] for times in each), 1e-6), race
    assert result['time'] == near(sum(times[1] for times in each) / len(each), 1e-6), race
    assert result['high'] == near(max(times[2] for times in each), 1e-6), race
    return each


def check_gain(race, result, mine, of_a):
    """An advantage over A is claimed where every rule shows it, and only there."""
    if None in (mine, of_a):
        assert (result['gain'], result['better']) == (None, False), race
        return None
    gains = [a[1] - own[1] for own, a in zip(mine, of_a)]
    if min(abs(gain) for gain in gains) > 1e-6:
        if len({gain > 0 for gain in gains}) == 2:
            assert result['gain'] is None, race
        else:
            assert abs(result['gain']) == near(min(abs(gain) for gain in gains), 1e-6) and (result['gain'] > 0) == (gains[0] > 0), race
    clear = [a[0] - own[2] for own, a in zip(mine, of_a)]
    if min(abs(gap) for gap in clear) > 1e-5:
        assert result['better'] == all(gap > 0 for gap in clear), race
    return result['gain'] is None


def test_random_inputs_against_every_set_of_stop_laps():
    """Acceptance point 2: 10,000 made-up inputs."""
    rng = random.Random(23)
    seen = dict.fromkeys(('A0', 'A1', 'A2', 'A3', 'A4', 'no A', 'B', 'B at the pump', 'B first stop',
                          'C', 'C with stops', 'no refuelling', 'better', 'up to the rule',
                          'B at worst', 'C at worst', 'A fails at worst'), 0)
    less = 1e-4  # litres a lap
    for _ in range(10000):
        capacity = rng.randint(50, 250) / 10
        race = Race(fuel=min(rng.randint(5, 250) / 10, capacity), per_lap=rng.randint(10, 60) / 10,
                    laps_left=rng.randint(1, 9), capacity=capacity, reserve=rng.choice((0, 0.5, 1, 2.5)),
                    refuel=rng.choice((True,) * 8 + (False, None)), limit=rng.choice((0.2, 1, 3, 6)),
                    lap_time=rng.uniform(60, 120), drive=rng.uniform(5, 40), rate=rng.uniform(1, 3),
                    tyre_time=rng.choice((0, 3, 8)), price=rng.choice((None, 0, 0.1, 0.5, 2)),
                    service=rng.choice((PARALLEL, SERIAL, UNKNOWN)), base=rng.uniform(0, 2))
        rate, tyre_time = race.rate, race.tyre_time
        if rng.random() < 0.5:
            race = replace(race, lap_time=Value(race.lap_time, 0.1), drive=Value(race.drive, rng.uniform(0, 3)),
                           rate=Value(rate, 0.1), tyre_time=Value(tyre_time, 0.5 if tyre_time else 0), base=Value(race.base, 0.2),
                           price=race.price if race.price is None else Value(race.price, 0.05))

        fuel, per_lap = race.fuel, race.per_lap
        if rng.random() < 0.5:
            race = replace(race, fuel=Value(fuel, rng.choice((0, 0.1, 0.5))), per_lap=Value(per_lap, rng.choice((0, 0.05, 0.2))))
        low, high = fuel - off(race.fuel), per_lap + off(race.per_lap)
        uncertain = (low, high) != (fuel, per_lap)

        def at(use):
            return tried(fuel, use, race.laps_left, capacity, race.reserve, race.refuel)

        def worst(saved):
            """The same with the least in the tank and the highest consumption."""
            return tried(low, high - saved, race.laps_left, capacity, race.reserve, race.refuel)

        def holds(result):
            return driven(low, high - result['saved'], race.laps_left, capacity, race.reserve, result['laps'])

        found, full = variants(race), at(per_lap)
        a, b, c = (found[name] for name in 'ABC')
        times = {}
        for name in 'ABC':
            assert (found[name] is None) == (name in found['reasons']), (race, name)
            if found[name]:
                assert 0 <= found[name]['saved'] <= race.limit + 1e-5, race
                assert found[name]['per_lap'] == near(per_lap - found[name]['saved']), race
                assert found[name]['robust'] == (holds(found[name]) if uncertain else None), race
                assert race.refuel is True or found[name]['stops'] == 0, race
                check_tank(race, found[name])
                times[name] = check_time(race, found[name])
        for name in 'BC':
            if a and found[name]:
                seen['up to the rule'] += bool(check_gain(race, found[name], times[name], times['A']))
                seen['better'] += found[name]['better']
        if a is None:
            assert full is None, race
            seen['no A'] += 1
        elif a['stops'] > 4:
            assert full is None, race
        else:
            assert (a['stops'], a['saved']) == (full[0], 0), race
            assert a['window'] == ((min(full[1]), max(full[1])) if a['stops'] else None), race
            seen[f"A{a['stops']}"] += 1
        seen['A fails at worst'] += bool(a and a['robust'] is False)
        if b:
            assert b['saved'] > 0, race
            if a and b['why'] == 'kürzeres Tanken':
                assert (b['stops'], b['laps']) == (a['stops'], a['laps']), race
                # All are done with the tyres, and one just so.
                assert race.service == PARALLEL and max(b['litres']) / rate == near(tyre_time, 1e-6), race
                assert max(a['litres']) / rate > tyre_time, race
                seen['B at the pump'] += 1
            else:
                # It works at the worst, and the window is the one of then.
                there, before = worst(b['saved']), worst(b['saved'] - less)
                assert holds(b) and b['window'][0] <= b['laps'][0] <= b['window'][1], race
                if b['stops'] <= 4:
                    assert (there[0], min(there[1]), max(there[1])) == (b['stops'], *b['window']), race
                if a is None:
                    # A little less saving and there is no plan at all.
                    assert before is None, race
                    seen['B first stop'] += 1
                elif b['stops'] <= 4:
                    # With a little less no lap but those of A is open to as many stops.
                    assert b['stops'] == a['stops'] and b['laps'][0] not in full[1], race
                    assert before is None or before[0] > b['stops'] or before[0] == b['stops'] and before[1] <= full[1], race
                    assert uncertain or there[1] > full[1] and before == full, race
                seen['B at worst'] += uncertain
            seen['B'] += 1
        if c:
            # At its saving a stop less is enough at the worst, a little less is not.
            goal = a['stops'] - 1 if a else 0
            there, before = worst(c['saved']), worst(c['saved'] - less)
            assert holds(c) and c['stops'] <= goal, race
            if c['stops'] <= 4:
                assert there[0] == c['stops'], race
                assert c['window'] == ((min(there[1]), max(there[1])) if c['stops'] else None), race
            if goal < 4:
                assert before is None or before[0] > goal, race
            seen['C'] += 1
            seen['C with stops'] += c['stops'] > 0
            seen['no refuelling'] += race.refuel is not True
            seen['C at worst'] += uncertain
    assert seen['A0'] >= 300 and min(seen.values()) >= 25, seen


def test_command_names_the_service(capsys):
    call = ['20', '3', '12', '--capacity', '30', '--reserve', '1.5', '--refuel', 'ja', '--limit', '2', '--lap-time', '90',
            '--drive', '25', '--rate', '2.5', '--price', '2.2', '--tyre-time', '10', '--base', '1']
    assert main(call) == 0
    printed = capsys.readouterr().out.split('\n')
    # 1119.5 s, from 1116 to 1123 s; C takes 1118.5 s.
    assert printed[1] == 'Tanken und Reifenwechsel: unbekannt, die Zeiten reichen von gleichzeitig bis nacheinander'
    assert printed[6] == '  Zeit bis ins Ziel: 18:39,5 (18:36,0 bis 18:43,0)'
    assert printed[-2] == '  Gegen Plan A: schneller oder langsamer, je nachdem ob Tanken und Reifen gleichzeitig laufen'
    assert main([*call, '--service', 'nacheinander']) == 0
    printed = capsys.readouterr().out.split('\n')
    assert printed[1] == 'Tanken und Reifenwechsel: nacheinander'
    assert printed[-2] == '  Gegen Plan A: 4,5 s schneller, mehr als die Unsicherheit beider Pläne'


def test_command(capsys):
    assert main(['20:0.3', '3:0.1', '12', '--capacity', '30', '--reserve', '1.5', '--refuel', 'ja', '--limit', '2',
                 '--lap-time', '90', '--drive', '25:1', '--rate', '2.5', '--price', '1:0.1']) == 0
    printed = capsys.readouterr().out.split('\n')
    assert printed[0] == 'Simulation: keiner dieser Pläne wurde gefahren. Runden zählen ab jetzt.'
    # 1112 s = 18:32. 17.5 -+ 1.5 l are 6.4 and 7.6 s, driving through 24 and 26 s.
    assert printed[1:8] == [
        'Plan A (volle Pace): Stopps 1', '  Stopp am Ende von Runde 6: 17,5 l', '  Fenster des ersten Stopps: Runde 3 bis 6',
        '  Verbrauch 3,000 l je Runde, gespart 0,000 l · im Ziel 1,5 l, Reserve 1,5 l',
        '  Geht auch beim höchsten Verbrauch und niedrigsten Tankstand auf: nein',
        '  Zeit bis ins Ziel: 18:32,0 (18:30,4 bis 18:33,6)', 'Plan B (Stoppfenster): Stopps 1']
    # Both save for 19.7 l and 3.1 l a lap. B 0.25 l: 1080 + 3 + 25 + 5.8 =
    # 1113.8 s. C 1.5833 l: 1080 + 19 s.
    assert printed[9] == '  Fenster des ersten Stopps: Runde 2 bis 6, auch beim höchsten Verbrauch'
    assert printed[11] == '  Geht auch beim höchsten Verbrauch und niedrigsten Tankstand auf: ja'
    assert printed[13] == '  Gegen Plan A: 1,8 s langsamer, innerhalb der Unsicherheit beider Pläne'
    assert printed[-2] == '  Gegen Plan A: 13,0 s schneller, mehr als die Unsicherheit beider Pläne'
    assert main(['20', '3', '12', '--capacity', '30', '--refuel', 'ja', '--limit', '1']) == 0
    printed = capsys.readouterr().out
    assert printed.count('Zeit bis ins Ziel: unbekannt') == 2 and 'Gegen Plan A' not in printed and 'höchsten' not in printed
    assert 'Plan C: entfällt – über dem Sparpotenzial, nötig 1,333 l je Runde' in printed
    assert main(['20', '3', '12', '--refuel', 'nein']) == 0
    assert 'Plan A: entfällt – Betankung verboten' in capsys.readouterr().out
    assert main(['20', '3', '12']) == 0
    assert 'Plan A: entfällt – Reglement ungeklärt' in capsys.readouterr().out
    # B slower than A for sure: 1114.88 s against 1112 s.
    assert main(['20', '3', '12', '--capacity', '30', '--reserve', '1.5', '--refuel', 'ja', '--limit', '1', '--lap-time', '90',
                 '--drive', '25', '--rate', '2.5', '--price', '2']) == 0
    assert 'Gegen Plan A: 2,9 s langsamer, mehr als die Unsicherheit beider Pläne' in capsys.readouterr().out
