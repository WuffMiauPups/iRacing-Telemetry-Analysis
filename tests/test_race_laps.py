"""Which laps the analysis keeps, from the ticks of a drive to filter_laps."""
import pytest

from telemetry.data_logger import DataLogger
from telemetry.lap_data import drop_fragments, filter_laps, load_with_metadata
from tests.test_timing_math import FakeConn

GREEN = 0x80000004  # the start lights and the green flag, as at the start of a race
FLAG, WHITE, CHECKERED = 0x4, 0x2, 0x1  # the same flags are shown in qualifying


def drive(lap, start, end, flags=0, pit=False, step=.01):
    """Ticks of the lap counter `lap` from one share of the lap to another."""
    return [(lap, start + i * step, flags, pit, 50.0) for i in range(round((end - start) / step))]


def stand(lap, pct, flags=0, pit=False):
    return [(lap, pct, flags, pit, 0.0)] * 10


# The first tick of a session: the car has just been put into the world.
ENTER = [(-1, -1.0, 0, False, 0.0)]


def kept(folder, session_type, *sessions, numbered=True):
    """Numbers of the laps that stay. The number goes up with every change of
    the lap counter, so in a drive that begins with counter 0 both are equal."""
    logger = DataLogger(folder)
    for number, ticks in enumerate(sessions):
        for i, (lap, pct, flags, pit, speed) in enumerate(ticks):
            logger.log_tick(FakeConn({
                'SessionNum': number if numbered else None, 'SessionTime': i / 2,
                'SessionFlags': flags, 'OnPitRoad': pit, 'Speed': speed,
                'CarIdxLap': [lap], 'CarIdxLapDistPct': [pct]}), 0)
    logger.close()
    laps, meta, bounds = load_with_metadata(folder / 'telemetry_detailed.csv')
    laps = drop_fragments(laps, meta)
    return sorted(filter_laps(laps, meta, bounds, session_type)[0])


STARTS = {
    'over the line a moment before green':
        drive(0, .2, 1) + drive(1, 0, .02) + drive(1, .02, 1, GREEN),
    'green a moment before the line':
        drive(0, .2, .97) + drive(0, .97, 1, GREEN) + drive(1, 0, .08, GREEN) + drive(1, .08, 1),
    'from the grid before the line':
        stand(0, .94) + stand(0, .94, GREEN) + drive(0, .94, 1, GREEN, step=.001) + drive(1, 0, 1),
    'from the grid past the line':
        stand(0, .03) + stand(0, .03, GREEN) + drive(0, .03, .04, GREEN) + drive(1, .04, 1),
    'from the pits':
        stand(0, .03, pit=True) + stand(0, .03, GREEN, pit=True)
        + drive(1, .03, .08, pit=True) + drive(1, .08, 1),
}
# Laps 2, 3 and 6 are normal ones; a stop at the end of lap 4, the finish in lap 7.
REST = [*drive(2, 0, 1), *drive(3, 0, 1),
        *drive(4, 0, .95), *drive(4, .95, 1, pit=True), *drive(5, 0, .05, pit=True), *drive(5, .05, 1),
        *drive(6, 0, 1), *drive(7, 0, .93), *drive(7, .93, 1, CHECKERED), *drive(8, 0, .8, CHECKERED)]


@pytest.mark.parametrize('session_type', ['Race', 'Lone Qualify'])
@pytest.mark.parametrize('start', STARTS)
def test_race_without_start_stops_and_finish(tmp_path, start, session_type):
    """A recording can also begin before the race, but with no lap driven there."""
    assert kept(tmp_path, session_type, STARTS[start] + REST) == [2, 3, 6]


@pytest.mark.parametrize('session_type', ['Race', 'Lone Qualify'])
def test_race_that_ends_in_its_first_lap(tmp_path, session_type):
    race = drive(0, .2, .97) + drive(0, .97, 1, GREEN) + drive(1, 0, .4, step=.005)
    assert kept(tmp_path, session_type, race) == []


PRACTICE = [*drive(0, .03, .08, pit=True), *drive(0, .08, 1), *drive(1, 0, 1), *drive(2, 0, 1),
            *drive(3, 0, .95), *drive(3, .95, 1, pit=True)]
# The flags of a qualifying session, but no start lights.
QUALIFYING = [*drive(0, .03, .08, pit=True), *drive(0, .08, .9), *drive(0, .9, 1, FLAG),
              *drive(1, 0, .9, FLAG), *drive(1, .9, 1, WHITE),
              *drive(2, 0, .9, WHITE), *drive(2, .9, 1, CHECKERED), *drive(3, 0, .8, CHECKERED)]


def test_practice_and_qualifying_lose_only_the_first_lap_and_pit_laps(tmp_path):
    assert kept(tmp_path / 'a', 'Practice', PRACTICE) == [1, 2]
    assert kept(tmp_path / 'b', 'Lone Qualify', QUALIFYING) == [1, 2, 3]
    assert kept(tmp_path / 'c', 'Practice', PRACTICE[5:-5]) == [1, 2, 3]  # no pit road


@pytest.mark.parametrize('numbered', [True, False])  # older recordings have no SessionNum
def test_race_after_practice_and_qualifying(tmp_path, numbered):
    race = STARTS['green a moment before the line'] + REST
    # Entering the car changes the counter twice more: the laps of qualifying
    # are 5 to 8, those of the race 10 to 18.
    assert kept(tmp_path, 'Practice', PRACTICE, ENTER + QUALIFYING, ENTER + race,
                numbered=numbered) == [1, 2, 6, 7, 8, 12, 13, 16]


@pytest.mark.parametrize('numbered', [True, False])
def test_two_races(tmp_path, numbered):
    first, second = (STARTS[name] + REST for name in list(STARTS)[:2])
    assert kept(tmp_path, 'Race', first, ENTER + second,
                numbered=numbered) == [2, 3, 6, 12, 13, 16]


def test_race_joined_after_its_start(tmp_path):
    late = [*stand(0, .03, pit=True), *drive(0, .03, .08, pit=True), *drive(0, .08, 1),
            *drive(1, 0, 1), *REST]
    assert kept(tmp_path, 'Race', late) == [1, 2, 3, 6]
