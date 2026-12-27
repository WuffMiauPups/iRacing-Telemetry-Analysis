"""Stops with new tyres and stops towards the end of a race: made-up cars at a constant pace, driven through the real model."""
import copy
import math

import pytest

from engineer.strategy import driver, rejoin
from engineer.strategy.fuel import TYRE_TIME

FUEL, ALL, WHITE = 16, 15, 0x2
TYRES = TYRE_TIME['Ferrari 296 GT3']


class Race:
    """Every car is (laps behind it at tick 0, ticks for a lap), the own one comes first and is last by the
    official places. Laps of a few seconds keep it short. The clock runs out at tick `out`. `pits` says for
    a car between which places it is on pit road, `gone` from which one on it is out of sight. The model sees
    the race from tick `begin` on."""

    def __init__(self, cars, out, pits=None, gone=None, clock=None, after=0., white=None, begin=0):
        self.cars, self.out, self.pits, self.gone = cars, out, pits or {}, gone or {}
        self.clock, self.after, self.white, self.begin = clock, after, white, begin
        lines = [[math.ceil((lap-start)*pace) for lap in range(1, 20)] for i, (start, pace) in enumerate(cars) if i not in self.gone]
        # The rule of the sim: once the clock has run out the first car to finish a lap nobody has ends the race.
        self.end = next(first for first in map(min, zip(*lines)) if first >= out)
        self.laps = next(lap for lap, tick in enumerate(lines[0], 1) if tick >= self.end)

    def row(self, tick):
        at = [start + tick/pace for start, pace in self.cars]
        away = [i in self.gone and p >= self.gone[i] for i, p in enumerate(at)]
        left, n = (self.out-tick)/60, len(at)
        # Below zero for a moment after the start, too.
        clock = self.clock(tick) if self.clock else -1. if tick < 20 else left if left > 0 else self.after
        return dict(SessionTime=tick/60, SessionTick=1000+tick, SessionNum=2, SessionState=4, PlayerCarIdx=0,
                    SessionFlags=WHITE if self.white and at[0] >= self.white else 0, SessionTimeRemain=clock,
                    CarIdxClass=[1]*n, CarIdxLapCompleted=[-1 if a else int(p) for a, p in zip(away, at)],
                    CarIdxLapDistPct=[-1. if a else p % 1 for a, p in zip(away, at)],
                    CarIdxOnPitRoad=[i in self.pits and self.pits[i][0] <= p <= self.pits[i][1] for i, p in enumerate(at)],
                    CarIdxTrackSurface=[-1 if a else 3 for a in away], CarIdxLastLapTime=[p/60 for _, p in self.cars],
                    CarIdxPosition=[n, *range(1, n)], CarIdxClassPosition=[n, *range(1, n)],
                    Lap=int(at[0])+1, LapDistPct=at[0] % 1, FuelLevel=60., OnPitRoad=False, IsOnTrack=True,
                    PitSvFuel=20., PitSvFlags=FUEL, PitRepairLeft=0., PitOptRepairLeft=0.)

    def frames(self):
        """Tick, stops, status and the stops that can be reached, once the own car has driven all parts of the track."""
        model = driver.Driver('monza full', 'Ferrari 296 GT3', {})
        start, pace = self.cars[0]
        for tick in range(self.begin, self.end):
            frame = model.feed(self.row(tick))
            if frame and tick > self.begin + 1.5*pace:
                first = math.floor(start + tick/pace - .89548) + 2
                yield tick, [plan['lap'] for plan in frame['plans']], frame['status'], [first, first+1, first+2]


OWN = (.3, 240)
RACES = {
    # The own car comes to the line just after the clock has run out, the one ahead of it just before: a lap more.
    'behind': Race([OWN, (.7, 240)], 1100),
    'behind, clock below zero': Race([OWN, (.7, 240)], 1100, after=-1.),
    # The own car goes past the official leader on the road and ends the race itself.
    'passing': Race([(.3, 220), (.6, 240)], 1100),
    # The first over the line with the clock run out is a car that was lapped.
    'lapped car': Race([OWN, (.9, 240), (.3, 300)], 1100),
    # The own car is a lap down, and so is its race.
    'lap down': Race([(.3, 300), (.9, 240)], 1400),
    # The first car crosses the line on pit road, and the clock runs out before the next one is there.
    'on pit road': Race([OWN, (.7, 240), (.55, 240)], 1050, pits={1: (4.5, 5.2)}),
    # As 'behind', but seen from the middle of the race on: the car ahead was in the pits and has no times yet for the last part.
    'no times': Race([OWN, (.7, 240)], 1100, pits={1: (2.9, 4.05)}, begin=400),
    # The car with the most laps has left the race.
    'gone': Race([OWN, (.6, 240), (5.9, 240)], 1240, gone={2: 6.5}),
    'alone': Race([OWN], 1240),
}


@pytest.mark.parametrize('name', RACES)
def test_a_stop_is_offered_as_long_as_a_lap_follows_it(name):
    race, seen = RACES[name], set()
    for tick, stops, status, reachable in race.frames():
        expected = [lap for lap in reachable if lap < race.laps]
        assert (tick, stops, status) == (tick, expected, 'running' if expected else 'over')
        seen.add(len(expected))
    assert race.laps == 6 and seen >= {0, 1, 2}


@pytest.mark.parametrize('given', [
    # The first car comes two ticks after the clock has run out. The forecast cannot tell that from two before.
    dict(cars=[OWN, (.7, 240)], out=1270),
    # It is a lap ahead and at the line two ticks before the own car. Two after it, and the own car would have a lap more.
    dict(cars=[OWN, (1.3+2/240, 240)], out=1200),
    # It is ahead by more, but on pit road, and may stay there.
    dict(cars=[OWN, (1.5, 240)], out=1200, pits={1: (4., 6.95)}),
], ids=['close to the clock', 'close to the own car', 'on pit road'])
def test_a_close_finish_is_open_until_the_white_flag(given):
    race, white, last = Race(**given), Race(**given, white=4.94), 1128  # the tick with which the own last lap begins
    offered = [tick for tick, stops, _, _ in race.frames() if 6 in stops]
    assert race.laps == 6 and offered[0] < last - 240 and offered[-1] > last
    # The flag comes 14 ticks before that lap, and with the lap a new plan.
    frames = list(white.frames())
    assert [tick for tick, stops, _, _ in frames if 6 in stops] == [tick for tick in offered if tick < last]
    assert all((stops, status) == ([], 'over') for tick, stops, status, _ in frames if tick >= last)


@pytest.mark.parametrize('clock', [lambda tick: 604800., lambda tick: 86400.-tick/60, lambda tick: -1.],
                         ids=['a week', 'counts down from a day', 'never runs'])
def test_nothing_is_left_out_in_a_race_over_a_number_of_laps(clock):
    frames = list(Race([OWN, (.7, 240)], 1100, clock=clock, white=4.94).frames())
    assert frames and all((stops, status) == (reachable, 'running') for _, stops, status, reachable in frames)


def test_before_all_parts_of_the_track_were_driven_it_does_not_say_that_no_stop_is_left():
    race, model = Race([OWN, (.7, 240)], 60), driver.Driver('monza full', 'Ferrari 296 GT3', {})
    frames = [frame for frame in (model.feed(race.row(tick)) for tick in range(100)) if frame]
    assert frames and all((frame['status'], frame['plans']) == ('running', []) for frame in frames)


def test_an_answer_comes_with_a_part_of_the_track_nobody_has_a_time_for(monkeypatch):
    """Alone, seen from the middle of the race on, and one part of the lap was not driven cleanly yet."""
    asked = []

    def passing(*args):
        asked.append(args)
        assert len(asked) < 20
        return rejoin.passing(*args)

    monkeypatch.setattr(driver, 'passing', passing)
    # The clock runs out four ticks before the line. That is too close to tell half a lap before, but not a quarter of a lap before.
    race, model, status = Race([OWN], 644, begin=300, pits={0: (2.28, 2.32)}), driver.Driver('monza full', 'Ferrari 296 GT3', {}), {}
    for tick in range(race.begin, race.end):
        asked.clear()
        frame = model.feed(race.row(tick), force=tick in (550, 600))
        if tick in (550, 600):
            assert asked and math.isnan(model.field.traffic.sectors[0, 15])
            status[tick] = frame['status']
    assert race.laps == 3 and status == {550: 'running', 600: 'over'}


def lapped(level=lambda tick: 60., **given):
    """The model after a good lap with only fuel chosen, and the next row: .675 of a lap."""
    race, model = Race([OWN, (.7, 240)], 4000), driver.Driver('monza full', 'Ferrari 296 GT3', {}, **given)
    rows = [dict(race.row(tick), FuelLevel=level(tick)) for tick in range(331)]
    for row in rows[:-1]:
        model.feed(row)
    return model, rows[-1]


@pytest.fixture(scope='module')
def warm():
    return lapped()


def shown(warm, **change):
    model, row = warm
    return copy.deepcopy(model).feed(dict(row, **change), force=True)


REF = driver.reference(driver.find({'TrackName': 'monza full'}), 'Ferrari 296 GT3')


def losses(*litres, tyres=0.):
    """What stops with so much fuel cost at the first point after pit road. With 32 l it was 32.2 s at a recorded stop."""
    assert REF['points']['B']['loss'] + 32/REF['rate'] == pytest.approx(32.16, abs=.02)
    return pytest.approx([REF['points']['B']['loss'] + each/REF['rate'] + tyres for each in litres], abs=.001)


def test_four_new_tyres_are_in_the_plan(warm):
    without, frame = shown(warm), shown(warm, PitSvFlags=FUEL | ALL)
    assert (without['status'], without['tyres']) == ('running', None)
    assert (frame['status'], frame['tyres']) == ('running', TYRES)
    assert [plan['lap'] for plan in frame['plans']] == [plan['lap'] for plan in without['plans']] == [2, 3, 4]
    assert [plan['loss'] for plan in without['plans']] == losses(20, 20, 20)
    # The crew begins with the tyres after the fuel.
    assert [plan['loss'] for plan in frame['plans']] == losses(20, 20, 20, tyres=TYRES)
    assert [a['eta']-b['eta'] for a, b in zip(frame['plans'], without['plans'])] == pytest.approx([TYRES]*3, abs=.002)


def test_four_new_tyres_without_fuel_are_a_stop_too(warm):
    frame = shown(warm, PitSvFlags=ALL)
    assert (frame['status'], frame['added'], frame['tyres']) == ('running', 0, TYRES)
    assert [plan['loss'] for plan in frame['plans']] == losses(0, 0, 0, tyres=TYRES)
    for flags in (0, 1, 7):
        frame = shown(warm, PitSvFlags=flags)
        assert (frame['status'], frame['plans'], frame['tyres']) == ('no_service', [], None)


@pytest.mark.parametrize('wheels', range(1, 15))
def test_one_to_three_new_tyres_give_no_plan(warm, wheels):
    frame = shown(warm, PitSvFlags=FUEL | wheels)
    assert (frame['status'], frame['plans'], frame['tyres']) == ('tyres', [], None)


def test_four_new_tyres_give_no_plan_where_their_time_is_not_known(warm, monkeypatch):
    monkeypatch.setattr(driver, 'TYRE_TIME', {})
    frame = shown(warm, PitSvFlags=FUEL | ALL)
    assert (frame['status'], frame['plans'], frame['tyres']) == ('tyres', [], None)


def test_with_new_tyres_chosen_pit_road_is_still_pit_road(warm):
    frame = shown(warm, PitSvFlags=FUEL | ALL, OnPitRoad=True)
    assert (frame['status'], frame['plans']) == ('pit', [])


def room(use):
    """What fits in at the three entries, 20 l now: every lap to them makes room for what the car uses in it."""
    return [20 + use*(REF['entry']-.675+lap) for lap in range(3)]


@pytest.mark.parametrize('chosen', [40., 25., 22., 20.])
def test_no_more_fuel_goes_in_than_the_tank_has_room_for_at_that_entry(chosen):
    model, row = lapped(lambda tick: 30., tank=50.)
    model.uses.extend([3.]*3)
    frame = model.feed(dict(row, PitSvFuel=chosen), force=True)
    assert [plan['loss'] for plan in frame['plans']] == losses(*(min(chosen, each) for each in room(3)))
    assert (frame['added'], frame['use']) == (chosen, 3.)


@pytest.mark.parametrize('level, use', [
    (lambda tick: 30. + (330-tick)*3/240, 3),
    # 12 l go in on the way, tick by tick as at a stop: what was used counts from there on.
    (lambda tick: 30. + (330-max(tick, 150))*3/240 - max(0, 150-tick)*.04, 3),
    # Not half a lap since then says too little.
    (lambda tick: 30. + (330-max(tick, 250))*3/240 - max(0, 250-tick)*.04, 0),
], ids=['from the start', 'from the stop', 'just after the stop'])
def test_before_three_laps_are_measured_the_car_uses_what_it_did_so_far(level, use):
    model, row = lapped(level, tank=50.)
    frame = model.feed(dict(row, PitSvFuel=40.), force=True)
    assert [plan['loss'] for plan in frame['plans']] == losses(*room(use))
    assert frame['use'] is None


def test_without_the_size_of_the_tank_all_that_is_chosen_goes_in():
    model, row = lapped()
    model.uses.extend([3.]*3)
    frame = model.feed(dict(row, FuelLevel=30., PitSvFuel=40.), force=True)
    assert [plan['loss'] for plan in frame['plans']] == losses(40, 40, 40)
