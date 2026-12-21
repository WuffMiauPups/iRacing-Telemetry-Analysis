"""Start, laps and finish of a race.

The recording here is made up, not cut from a real race: ten seconds at
60 Hz with every event placed by hand at a known sample. All expected values
follow from that table, not from the code.

    sample   0   recording begins in a practice session, car on pit road
            20   leaves pit road
            30   crosses the line in practice (session state "racing")
            40   drives into the pit lane in practice, out again at 50
            60   race session begins, cars parade
            70   crosses the line during the parade
            90   race is under way
           100   crosses the line: the start
           220   lap 1
           340   lap 2
           400   session state changes to "chequered"
           430   chequered flag is shown to the driver
           460   lap 3: the finish
           520   session state changes to "cool down"
           540   enters pit road
           560   crosses the line in the pit lane
           599   last sample

Fuel falls from 50 l by 0.01 l per sample.
"""
import numpy as np
import pytest

from engineer.replay import race as module
from engineer.replay.race import clock, left_line, main, race, report

SAMPLES = 600
CROSSINGS = [30, 70, 100, 220, 340, 460, 560]
OTHER_FLAG = 0x10000000


def recording(samples=SAMPLES, state_change=400, parade=70):
    i = np.arange(SAMPLES)
    position = np.zeros(SAMPLES)
    edges = [0, 30, parade, *CROSSINGS[2:], SAMPLES]
    for a, b in zip(edges, edges[1:]):
        position[a:b] = (i[a:b] - a) / (b - a) * .999
    state = np.select([i < 60, i < 90, i < state_change, i < 520], [4, 3, 4, 5], 6)
    data = {
        'SessionTick': 1000 + i,
        'SessionNum': np.where(i < 60, 0, 1),
        'SessionState': state,
        'SessionFlags': np.where(i >= 430, OTHER_FLAG | 1, OTHER_FLAG).astype('u4'),
        'LapDistPct': position.astype('f4'),
        'FuelLevel': (50 - i / 100).astype('f4'),
        'OnPitRoad': (i < 20) | ((i >= 40) & (i < 50)) | (i >= 540),
    }
    return {name: values[:samples] for name, values in data.items()}


def at(point):
    return point and (point['index'], pytest.approx(point['time']), pytest.approx(point['fuel'], abs=1e-4))


def test_start_laps_and_finish_of_a_complete_race():
    result = race(recording(), session=1)
    # Seconds are samples / 60, fuel is 50 - sample / 100.
    assert at(result['begin']) == (0, 0.0, 50.0)
    assert at(result['start']) == (100, 100 / 60, 49.0)
    assert [lap['index'] for lap in result['laps']] == [220, 340, 460]
    assert at(result['finish']) == (460, 460 / 60, 45.4)
    assert at(result['pit_entry']) == (540, 9.0, 44.6)
    assert at(result['end']) == (599, 599 / 60, 44.01)
    # Not the change of state (400), not the flag alone (430), not the last
    # line crossing in the pit lane (560), not the end of the recording.
    assert result['finish']['index'] not in (400, 430, 560, 599)
    assert result['laps'][-1] == result['finish']


def test_crossing_after_the_change_of_state_but_before_the_flag_is_a_lap():
    # The state changes at 330, before the crossing at 340; the flag is shown
    # at 430 as before. The development plan counts the first crossing under
    # the flag, so 340 stays an ordinary lap. No real recording with such a
    # crossing has been looked at yet.
    result = race(recording(state_change=330), session=1)
    assert [lap['index'] for lap in result['laps']] == [220, 340, 460]
    assert result['finish']['index'] == 460


def test_time_counts_ticks_and_survives_a_lost_one():
    data = recording()
    # One tick lost before sample 300: every later sample is 1/60 s further on.
    data['SessionTick'] = data['SessionTick'] + (np.arange(SAMPLES) >= 300)
    result = race(data, session=1)
    assert result['laps'][0]['time'] == pytest.approx(220 / 60)
    assert result['finish']['time'] == pytest.approx(461 / 60)


def test_finish_is_unknown_until_the_line_is_crossed_under_the_flag():
    # Cut at sample 450: the state changed at 400 and the flag is out since
    # 430, but the car has not reached the line.
    result = race(recording(450), session=1)
    assert result['finish'] is None and result['pit_entry'] is None
    assert [lap['index'] for lap in result['laps']] == [220, 340]
    assert at(result['end']) == (449, 449 / 60, 45.51)
    # What was known by then does not change when the rest is added.
    complete = race(recording(), session=1)
    assert result['start'] == complete['start']
    assert result['laps'] == complete['laps'][:2]


def test_only_the_named_session_counts():
    # In the practice session the crossing at 30 is the only one.
    practice = race(recording(), session=0)
    assert practice['start']['index'] == 30
    assert practice['laps'] == [] and practice['finish'] is None
    nothing = race(recording(), session=5)
    assert nothing['start'] is None and nothing['laps'] == [] and nothing['finish'] is None


def test_missing_channels_are_named():
    data = recording()
    del data['SessionFlags'], data['FuelLevel']
    with pytest.raises(ValueError, match='es fehlt SessionFlags, FuelLevel'):
        race(data, session=1)


def test_clock_rounds_to_hundredths():
    assert clock(0) == '00:00,00'
    assert clock(231.5333) == '03:51,53'
    assert clock(59.999) == '01:00,00'
    assert clock(2216.25) == '36:56,25'


def test_command_prints_the_points_and_the_laps(monkeypatch, capsys):
    meta = {'sessions': ['Practice', 'Race'], 'hz': 60}
    monkeypatch.setattr(module, 'read_ibt', lambda path: (meta, recording()))
    assert main(['race.ibt']) == 0
    printed = capsys.readouterr().out
    # 460 / 60 = 7.67 s, 540 / 60 = 9 s.
    assert 'Eigene Zieldurchfahrt unter Zielflagge' + ' ' * 8 + '  00:07,67    45.400 l' in printed
    assert 'Einfahrt in die Boxengasse nach dem Ziel' + ' ' * 6 + '  00:09,00    44.600 l' in printed
    assert 'Rennrunden: 3' in printed
    # Lap 1 from sample 100 to 220: 2 s, 49.0 - 47.8 = 1.2 l.
    assert '    1   00:03,67        2.00    47.800      1.200' in printed

    monkeypatch.setattr(module, 'read_ibt', lambda path: (meta, recording(450)))
    assert main(['race.ibt']) == 0
    printed = capsys.readouterr().out
    assert 'Rennrunden: unbekannt (bisher 2 Überfahrten nach dem Start)' in printed
    assert 'Eigene Zieldurchfahrt unter Zielflagge' + ' ' * 8 + ' unbekannt   unbekannt' in printed

    monkeypatch.setattr(module, 'read_ibt', lambda path: ({'sessions': ['Practice'], 'hz': 60}, recording()))
    assert main(['race.ibt']) == 1
    assert 'kein Rennen' in capsys.readouterr().out
    assert main([]) == 2
    assert report(race(recording(), session=5)).count('unbekannt') == 7


def grid(position, step=.001, green=50, samples=1300):
    """A race alone, green at sample 50. The car stands at `position` and drives
    off with green, a thousandth of the lap per sample; 0.01 l per sample."""
    i = np.arange(samples)
    return {
        'SessionTick': 7000 + i,
        'SessionNum': np.zeros(samples, dtype=int),
        'SessionState': np.where(i < green, 3, 4),
        'SessionFlags': np.zeros(samples, dtype='u4'),
        'LapDistPct': (position + np.clip(i - green, 0, None) * step) % 1,
        'FuelLevel': 40 - np.clip(i - green, 0, None) / 100,
        'OnPitRoad': np.zeros(samples, dtype=bool),
    }


def test_a_car_before_the_line_starts_at_the_line():
    # From .9705 the line is 29.5 samples away: crossed at 50 + 30 = 80, and again at 1080.
    result = race(grid(.9705), session=0)
    assert result['start']['index'] == 80 and 'behind' not in result['start']
    assert [lap['index'] for lap in result['laps']] == [1080]


def test_a_car_past_the_line_starts_with_green_on_a_shortened_lap():
    # From .0205 the line is 979.5 samples away: crossed at 50 + 980 = 1030.
    result = race(grid(.0205), session=0)
    assert at(result['start']) == (50, 50 / 60, 40.0)
    assert result['start']['behind'] == pytest.approx(.0205)
    assert [lap['index'] for lap in result['laps']] == [1030]
    # The start is known at green, not only once the lap is driven.
    known = race({name: values[:51] for name, values in grid(.0205).items()}, session=0)
    assert known['start'] == result['start']
    assert race({name: values[:50] for name, values in grid(.0205).items()}, session=0)['start'] is None


@pytest.mark.parametrize('position, start', [(0.0, 50), (.4995, 50), (.5, 550), (.7, 350)])
def test_past_the_line_is_the_first_half_of_the_lap(position, start):
    # From .5 and .7 the line is 500 and 300 samples away. The half of a thousandth
    # keeps the crossing clear of rounding.
    data = grid(position)
    data['LapDistPct'][51:] += .0005
    assert race(data, session=0)['start']['index'] == start


def test_a_position_that_is_not_known_is_not_past_the_line():
    data = grid(.0205)
    data['LapDistPct'][:60] = -1
    assert race(data, session=0)['start']['index'] == 1030


def test_green_before_the_recording_leaves_the_first_crossing():
    # The first sample is already under green: nobody saw where the car stood then.
    data = {name: values[50:] for name, values in grid(.0205).items()}
    result = race(data, session=0)
    assert result['start']['index'] == 980 and 'behind' not in result['start']
    # A change from another session to a race under way is no change to green either.
    data = grid(.0205)
    data['SessionNum'][:50] = 1
    assert race(data, session=0)['start']['index'] == 1030
    # Nor is one in another session, or one back from the chequered state.
    data = grid(.0205)
    data['SessionNum'][:] = 1
    assert race(data, session=0)['start'] is None
    data = grid(.0205)
    data['SessionState'][:50] = 5
    assert race(data, session=0)['start']['index'] == 1030


def test_ticks_lost_around_green():
    def without(data, begin, stop):
        keep = np.ones(len(data['SessionTick']), dtype=bool)
        keep[begin:stop] = False
        return {name: values[keep] for name, values in data.items()}

    # The last tick before green is gone: the one before it is under parade too.
    result = race(without(grid(.0205), 49, 50), session=0)
    assert (result['start']['index'], result['start']['time']) == (49, pytest.approx(50 / 60))
    # The first twenty under green are gone too: the start is the first one there is,
    # 20 samples late and 20 thousandths further on.
    result = race(without(grid(.0205), 49, 70), session=0)
    assert (result['start']['index'], result['start']['time']) == (49, pytest.approx(70 / 60))
    assert result['start']['behind'] == pytest.approx(.0405)
    # Gone together with the line at 80: from .9705 before to .0105 after is a crossing.
    result = race(without(grid(.9705), 49, 90), session=0)
    assert (result['start']['index'], result['start']['time']) == (49, pytest.approx(90 / 60))
    assert 'behind' not in result['start']


@pytest.mark.parametrize('position, start', [(.0205, 50), (.9705, 80)])
def test_a_start_from_the_pit_lane(position, start):
    # The lane lies on both sides of the line; what counts is where the car stands at green.
    data = grid(position)
    data['OnPitRoad'][:200] = True
    result = race(data, session=0)
    assert result['start']['index'] == start
    assert ('behind' in result['start']) == (position < .5)


def test_green_on_the_very_sample_of_a_crossing_starts_a_whole_lap():
    data = grid(.9995, green=50)
    data['LapDistPct'][50:] = np.arange(1250) * .001 % 1
    result = race(data, session=0)
    assert result['start']['index'] == 50 and 'behind' not in result['start']


def test_the_second_green_is_no_start():
    data = recording()
    data['SessionState'][110:120] = 3
    result = race(data, session=1)
    assert result['start']['index'] == 100 and 'behind' not in result['start']


def test_the_cars_of_the_table_just_short_of_half_a_lap_at_green():
    # With the line of the parade at 80 the car is at 10 / 20 * .999 = .4995 at
    # green, sample 90: past the line, so the crossing at 100 ends a shortened lap.
    result = race(recording(parade=80), session=1)
    assert result['start']['index'] == 90 and result['start']['behind'] == pytest.approx(.4995)
    assert [lap['index'] for lap in result['laps']] == [100, 220, 340, 460]


def test_the_report_names_a_shortened_first_lap():
    printed = report(race(grid(.0205), session=0))
    # Green at 50 / 60 = 0.83 s; the line at 1030 / 60 = 17.17 s, 16.33 s and 9.8 l later.
    assert 'Start bei Grün, schon hinter der Linie' + ' ' * 8 + '  00:00,83    40.000 l' in printed
    assert 'Runde 1 ist keine ganze Runde: 2.05% lagen beim Start schon hinter dem Auto.\n' in printed
    assert '    1   00:17,17       16.33    30.200      9.800' in printed
    assert 'Erste Startlinienüberfahrt' not in printed
    printed = report(race(grid(.9705), session=0))
    assert 'Erste Startlinienüberfahrt im laufenden Rennen' + '  00:01,33' in printed
    assert 'keine ganze Runde' not in printed


def test_a_crossing_says_whether_pit_road_came_before_it():
    # Lines at 100, 220, 340 and 460. The car is on pit road from 230 to 240.
    data = recording()
    data['OnPitRoad'][:460] = False
    data['OnPitRoad'][230:241] = True
    assert ['pit' in lap for lap in race(data, session=1)['laps']] == [False, True, False]
    data['OnPitRoad'][230:241] = False
    data['OnPitRoad'][90:101] = True  # up to the start: before the first lap
    assert ['pit' in lap for lap in race(data, session=1)['laps']] == [False, False, False]


@pytest.mark.parametrize('before, position, left', [
    (.0999, .1, True), (.9001, .9, True), (.5, .5, True),    # on the lap
    (.0998, .0999, False), (.9002, .9001, False),            # within a tenth of the line
    (.9999, .0001, False), (.0001, .9999, False),            # over it, either way
    (.03, .0405, True), (.03, .0395, False),                 # a hundredth of the lap at once
    (.06, .94, True), (.94, .06, True), (.9999, .0201, True)])
def test_when_the_car_has_left_the_line(before, position, left):
    assert left_line(before, position) == left
    assert left_line(np.array([before]), np.array([position])).tolist() == [left]


def rolled_back(data, line, ahead=40, behind=30):
    """The recording with the car going back over the line crossed at sample `line`: `ahead` samples
    on, back to `behind` samples before the line and on again, a sample of the lap each tick."""
    way = np.r_[np.arange(line + ahead), np.arange(line + ahead, line - behind, -1), np.arange(line - behind, len(data['SessionTick']))]
    position = data['LapDistPct'][way]
    longer = {name: values[np.clip(np.arange(len(way)), None, len(values) - 1)] for name, values in data.items()}
    return {**longer, 'LapDistPct': position, 'SessionTick': data['SessionTick'][0] + np.arange(len(way))}


def test_a_line_crossed_twice_ends_one_lap():
    # Start at 80, lap 1 at 1080, lap 2 at 2080. Forty samples on and seventy back make the car
    # cross again at 1080 + 40 + 70 + 30 = 1220 and every later line come 140 samples later.
    data = rolled_back(grid(.9705, samples=2300), 1080)
    assert np.flatnonzero((data['LapDistPct'][:-1] > .9) & (data['LapDistPct'][1:] < .1)).tolist() == [79, 1079, 1219, 2219]
    assert [lap['index'] for lap in race(data, session=0)['laps']] == [1080, 2220]
    # The same at the start, and after a start past the line: from .0205 the car is back at the line after 21 samples.
    data = rolled_back(grid(.9705), 80)
    result = race(data, session=0)
    assert result['start']['index'] == 80 and [lap['index'] for lap in result['laps']] == [1220]
    data = grid(.0205)
    data['LapDistPct'] = (.0205 + np.interp(np.arange(1300), [50, 90, 1299], [0, -.04, 1.169])) % 1
    result = race(data, session=0)
    assert result['start']['index'] == 50 and result['start']['behind'] == pytest.approx(.0205)
    # Back at -.0195 at 90, the line again at 110 and, a thousandth a sample, at 1110.
    assert [lap['index'] for lap in result['laps']] == [1110]


def test_the_flag_between_two_crossings_of_one_line_is_not_the_finish():
    data = rolled_back(grid(.9705, samples=2300), 1080)
    data['SessionFlags'][1100:] = 1
    result = race(data, session=0)
    assert result['finish']['index'] == 2220 and [lap['index'] for lap in result['laps']] == [1080, 2220]


def test_a_race_started_again_in_the_same_session_begins_anew():
    # The race of the table twice in session 1, the second time from getting in the car on. The first
    # attempt goes on to its finish or stops in lap 2.
    second = {name: values[60:] for name, values in recording().items()}
    second['SessionState'] = np.where(np.arange(540) < 10, 1, second['SessionState'])
    for end in (600, 300):
        first = recording(end)
        first['SessionState'][60:70] = 1
        data = {name: np.concatenate([values, second[name]]) for name, values in first.items()}
        data['SessionTick'] = 1000 + np.arange(end + 540)
        result = race(data, session=1)
        moved = end - 60
        assert result['start']['index'] == 100 + moved
        assert [lap['index'] - moved for lap in result['laps']] == [220, 340, 460]
        assert result['finish']['index'] == 460 + moved and result['pit_entry']['index'] == 540 + moved
        # As soon as the car is got into again, nothing is told of the first attempt.
        again = race({name: values[:end + 1] for name, values in data.items()}, session=1)
        assert again['start'] is None and again['laps'] == [] and again['finish'] is None
        assert len(race({name: values[:end] for name, values in data.items()}, session=1)['laps']) == (3 if end == 600 else 1)


@pytest.mark.parametrize('state, start', [(0, 100), (1, 220), (2, 220), (3, 100), (5, 100)])
def test_only_getting_in_the_car_and_the_warm_up_say_that_no_race_has_begun(state, start):
    data = recording()
    # Under way again at 170, .58 into the lap: the next line is the one at 220.
    data['SessionState'][160:170] = state
    assert race(data, session=1)['start']['index'] == start
    # In another session they say nothing.
    data = recording()
    data['SessionState'][10:20] = state
    data['SessionNum'][500:] = 2
    data['SessionState'][510:520] = state
    assert race(data, session=1)['start']['index'] == 100
