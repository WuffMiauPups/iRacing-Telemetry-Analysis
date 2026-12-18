"""The live forecast against the replay of the same recording.

The recordings are the made-up race of test_fuel_replay and variants of it.
They reach the live forecast the way the app reads the sim: published into a
stand-in for its shared memory and read from there tick by tick.
"""
import numpy as np
import pytest

from engineer.replay.fuel import replay
from engineer.strategy.fuel import table
from engineer.strategy.live import (FINISHED, FIXED, LIMIT, NO_DATA, STALE, WAITING,
                                    LiveFuel, sample)
from telemetry.tick_source import BufferRing
from tests.fake_sim import FakeSim
from tests.test_fuel_replay import CROSSINGS, FORECAST, HZ, recording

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


@pytest.mark.parametrize('name, data', variants(), ids=[name for name, _ in variants()])
def test_live_gives_the_forecasts_of_the_replay_at_every_line(name, data):
    _, rows = replay(data, session=0, hz=HZ)
    _, seen = live(data)
    assert [row['index'] for row in seen] == [row['index'] for row in rows]
    # The same in every field known at the line, to the last bit.
    assert seen == [{key: row[key] for key in FORECAST} for row in rows]
    for capacity, reserve in ((30.0, 0.0), (30.0, 13.2), (None, 1.5)):
        assert ([plans for _, *plans in table(seen, capacity, reserve)]
                == [plans for _, *plans in table(rows, capacity, reserve)])


def test_the_variants_are_not_all_alike():
    lines = {name: [row['index'] for row in live(data)[1]] for name, data in variants()}
    assert lines['the race'] == CROSSINGS[:-1]
    assert lines['not under way at the first line'] == CROSSINGS[1:-1]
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
    filled = live(dict(variants())['filled up in lap 4'])[1]
    assert [row['laps_left'] is None for row in filled] == [True, False, False, False] + [True] * 4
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
