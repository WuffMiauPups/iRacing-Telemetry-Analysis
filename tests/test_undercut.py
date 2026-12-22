"""Undercut and overcut as scenarios: who is ahead once both have stopped.

Every case here is made up, nothing of it was driven. The expected values are
worked out by hand in the comments, or come from driven(), which takes both
cars around lap by lap and knows none of the formulas of the module.
"""
import itertools
import random
from dataclasses import replace

import pytest

from engineer.strategy.plans import Value
from engineer.strategy.undercut import (LEVEL, OTHER, OVERCUT, OWN, TIE, UNDERCUT, Car, Duel, compare, main, report,
                                        scenarios)

# The opponent is 1.5 s ahead, both lap in 90 s and lose 30 s per stop.
CAR = Car(90, 30)
DUEL = Duel(1.5, CAR, CAR, 12)
FRESH = replace(CAR, gain=0.5, hold=10)       # half a second a lap for ten laps


def near(value, off=1e-9):
    return pytest.approx(value, abs=off)


def test_an_undercut_that_works_and_one_that_fails():
    duel = replace(DUEL, me=FRESH)
    # Four laps on fresh tyres bring 2 s: 1.5 - 2.
    found = compare(duel, 0, 4)
    assert (found['kind'], found['gap'], found['ahead'], found['certain']) == (UNDERCUT, near(-0.5), OWN, True)
    assert (found['missing'], found['break_even'], found['laps'], found['reason']) == (None, None, None, None)
    # Two laps bring 1 s, from whichever lap on.
    for mine, theirs in ((0, 2), (1, 3), (2, 4)):
        found = compare(duel, mine, theirs)
        assert (found['gap'], found['ahead'], found['certain']) == (near(0.5), OTHER, True)
        assert (found['low'], found['high']) == (near(0.5), near(0.5))


def test_where_the_undercut_tips_over():
    # Three laps at 0.5 s are the 1.5 s of the gap: level. A hundredth more or
    # less in the gap, in the gain, or in a stop decides it.
    duel = replace(DUEL, me=FRESH)
    found = compare(duel, 0, 3)
    assert (found['gap'], found['ahead'], found['certain']) == (near(0), TIE, False)
    for change, gap, ahead in ((dict(gap=1.49), -0.01, OWN), (dict(gap=1.51), 0.01, OTHER),
                               (dict(me=replace(FRESH, gain=0.51)), -0.03, OWN), (dict(me=replace(FRESH, gain=0.49)), 0.03, OTHER),
                               (dict(me=replace(FRESH, loss=29.99)), -0.01, OWN), (dict(me=replace(FRESH, loss=30.01)), 0.01, OTHER)):
        found = compare(replace(duel, **change), 0, 3)
        assert (found['gap'], found['ahead'], found['certain']) == (near(gap), ahead, True), change
    # Three laps 0.1 s faster are 0.3 s, also where the last digit of a float says otherwise.
    for pace, gap in ((0.1, 0.3), (0.4, 1.2)):
        found = compare(Duel(gap, CAR, Car(90 + pace, 30), 12), 3, 3)
        assert found['gap'] != 0 and (found['gap'], found['ahead'], found['certain']) == (near(0), TIE, False)
    # A lap more or less until the opponent stops is half a second.
    assert [compare(duel, 0, theirs)['ahead'] for theirs in (2, 3, 4)] == [OTHER, TIE, OWN]
    # The gain is over after two laps: 1.5 - 1. After three it is enough again.
    assert compare(replace(duel, me=replace(FRESH, hold=2)), 0, 3)['gap'] == near(0.5)
    assert compare(replace(duel, me=replace(FRESH, hold=3)), 0, 3)['ahead'] == TIE


def test_losses_and_pace_count_for_both_cars():
    # 2 s + 25 s - 27 s, and two laps in which the own car is 0.3 s slower.
    duel = Duel(2, Car(90.3, 25, 0, 1), Car(90, 27), 12)
    assert compare(duel, 0, 0)['gap'] == near(0)
    assert compare(duel, 0, 2)['gap'] == near(0.6)
    # In the same lap nobody has driven on fresh tyres: no gain is missing.
    found = compare(replace(DUEL, opponent=Car(90, 32)), 1, 1)
    assert (found['kind'], found['gap'], found['ahead'], found['certain']) == (LEVEL, near(-0.5), OWN, True)
    assert (found['missing'], found['break_even']) == (None, None)


def test_the_opponent_stops_first():
    # Two laps of 0.5 s for the opponent: -0.4 + 1. The own gain changes nothing.
    duel = replace(DUEL, gap=-0.4, opponent=FRESH)
    for me in (CAR, FRESH, replace(CAR, gain=9, hold=9)):
        found = compare(replace(duel, me=me), 2, 0)
        assert (found['kind'], found['gap'], found['ahead'], found['certain']) == (OVERCUT, near(0.6), OTHER, True)
    # An overcut works with a clear track ahead: 1.5 + 1 s less two laps at 1.4 s.
    found = compare(Duel(1.5, Car(88.6, 30), FRESH, 12), 2, 0)
    assert (found['gap'], found['ahead']) == (near(-0.3), OWN)


def test_without_a_measured_gain_nobody_gets_any():
    # The 1.5 s stay as they are. Over 1, 2 and 3 laps that is 1.5, 0.75 and 0.5 s a lap.
    for theirs, even in ((1, 1.5), (2, 0.75), (3, 0.5)):
        found = compare(DUEL, 0, theirs)
        assert (found['gap'], found['ahead'], found['certain']) == (near(1.5), OTHER, None)
        assert (found['missing'], found['laps'], found['break_even']) == ('Reifenvorteil', theirs, (near(even),) * 3)
        # With exactly that the cars are level.
        assert compare(replace(DUEL, me=replace(CAR, gain=even, hold=theirs)), 0, theirs)['ahead'] == TIE
    # The opponent stops first from 1.5 s ahead: fresh tyres may be 0.75 s a lap slower.
    found = compare(DUEL, 2, 0)
    assert (found['gap'], found['certain'], found['break_even']) == (near(1.5), None, (near(-0.75),) * 3)
    # The own car is 1 s ahead: the opponent needs 0.5 s a lap to draw level.
    found = compare(replace(DUEL, gap=-1), 2, 0)
    assert (found['ahead'], found['certain'], found['break_even'][0]) == (OWN, None, near(0.5))
    # Level without any gain, so any gain is enough.
    assert compare(replace(DUEL, gap=0), 0, 2)['break_even'] == (near(0),) * 3


def test_a_gain_known_for_one_car_only():
    duel = replace(DUEL, me=FRESH)
    # The own car stops first: its gain is all it takes. The opponent first: his is missing, and not 0.
    assert compare(duel, 0, 1)['missing'] is None
    found = compare(duel, 1, 0)
    assert (found['missing'], found['gap'], found['certain'], found['break_even'][0]) == ('Reifenvorteil', near(1.5), None, near(-1.5))
    other = replace(DUEL, opponent=FRESH)
    assert compare(other, 0, 1)['missing'] == 'Reifenvorteil' and compare(other, 1, 0)['missing'] is None
    # How long it lasts has to be known too. Nothing is credited without it.
    found = compare(replace(DUEL, me=replace(CAR, gain=0.5)), 0, 3)
    assert (found['missing'], found['gap'], found['certain']) == ('Dauer des Reifenvorteils', near(1.5), None)
    # It lasts two of the three laps: 0.75 s in each of them.
    found = compare(replace(DUEL, me=replace(CAR, hold=2)), 0, 3)
    assert (found['missing'], found['laps'], found['break_even'][0]) == ('Reifenvorteil', 2, near(0.75))


def test_cold_tyres_cost_the_first_to_stop():
    # 0.8 s once, in the lap after the stop: 1.5 - 4 * 0.5 + 0.8, 1.5 + 2 * 0.5 - 0.8.
    duel = Duel(1.5, FRESH, FRESH, 12, cold=0.8)
    assert compare(duel, 0, 4)['gap'] == near(0.3)
    assert compare(duel, 2, 0)['gap'] == near(1.7)
    assert compare(duel, 1, 1)['gap'] == near(1.5)
    # The fresh tyres have to bring it back: 2.3 s in two laps.
    assert compare(replace(DUEL, cold=0.8), 0, 2)['break_even'][0] == near(1.15)


def test_the_range_and_what_is_certain():
    duel = Duel(Value(1.5, 0.2), Car(Value(90, 0.1), Value(30, 0.5), Value(1, 0.3), 10), Car(Value(90, 0.05), Value(30, 0.4)), 12,
                Value(0.5, 0.1))
    # After two laps: 1.5 - 2 + 0.5 = 0. The halves add up: 0.2 + 2 * 0.1 + 0.5
    # + 2 * 0.3 + 2 * 0.05 + 0.4 + 0.1 = 2.1.
    found = compare(duel, 0, 2)
    assert (found['low'], found['gap'], found['high'], found['certain']) == (near(-2.1), near(0), near(2.1), False)
    # In the same lap, after one: 0.2 + 0.1 + 0.5 + 0.05 + 0.4 = 1.25.
    found = compare(duel, 1, 1)
    assert (found['low'], found['high'], found['certain']) == (near(0.25), near(2.75), True)
    # The opponent first: both halves of its tyres count. -2 s, gain 1 +- 0.3, cold 0.5 +- 0.1 and one lap.
    other = Duel(-2, CAR, replace(CAR, gain=Value(1, 0.3), hold=1), 12, Value(0.5, 0.1))
    found = compare(other, 2, 1)
    assert (found['low'], found['gap'], found['high']) == (near(-1.9), near(-1.5), near(-1.1))
    # 0.5 s ahead or behind: certain with less than 0.5 s either way, not when the range touches 0.
    for gap, ahead in ((0.5, OTHER), (-0.5, OWN)):
        for half, certain in ((0.49, True), (0.5, False), (0.51, False)):
            found = compare(replace(DUEL, gap=Value(gap, half)), 1, 1)
            assert (found['ahead'], found['certain']) == (ahead, certain), half
    # The break-even has the range of the gap: 1.5 +- 0.5 over two laps, low end first for both.
    wide = replace(DUEL, gap=Value(1.5, 0.5))
    assert compare(wide, 0, 2)['break_even'] == (near(0.75), near(0.5), near(1))
    assert compare(wide, 2, 0)['break_even'] == (near(-0.75), near(-1), near(-0.5))


def test_no_gap_before_both_have_stopped():
    found = compare(replace(DUEL, me=FRESH), 0, None)
    assert found['reason'] == 'der Gegner stoppt nicht, einen Abstand nach beiden Stopps gibt es nicht'
    assert {found[name] for name in ('gap', 'low', 'high', 'ahead', 'certain', 'break_even', 'kind')} == {None}
    # Two laps to go: a stop after one of them is the last one possible.
    short = replace(DUEL, laps_left=2)
    assert compare(short, 1, 1)['gap'] == near(1.5)
    for mine, theirs, reason in ((2, 1, 'eigene Stopprunde nicht mehr möglich'), (2, None, 'eigene Stopprunde nicht mehr möglich'),
                                 (1, 2, 'Stopprunde des Gegners nicht mehr möglich'), (0, 3, 'Stopprunde des Gegners nicht mehr möglich')):
        found = compare(short, mine, theirs)
        assert (found['reason'], found['gap'], found['ahead'], found['certain']) == (reason, None, None, None)


def test_every_own_lap_against_every_assumed_one():
    found = scenarios(DUEL, [1, None])
    assert [(one['mine'], one['theirs']) for one in found] == [(0, 1), (1, 1), (2, 1), (0, None), (1, None), (2, None)]
    assert [one['kind'] for one in found[:3]] == [UNDERCUT, LEVEL, OVERCUT]
    assert len(scenarios(DUEL, [4], mine=[3])) == 1
    with pytest.raises(ValueError, match='keine Stopprunde des Gegners'):
        scenarios(DUEL, [])


@pytest.mark.parametrize('build, what', [
    (lambda: replace(DUEL, gap=None), 'Abstand fehlt'),
    (lambda: replace(DUEL, gap=float('nan')), 'Abstand fehlt'),
    (lambda: replace(DUEL, gap=Value(1, -0.1)), 'Abstand ist .* negative Halbbreite'),
    (lambda: replace(DUEL, laps_left=0), 'Zahl der Runden'),
    (lambda: replace(DUEL, laps_left=2.5), 'Zahl der Runden'),
    (lambda: replace(DUEL, cold=-0.1), 'kalten Reifen ist zu klein'),
    (lambda: Car(None, 30), 'Rundenzeit fehlt'),
    (lambda: Car(0, 30), 'Rundenzeit ist zu klein'),
    (lambda: Car(90, float('inf')), 'Verlust je Stopp fehlt'),
    (lambda: Car(90, Value(1, 1.1)), 'Verlust je Stopp ist zu klein'),
    (lambda: Car(90, 30, float('nan'), 1), 'Reifenvorteil fehlt'),
    (lambda: Car(90, 30, 0.5, 0), 'Dauer des Reifenvorteils'),
    (lambda: compare(DUEL, -1, 0), 'Eigene Stopprunde'),
    (lambda: compare(DUEL, None, 0), 'Eigene Stopprunde'),
    (lambda: compare(DUEL, 0, -1), 'Stopprunde des Gegners'),
    (lambda: compare(DUEL, 0, 1.5), 'Stopprunde des Gegners'),
])
def test_invalid_inputs(build, what):
    with pytest.raises(ValueError, match=what):
        build()


def test_what_is_still_allowed():
    # A stop that costs nothing, tyres that are slower, a loss on cold tyres of 0.
    assert compare(Duel(0, Car(90, 0, -0.2, 5), Car(90, Value(1, 1)), 3, cold=0), 0, 2)['gap'] == near(-0.6)


# --- against a model that drives ------------------------------------------

def driven(gap, me, opponent, cold, mine, theirs):
    """The clock of both cars, lap by lap until both have stopped. Cars are
    (lap time, loss, gain, hold) as plain numbers."""
    clocks, stops, age = [gap, 0], [mine, theirs], [None, None]
    lap = 0
    while True:
        for k, (_, loss, _, _) in enumerate((me, opponent)):
            if stops[k] == lap:
                clocks[k] += loss
                age[k] = 0
        if None not in age:
            return clocks[0] - clocks[1]
        for k, (lap_time, _, gain, hold) in enumerate((me, opponent)):
            clocks[k] += lap_time
            if age[k] is not None:
                clocks[k] += cold if age[k] == 0 else 0
                clocks[k] -= gain if age[k] < hold else 0
                age[k] += 1
        lap += 1


def test_against_a_model_that_drives_lap_by_lap():
    # Whole numbers are tenths of a second, so that ties occur and are exact.
    rng, seen = random.Random(26), {}
    for _ in range(4000):
        middles = [rng.randint(-40, 40), rng.randint(900, 906), rng.randint(290, 300), rng.randint(-2, 12),
                   rng.randint(900, 906), rng.randint(290, 300), rng.randint(-2, 12), rng.randint(0, 9)]
        halves = [0] * 8
        for k in rng.sample(range(7), rng.randint(0, 4)):
            halves[k] = rng.randint(1, 9)
        halves[7] = rng.randint(0, middles[7])
        holds, (mine, theirs) = (rng.randint(1, 5), rng.randint(1, 5)), (rng.randint(0, 5), rng.randint(0, 5))
        known = rng.choices((True, False), (4, 1), k=2)
        gaps = []
        for signs in itertools.product(*((-1, 1) if half else (0,) for half in halves)):
            gap, lap, loss, gain, lap2, loss2, gain2, cold = (m + s * h for m, s, h in zip(middles, signs, halves))
            gaps.append(driven(gap, (lap, loss, gain * known[0], holds[0]), (lap2, loss2, gain2 * known[1], holds[1]), cold, mine, theirs))
        # It is linear in every input, so the middle lies between the corners.
        low, high = min(gaps), max(gaps)
        middle = (low + high) / 2

        gap, lap, loss, gain, lap2, loss2, gain2, cold = (Value(m / 10, h / 10) for m, h in zip(middles, halves))
        found = compare(Duel(gap, Car(lap, loss, gain if known[0] else None, holds[0]), Car(lap2, loss2, gain2 if known[1] else None, holds[1]),
                             6, cold), mine, theirs)
        assert (found['gap'], found['low'], found['high']) == (near(middle / 10, 1e-7), near(low / 10, 1e-7), near(high / 10, 1e-7))
        assert found['ahead'] == (OTHER if middle > 0 else OWN if middle < 0 else TIE)
        lacks = mine < theirs and not known[0] or theirs < mine and not known[1]
        assert found['certain'] is (None if lacks else low > 0 or high < 0)
        assert (found['missing'] is None) is (found['break_even'] is None) is (not lacks)
        if lacks:
            # The gain at the break-even, driven, ends level.
            even = found['break_even'][0] * 10
            assert driven(middles[0], (*middles[1:3], even, holds[0]), (*middles[4:6], even, holds[1]), middles[7], mine, theirs) == near(0, 1e-6)
        case = found['kind'], found['ahead'], found['certain']
        seen[case] = seen.get(case, 0) + 1
    # Every outcome occurs. Stops in different laps: ahead or behind, each certain, not certain or open, and level,
    # not certain or open. In the same lap nothing is open.
    assert len(seen) == 8 + 8 + 5


# --- the text --------------------------------------------------------------

def test_the_text_names_everything_that_is_assumed():
    duel = Duel(Value(1.5, 0.5), Car(90, Value(30, 1), hold=2), Car(90.25, 31, Value(0.5, 0.1)), 12)
    lines = report(duel, scenarios(duel, [2, None], mine=[0, 2, 3])).split('\n')
    assert lines[0] == 'Simulation: nichts davon wurde gefahren, die Stopprunden des Gegners sind angenommen.'
    assert lines[1:7] == [
        'Annahmen:',
        '  Abstand jetzt: Gegner 1,50 s vorn ± 0,50 s, noch 12 Runden',
        '  Eigenes Auto: 90,00 s je Runde auf alten Reifen, 30,00 ± 1,00 s Verlust je Stopp, Reifenvorteil unbekannt, Dauer 2 Runden',
        '  Gegner: 90,25 s je Runde auf alten Reifen, 31,00 s Verlust je Stopp, Reifenvorteil 0,50 ± 0,10 s je Runde, Dauer unbekannt',
        '  Kalte Reifen in der ersten Runde nach dem Stopp: nicht enthalten',
        '  Verkehr nach dem Stopp und gelbe Flaggen: nicht enthalten']
    text = '\n'.join(lines[7:13])
    for said in ('Abbau der alten Reifen ist nicht enthalten', 'höchstens einmal', 'frische Reifen', 'in ganzen Runden ab jetzt',
                 'direkt nach dem späteren Stopp', 'am ungünstigen Ende', 'ohne ± gelten als genau', 'Ein Undercut geht auf'):
        assert said in text
    assert lines[13:] == [
        # 1.5 + 30 - 31 - 2 * 0.25 = 0, and 0.5 + 1 either way. Over two laps.
        'Simulation Undercut: eigener Stopp jetzt, Gegner nach 2 Runden',
        '  Solange nur einer gestoppt hat (eigenes Auto): noch nicht vergleichbar',
        '  Nach beiden Stopps ohne Reifenvorteil: gleichauf (von eigenes Auto 1,50 s vorn bis Gegner 1,50 s vorn)',
        '  Wer vorn ist, bleibt offen. Es fehlt: Reifenvorteil (eigenes Auto), nicht gemessen und deshalb weggelassen',
        '  Break-even, reine Rechnung und keine Vorhersage: der Undercut (eigenes Auto) geht auf, wenn frische Reifen mehr als '
        '0,00 s je Runde bringen (Spanne -0,75 bis 0,75), 2 Runden lang',
        'Simulation Stopp in derselben Runde: eigener Stopp nach 2 Runden, Gegner nach 2 Runden',
        '  Nach beiden Stopps: gleichauf (von eigenes Auto 1,50 s vorn bis Gegner 1,50 s vorn)',
        '  Wer vorn ist, ist in diesem Szenario nicht sicher: die Spanne enthält 0',
        # A quarter of a second better after three laps: the opponent needs it back in one.
        'Simulation Overcut: eigener Stopp nach 3 Runden, Gegner nach 2 Runden',
        '  Solange nur einer gestoppt hat (Gegner): noch nicht vergleichbar',
        '  Nach beiden Stopps ohne Reifenvorteil: eigenes Auto 0,25 s vorn (von eigenes Auto 1,75 s vorn bis Gegner 1,25 s vorn)',
        '  Wer vorn ist, bleibt offen. Es fehlt: Dauer des Reifenvorteils (Gegner), nicht gemessen und deshalb weggelassen',
        '  Break-even, reine Rechnung und keine Vorhersage: der Undercut (Gegner) geht auf, wenn frische Reifen mehr als '
        '0,25 s je Runde bringen (Spanne -1,25 bis 1,75), 1 Runde lang',
    ] + [line for when in ('jetzt', 'nach 2 Runden', 'nach 3 Runden') for line in (
        f'Simulation: eigener Stopp {when}, Gegner nie',
        '  Kein Vergleich: der Gegner stoppt nicht, einen Abstand nach beiden Stopps gibt es nicht')]


def test_the_text_without_anything_unknown():
    duel = Duel(1.5, FRESH, FRESH, 1, cold=Value(0.8, 0.1))
    text = report(duel, [compare(duel, 0, 0), compare(duel, 0, 1)])
    assert 'noch 1 Runde\n' in text and 'Reifenvorteil 0,50 s je Runde, Dauer 10 Runden\n' in text
    assert 'nach dem Stopp: 0,80 ± 0,10 s Verlust, für beide Autos gleich.\n' in text
    # Cold tyres count without a known gain too: 1.5 + 0.8 for the own car, and the text says so.
    duel = replace(DUEL, gap=1.5, cold=0.8)
    found = compare(duel, 0, 1)
    assert found['missing'] and found['gap'] == near(2.3)
    said = 'Wer zuerst stoppt, hat ihn im Abstand, auch wenn sein Reifenvorteil fehlt.'
    assert said in report(duel, [found]) and said not in report(replace(duel, cold=None), [])
    # No range without half widths, and none of the notes for a missing gain.
    assert '  Nach beiden Stopps: Gegner 1,50 s vorn\n  Wer vorn ist, ist in diesem Szenario sicher\n' in text
    assert text.endswith('  Kein Vergleich: Stopprunde des Gegners nicht mehr möglich')
    assert 'Break-even' not in text and 'weggelassen' not in text
    # An undercut that needs no gain says so: 1 s ahead already, over one lap.
    duel = replace(DUEL, gap=-1)
    assert 'der Undercut (eigenes Auto) geht schon ohne Reifenvorteil auf, solange frische Reifen mehr als -1,00 s je Runde bringen, 1 Runde lang' \
        in report(duel, [compare(duel, 0, 1)])
    # Level without any gain, the opponent first: 0, not -0.
    duel = replace(DUEL, gap=0)
    assert 'der Undercut (Gegner) geht auf, wenn frische Reifen mehr als 0,00 s je Runde bringen' in report(duel, [compare(duel, 1, 0)])
    # An unknown gain is listed as unknown, not as 0.
    assert 'Gegner: 90,00 s je Runde auf alten Reifen, 30,00 s Verlust je Stopp, Reifenvorteil unbekannt\n' in report(DUEL, [])


ARGUMENTS = ['--gap=-1.5:0.2', '--lap-time', '90', '--their-lap-time', '91', '--loss', '30', '--their-loss', '28', '--laps-left', '9']


def test_the_command_line(capsys):
    assert main([*ARGUMENTS, '--their-stops', '1', 'nie', '--gain', '0.5:0.1', '--hold', '4', '--their-gain', '0.75', '--their-hold', '3',
                 '--cold', '0.25']) == 0
    text = capsys.readouterr().out
    assert 'Abstand jetzt: eigenes Auto 1,50 s vorn ± 0,20 s, noch 9 Runden' in text
    assert 'Eigenes Auto: 90,00 s je Runde auf alten Reifen, 30,00 s Verlust je Stopp, Reifenvorteil 0,50 ± 0,10 s je Runde, Dauer 4 Runden' in text
    assert 'Gegner: 91,00 s je Runde auf alten Reifen, 28,00 s Verlust je Stopp, Reifenvorteil 0,75 s je Runde, Dauer 3 Runden' in text
    # Now against after one lap: -1.5 + 2 - 1 + 0.25 - 0.5 = -0.75, 0.2 + 0.1 either way.
    assert 'Nach beiden Stopps: eigenes Auto 0,75 s vorn (von eigenes Auto 1,05 s vorn bis eigenes Auto 0,45 s vorn)' in text
    assert text.count('\nSimulation') == 6 and text.count('Gegner nie') == 3
    # Nothing but what is needed: the gains are unknown.
    assert main([*ARGUMENTS, '--their-stops', '1']) == 0
    assert capsys.readouterr().out.count('Reifenvorteil unbekannt') == 2


def test_the_command_line_says_what_is_wrong(capsys):
    for more, said in ((['--their-stops', '-1'], 'Stopprunde des Gegners muss eine ganze Zahl ab 0 sein'),
                       (['--their-stops', '1', '--hold', '0'], 'Dauer des Reifenvorteils muss eine ganze Zahl ab 1 sein'),
                       ([], '--their-stops')):
        with pytest.raises(SystemExit) as stopped:
            main([*ARGUMENTS, *more])
        assert stopped.value.code == 2 and said in capsys.readouterr().err
