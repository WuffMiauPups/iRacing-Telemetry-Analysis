"""The comparison of several drives on a made-up track of 600 m.

A lap is a row every step metres beginning at 1 m, so the next lap begins at
601 m = 1 m again. One row is one tick, 60 ticks are a second. The line lies
1 m before the first row: 1 / step ticks, with the step of the lap before.
A lap of 600 / step rows therefore lasts 600 / step + 1 / previous - 1 / step
ticks. Every expected value is worked out by hand next to its test."""
import struct

import numpy as np
import pytest

import engineer.aero.report as module
import tests.test_continuity as recordings
from engineer.aero.report import (at, block, brakings, compared, conditions, evaluate, main,
                                  off_track, read, report, select, spread, warnings, zones)
from engineer.aero.windows import laps
from tests.test_continuity import write_ibt

LENGTH = 600
WHEELS = ('LF', 'RF', 'LR', 'RR')
TEMPERATURES = ('tempL', 'tempM', 'tempR', 'tempCL', 'tempCM', 'tempCR')
KINDS = {'SessionTick': 'i', 'SessionNum': 'i', 'Lap': 'i', 'OnPitRoad': '?', 'LapDist': 'f',
         'LapDistPct': 'f', 'Speed': 'f', 'Throttle': 'f', 'Brake': 'f', 'FuelLevel': 'f',
         'PlayerTrackSurface': 'i', 'PlayerTrackSurfaceMaterial': 'i',
         'AirTemp': 'f', 'TrackTempCrew': 'f', 'WindVel': 'f',
         'WindDir': 'f', **{w + 'rideHeight': 'f' for w in WHEELS},
         **{w + 'pressure': 'f' for w in WHEELS}, **{w + t: 'f' for w in WHEELS for t in TEMPERATURES}}
UNITS = {'LapDist': 'm', 'LapDistPct': '%', 'Speed': 'm/s', 'Throttle': '%', 'Brake': '%',
         'FuelLevel': 'l', **{w + 'rideHeight': 'm' for w in WHEELS},
         **{w + 'pressure': 'kPa' for w in WHEELS}, **{w + t: 'C' for w in WHEELS for t in TEMPERATURES}}
TYPES = {'i': 'i4', '?': '?', 'f': 'f4'}
# 70 m/s = 252 km/h; front (30 + 34) / 2 = 32 mm; rear (40 + 50) / 2 = 45 mm.
USUAL = {'SessionNum': 0, 'OnPitRoad': False, 'Speed': 70.0, 'Throttle': 1.0, 'Brake': 0.0,
         'PlayerTrackSurface': 3, 'PlayerTrackSurfaceMaterial': 1,
         'AirTemp': 20.0, 'TrackTempCrew': 30.0, 'WindVel': 2.0,
         'WindDir': 1.0, 'LFrideHeight': .030, 'RFrideHeight': .034, 'LRrideHeight': .040,
         'RRrideHeight': .050}


def braking(rows, metre, first):
    """Brake in the rows of the 20 m behind metre: the first one carries the pedal
    at first and still 70 m/s, the others .5 and 40 m/s. That takes off 108 km/h."""
    inside = [row for row in rows if metre <= row['LapDist'] < metre + 20]
    for row in inside:
        row.update(Throttle=0.0, Brake=.5, Speed=40.0)
    inside[0].update(Brake=first, Speed=70.0)


def lap(number, step=2.0, begin=1.0, brakes=((200, .1), (400, .1)), **changes):
    """One lap; changes hold for every row. brakes: (metre, pedal in the first row).
    A pedal of .1 in the row at 201 m passes .05 half way from 199 m, at 200 m."""
    places = [begin + step * i for i in range(LENGTH * 2) if begin + step * i < LENGTH - .6]
    rows = [{**USUAL, 'Lap': number, 'LapDist': x, 'LapDistPct': x / LENGTH, **changes}
            for x in places]
    for metre, first in brakes:
        braking(rows, metre, first)
    return rows


def numbered(*parts):
    """One tick and .01 l per row, from 50 l; the pressure rises .01 kPa a row from
    160, the three surface temperatures .01 °C a row from 40, 43 and 49."""
    result = []
    for i, row in enumerate(sum(parts, [])):
        tyres = {}
        for wheel in WHEELS:
            tyres.update({wheel + 'pressure': 160 + i / 100, wheel + 'tempL': 40 + i / 100,
                          wheel + 'tempM': 43 + i / 100, wheel + 'tempR': 49 + i / 100,
                          wheel + 'tempCL': 60.0, wheel + 'tempCM': 60.0, wheel + 'tempCR': 60.0})
        result.append({'SessionTick': 10 + i, 'FuelLevel': 50 - i / 100, **tyres, **row})
    return result


def channels(rows):
    return {name: np.array([row[name] for row in rows], dtype=TYPES[kind])
            for name, kind in KINDS.items()}


def recording(*parts, name='one', setup=None, track='testring', car='car', rubber=('low usage',),
              **session):
    meta = {'track': track, 'car': car, 'sessions': ['Offline Testing'], 'session': session,
            'setup': {'Wing': '10'} if setup is None else setup}
    return {'name': name, 'meta': meta, 'data': channels(numbered(*parts)), 'rubber': list(rubber)}


def stint(*steps, **changes):
    """Out lap 0 and one lap per step, then the next lap."""
    return [lap(0), *(lap(i, step, **changes) for i, step in enumerate(steps, 1)),
            lap(len(steps) + 1)]


def lap_of(data, number):
    return next(entry for entry in laps(data) if entry['lap'] == number and not entry['reason'])


def at_place(result, quantity, place=''):
    return result['values'][quantity, place]


def test_lap_time_fuel_and_sections_from_line_to_line():
    result = evaluate([recording(*stint(2, 2.5, 2))], [(1, 3)], [100, 300])
    # 300 ticks; 240 + 1/2 - 1/2.5 = 240.1; 300 + 1/2.5 - 1/2 = 299.9 ticks.
    assert at_place(result, 'time')[0] == pytest.approx(
        {1: 300 / 60, 2: 240.1 / 60, 3: 299.9 / 60}, abs=1e-6)
    # .01 l per tick.
    assert at_place(result, 'fuel')[0] == pytest.approx({1: 3, 2: 2.401, 3: 2.999}, abs=1e-5)
    # 70 m/s.
    assert at_place(result, 'top')[0] == pytest.approx({1: 252, 2: 252, 3: 252})
    # Lap 2 stands at 198.5 m in row 79 and at 201 m in row 80: 200 m after 79.6 + .5 ticks,
    # 400 m 80 ticks later (398.5 in row 159), the line again 80 ticks later.
    sections = [[at_place(result, 'section', place)[0][n] * 60 for place in (
        'Linie bis Meter 200', 'Meter 200 bis Meter 400', 'Meter 400 bis Linie')] for n in (1, 2)]
    assert sections == [pytest.approx([100, 100, 100], abs=1e-3),
                        pytest.approx([80.1, 80, 80], abs=1e-3)]


def test_sections_add_up_to_the_lap_time_in_every_recording():
    result = evaluate([recording(*stint(2, 2.5, 1.5)), recording(*stint(1.5, 2, 2.5))],
                      [(1, 3)] * 2, [100])
    places = [key for key in result['values'] if key[0] == 'section']
    assert len(places) == 3
    for i in (0, 1):
        assert len(at_place(result, 'time')[i]) == 3
        for number, time in at_place(result, 'time')[i].items():
            assert sum(result['values'][key][i][number] for key in places) == pytest.approx(
                time, abs=1e-9)


def test_a_first_row_just_before_the_line():
    # Lap 1 begins at -.5 m: the position has turned over, the line is still ahead. It
    # comes a quarter of the way to 1.5 m. The last of the 300 rows stands at 597.5, the
    # next row at 600.5 m: 2.5 / 3 of a tick. Together 299 + 2.5 / 3 - .25 ticks.
    parts = [lap(0), lap(1, begin=-.5), lap(2, begin=.5), lap(3)]
    result = evaluate([recording(*parts)], [(1, 1)], [100])
    expected = 299 + 2.5 / 3 - .25
    assert at_place(result, 'time')[0][1] == pytest.approx(expected / 60, abs=1e-5)
    assert at_place(result, 'fuel')[0][1] == pytest.approx(expected / 100, abs=1e-4)


def test_the_line_behind_the_first_row_of_the_next_lap():
    # Lap 2 begins at -.5 m, so lap 1 ends between the first and second row of lap 2:
    # half a tick before its own first row, 300 rows, then a quarter. 300.75 ticks.
    parts = [lap(0), lap(1), lap(2, begin=-.5), lap(3, begin=.5)]
    result = evaluate([recording(*parts)], [(1, 1)], [100])
    assert at_place(result, 'time')[0][1] == pytest.approx(300.75 / 60, abs=1e-5)


def test_value_at_a_metre():
    distance, values = np.array([0., 2., 4.]), np.array([10., 20., 40.])
    assert [at(distance, values, metre) for metre in (1, 2, 3.5)] == [15, 20, 35]


def test_heights_and_tyres_per_lap():
    data = recording(*stint(2, 2))
    result = evaluate([data], [(1, 2)], [100, 300])
    assert at_place(result, 'front', 'Meter 100')[0] == pytest.approx({1: 32, 2: 32}, abs=1e-4)
    assert at_place(result, 'rear', 'Meter 300')[0] == pytest.approx({1: 45, 2: 45}, abs=1e-4)
    assert at_place(result, 'speed', 'Meter 300')[0] == pytest.approx({1: 252, 2: 252}, abs=1e-4)
    # Lap 1 begins with row 300, lap 2 with row 600: 160 + 3 and 160 + 6 kPa;
    # (40 + 43 + 49) / 3 = 44 °C, plus 3 and 6.
    for place in ('vorne links', 'vorne rechts', 'hinten links', 'hinten rechts'):
        assert at_place(result, 'pressure', place)[0] == pytest.approx({1: 163, 2: 166}, abs=1e-4)
        assert at_place(result, 'surface', place)[0] == pytest.approx({1: 47, 2: 50}, abs=1e-4)
        # 60 °C in every row: the channel stands still.
        assert at_place(result, 'carcass', place)[0] == {1: None, 2: None}
    del data['data']['RRpressure']
    result = evaluate([data], [(1, 2)], [100])
    assert at_place(result, 'pressure', 'hinten rechts')[0] == {1: None, 2: None}
    assert at_place(result, 'pressure', 'hinten links')[0][1] == pytest.approx(163, abs=1e-4)


def test_each_wheel_is_read_from_its_own_channel():
    data = recording(*stint(2))
    for i, wheel in enumerate(WHEELS):
        data['data'][wheel + 'pressure'] = data['data'][wheel + 'pressure'] + 10 * i
    result = evaluate([data], [(1, 1)], [100])
    assert [at_place(result, 'pressure', place)[0][1] for place in (
        'vorne links', 'vorne rechts', 'hinten links', 'hinten rechts')] == pytest.approx(
        [163, 173, 183, 193], abs=1e-4)


def test_a_window_without_full_throttle_has_no_height_but_a_reason():
    # The window ±10 m around 210 lies in the braking from 200 m.
    result = evaluate([recording(*stint(2))], [(1, 1)], [100, 210])
    assert at_place(result, 'front', 'Meter 210')[0] == {1: None}
    assert at_place(result, 'front', 'Meter 100')[0][1] == pytest.approx(32, abs=1e-4)
    (i, number, metre, reason), = result['gaps']
    assert (i, number, metre) == (0, 1, 210) and 'Gas nicht über 98 %' in reason


def test_heights_belong_to_their_lap():
    # Lap 1 is not selected; laps 2 and 3 are 40 and 80 mm higher at the left front.
    parts = [lap(0), lap(1), lap(2, LFrideHeight=.07), lap(3, LFrideHeight=.11), lap(4)]
    result = evaluate([recording(*parts)], [(2, 3)], [100, 300])
    # (70 + 34) / 2 and (110 + 34) / 2.
    for place in ('Meter 100', 'Meter 300'):
        assert at_place(result, 'front', place)[0] == pytest.approx({2: 52, 3: 72}, abs=1e-4)


def test_braking_begins_where_the_pedal_passes_five_percent():
    # Rows at 199 and 201 m, pedal 0 and .2: .05 after a quarter, 199.5 m.
    # Pedal .1 at 401 m: half way, 400 m. 70 - 40 m/s = 108 km/h.
    data = channels(numbered(*stint(2, brakes=((200, .2), (400, .1)))))
    found = brakings(data, lap_of(data, 1))
    assert [metre for metre, _ in found] == pytest.approx([199.5, 400], abs=1e-3)
    assert [lost for _, lost in found] == pytest.approx([108, 108], abs=1e-3)


def test_braking_counts_only_after_full_throttle():
    # From 201 to 219 m braking, then half throttle until 299 m with a second push at
    # 250 m and slower still: 30 m/s. One braking, 70 - 30 m/s = 144 km/h.
    rows = lap(1, brakes=((200, .2),))
    for row in rows:
        if 220 <= row['LapDist'] < 300:
            row.update(Throttle=.5)
        if 250 <= row['LapDist'] < 260:
            row.update(Brake=.5, Speed=30.0)
        if 500 <= row['LapDist'] < 510:
            row.update(Brake=.04)       # not above five percent
    data = channels(numbered(lap(0), rows, lap(2)))
    (metre, lost), = brakings(data, lap_of(data, 1))
    assert metre == pytest.approx(199.5, abs=1e-3) and lost == pytest.approx(144, abs=1e-3)


def test_overlapping_pedals_do_not_end_the_braking():
    # The throttle stays down in the first two rows of the braking, 201 and 203 m.
    rows = lap(1, brakes=((200, .2),))
    for row in rows:
        if 200 <= row['LapDist'] < 204:
            row.update(Throttle=1.0)
    data = channels(numbered(lap(0), rows, lap(2)))
    (_, lost), = brakings(data, lap_of(data, 1))
    assert lost == pytest.approx(108, abs=1e-3)


def test_speed_lost_ends_with_full_throttle():
    # Slower behind the braking, with the throttle down: 35 m/s at 301 m does not count.
    rows = lap(1, brakes=((200, .2),))
    rows[150].update(Speed=35.0)
    data = channels(numbered(lap(0), rows, lap(2)))
    (_, lost), = brakings(data, lap_of(data, 1))
    assert lost == pytest.approx(108, abs=1e-3)


def test_zones_are_matched_between_laps_and_recordings():
    found = zones([{2: [(200, 100), (900, 50)], 3: [(290, 80), (910, 60)]},
                   {2: [(220, 120), (230, 10), (905, 70), (1300, 90)]}])
    # 200, 220, 230, 290: gaps up to 60 m, one zone; the next is 610 m away. In the second
    # recording the braking at 220 is stronger than the one at 230. Medians: 200, 220, 290 and
    # 80, 100, 120; 900, 905, 910 and 50, 60, 70.
    assert found == [
        {'metre': 220, 'lost': 100, 'points': {(0, 2): 200, (0, 3): 290, (1, 2): 220}},
        {'metre': 905, 'lost': 60, 'points': {(0, 2): 900, (0, 3): 910, (1, 2): 905}},
        {'metre': 1300, 'lost': 90, 'points': {(1, 2): 1300}}]


def test_limits_of_a_zone():
    # 100 m apart still belong together, 101 m do not. 30 km/h are strong enough, 29 not.
    assert [z['metre'] for z in zones([{1: [(100, 30)], 2: [(200, 30)]}])] == [150]
    assert [z['metre'] for z in zones([{1: [(100, 30)], 2: [(201, 30)]}])] == [100, 201]
    assert zones([{1: [(100, 29)]}]) == []


def test_a_zone_counts_only_if_every_lap_has_it():
    # Lap 2 of the second recording does not brake at 400 m.
    second = [lap(0), lap(1), lap(2, brakes=((200, .1),)), lap(3)]
    both = [recording(*stint(2, 2)), recording(*second)]
    result = evaluate(both, [(1, 2)] * 2, [100])
    assert [(z['metre'], len(z['points'])) for z in result['zones']] == [(200, 4), (400, 3)]
    assert [place for name, place in result['values'] if name == 'braking'] == ['Zone bei Meter 200']
    assert [place for name, place in result['values'] if name == 'section'] == [
        'Linie bis Meter 200', 'Meter 200 bis Linie']
    text = report(both, [(1, 2)] * 2, [100])
    assert 'Meter 200: 108 km/h, in 4 von 4 Runden\n' in text
    assert 'Meter 400: 108 km/h, in 3 von 4 Runden, nicht gewertet' in text


def test_braking_points_of_both_recordings():
    # First pedal .1, .2, .0625 between 199 and 201 m: .05 after 1/2, 1/4 and 4/5 of 2 m,
    # 200, 199.5 and 200.6 m.
    first = [lap(0), lap(1), lap(2, brakes=((200, .2), (400, .1))), lap(3)]
    second = [lap(0), lap(1, brakes=((200, .0625), (400, .1))), lap(2)]
    result = evaluate([recording(*first), recording(*second)], [(1, 2), (1, 1)], [100])
    one, two = at_place(result, 'braking', 'Zone bei Meter 200')
    assert one == pytest.approx({1: 200, 2: 199.5}, abs=1e-3)
    assert two == pytest.approx({1: 200.6}, abs=1e-3)


def off(rows, begin, end, surface=0, material=27):
    # 27 is astroturf, 15 to 18 grass, 19 to 22 dirt, 23 sand, 24 and 25 gravel.
    for row in rows[begin:end]:
        row.update(PlayerTrackSurface=surface, PlayerTrackSurfaceMaterial=material)
    return rows


def test_longest_stretch_off_the_track():
    # 30 rows from 21 m, 60 rows from 201 m, 10 rows in the approach to the pits.
    data = channels(numbered(off(off(off(lap(1), 10, 40), 100, 160, -1), 200, 210, 2)))
    assert off_track(data, 0, 300) == ((1.0, 201.0), None)
    assert off_track(data, 160, 300) == ((0.0, None), None)


def test_a_lap_counts_only_if_it_was_driven_cleanly():
    standing = lap(3)
    standing[50]['Speed'] = .4
    rows = numbered(lap(0), off(lap(1), 100, 220), off(lap(2), 100, 221), standing, lap(4),
                    lap(5, OnPitRoad=True), lap(6))
    del rows[4 * 300 + 10]      # one row in the middle of lap 4
    found = select(channels(rows), 1, 7)
    # 120 ticks are two seconds and still count, 121 do not; row 100 stands at 201 m.
    assert {number: entry['reason'] for number, entry in found.items()} == {
        1: '', 2: 'neben der Strecke, 2.02 s ab Meter 201', 3: 'Stand', 4: 'Ticklücke',
        5: 'Boxengasse', 6: 'nicht von Linie zu Linie', 7: 'nicht aufgezeichnet'}
    assert found[1]['off'] == (2.0, 201.0)


def judged(rows):
    return select(channels(numbered(lap(0), rows, lap(2))), 1, 1)[1]


def test_half_a_second_on_loose_ground_spoils_a_lap():
    # 29 rows are .48 s, 30 rows .5 s; row 100 stands at 201 m.
    for material, name in ((15, 'Gras'), (18, 'Gras'), (19, 'Erde'), (22, 'Erde'), (23, 'Sand'),
                           (24, 'Kies'), (25, 'Kies')):
        short, long = (judged(off(lap(1), 100, end, material=material)) for end in (129, 130))
        assert (short['reason'], short['loose']) == ('', (29 / 60, name, 201.0))
        assert long['reason'] == f'neben der Strecke, 0.50 s auf {name} ab Meter 201'


def test_other_grounds_fall_under_the_two_seconds_only():
    # 84 rows are 1.4 s: asphalt, paint, kerb, the neighbours 14 and 26, astroturf.
    for material in (1, 9, 11, 14, 26, 27):
        found = judged(off(lap(1), 100, 184, material=material))
        assert (found['reason'], found['off'], found['loose']) == ('', (1.4, 201.0), None)


def test_grass_and_gravel_in_one_stretch():
    # 15 rows of grass from 201 m and 15 of gravel: together .5 s.
    rows = off(off(lap(1), 100, 115, material=15), 115, 130, material=24)
    assert judged(rows)['reason'] == 'neben der Strecke, 0.50 s auf Gras/Kies ab Meter 201'
    # A row of astroturf between them parts them: 15 and 14 rows, .25 s from 201 m.
    off(rows, 115, 116)
    found = judged(rows)
    assert (found['reason'], found['loose']) == ('', (.25, 'Gras', 201.0))


def test_loose_ground_under_a_car_on_the_track_does_not_count():
    found = judged(off(lap(1), 100, 160, surface=3, material=24))
    assert (found['reason'], found['loose']) == ('', None)


def test_more_than_two_seconds_are_named_as_before():
    # 121 rows, gravel all the way.
    assert (judged(off(lap(1), 100, 221, material=24))['reason']
            == 'neben der Strecke, 2.02 s ab Meter 201')


def test_what_the_report_says_about_the_ground():
    # 60 rows of astroturf from 201 m, 12 rows of gravel from 501 m.
    rows = off(off(lap(1), 100, 160), 250, 262, material=24)
    data = recording(lap(0), rows, lap(2))
    text = report([data], [(1, 1)], [100])
    assert ('    Runde 1 zählt, war aber 1.00 s neben der Strecke ab Meter 201, '
            'auf losem Grund 0.20 s (Kies) ab Meter 501\n') in text
    assert 'mindestens 0.5 s\nam Stück auf Gras, Erde, Sand oder Kies' in text
    assert 'eigene Festlegungen' in text and 'Untergrund: nicht gemessen' not in text
    # With the channel both laps are out; without it a second of gravel stays, 2.02 s do not.
    data = recording(lap(0), off(lap(1), 100, 160, material=24), off(lap(2), 100, 221), lap(3))
    assert [entry['reason'] != '' for entry in select(data['data'], 1, 2).values()] == [True, True]
    del data['data']['PlayerTrackSurfaceMaterial']
    text = report([data], [(1, 2)], [100])
    assert '    Untergrund: nicht gemessen, es gilt nur die Regel mit 2 s\n' in text
    assert '    Runde 1 zählt, war aber 1.00 s neben der Strecke ab Meter 201\n' in text
    assert '    Runde 2 fehlt: neben der Strecke, 2.02 s ab Meter 201\n' in text


def test_half_a_metre_per_second_is_not_standing():
    slow = lap(1)
    slow[50]['Speed'] = .5
    assert select(channels(numbered(lap(0), slow, lap(2))), 1, 1)[1]['reason'] == ''


def test_a_lost_tick_on_the_line_spoils_both_laps():
    rows = numbered(lap(0), lap(1), lap(2), lap(3))
    del rows[600]       # the first row of lap 2
    found = select(channels(rows), 1, 2)
    assert [found[n]['reason'] for n in (1, 2)] == ['Ticklücke'] * 2


def test_a_car_put_back_behind_the_line_spoils_both_laps():
    # Lap 1 ends at 579 m, lap 2 begins one tick later at 1 m.
    data = channels(numbered(lap(0), lap(1)[:290], lap(2), lap(3)))
    assert [entry['reason'] for entry in laps(data)][1:3] == ['', '']
    assert [entry['reason'] for entry in select(data, 1, 2).values()] == ['Positionssprung'] * 2


def test_a_recording_that_ends_on_the_line():
    rows = numbered(lap(0), lap(1), lap(2))
    assert select(channels(rows[:601]), 1, 1)[1]['reason'] == 'Aufzeichnung endet auf der Linie'
    assert select(channels(rows[:602]), 1, 1)[1]['reason'] == ''


def test_without_the_surface_channel_nothing_is_said_about_it():
    data = recording(lap(0), off(lap(1), 0, 200), lap(2))
    del data['data']['PlayerTrackSurface']
    assert select(data['data'], 1, 1)[1]['reason'] == ''
    assert 'neben der Strecke: nicht gemessen' in report([data], [(1, 1)], [100])


def test_the_same_lap_number_twice():
    # A whole lap 1 and later a piece numbered 1: the whole lap counts. Then the piece first.
    assert select(channels(numbered(lap(0), lap(1), lap(2), lap(1))), 1, 1)[1]['begin'] == 300
    assert select(channels(numbered(lap(1), lap(1), lap(2))), 1, 1)[1]['begin'] == 300
    # The car stood in the whole lap: that reason stays when a piece follows.
    stood = lap(1)
    stood[50]['Speed'] = .4
    assert select(channels(numbered(lap(0), stood, lap(2), lap(1))), 1, 1)[1]['reason'] == 'Stand'
    with pytest.raises(ValueError, match='Runde 1 gibt es in der Aufzeichnung zweimal'):
        select(channels(numbered(lap(0), lap(1), lap(1), lap(2))), 1, 1)


def test_refused_recordings():
    good = recording(*stint(2))
    with pytest.raises(ValueError, match='Verschiedene Strecken: other, testring'):
        evaluate([good, recording(*stint(2), track='other')], [(1, 1)] * 2, [100])
    with pytest.raises(ValueError, match='Verschiedene Autos: bus, car'):
        evaluate([good, recording(*stint(2), car='bus')], [(1, 1)] * 2, [100])
    with pytest.raises(ValueError, match='Keine gültige Runde in one: Runde 2: nicht von Linie '
                                         'zu Linie; Runde 3: nicht aufgezeichnet'):
        evaluate([good], [(2, 3)], [100])


def test_spread_is_the_sample_standard_deviation():
    # 10, 12, 14 around 12: (4 + 0 + 4) / 2 = 4, root 2.
    assert spread([10, 12, 14]) == pytest.approx(2)
    assert spread([10]) is None


def test_rule_for_not_distinguishable():
    # Spread 2 on both sides, three laps each: 2 * sqrt(4/3 + 4/3) = 3.26599.
    difference, limit, distinguishable = compared([10, 12, 14], [13, 15, 17])
    assert (difference, distinguishable) == (3, False)
    assert limit == pytest.approx(3.26599, abs=1e-5)
    assert compared([10, 12, 14], [13.5, 15.5, 17.5])[2] is True
    assert compared([13.5, 15.5, 17.5], [10, 12, 14])[::2] == (-3.5, True)
    # Sixteen laps 10 and 14: squares 16 * 4, root of 64 / 15 = 2.06559, more than
    # 2 * sqrt(2 * 64 / 15 / 16) = 1.46059.
    many = [10, 14] * 8
    assert compared(many, [v + 2 for v in many])[1:] == (pytest.approx(2.06559, abs=1e-5), False)
    assert compared(many, [v + 2.1 for v in many])[2] is True
    # One side without spread: the other one's counts, whichever it is.
    for pair in ((many, [14] * 16), ([14] * 16, many)):
        assert compared(*pair)[1:] == (pytest.approx(2.06559, abs=1e-5), False)
    # Unequal numbers: 2 * sqrt(4 / 3 + 4.26667 / 16) = 2 * sqrt(1.6) = 2.52982.
    assert compared([10, 12, 14], many)[1] == pytest.approx(2.52982, abs=1e-5)
    # No spread at all: equal is not distinguishable, different is.
    assert compared([5, 5, 5], [5, 5, 5]) == (0, 0, False)
    assert compared([5, 5, 5], [6, 6, 6]) == (1, 0, True)
    # Two laps on one side are too few, none gives nothing.
    assert compared([10, 10, 10], [20, 20]) == (10, None, False)
    assert compared([], [1, 2, 3]) == (None, None, False)
    assert compared([1, 2, 3], []) == (None, None, False)


def test_block_with_the_last_three_laps():
    chosen = {number: {'reason': ''} for number in range(2, 7)}
    result = {'selected': [chosen, chosen]}
    first = {2: 110.0, 3: 102.0, 4: 103.0, 6: 101.0}
    second = {2: 100.0, 3: 100.0, 4: 100.0, 5: 100.0, 6: 100.0}
    lines = block('time', '', [first, second], result, [(2, 6)] * 2)
    assert lines[0] == 'Rundenzeit (s)'
    # 416 / 4 = 104; middle of 102 and 103; squares 36 + 4 + 1 + 9 = 50, root of 50 / 3.
    # Laps 4 to 6 without 5: 103 and 101, mean 102, root of 2. Lap 5 is missing.
    assert lines[2].replace('|', ' ').split() == [
        '[1]', '4', '104.000', '102.500', '4.082', '2', '102.000', '1.414',
        '110.000', '102.000', '103.000', '-', '101.000']
    assert lines[4] == '  beste Runde: [1] 101.000 (Runde 6) · [2] 100.000 (Runde 2)'
    # The spread 4.082 is the same as 2 * sqrt(16.667 / 4) and more than the 4 s.
    assert lines[5] == ('  [2] minus [1]: -4.000 nicht unterscheidbar (Grenze 4.082) | letzte 3: '
                        '-2.000 nicht unterscheidbar (zu wenige Runden)')
    # Five laps of 100 against five of 99: no spread, the limit is 0.
    other = block('fuel', '', [second, {n: 99.0 for n in second}], result, [(2, 6)] * 2)
    assert other[0] == 'Verbrauch (l)' and not any('beste' in line for line in other)
    assert other[-1] == ('  [2] minus [1]: -1.000 über der Grenze 0.000 | letzte 3: '
                         '-1.000 über der Grenze 0.000')


def test_block_without_values():
    result = {'selected': [{1: {}}, {1: {}}]}
    none, some, ranges = {1: None}, {1: 170.0}, [(1, 1)] * 2
    assert block('carcass', 'vorne links', [none, none], result, ranges) == [
        'Reifentemperatur Karkasse am Rundenbeginn, vorne links (°C): nicht gemessen']
    assert block('front', 'Meter 350', [none, none], result, ranges) == [
        'Höhe vorne, Meter 350 (mm): keine Runde erfüllt das Fenster']
    assert block('pressure', 'vorne links', [some, none], result, ranges)[-2:] == [
        '  [2] nicht gemessen', '  [2] minus [1]: unbekannt | letzte 3: unbekannt']
    assert block('front', 'Meter 350', [none, some], result, ranges)[2] == '  [1] keine Runde'


def test_conditions_over_the_laps_that_count():
    # Only lap 2 is selected, the others are warmer. The wind turns between 350° and 10°:
    # the mean direction is 0°, not 180°.
    rows = lap(2, AirTemp=21.5, TrackTempCrew=31.0, WindVel=3.0)
    for i, row in enumerate(rows):
        row['WindDir'] = np.radians(350 if i % 2 else 10)
    warm = {'AirTemp': 31.5, 'TrackTempCrew': 41.0, 'WindVel': 9.0}
    one = recording(lap(0, **warm), lap(1, **warm), rows, lap(3, **warm), BuildVersion='1.2',
                    DriverCarVersion='3.4', TrackVersion='5.6')
    found = conditions(one, {2: lap_of(one['data'], 2)})
    # 50 l in the first row, 600 rows later 44 l.
    assert found == {
        'Tank am Anfang der Aufzeichnung': '50.0 l',
        'Tank am Beginn der ersten gültigen Runde': '44.0 l', 'Lufttemperatur': '21.5 °C',
        'Streckentemperatur': '31.0 °C', 'Wind': '3.0 m/s', 'Windrichtung': '0°',
        'Streckenzustand (Gummi)': 'low usage', 'Sitzungsart': 'Offline Testing',
        'Simulationsversion': '1.2', 'Fahrzeugversion': '3.4', 'Streckenversion': '5.6'}
    for name in ('AirTemp', 'TrackTempCrew', 'WindVel', 'WindDir'):
        del one['data'][name]
    one['rubber'] = []
    missing = conditions(one, {2: lap_of(one['data'], 2)})
    assert [missing[k] for k in ('Lufttemperatur', 'Streckentemperatur', 'Wind', 'Windrichtung',
                                 'Streckenzustand (Gummi)')] == ['nicht gemessen'] * 4 + ['unbekannt']


def test_warnings_name_what_differs():
    a = recording(*stint(2), setup={'Wing': '10', 'Spring': '250', 'Cross': '50'}, BuildVersion='1')
    b = recording(*stint(2, AirTemp=22.0), setup={'Wing': '8', 'Spring': '250', 'Bar': '3'},
                  BuildVersion='2')
    c = recording(*stint(2), setup={}, BuildVersion='1')
    valid = [{1: lap_of(r['data'], 1)} for r in (a, b, c)]
    lines, same = warnings([a, b, c], valid)
    assert 'WARNUNG Lufttemperatur: [1] 20.0 °C · [2] 22.0 °C · [3] 20.0 °C' in lines
    assert 'WARNUNG Simulationsversion: [1] 1 · [2] 2 · [3] 1' in lines
    assert 'WARNUNG Setup: keine Einstellungen in [3], Vergleich nicht möglich' in lines
    assert 'WARNUNG Setup [1] gegen [2]: 3 verschiedene Einstellungen: Wing, Cross, Bar' in lines
    assert sum('gegen' in line for line in lines) == 1
    assert any('nicht sicher ein anderes Setup' in line for line in lines)
    assert 'Wind 2.0 m/s' in same and not any(text.startswith('Setup') for text in same)
    lines, same = warnings([a, a], valid[:1] * 2)
    assert lines == [] and 'Setup [1] und [2]' in same and 'Simulationsversion 1' in same


TEXT = ('---\nWeekendInfo:\n TrackName: {track}\n BuildVersion: {build}\nSessionInfo:\n'
        ' Sessions:\n - SessionNum: 0\n   SessionType: Offline Testing\n'
        '   SessionTrackRubberState: {rubber}\nDriverInfo:\n DriverCarIdx: 0\n Drivers:\n'
        ' - CarIdx: 0\n   CarPath: testcar\nCarSetup:\n Chassis:\n  Wing: {wing}\n')


def save(path, rows, monkeypatch, units=UNITS, rate=60, kinds=KINDS, **text):
    values = {'track': 'testring', 'build': '1.2', 'rubber': 'low usage', 'wing': '10', **text}
    monkeypatch.setattr(recordings, 'drive', lambda i: rows[i])
    write_ibt(path, range(len(rows)), rate=rate, channels={k: (v, 1) for k, v in kinds.items()},
              info=TEXT.format(**values).encode())
    blob = bytearray(path.read_bytes())
    for i, name in enumerate(kinds):    # the unit is the last text of a 144-byte table entry
        struct.pack_into('<32s', blob, 144 + 144 * i + 112, units.get(name, '').encode())
    path.write_bytes(bytes(blob))


def test_command_line(tmp_path, monkeypatch, capsys):
    one, two = tmp_path / 'one.ibt', tmp_path / 'two.ibt'
    save(one, numbered(*stint(2, 2, 2, 2, 2, 2)), monkeypatch)
    save(two, numbered(*stint(2, 2.5, 2.5, 2.5, 2.5, 2.5)), monkeypatch, wing='8', build='1.3',
         rubber='high usage')
    assert read(one)['rubber'] == ['low usage']
    assert main([str(one), str(two), '--meter', '100', '300']) == 0
    text = capsys.readouterr().out
    lines = text.splitlines()
    for expected in ('WARNUNG Simulationsversion: [1] 1.2 · [2] 1.3',
                     'WARNUNG Streckenzustand (Gummi): [1] low usage · [2] high usage',
                     'WARNUNG Setup [1] gegen [2]: 1 verschiedene Einstellungen: Chassis / Wing',
                     '[1] one.ibt: Runden 2-6, gültig 5 von 5',
                     '[2] two.ibt: Runden 2-6, gültig 5 von 5'):
        assert expected in lines
    # The warnings come before everything else.
    warned = [i for i, line in enumerate(lines) if line.startswith('WARNUNG')]
    assert warned == list(range(len(warned)))
    assert 'kein Signifikanztest' in text and 'zählt, war aber' not in text
    # Laps of 300 ticks = 5 s against 240.1 ticks once and 240 four times: 4.00167 and
    # 4 s, mean 4.00033, spread .00167 / sqrt(5) = .00075.
    start = lines.index('Rundenzeit (s)')
    assert lines[start + 2].split()[:5] == ['[1]', '5', '5.000', '5.000', '0.000']
    assert lines[start + 3].split()[:5] == ['[2]', '5', '4.000', '4.000', '0.001']
    assert '[2] minus [1]: -1.000 über der Grenze 0.001' in lines[start + 5]
    for word in ('Sieger', 'besser', 'schneller', 'empf', 'Empf'):
        assert word not in text
    # The blocks stand in this order.
    titles = ['Rundenzeit (s)', 'Verbrauch (l)', 'Höchsttempo (km/h)',
              'Bremsbeginn, Zone bei Meter 200 (m)', 'Abschnitt, Linie bis Meter 200 (s)',
              'Tempo im Fenster, Meter 100 (km/h)', 'Höhe vorne, Meter 100 (mm)',
              'Höhe hinten, Meter 300 (mm)', 'Reifendruck am Rundenbeginn, vorne links (kPa)',
              'Reifentemperatur Oberfläche am Rundenbeginn, vorne links (°C)',
              'Reifentemperatur Karkasse am Rundenbeginn, vorne links (°C): nicht gemessen']
    places = [lines.index(title) for title in titles]
    assert places == sorted(places)


def test_command_line_with_one_range_per_recording(tmp_path, monkeypatch, capsys):
    one, two = tmp_path / 'one.ibt', tmp_path / 'two.ibt'
    parts = stint(2, 2, 2)
    off(parts[2], 100, 130)
    off(parts[3], 100, 250)
    save(one, numbered(*parts), monkeypatch)
    save(two, numbered(*stint(2, 2)), monkeypatch)
    assert main([str(one), str(two), '--runden', '1-3', '1-2', '--meter', '100', '210']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert '[1] one.ibt: Runden 1-3, gültig 2 von 3' in lines
    assert '[2] two.ibt: Runden 1-2, gültig 2 von 2' in lines
    # 30 and 150 rows from 201 m.
    assert '    Runde 2 zählt, war aber 0.50 s neben der Strecke ab Meter 201' in lines
    assert '    Runde 3 fehlt: neben der Strecke, 2.50 s ab Meter 201' in lines
    assert any(line.startswith('  ohne Wert: [1] Runde 1, Meter 210: Gas nicht') for line in lines)
    with pytest.raises(SystemExit):
        main([str(one), str(two), '--runden', '1-2', '1-2', '1-2'])


def test_default_metres_and_unreadable_input(tmp_path, monkeypatch, capsys):
    one, rows = tmp_path / 'one.ibt', numbered(*stint(2, 2))
    save(one, rows, monkeypatch)
    # 650 m and more do not exist on a track of 600 m.
    assert main([str(one), '--runden', '1-2']) == 1
    assert 'Meter 650 reicht über die Start-Ziel-Linie' in capsys.readouterr().out
    for changes, message in (
            ({'units': {**UNITS, 'FuelLevel': 'gal'}}, 'FuelLevel in gal statt l'),
            ({'units': {**UNITS, 'LFpressure': 'psi'}}, 'LFpressure in psi statt kPa'),
            ({'units': {**UNITS, 'Speed': 'km/h'}}, 'Speed in km/h statt m/s'),
            ({'rate': 30}, 'one.ibt hat 30 statt 60 Zeilen je Sekunde'),
            ({'kinds': {k: v for k, v in KINDS.items() if k != 'FuelLevel'}},
             'es fehlt FuelLevel')):
        save(one, rows, monkeypatch, **changes)
        assert main([str(one), '--runden', '1-2', '--meter', '100']) == 1
        assert message in capsys.readouterr().out
    assert main([str(tmp_path / 'none.ibt')]) == 1


def test_defaults_are_the_places_and_laps_of_the_test_plan(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(module, 'read', lambda path: path)
    monkeypatch.setattr(module, 'report', lambda *given: seen.append(given) or 'text')
    assert main(['a', 'b', 'c']) == 0
    assert seen == [(['a', 'b', 'c'], [(2, 6)] * 3, [350, 650, 1900, 3600, 4850])]


def test_full_throttle_begins_above_98_percent():
    # Braking from 200 m; the throttle of the whole lap before it is 97 or 99 percent.
    for throttle, count in ((.97, 0), (.99, 1)):
        rows = lap(1, brakes=((200, .1),), Throttle=throttle)
        data = channels(numbered(lap(0), rows, lap(2)))
        assert len(brakings(data, lap_of(data, 1))) == count


def test_a_temperature_is_measured_only_if_all_its_parts_move():
    data = recording(*stint(2))
    data['data']['LFtempM'] = np.full_like(data['data']['LFtempM'], 43)
    result = evaluate([data], [(1, 1)], [100])
    assert at_place(result, 'surface', 'vorne links')[0] == {1: None}
    assert at_place(result, 'surface', 'vorne rechts')[0][1] == pytest.approx(47, abs=1e-4)


def test_a_recording_that_begins_without_a_position():
    # The first rows of real recordings stand at 0 m of 0 %.
    out = lap(0)
    for row in out[:5]:
        row.update(LapDist=0.0, LapDistPct=0.0)
    result = evaluate([recording(out, lap(1), lap(2))], [(1, 1)], [100])
    assert at_place(result, 'time')[0][1] == pytest.approx(5, abs=1e-6)


def test_state_of_the_session_the_laps_belong_to():
    # Session 1 of two; the tank at the first of two laps: 50 l less 300 rows, 47 l.
    one = recording(*[[{**row, 'SessionNum': 1} for row in part] for part in stint(2, 2)],
                    rubber=['low usage', 'high usage'])
    one['meta']['sessions'] = ['Practice', 'Race']
    found = conditions(one, {n: lap_of(one['data'], n) for n in (1, 2)})
    assert (found['Sitzungsart'], found['Streckenzustand (Gummi)']) == ('Race', 'high usage')
    assert found['Tank am Beginn der ersten gültigen Runde'] == '47.0 l'


def test_three_recordings_are_compared_pair_by_pair():
    three = [recording(*stint(2), setup={'Wing': wing}) for wing in ('10', '8', '6')]
    lines = report(three, [(1, 1)] * 3, [100]).splitlines()
    start = lines.index('Rundenzeit (s)')
    assert [line.split(':')[0].strip() for line in lines[start + 6:start + 9]] == [
        '[2] minus [1]', '[3] minus [1]', '[3] minus [2]']
    assert [line for line in lines if 'gegen' in line] == [
        f'WARNUNG Setup [{a}] gegen [{b}]: 1 verschiedene Einstellungen: Wing'
        for a, b in ((1, 2), (1, 3), (2, 3))]
