"""What a pit stop costs against the own clean passes of the same stretch.

The race here is made up, 60 samples a second on a lap of 3600 m. The car
starts 100 m before the line and drives 60 m/s, one metre a sample. The pit
lane begins 300 m before the line and ends 200 m past it. The points lie 500 m
further out, so the stretch begins 800 m before the line and ends 700 m past
it, 1500 m in all. It is driven at another speed at the end of every lap:

    end of lap   speed        1500 m take
        1        30 m/s       50 s      first lap: does not count
        2        60 m/s       25 s
        3        50 m/s       30 s
        4        75 m/s       20 s
        5        pit stop
        6        30 m/s       50 s      first pass after the stop: does not count
        7        62.5 m/s     24 s
        8        40 m/s       37.5 s

Clean are 20, 24, 25, 30 and 37.5 s: median 25, middle half 24 to 30.

The stop: 500 m at 60 m/s, the 500 m of the pit lane at 30 m/s, 4 s standing
100 m before the line, 500 m at 60 m/s: 8.333 + 16.667 + 4 + 8.333 = 37.333 s.
So the loss is 12.333 s, of which 4 s are standing and 8.333 s the drive.

After the second point the car does 50 instead of 60 m/s up to the next
stretch, 2100 m. All expected values follow from this, not from the code."""
import json
from functools import lru_cache

import numpy as np
import pytest

from engineer.data.stops import visits
from engineer.strategy import pitloss
from engineer.strategy.pitloss import Course, loss, main, refuelling, spread, through, usable
from tests import test_continuity
from tests.test_continuity import write_ibt

LAP = 3600
PACE = {1: 30, 2: 60, 3: 50, 4: 75, 6: 30, 7: 62.5, 8: 40}
META = {'hz': 60, 'sessions': ['Race'], 'TrackLength': '3.60 km'}
NEAR = .002  # seconds
STOP = ((5, 240),)  # at the end of which lap the car stands, and for how many samples


@lru_cache
def driven(stands=STOP, lanes=(5,), pace=()):
    """Metres and speed of every sample. Steps are whole 24ths of a metre."""
    pace, waiting = PACE | dict(pace), {lap * LAP + 3500: samples for lap, samples in stands}
    metres, speeds, now = [], [], (LAP - 100) * 24
    while now < (9 * LAP + 750) * 24:
        lap, metre = divmod(now / 24, LAP)
        stretch = lap if metre >= 2800 else lap - 1 if metre < 700 else None
        speed = pace.get(stretch, 60)
        if stretch in lanes and (metre >= 3300 or metre < 200):
            speed = 30
        if stretch is None and lap == 6:
            speed = 50
        samples = waiting.pop(now / 24, 0)
        metres += [now / 24] * (samples + 1)
        speeds += [0] * samples + [speed]
        now += round(speed * 24 / 60)
    assert not waiting
    return np.array(metres), np.array(speeds, dtype=float)


def recording(lanes=(5,), **options):
    metres, speed = driven(lanes=lanes, **options)
    n = len(metres)
    inside = np.zeros(n, dtype=bool)
    for lap in lanes:
        inside |= (metres >= lap * LAP + 3300) & (metres < (lap + 1) * LAP + 200)
    still = np.flatnonzero(speed == 0)
    service, rise = np.zeros(n, dtype=bool), np.zeros(n)
    if len(still):
        service[still[10]:still[-1]] = True
        rise[still[20] + 1:still[20] + 101] = .04     # 4 l within 100 samples
    return {
        'SessionTick': 7000 + np.arange(n), 'SessionNum': np.zeros(n, dtype=int),
        'SessionState': np.full(n, 4), 'SessionFlags': np.zeros(n, dtype='u4'),
        'LapDistPct': metres / LAP % 1, 'Speed': speed.copy(), 'FuelLevel': 10 + np.cumsum(rise),
        'OnPitRoad': inside, 'PitstopActive': service, 'dpTireChange': np.ones(n),
        'PitRepairLeft': np.where(inside, 12.5, 0), 'PitOptRepairLeft': np.where(inside, 7.5, 0),
    }


def at(lap, metre):
    """First sample at or past this place in the drive with the one stop."""
    return int(np.searchsorted(driven()[0], lap * LAP + metre))


def since(data, sample):
    return np.arange(len(data['Speed'])) >= sample


def part(data, begin, stop):
    return {name: values[begin:stop] for name, values in data.items()}


def measured(data, number=0, meta=META):
    course = Course(data, meta)
    return loss(data, course, course.visits[number])


def test_every_number_of_a_stop():
    begin = at(5, 3300)
    assert measured(recording()) == {
        'begin': begin, 'begin_time': pytest.approx(begin / 60, abs=.001),
        'first': .77778, 'second': .19444,      # 2800 / 3600 and 700 / 3600
        'passage': pytest.approx(37.333, abs=NEAR), 'clean': 5,
        'normal': pytest.approx(25, abs=NEAR), 'low': pytest.approx(24, abs=NEAR),
        'high': pytest.approx(30, abs=NEAR),
        'loss': pytest.approx(12.333, abs=NEAR), 'standing': 4.0, 'drive': pytest.approx(8.333, abs=NEAR),
        'litres': 4.0, 'fuel_seconds': 1.667, 'rate': 2.4,      # 100 / 60 s, 4 / (100 / 60)
        'tyres': ['LF', 'RF', 'LR', 'RR'], 'repair': 12.5, 'optional_repair': 7.5,
        'damaged': False, 'yellow': False,
        # From 700 m to the line. This lap: 2100 / 50 + 800 / 30 = 68.667 s. The
        # others: 35 s + 800 m at the pace of the stretch = 48.333, 51, 45.667,
        # 47.8 and 55 s, median 48.333.
        'rest': pytest.approx(20.333, abs=NEAR), 'rest_clean': 5,
        # Lap 7: 700 / 30 + 2100 / 60 + 800 / 62.5 = 71.133 s. Laps 2, 3, 4 and 8:
        # 71.667, 62.667, 59.667 and 66.2 s, median 64.433.
        'next': pytest.approx(6.7, abs=NEAR), 'next_clean': 4,
        'note': None}


def test_services_at_the_same_time_are_in_the_loss_once():
    # Twice the fuel within the same stand changes nothing but the litres.
    data = recording()
    one, two = measured(data), measured(data | {'FuelLevel': 10 + 2 * (data['FuelLevel'] - 10)})
    assert two['litres'] == 8.0
    assert (two['loss'], two['standing'], two['drive']) == (one['loss'], one['standing'], one['drive'])


def test_a_passing_time_lies_between_the_two_samples():
    # 20 m a sample: 3590, then 3610 m, so the line is half a sample past the first.
    metres = np.array([3550, 3570, 3590, 3610, 3630, 3650])
    data = {name: np.zeros(6, dtype=int) for name in ('SessionNum', 'SessionFlags', 'PitstopActive', 'FuelLevel')}
    data |= {'SessionTick': np.array([5, 6, 7, 8, 9, 10]), 'SessionState': np.full(6, 4),
             'LapDistPct': metres / LAP % 1, 'Speed': np.full(6, 1200.),
             'OnPitRoad': np.array([0, 0, 0, 0, 0, 1], dtype=bool)}
    course = Course(data, META)
    assert course.crossings(0).tolist() == [3]
    assert course.time(3, 0) == pytest.approx(7.5 / 60)
    assert course.time(1, 3555 / LAP) == pytest.approx(5.25 / 60)
    assert course.seconds((1, 3), 3555 / LAP, 0) == pytest.approx(2.25 / 60)
    # Two ticks are lost between these samples, so it is half of three ticks.
    data['SessionTick'] = np.array([5, 6, 7, 10, 11, 12])
    assert Course(data, META).time(3, 0) == pytest.approx(8.5 / 60)


@pytest.mark.parametrize('bit', [0x8, 0x100, 0x4000, 0x8000])
def test_a_pass_under_yellow_is_not_clean(bit):
    data = recording()
    data['SessionFlags'][at(3, 3000)] = bit
    result = measured(data)
    # Without the 30 s: 20, 24, 25 and 37.5 s, median 24.5.
    assert result['clean'] == 4 and result['normal'] == pytest.approx(24.5, abs=NEAR)
    assert result['yellow'] is False


def test_other_flags_do_not_matter_and_yellow_at_the_stop_is_told():
    data = recording()
    data['SessionFlags'][:] = 0x10040024    # green, blue, serviceable, start hidden
    assert measured(data)['clean'] == 5
    data['SessionFlags'][at(6, 600)] = 0x100
    result = measured(data)
    assert result['yellow'] is True and result['clean'] == 5
    assert result['loss'] == pytest.approx(12.333, abs=NEAR)


def test_a_damaged_car_is_told():
    data = recording()
    data['SessionFlags'][at(5, 3300)] = 0x100000
    assert measured(data)['damaged'] is True


@pytest.mark.parametrize('channel, value', [('SessionState', 5), ('SessionNum', 1), ('OnPitRoad', True),
                                            ('Speed', .4)])
def test_a_pass_with_another_disturbance_is_not_clean(channel, value):
    data = recording()
    data[channel][at(3, 3000)] = value
    # The pass after a visit to the pit lane does not count either: the 20 s of lap 4.
    rest = [25, 24, 37.5] if channel == 'OnPitRoad' else [25, 20, 24, 37.5]
    assert Course(data, META).clean(2800 / LAP, 700 / LAP, 0) == pytest.approx(rest, abs=NEAR)


def test_slow_is_not_standing():
    data = recording()
    data['Speed'][at(3, 3000)] = .5
    assert measured(data)['clean'] == 5


@pytest.mark.parametrize('metre, clean', [(2797, 5), (2801, 4), (4298, 4), (4303, 5)])
def test_only_what_happens_between_the_points_disturbs(metre, clean):
    # The stretch goes from 2800 to 4300 m.
    data = recording()
    data['SessionFlags'][at(2, metre)] = 8
    assert measured(data)['clean'] == clean


def test_a_lost_tick_spoils_a_clean_pass_but_not_the_stop():
    data = recording()
    assert measured(data | {'SessionTick': data['SessionTick'] + since(data, at(3, 3000))})['clean'] == 4
    # 30 ticks lost while the car stands: it stood for 270 ticks.
    result = measured(data | {'SessionTick': data['SessionTick'] + 30 * since(data, at(5, 3500) + 5)})
    assert result['clean'] == 5 and result['standing'] == 4.5
    assert result['loss'] == pytest.approx(12.833, abs=NEAR)
    assert result['drive'] == pytest.approx(8.333, abs=NEAR)


def moved(data, sample, metres):
    """The car is further on from this sample than it can have driven."""
    return data | {'LapDistPct': (data['LapDistPct'] + since(data, sample) * metres / LAP) % 1}


def test_a_position_jump_spoils_a_clean_pass():
    data = moved(moved(recording(), at(3, 3000), 5), at(3, 3100), -5)
    assert measured(data)['clean'] == 4


def test_a_position_jump_at_the_stop_gives_no_loss():
    data = moved(moved(recording(), at(5, 2900), 50), at(5, 3000), -50)
    result = measured(data)
    assert result['loss'] is None and result['note'] == 'Positionssprung im Abschnitt'
    # Driven, and on the way to the pit lane: there the share of the lap snaps
    # over to the other road, the car does not.
    way = np.where(since(data, at(5, 2850)) & ~since(data, at(5, 3300)), 2, 3)
    assert measured(data | {'PlayerTrackSurface': way})['loss'] == pytest.approx(12.333, abs=NEAR)
    for other in (at(5, 2900) - 1, at(5, 2900)):
        track = way.copy()
        track[other] = 3
        assert measured(data | {'PlayerTrackSurface': track})['note'] == 'Positionssprung im Abschnitt'
        # A standing car was put there.
        speed = data['Speed'].copy()
        speed[other] = 0
        result = measured(data | {'PlayerTrackSurface': way, 'Speed': speed})
        assert result['note'] == 'Positionssprung im Abschnitt'


def test_the_first_lap_ends_at_the_first_line_half_a_lap_away():
    # The race gets under way 40 m past the line instead of 100 m before it.
    data = recording()
    data['SessionState'][:at(1, 40)] = 3
    assert measured(data)['clean'] == 5
    # Or at 2000 m of lap 1: the next line is less than half a lap away, so the
    # pass at the end of lap 2 belongs to the first lap too. 20, 24, 30, 37.5 s.
    data['SessionState'][:at(1, 2000)] = 3
    result = measured(data)
    assert result['clean'] == 4 and result['normal'] == pytest.approx(27, abs=NEAR)


def test_no_race_no_clean_passes():
    data = recording()
    assert Course(data, META).clean(.8, .2, 1) == []
    data['SessionState'][:] = 3
    assert Course(data, META).clean(.8, .2, 0) == []
    data['SessionState'][at(9, 700):] = 4   # under way, but there is no line any more
    assert Course(data, META).clean(.8, .2, 0) == []


def test_a_pit_lane_that_does_not_touch_the_line():
    # The same drive with the line 1800 m further on and the race under way from
    # 100 m before it. The stretch goes from 1000 to 2500 m, the passes stay.
    data = recording()
    data['LapDistPct'] = (data['LapDistPct'] + .5) % 1
    data['SessionState'][:at(1, 1700)] = 3
    result = measured(data)
    assert (result['first'], result['second']) == (.27778, .69444)
    assert result['clean'] == 5 and result['loss'] == pytest.approx(12.333, abs=NEAR)
    # From 2500 m to the line: 1100 m at 50 instead of 60 m/s, 22 - 18.333 s.
    assert result['rest'] == pytest.approx(3.667, abs=NEAR)


def test_a_line_between_the_pit_exit_and_the_second_point():
    # The same drive with the line 500 m further on, the exit 300 m before it and
    # the second point 200 m past it.
    data = recording()
    data['LapDistPct'] = (data['LapDistPct'] - 500 / LAP) % 1
    data['SessionState'][:at(1, 400)] = 3
    result = measured(data)
    assert result['clean'] == 5 and result['loss'] == pytest.approx(12.333, abs=NEAR)
    # Up to the line: 2100 / 50 + 1300 / 30 = 85.333 s. The others: 35 s + 1300 m at the
    # pace of the stretch = 56.667, 61, 52.333, 55.8 and 67.5 s, median 56.667.
    assert result['rest'] == pytest.approx(28.667, abs=NEAR)
    # The lap after that: 200 / 30 + 35 + 1300 / 62.5 = 62.467 s. The others, without the
    # one that began at the pit exit: 63.333, 64.333, 56.333 and 70.7 s, median 63.833.
    assert result['next'] == pytest.approx(-1.367, abs=NEAR) and result['next_clean'] == 4


@pytest.mark.parametrize('spoiled, known', [(2, True), (3, False)])
def test_three_clean_passes_are_needed(spoiled, known):
    data = recording()
    for lap in (2, 3, 4)[:spoiled]:
        data['SessionFlags'][at(lap, 3000)] = 8
    result = measured(data)
    assert result['clean'] == 5 - spoiled
    assert (result['loss'] is not None) is known
    if not known:
        assert result['note'] == 'saubere Vergleichsdurchfahrten: 2, nötig sind 3'
        assert result['drive'] is result['normal'] is result['low'] is result['high'] is None
        assert result['passage'] == pytest.approx(37.333, abs=NEAR) and result['standing'] == 4.0
        assert result['rest'] is None and result['rest_clean'] == 2


def test_a_stop_whose_points_are_not_both_in_the_recording():
    data = recording()
    result = measured(part(data, at(5, 2900), None))
    assert result['loss'] is None and result['note'] == 'erster Bezugspunkt nicht durchfahren'
    result = measured(part(data, 0, at(6, 600)))
    assert result['loss'] is None and result['note'] == 'zweiter Bezugspunkt nicht durchfahren'


@pytest.mark.parametrize('number, lap, metre', [(1, 5, 2900), (0, 6, 400)])
def test_another_visit_between_the_points(number, lap, metre):
    data = recording()
    data['OnPitRoad'][at(lap, metre):at(lap, metre) + 20] = True
    result = measured(data, number)
    assert result['loss'] is None and result['note'] == 'weiterer Boxenaufenthalt im Abschnitt'


def test_each_stop_is_measured():
    # A second one of 2 s at the end of lap 8. Clean are 20, 24, 25 and 30 s,
    # median 24.5: 37.333 - 24.5 and 35.333 - 24.5 s.
    data = recording(lanes=(5, 8), stands=((5, 240), (8, 120)), pace=((8, 60),))
    first, second = measured(data, 0), measured(data, 1)
    assert first['clean'] == second['clean'] == 4
    assert first['loss'] == pytest.approx(12.833, abs=NEAR)
    assert second['loss'] == pytest.approx(10.833, abs=NEAR)
    assert second['standing'] == 2.0 and second['rest'] is None     # the recording ends before


def test_a_next_lap_that_ends_in_the_pit_lane_is_not_compared():
    result = measured(recording(lanes=(5, 7), stands=((5, 240), (7, 120)), pace=((7, 60),)))
    assert result['rest'] is not None and result['next'] is None


def test_after_the_race_nothing_is_compared_any_more():
    data = recording()
    data['SessionState'][at(6, 3000):] = 5
    result = measured(data)
    assert result['loss'] is not None and result['rest'] is not None and result['next'] is None


def test_a_jump_or_a_new_session_after_the_second_point():
    assert measured(moved(recording(), at(6, 1500), 50))['rest'] is None
    data = recording()
    data['SessionNum'][at(6, 1500):] = 1
    result = measured(data)
    assert result['loss'] is not None and result['rest'] is None


def test_on_a_very_short_lap_the_points_share_the_open_road():
    # Everything a sixth as long: the lane takes 83.3 m from 550 m on, the open
    # road is 516.7 m and a third of it 172.2 m. So the points lie at 550 - 172.2
    # and 33.3 + 172.2 m.
    data = recording()
    data['Speed'] = data['Speed'] / 6
    result = measured(data, meta=META | {'TrackLength': '0.60 km'})
    assert result['first'] == pytest.approx(377.8 / 600, abs=.0001)
    assert result['second'] == pytest.approx(205.6 / 600, abs=.0001)


def test_a_car_that_rolls_back_is_timed_from_the_last_time_it_passes():
    data = recording()
    here = at(3, 2800)
    metres = driven()[0].copy()
    metres[here + 3:here + 9] = metres[here] + np.array([.9, 0, -.9, -1.8, -.9, 0])
    data['LapDistPct'] = metres / LAP % 1
    begins = [begin for begin, _ in Course(data, META).passes(2799.9 / LAP, 700 / LAP)]
    assert len(begins) == 8      # one at the end of every lap
    assert here + 8 in begins and here not in begins


def visit(**fields):
    return dict(under_way=True, entry='hineingefahren', exit='herausgefahren',
                standing=1.0, service=.5) | fields


def test_which_visits_are_stops():
    assert usable(visit())
    for fields in (dict(under_way=False), dict(under_way=None), dict(entry='hineingesetzt: Abschleppen'),
                   dict(exit='Dateiende'), dict(standing=.983), dict(service=0)):
        assert not usable(visit(**fields))
    assert through(visit(standing=0, service=0)) and not through(visit(exit='Sprung'))
    assert usable(visit(position='vor dem Start'))     # the race was under way


def test_refuelling_by_hand():
    data = recording()
    stop, = visits(data, META)
    assert refuelling(data, stop, 60) == {'litres': 4.0, 'seconds': 1.667, 'rate': 2.4}
    # 20 ticks lost while the fuel flows: 120 ticks = 2 s for the 4 l.
    late = data | {'SessionTick': data['SessionTick'] + 20 * since(data, at(5, 3500) + 60)}
    stop, = visits(late, META)
    assert refuelling(late, stop, 60) == {'litres': 4.0, 'seconds': 2.0, 'rate': 2.0}


def test_refuelling_cut_off_by_the_end_of_the_recording():
    # The last sample is the 60th with fuel: 60 x 0.04 l within 1 s.
    data = part(recording(), 0, at(5, 3500) + 20 + 61)
    stop, = visits(data, META)
    assert stop['exit'] == 'Dateiende'
    assert refuelling(data, stop, 60) == {'litres': 2.4, 'seconds': 1.0, 'rate': 2.4}


def test_no_rate_without_fuel_or_while_the_car_moves():
    data = recording()
    stop, = visits(data, META)
    dry = data | {'FuelLevel': np.full(len(data['Speed']), 10.)}
    assert refuelling(dry, visits(dry, META)[0], 60) is None
    # The first rise begins at sample 20 of the stand, the last one ends at 120.
    for sample, standing in ((19, True), (20, False), (120, False), (121, True)):
        speed = data['Speed'].copy()
        speed[at(5, 3500) + sample] = .5
        assert (refuelling(data | {'Speed': speed}, stop, 60) is not None) is standing


def test_a_jump_of_the_fuel_level_does_not_stretch_the_refuelling():
    data = recording()
    data['FuelLevel'] = data['FuelLevel'] + 5. * since(data, at(5, 3500) + 200)
    stop, = visits(data, META)
    assert refuelling(data, stop, 60) == {'litres': 4.0, 'seconds': 1.667, 'rate': 2.4}


def test_missing_channels_are_named():
    data = recording()
    del data['SessionFlags']
    with pytest.raises(ValueError, match='es fehlt SessionFlags'):
        Course(data, META)


def test_smallest_median_and_largest():
    assert spread([1.234]) == '1,23 (Einzelwert)'
    assert spread([3., 1., 2.5], 3) == '1,000 / 2,500 / 3,000 (3 Werte)'


CODES = {'SessionTick': 'i', 'SessionNum': 'i', 'SessionState': 'i', 'SessionFlags': 'I',
         'OnPitRoad': '?', 'PitstopActive': '?'}


def stored(path, data, monkeypatch, track='testring', kind='Race'):
    """The made-up recording as a disk recording; the car is the name up to the underscore."""
    text = f"""---
WeekendInfo:
 TrackName: {track}
 TrackLength: 3.60 km
SessionInfo:
 Sessions:
 - SessionNum: 0
   SessionType: {kind}
"""
    monkeypatch.setattr(test_continuity, 'drive',
                        lambda n: {name: values[n] for name, values in data.items()})
    write_ibt(path, range(len(data['Speed'])), info=text.encode(),
              channels={name: (CODES.get(name, 'f'), 1) for name in data})


def test_command_line_over_a_folder(tmp_path, monkeypatch, capsys):
    folder = tmp_path / 'disk'
    (folder / 'deeper').mkdir(parents=True)
    stored(folder / 'red_a.ibt', recording(), monkeypatch)
    # 3 s instead of 4 s standing, damaged and under a waved yellow.
    other = recording(stands=((5, 180),))
    other['SessionFlags'][at(5, 3300)] = 0x100100
    stored(folder / 'deeper' / 'red_b.ibt', other, monkeypatch)
    # Through the pit lane without a stop: 33.333 s.
    stored(folder / 'red_c.ibt', recording(stands=()), monkeypatch)
    # Another car and track, only from lap 5 on: two passes to compare with.
    stored(folder / 'blue_d.ibt', part(recording(), at(5, 0), None), monkeypatch, track='oval')
    # In practice, and cut off in the pit lane: only the refuelling counts.
    stored(folder / 'blue_e.ibt', part(recording(), at(5, 0), at(6, 0)), monkeypatch, kind='Practice')
    (folder / 'broken.ibt').write_bytes(b'too short')
    out = tmp_path / 'stops.jsonl'
    assert main(['--ibt', str(folder), '--out', str(out)]) == 0
    printed = capsys.readouterr().out.splitlines()
    # Samples to the entry: 100 m, then lap by lap (metres over speed, in samples)
    # 2800, 1500 / 30, 2100, 1500, 2100, 1500 / 50, 2100, 1500 / 75, 2100, 500:
    # 100 + 2800 + 3000 + 2100 + 1500 + 2100 + 1800 + 2100 + 1200 + 2100 + 500.
    assert at(5, 3300) == 19300                             # 321.67 s = 5 min 21.67 s
    assert at(5, 3300) - at(5, 0) == 560 + 2100 + 500 == 3160   # 700 m at 75 m/s are 560 samples
    asked = ' | Reifen LF RF LR RR | Reparatur 12,5 s + wahlweise 7,5 s'
    fuel = ' | getankt 4,00 l in 1,67 s = 2,40 l/s'
    later = (' | danach Rest der Runde +20,33 s, nächste Runde +6,70 s'
             ' | Vergleichsdurchfahrten 5, mittlere Hälfte 24,00 bis 30,00 s')
    assert printed == [
        'Aufzeichnungen: 6 · nicht auswertbar: 1',
        '  broken.ibt: ValueError: IBT-Kopf unvollständig',
        'Stopps im laufenden Rennen: 3 · mit Verlust: 2',
        '  blue_d.ibt | Zeile 3160 | Einfahrt 00:52,67'
        ' | kein Verlust, saubere Vergleichsdurchfahrten: 2, nötig sind 3'
        f' | Stand 4,00 s | Durchfahrt unbekannt{fuel}{asked}'
        ' | danach Rest der Runde unbekannt, nächste Runde unbekannt | Vergleichsdurchfahrten 2',
        '  deeper/red_b.ibt | Zeile 19300 | Einfahrt 05:21,67 | Verlust 11,33 s'
        f' | Stand 3,00 s | Durchfahrt 8,33 s{fuel}{asked}{later} | beschädigt eingefahren | Gelb im Abschnitt',
        '  red_a.ibt | Zeile 19300 | Einfahrt 05:21,67 | Verlust 12,33 s'
        f' | Stand 4,00 s | Durchfahrt 8,33 s{fuel}{asked}{later}',
        'Durchfahrten mit weniger als 1 s Stand: 1',
        '  red_c.ibt | Zeile 19300 | Einfahrt 05:21,67 | Verlust 8,33 s'
        f' | Stand 0,00 s | Durchfahrt 8,33 s | getankt 0,00 l{asked}{later}',
        'Je Auto und Layout, kleinster / mittlerer / größter Wert in Sekunden:',
        '  blue · oval | kein Verlust bestimmbar',
        '  red · testring | Verlust 11,33 / 11,83 / 12,33 (2 Werte)'
        ' | Stand 3,00 / 3,50 / 4,00 (2 Werte) | Durchfahrt 8,33 / 8,33 / 8,33 (2 Werte)',
        'Tankgeschwindigkeit je Auto, 4 Tankvorgänge im Stand, kleinster / mittlerer / größter Wert'
        ' in Litern je Sekunde:',
        '  blue | 2,400 / 2,400 / 2,400 (2 Werte)',
        '  red | 2,400 / 2,400 / 2,400 (2 Werte)',
    ]
    written = [json.loads(line) for line in out.read_text(encoding='utf-8').splitlines()]
    assert [(entry['kind'], entry['recording']) for entry in written] == [
        ('Stopp', 'blue_d.ibt'), ('Tanken', 'blue_d.ibt'), ('Tanken', 'blue_e.ibt'),
        ('Stopp', 'deeper/red_b.ibt'), ('Tanken', 'deeper/red_b.ibt'),
        ('Stopp', 'red_a.ibt'), ('Tanken', 'red_a.ibt'), ('Durchfahrt', 'red_c.ibt')]
    assert written[2] == {'kind': 'Tanken', 'recording': 'blue_e.ibt', 'car': 'blue', 'track': 'testring',
                          'begin': 3160, 'session': 'Practice', 'litres': 4.0, 'seconds': 1.667, 'rate': 2.4}


def test_command_line_over_a_single_file(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'red_a.ibt'
    stored(path, recording(), monkeypatch)
    assert main(['--ibt', str(path)]) == 0
    printed = capsys.readouterr().out
    assert 'Stopps im laufenden Rennen: 1 · mit Verlust: 1' in printed
    assert 'Verlust 12,33 (Einzelwert) | Stand 4,00 (Einzelwert) | Durchfahrt 8,33 (Einzelwert)' in printed
    assert main(['--ibt', str(tmp_path / 'missing')]) == 1
    assert 'Nicht gefunden' in capsys.readouterr().out


def test_nothing_is_written_next_to_the_recordings(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'red_a.ibt'
    path.write_bytes(b'')
    monkeypatch.setattr(pitloss, 'scan', lambda source: pytest.fail('must not get this far'))
    for source, out in ((tmp_path, 'x.jsonl'), (tmp_path, 'deeper/x.jsonl'), (path, 'x.jsonl')):
        assert main(['--ibt', str(source), '--out', str(tmp_path / out)]) == 2
    assert [p.name for p in tmp_path.iterdir()] == ['red_a.ibt']
    assert 'nichts geschrieben' in capsys.readouterr().out
