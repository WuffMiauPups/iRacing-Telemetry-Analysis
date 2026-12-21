"""The live forecast against the replay of the same recording.

The recordings are the made-up race of test_fuel_replay and variants of it.
They reach the live forecast the way the app reads the sim: published into a
stand-in for its shared memory and read from there tick by tick.
"""
import numpy as np
import pytest

from engineer.replay.fuel import replay
from engineer.strategy.fuel import table
from engineer.strategy.live import (FINISHED, FIXED, LIMIT, NO_DATA, REFUELLED, STALE, WAITING,
                                    LiveFuel, sample)
from telemetry.tick_source import BufferRing
from tests.fake_sim import FakeSim
from tests.test_fuel_replay import (CROSSINGS, FORECAST, HZ, back_over_the_line, past_the_line, pit_stop, recording,
                                    started_again)

LAYOUT = {'SessionTick': ('i', 1), 'SessionNum': ('i', 1), 'SessionState': ('i', 1),
          'SessionFlags': ('I', 1), 'LapDistPct': ('f', 1), 'FuelLevel': ('f', 1),
          'OnPitRoad': ('?', 1), 'SessionTimeRemain': ('d', 1), 'SessionLapsTotal': ('i', 1),
          'IsOnTrack': ('?', 1)}


def ticks(data, layout=LAYOUT):
    """The samples of a recording as the reader hands them on, one a tick."""
    sim = FakeSim(layout)
    ring = BufferRing(sim.memory)
    for n in range(len(data['SessionTick'])):
        values = {'IsOnTrack': True, **{name: data[name][n] for name in data}}
        sim.publish(n + 1, sim.pack({name: values[name] for name in layout}))
        tick, = ring.read_new()
        yield n, tick


def live(data, session=0):
    engine, rows = LiveFuel(session, HZ), []
    for n, tick in ticks(data):
        row = engine.feed(sample(tick), at=n / HZ)
        if row:
            rows.append(row)
    return engine, rows


def variants():
    yield 'the race', recording()
    yield 'the tank runs empty', recording(tank=13.0)
    yield 'other laps', recording(crossings=[30, 300, 520, 900, 1210, 1500, 1700])
    data = recording()
    data['FuelLevel'][700:] += 9
    yield 'filled up in lap 4', data
    data = recording()
    data['SessionState'][:60] = 3
    yield 'not under way at the first line', data
    data = recording()
    data['SessionFlags'] |= np.uint32(0x80000000)
    yield 'a flag in the highest bit', data
    data = recording()
    keep = np.ones(len(data['SessionTick']), dtype=bool)
    keep[400:440] = keep[845:852] = False
    yield 'ticks lost, some of them at a line', {name: values[keep] for name, values in data.items()}
    data = recording()
    data['SessionNum'][:] = 1
    yield 'another session', data
    data = recording()
    data['SessionNum'][:250] = 1
    yield 'the session begins on a line', data
    data = recording()
    data['SessionNum'][1300:] = 1
    yield 'the session ends on a line', data
    data = recording()
    keep = np.ones(len(data['SessionTick']), dtype=bool)
    keep[845:880] = False
    yield 'a line lost with the ticks around it', {name: values[keep] for name, values in data.items()}
    data = recording()
    keep = np.ones(len(data['SessionTick']), dtype=bool)
    keep[790:852] = False
    yield 'a line lost with the ticks before it', {name: values[keep] for name, values in data.items()}
    data = recording(crossings=CROSSINGS + [1760])
    data['SessionFlags'][1720:] = 0
    yield 'a line after the finish without the flag', data
    yield 'green well past the line', past_the_line()
    data = past_the_line()
    data['FuelLevel'][200:] += 9
    yield 'filled up in a shortened first lap', data
    for name, begin, stop in (('the last tick before green lost', 139, 140), ('ticks around green lost', 120, 145),
                              ('green lost with the rest of the lap', 120, 230)):
        data = past_the_line()
        keep = np.ones(len(data['SessionTick']), dtype=bool)
        keep[begin:stop] = False
        yield name, {key: values[keep] for key, values in data.items()}
    data = past_the_line()
    data['LapDistPct'][:200] = -1
    yield 'green with no position', data
    data = past_the_line()
    data['SessionState'][:140] = 5
    yield 'under way after the chequered state', data
    data = past_the_line()
    data['SessionNum'][:140] = 1
    yield 'the session begins under green', data
    data = recording()
    data['SessionState'][300:320] = 3
    yield 'green a second time', data
    data = recording()
    data['SessionState'][:50] = 3
    yield 'green on the line', data
    yield 'a stop', pit_stop()
    yield 'a spin', recording(crossings=[50, 250, 450, 650, 1050, 1300, 1500, 1700])
    for name, begin, stop in (('a start from the pit lane', 0, 100), ('pit road up to a line', 440, 451),
                              ('pit road from a line on', 450, 460), ('pit road just after a line', 451, 452)):
        data = recording()
        data['OnPitRoad'][begin:stop] = True
        yield name, data
    data = past_the_line()
    data['OnPitRoad'][:160] = True
    yield 'green past the line on pit road', data
    yield 'back over a line', back_over_the_line(850, 1050)
    yield 'back over the start', back_over_the_line(50, 250)
    data = back_over_the_line(1500, 1700)
    data['SessionFlags'][1510:] = 1
    yield 'the flag before a line is crossed again', data
    data = back_over_the_line(850, 1050)
    data['OnPitRoad'][860:865] = True
    yield 'pit road between two crossings of a line', data
    data = back_over_the_line(850, 1050)
    keep = np.ones(len(data['SessionTick']), dtype=bool)
    keep[871:877] = False
    yield 'ticks lost as a line is crossed again', {name: values[keep] for name, values in data.items()}
    data = back_over_the_line(50, 250)
    data['SessionState'][:55] = 3
    yield 'back over the line from a start past it', data
    data = recording()
    data['LapDistPct'][860], data['LapDistPct'][861:900], data['OnPitRoad'][861:900] = 0, .94, True
    data['LapDistPct'][900:1050] = np.linspace(.94, 1.9985, 150) % 1
    yield 'a tow from just past the line to just before it', data
    data = recording()
    keep = np.ones(len(data['SessionTick']), dtype=bool)
    keep[860:1040] = False
    yield 'a lap lost with its ticks', {name: values[keep] for name, values in data.items()}
    data = recording()
    data['SessionState'][300:303] = 0
    yield 'a state that is not known', data


@pytest.mark.parametrize('name, data', variants(), ids=[name for name, _ in variants()])
def test_live_gives_the_forecasts_of_the_replay_at_every_line(name, data):
    _, rows = replay(data, session=0, hz=HZ)
    engine, seen = live(data)
    assert [row['index'] for row in seen] == [row['index'] for row in rows]
    start = replay(data, session=0, hz=HZ)[0]['start']
    assert engine.points[:1] == ([start] if start else [])
    # The same in every field known at the line, to the last bit.
    assert seen == [{key: row[key] for key in FORECAST} for row in rows]
    for capacity, reserve in ((30.0, 0.0), (30.0, 13.2), (None, 1.5)):
        assert ([plans for _, *plans in table(seen, capacity, reserve)]
                == [plans for _, *plans in table(rows, capacity, reserve)])


def test_the_variants_are_not_all_alike():
    lines = {name: [row['index'] for row in live(data)[1]] for name, data in variants()}
    assert lines['the race'] == CROSSINGS[:-1]
    # Green at 60, ten samples past the line: that is the start.
    assert lines['not under way at the first line'] == [60] + CROSSINGS[1:-1]
    assert lines['green well past the line'] == [140] + CROSSINGS[1:-1]
    assert lines['the last tick before green lost'] == [139] + [line - 1 for line in CROSSINGS[1:-1]]
    # First seen under green at sample 145, .4745 into the lap.
    assert lines['ticks around green lost'] == [120] + [line - 25 for line in CROSSINGS[1:-1]]
    # First seen under green at sample 230, .8991 into the lap: the start is the line at 250.
    assert lines['green lost with the rest of the lap'] == [line - 110 for line in CROSSINGS[1:-1]]
    for name in ('green with no position', 'under way after the chequered state', 'the session begins under green'):
        assert lines[name] == CROSSINGS[1:-1], name
    assert lines['green a second time'] == lines['green on the line'] == CROSSINGS[:-1]
    assert lines['another session'] == []
    assert lines['the session begins on a line'] == CROSSINGS[2:-1]
    assert lines['the session ends on a line'] == CROSSINGS[:6]
    # 35 ticks gone from 845 on: the next one is 15 % into the lap, so the line at 850 is not seen.
    assert lines['a line lost with the ticks around it'] == [50, 250, 450, 650, 1015, 1265, 1465]
    # 62 ticks gone from 790 on: the last one before is 69 % into the lap, so the line at 850 is not seen.
    assert lines['a line lost with the ticks before it'] == [50, 250, 450, 650, 988, 1238, 1438]
    assert lines['a line after the finish without the flag'] == CROSSINGS[:-1]
    # 40 ticks gone before the line at 450, 7 more around the one at 850.
    assert lines['ticks lost, some of them at a line'] == [50, 250, 410, 610, 805, 1003, 1253, 1453]
    for name in ('back over a line', 'back over the start', 'the flag before a line is crossed again',
                 'pit road between two crossings of a line', 'a state that is not known'):
        assert lines[name] == CROSSINGS[:-1], name
    # .0175 before the line at 870 and .022 past it at 877: 6 ticks gone.
    assert lines['ticks lost as a line is crossed again'] == [50, 250, 450, 650, 850, 1044, 1294, 1494]
    assert lines['back over the line from a start past it'] == [55] + CROSSINGS[1:-1]
    # From .94 at 900 the line is .06 away, .0071 a sample: past it with the 9th.
    assert lines['a tow from just past the line to just before it'] == [50, 250, 450, 650, 850, 909, 1050, 1300, 1500]
    assert lines['a lap lost with its ticks'] == [50, 250, 450, 650, 850, 870, 1120, 1320]
    counted = [row['counted'] for row in live(dict(variants())['pit road between two crossings of a line'])[1]]
    assert counted == [False, True, True, True, True, False, True, True]
    filled = live(dict(variants())['filled up in lap 4'])[1]
    assert [row['laps_left'] is None for row in filled] == [True] + [False] * 7
    assert [row['counted'] for row in filled] == [False, True, True, True, False, True, True, True]
    assert [row['counted'] for row in live(dict(variants())['pit road from a line on'])[1]][:5] == [False, True, False, False, True]
    # Lap 6 of the race as worked out for the replay: 17.5 l, 12.5 / 6 l a lap, 2 laps to go.
    row = live(recording())[1][6]
    assert (row['lap'], row['laps_left']) == (6, 2)
    assert (row['fuel'], row['per_lap'], row['rest']) == pytest.approx((17.5, 12.5 / 6, 17.5 - 25 / 6), abs=1e-4)


def test_no_forecast_before_the_start_and_after_the_finish():
    engine = LiveFuel(0, HZ)
    assert engine.latest(0) == (None, NO_DATA)
    notes = {}
    for n, tick in ticks(recording()):
        engine.feed(sample(tick), at=n / HZ)
        notes[n] = engine.latest(n / HZ)
    assert notes[49] == (None, WAITING)
    assert notes[50][0]['lap'] == 0 and notes[50][1] is None
    # Between two lines the forecast of the last one stands.
    assert notes[1299][0]['lap'] == 5 and notes[1300][0]['lap'] == 6 and notes[1499][0] is notes[1300][0]
    assert notes[1699][0]['lap'] == 7
    assert notes[1700] == (None, FINISHED) and notes[1799] == (None, FINISHED)


def test_no_forecast_from_old_data():
    engine = LiveFuel(0, HZ)
    for n, tick in ticks(recording()):
        if n > 300:
            break
        engine.feed(sample(tick), at=n / HZ)
    row = engine.row
    assert row['lap'] == 1 and LIMIT == 3.0  # config.TICK_STAGNATION_S as it stands
    assert engine.latest(30.0) == (row, None)
    assert engine.latest(30.0 + 3.0) == (row, None)
    assert engine.latest(30.0 + 3.05) == (None, STALE)
    assert engine.latest(30.0 + 3600) == (None, STALE)
    assert engine.latest(30.0 + 1.0, limit=0.5) == (None, STALE)
    assert engine.latest(30.0 + 5.0, limit=5.0) == (row, None)
    # The next sample brings it back.
    values = dict(sample(tick))
    engine.feed(values, at=40.0)
    assert engine.latest(41.0) == (row, None)


def test_a_driver_off_the_track_is_no_sample():
    data = recording()
    engine, rows = LiveFuel(0, HZ), []
    for n, tick in ticks(data):
        values = sample(tick)
        # Out of the car past 90 % of every lap: the position reads -1 there.
        row = engine.feed({**values, 'IsOnTrack': False, 'LapDistPct': -1.0, 'FuelLevel': 0.0}, at=n / HZ + .01)
        assert row is None
        row = engine.feed(values, at=n / HZ)
        if row:
            rows.append(row)
    _, expected = live(data)
    assert rows == expected and engine.count == len(data['SessionTick'])
    # Off the track the data grow old.
    engine.feed({**values, 'IsOnTrack': False}, at=500.0)
    assert engine.latest(500.0) == (None, STALE)


@pytest.mark.parametrize('out_from, index, time, fuel, behind', [
    # In the car until sample 100, back at 145, green at 140 in between: the race starts there for this
    # side, 95 / 200 * .999 of a lap past the line, with 30 - .95 = 29.05 l. It is the 101st sample taken.
    (100, 100, 14.5, 29.05, 95 / 200 * .999),
    # Never in the car before 145: green is not seen, the start is the line at 250, 105 samples and 10.5 s on.
    (0, 105, 10.5, 28.0, None)])
def test_back_in_the_car_after_green(out_from, index, time, fuel, behind):
    engine = LiveFuel(0, HZ)
    for n, tick in ticks(past_the_line()):
        if n > 300:
            break
        engine.feed({**sample(tick), 'IsOnTrack': not out_from <= n < 145}, at=n / HZ)
    start = engine.points[0]
    assert (start['index'], start['time'], start['fuel']) == (index, time, pytest.approx(fuel, abs=1e-4))
    assert start.get('behind') == (None if behind is None else pytest.approx(behind))


def test_a_race_over_a_number_of_laps_gets_a_note_not_an_error():
    data = recording()
    data['SessionLapsTotal'][:] = 20
    with pytest.raises(ValueError, match='feste Rundenzahl'):
        replay(data, session=0, hz=HZ)
    engine, rows = live(data)
    assert rows == [] and engine.latest(179.9) == (None, FIXED)
    # What counts is the number at the start, as in the replay.
    data['SessionLapsTotal'][100:] = 32767
    with pytest.raises(ValueError, match='feste Rundenzahl'):
        replay(data, session=0, hz=HZ)
    engine, rows = live(data)
    assert rows == [] and engine.latest(179.9) == (None, FIXED)


def test_a_tick_without_a_needed_channel_is_no_sample():
    layout = {name: kind for name, kind in LAYOUT.items() if name != 'SessionTimeRemain'}
    engine = LiveFuel(0, HZ)
    for n, tick in ticks(recording(), layout):
        assert sample(tick) is None and engine.feed(sample(tick), at=n / HZ) is None
        if n > 300:
            break
    assert engine.count == 0 and engine.latest(30.0) == (None, NO_DATA)


def test_a_shortened_first_lap_is_known_as_one_from_green_on():
    engine, rows = live(past_the_line())
    assert engine.points[0]['behind'] == pytest.approx(90 / 200 * .999)
    assert [row['laps_left'] for row in rows] == [None, None, 6, 5, 4, 3, 2, 1]
    # Lap 6: 10.5 l over the five whole laps, 17.5 - 2 * 2.1 = 13.3 l at the finish.
    assert (rows[6]['per_lap'], rows[6]['rest']) == pytest.approx((2.1, 13.3), abs=1e-4)
    assert 'behind' not in live(recording())[0].points[0]


def test_a_race_over_a_number_of_laps_is_known_at_a_start_past_the_line():
    data = past_the_line()
    data['SessionLapsTotal'][:] = 20
    engine, rows = live(data)
    assert rows == [] and engine.points == [] and engine.latest(179.9) == (None, FIXED)


def test_no_forecast_from_filling_up_to_the_next_line():
    # Pit road from 1000 on, 10 l at 1100, the next line at 1300.
    engine = LiveFuel(0, HZ)
    said = {}
    for n, tick in ticks(pit_stop()):
        engine.feed(sample(tick), at=n / HZ)
        row, note = engine.latest(n / HZ)
        said[n] = row and row['lap'], note
    assert (said[1050], said[1099]) == ((5, None), (5, None))
    assert (said[1100], said[1299]) == ((None, REFUELLED), (None, REFUELLED))
    assert (said[1300], said[1301]) == ((6, None), (6, None))


@pytest.mark.parametrize('sample_, litres, line', [(1100, 1.5, 1050), (1250, 1.5, 1050), (1250, .2, 1050), (1301, 1.5, 1300)])
def test_a_splash_smaller_than_what_was_burnt_since_the_line_is_filling_up_too(sample_, litres, line):
    # The fuel goes in over ten samples, in which .1 l is burnt, so no single step is a large one. The tank is
    # back below what it held at the line, or never above it, long before the next line.
    data = recording()
    i = np.arange(len(data['FuelLevel']))
    data['OnPitRoad'][1000:1350] = True
    data['FuelLevel'] = (data['FuelLevel'] + litres * np.clip((i - sample_ + 1) / 10, 0, 1)).astype('f4')
    engine, notes = LiveFuel(0, HZ), []
    for n, tick in ticks(data):
        engine.feed(sample(tick), at=n / HZ)
        notes.append(engine.latest(n / HZ)[1])
    following = next(crossing for crossing in CROSSINGS if crossing > sample_)
    assert notes[line:sample_] == [None] * (sample_ - line)
    assert notes[sample_ + 10:following] == [REFUELLED] * (following - sample_ - 10)
    assert notes[following] is None


@pytest.mark.parametrize('end, driven', [(700, 4), (1800, 8), (30, 0)])
@pytest.mark.parametrize('state', [1, 2])
def test_a_race_started_again_begins_anew(end, driven, state):
    # The first attempt ends in lap 4, after its finish or before its start.
    data = started_again(end, state)
    engine, notes, seen = LiveFuel(0, HZ), {}, []
    for n, tick in ticks(data):
        row = engine.feed(sample(tick), at=n / HZ)
        seen += [row] if row else []
        notes[n] = engine.latest(n / HZ)
    # Each attempt is forecast as the replay does it with what was recorded by then.
    first = replay({name: values[:end] for name, values in data.items()}, session=0, hz=HZ)[1]
    whole, again = replay(data, session=0, hz=HZ)
    assert (len(first), len(again)) == (driven, 8)
    assert seen == [{key: row[key] for key in FORECAST} for row in first + again]
    # From getting in the car on there is no forecast, up to the second start.
    assert notes[end - 1][1] == {700: None, 1800: FINISHED, 30: WAITING}[end]
    assert {notes[n][1] for n in range(end, end + 50)} == {WAITING} and notes[end + 10][0] is None
    assert notes[end + 50][0]['lap'] == 0 and notes[end + 1700] == (None, FINISHED)
    assert engine.points[0] == whole['start']


def test_a_race_started_again_after_one_over_a_number_of_laps():
    data = started_again()
    data['SessionLapsTotal'][:700] = 20
    engine, rows = live(data)
    assert [row['index'] for row in rows] == [700 + line for line in CROSSINGS[:-1]]


def test_a_race_started_again_while_the_driver_is_out_of_the_car():
    # The first attempt ends .949 into a lap. The driver is back 10 samples past the second start, .05 into
    # the lap: from there to here is no crossing. The race starts for this side at the next line.
    engine, seen = LiveFuel(0, HZ), []
    for n, tick in ticks(started_again(640)):
        row = engine.feed({**sample(tick), 'IsOnTrack': not 640 <= n < 700}, at=n / HZ)
        seen += [(n, row['lap'])] if row else []
        if n == 645:
            assert engine.latest(n / HZ) == (None, WAITING)
    assert seen == [(50, 0), (250, 1), (450, 2)] + [(640 + line, lap) for lap, line in enumerate(CROSSINGS[1:-1])]


def test_getting_in_the_car_in_another_session_leaves_the_race_alone():
    data = recording()
    data['SessionNum'][1600:], data['SessionState'][1600:] = 1, 1
    engine, rows = live(data)
    assert [row['index'] for row in rows] == CROSSINGS[:-1] and engine.latest(179.9) == (rows[-1], None)


def test_the_flag_before_a_line_is_crossed_again_is_not_the_finish():
    # The line at 1500, the flag from 1510 on, the line again at 1524: there is a lap to go, to 1700.
    engine, notes = LiveFuel(0, HZ), {}
    for n, tick in ticks(dict(variants())['the flag before a line is crossed again']):
        engine.feed(sample(tick), at=n / HZ)
        row, note = engine.latest(n / HZ)
        notes[n] = row and row['lap'], note
    assert notes[1500] == notes[1524] == notes[1699] == (7, None) and notes[1700] == (None, FINISHED)
