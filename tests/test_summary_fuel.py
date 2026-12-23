"""Fuel in the lap summary and in the session summary, with refuelling."""
import re

import pytest

from telemetry import session_summary
from telemetry.data_logger import DataLogger
from tests.test_timing_math import FakeConn

# A tick: (lap counter, LapDistPct, FuelLevel, OnPitRoad)


@pytest.fixture(autouse=True)
def no_picture(monkeypatch):
    monkeypatch.setattr(session_summary, '_generate_position_graph', lambda *a: None)


def record(folder, *stints):
    """(FuelUsed of each lap, total and mean per lap from session_summary.txt).
    A stint is (SessionNum, SessionTime of its first tick, ticks)."""
    logger = DataLogger(folder)
    for session, time, ticks in stints:
        for i, (number, pct, fuel, pit) in enumerate(ticks):
            logger.log_tick(FakeConn({
                'SessionNum': session, 'SessionTime': time + i / 60, 'FuelLevel': fuel,
                'OnPitRoad': pit, 'CarIdxLap': [number], 'CarIdxLapDistPct': [pct],
                'CarIdxPosition': [3]}), 0)
    logger.flush_pending_lap()
    rows = logger.get_lap_data()
    logger.close()
    with open(session_summary.generate_session_summary(folder, rows), encoding='utf-8') as f:
        text = f.read()
    return ([float(row['FuelUsed']) for row in rows],
            *(re.search(rf'Verbrauch {name}: +(.*)', text)[1] for name in ('gesamt', 'pro Runde')))


@pytest.mark.parametrize('filled', [20.0, 2.0])  # more and less than the lap uses
def test_refuelling_is_no_negative_consumption(tmp_path, filled):
    race = [
        (0, .9998, 20.1, False),
        (1, .0002, 20.0, False), (1, .5, 18.5, False), (1, .9998, 17.1, False),
        (2, .0002, 17.0, False), (2, .5, 15.5, False), (2, .9998, 14.1, True),
        # the stop: 0.1 l from the line to the box, then two gulps
        (3, .0002, 14.0, True), (3, .02, 13.9, True), (3, .02, 13.9 + filled / 2, True),
        (3, .02, 13.9 + filled, True), (3, .5, 12.0 + filled, False),
        (3, .9998, 10.1 + filled, False),
        (4, .0002, 10.0 + filled, False), (4, .5, 8.5 + filled, False),
        (4, .9998, 7.2 + filled, False),
        # the recording ends inside lap 5
        (5, .0002, 7.1 + filled, False), (5, .4, 6.0 + filled, False)]
    used, total, per_lap = record(tmp_path, (0, 100.0, race))
    assert used == pytest.approx([.1, 3.0, 3.0, 4.0, 2.9])
    assert total == '14.10 L'  # those and the 1.1 l of lap 5
    assert per_lap == '2.95 L'  # laps 1 and 4; the others touch pit road


@pytest.mark.parametrize('session, time', [(0, 400.0), (1, 3.0)])
@pytest.mark.parametrize('level', [9.0, 50.0])
def test_a_level_set_by_the_sim_is_not_burned(tmp_path, session, time, level):
    # 2.0 l in the whole lap 1 and 1.0 l after it, then the car is out of the
    # world: back in the pits with another setup, or in the next session
    before = [(0, .9998, 20.1, False),
              (1, .0002, 20.0, False), (1, .5, 19.0, False), (1, .9998, 18.1, False),
              (2, .0002, 18.0, False), (2, .4, 17.0, False)]
    after = [(-1, -1.0, level, False), (0, .05, level, True), (0, .9998, level - 1.4, False),
             (1, .0002, level - 1.5, False), (1, .5, level - 2.5, False),
             (1, .9998, level - 3.6, False), (2, .0002, level - 3.7, False)]
    used, total, per_lap = record(tmp_path, (0, 100.0, before), (session, time, after))
    assert used == pytest.approx([.1, 2.0, 1.0, 0, 1.5, 2.2])
    assert total == '6.80 L'  # 3.1 and 3.7 l
    assert per_lap == '2.10 L'  # 2.0 l before and 2.2 l after


def test_without_a_whole_lap_no_mean_is_made_up(tmp_path):
    out_and_in = [(0, .05, 20.0, True), (0, .9998, 18.6, False),
                  (1, .0002, 18.5, False), (1, .9, 17.0, True), (1, .9998, 16.9, True),
                  (2, .0002, 16.8, True)]
    used, total, per_lap = record(tmp_path, (0, 100.0, out_and_in))
    assert used == pytest.approx([1.5, 1.7])
    assert (total, per_lap) == ('3.20 L', '-- (keine ganze Runde)')
