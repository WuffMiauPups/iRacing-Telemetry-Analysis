"""Fuel of whole laps for the pit window of the terminal version."""
import csv

import pytest

import main
from telemetry.data_logger import DataLogger
from telemetry.tick_source import BufferRing
from tests.fake_sim import CARS, CHANNELS, FakeSim
from tests.test_recording import Connection
from tests.test_timing_math import FakeConn

# A tick: (SessionNum, lap counter, LapDistPct, FuelLevel, OnPitRoad)


def lap(number, start, end, session=0, pit=False):
    """Five ticks of a lap that begins just past the line with `start` litres.
    The next lap's first tick holds `end`; the last one here still has 0.1 l more."""
    middle = (start + end) / 2
    return [(session, number, .0002, start, False),
            (session, number, .3, middle + .1, False),
            (session, number, .5, middle, pit),
            (session, number, .7, middle - .1, False),
            (session, number, .9998, end + .1, False)]


def log(folder, ticks):
    """(whole laps, FuelUsed column of lap_summary.csv)"""
    logger = DataLogger(folder)
    for i, (session, number, pct, fuel, pit) in enumerate(ticks):
        conn = FakeConn({'SessionNum': session, 'FuelLevel': fuel, 'OnPitRoad': pit,
                         'CarIdxLap': [7, number], 'CarIdxLapDistPct': [.5, pct]})
        logger.log_tick(conn, 1, now=1000.0 + i)
    logger.close()
    with open(folder / 'lap_summary.csv', encoding='utf-8') as f:
        return logger.whole_lap_fuel, [row['FuelUsed'] for row in csv.DictReader(f)]


# Practice: out of the pits with 30 l, over the line with 29 l, one whole lap
# of 2.0 l. The race begins on the grid at 3 % of the lap, where the counter
# goes from 0 to 1; the line is first crossed with 28.5 l. Then 1.5 and 1.6 l.
PRACTICE = [(0, -1, -1.0, 30.0, False), (0, 0, .05, 30.0, True), (0, 0, .9998, 29.1, False),
            *lap(1, 29.0, 27.0), (0, 2, .0002, 27.0, False)]
GRID = [(1, -1, -1.0, 30.0, False), (1, 0, .03, 30.0, False), (1, 1, .03, 29.9, False),
        (1, 1, .9998, 28.6, False)]
RACE = [*GRID, *lap(2, 28.5, 27.0, 1), *lap(3, 27.0, 25.4, 1), (1, 4, .0002, 25.4, False)]


def test_two_sessions_and_a_start_away_from_the_line(tmp_path):
    whole, column = log(tmp_path, PRACTICE + RACE)
    assert whole == pytest.approx([1.5, 1.6])
    # every change of the counter stays a row: the one-tick start, the out lap,
    # the whole lap, the jump to the race (27 to 30 l, clamped), the one-tick
    # start, the grid (30 - 29.9), the lap from the grid (29.9 - 28.5), two laps
    assert column == ['0.0', '1.0', '2.0', '0.0', '0.0', '0.1', '1.4', '1.5', '1.6']


def test_new_session_starts_empty(tmp_path):
    assert log(tmp_path / 'a', PRACTICE)[0] == pytest.approx([2.0])
    assert log(tmp_path / 'b', PRACTICE + GRID[:1])[0] == []


def test_session_change_on_the_line_is_no_lap(tmp_path):
    # counter, position and fuel go on as if nothing had happened
    ticks = [*BEFORE, *lap(3, 28.0, 26.5, 1), (1, 4, .0002, 26.5, False)]
    assert log(tmp_path, ticks)[0] == []


def test_session_change_inside_a_lap_is_no_lap(tmp_path):
    ticks = [*BEFORE[:3], *lap(2, 30.0, 28.0, 1)[2:], (1, 3, .0002, 28.0, False)]
    assert log(tmp_path, ticks)[0] == []


def test_coasting_keeps_the_lap(tmp_path):
    ticks = [*BEFORE, (0, 3, .0002, 28.0, False), (0, 3, .5, 27.0, False),
             (0, 3, .6, 27.0, False), (0, 3, .9998, 26.5, False), (0, 4, .0002, 26.5, False)]
    assert log(tmp_path, ticks)[0] == pytest.approx([2.0, 1.5])


def test_recording_that_begins_inside_a_lap(tmp_path):
    ticks = lap(4, 30.0, 28.5)[2:] + lap(5, 28.5, 27.2) + [(0, 6, .0002, 27.2, False)]
    assert log(tmp_path, ticks)[0] == pytest.approx([1.3])


def test_litres_are_not_rounded(tmp_path):
    ticks = lap(1, 30.0, 28.5) + lap(2, 28.5, 27.0552) + [(0, 3, .0002, 27.0552, False)]
    assert log(tmp_path, ticks)[0][0] == pytest.approx(1.4448, abs=1e-9)


# One whole lap of 2.0 l (counter 2) before, one of 1.5 l after the odd one.
BEFORE = [(0, 1, .9998, 30.1, False), *lap(2, 30.0, 28.0)]


@pytest.mark.parametrize('odd, after', [
    # the counter jumps back behind the line, as after a qualifying session
    ([(0, 3, .0002, 28.0, False), (0, 2, .03, 27.9, False), (0, 2, .9998, 26.6, False)], 3),
    # it jumps back at the line
    ([*lap(3, 28.0, 27.0), (0, 2, .0002, 27.0, False), (0, 2, .9998, 26.6, False)], 3),
    # it goes up by one away from the line
    ([(0, 3, .0002, 28.0, False), (0, 4, .5, 27.2, False), (0, 4, .9998, 26.6, False)], 5),
    # just past the line and just before it, but not across it
    ([(0, 3, .0002, 28.0, False), (0, 4, .0004, 27.9, False), (0, 4, .9998, 26.6, False)], 5),
    ([*lap(3, 28.0, 27.0), (0, 4, .9999, 27.0, False)], 5),
    # it goes up by two at the line: the laps on both sides of that line
    ([*lap(3, 28.0, 27.0), *lap(5, 27.0, 26.5)], 6),
    # the line is crossed while the counter stands still, on two laps in a row
    ([*lap(3, 28.0, 27.5), (0, 3, .0002, 27.5, False), (0, 3, .03, 27.4, False),
      (0, 4, .031, 27.4, False), (0, 4, .9998, 26.6, False)], 5),
    # pit road for one tick in the middle of the lap
    (lap(3, 28.0, 26.5, pit=True), 4),
    # pit road on the tick of the line only: neither the lap before nor the one after
    ([(0, 3, .0002, 28.0, False), (0, 3, .9998, 27.6, False), (0, 4, .0002, 27.5, True),
      (0, 4, .9998, 26.6, False)], 5),
    # refuelled by less than the lap used, so the level at the end is still lower
    ([(0, 3, .0002, 28.0, False), (0, 3, .5, 27.0, False), (0, 3, .6, 27.1, False),
      (0, 3, .9998, 26.6, False)], 4),
    # the level rises on the very tick of the line
    ([(0, 3, .0002, 28.0, False), (0, 3, .9998, 26.4, False)], 4),
    # ticks missing around the line: the last one before it, then the first one
    # after it, is too far away; both laps that share this line are lost
    ([*lap(3, 28.0, 27.0)[:-1], *lap(4, 27.0, 26.5)], 5),
    ([*lap(3, 28.0, 27.0), *lap(4, 27.0, 26.5)[1:]], 5),
    ([*lap(3, 28.0, 27.0)[:-1], (0, 3, .985, 27.1, False), *lap(4, 27.0, 26.5)], 5),
    ([*lap(3, 28.0, 27.0), (0, 4, .015, 26.9, False), *lap(4, 27.0, 26.5)[1:]], 5),
])
def test_odd_laps_are_left_out_and_the_next_one_counts(tmp_path, odd, after):
    ticks = [*BEFORE, *odd, *lap(after, 26.5, 25.0), (0, after + 1, .0002, 25.0, False)]
    assert log(tmp_path, ticks)[0] == pytest.approx([2.0, 1.5])


def test_a_few_missing_ticks_at_the_line_do_no_harm(tmp_path):
    ticks = [*BEFORE[:-1], (0, 2, .992, 28.1, False), (0, 3, .008, 28.0, False),
             (0, 3, .9998, 26.6, False), (0, 4, .0002, 26.5, False)]
    assert log(tmp_path, ticks)[0] == pytest.approx([2.0, 1.5])


def test_refuelled_at_the_line_the_next_lap_counts_from_the_new_level(tmp_path):
    ticks = [*lap(1, 30.0, 28.0), *lap(2, 35.0, 33.5), (0, 3, .0002, 33.5, False)]
    assert log(tmp_path, ticks)[0] == pytest.approx([1.5])


def test_lap_into_the_pits_after_the_finish_is_left_out(tmp_path):
    # the line is crossed on pit road, as in the recorded race
    ticks = [*BEFORE, (0, 3, .0002, 28.0, False), (0, 3, .97, 26.9, True),
             (0, 3, .9998, 26.8, True), (0, 4, 0.0, 26.8, True), (0, 3, .02, 26.8, True)]
    assert log(tmp_path, ticks)[0] == pytest.approx([2.0])


@pytest.mark.parametrize('field', range(1, 5))
@pytest.mark.parametrize('at', (2, 4, 5))
def test_unknown_value_spoils_the_lap(tmp_path, field, at):
    """In the middle of lap 3, on its last tick, on the first tick of lap 4."""
    odd = [*lap(3, 28.0, 27.0), *lap(4, 27.0, 26.5)]
    odd[at] = tuple(None if i == field else value for i, value in enumerate(odd[at]))
    ticks = [*BEFORE, *odd, *lap(5, 26.5, 25.0), (0, 6, .0002, 25.0, False)]
    # lap 4 (0.5 l) is whole unless the unknown value stood at its line
    expected = [2.0, .5, 1.5] if at == 2 else [2.0, 1.5]
    assert log(tmp_path, ticks)[0] == pytest.approx(expected)


class Screen:
    """Takes the place of the terminal: keeps the pit window of every refresh."""
    console = None

    def __init__(self, *args, **kwargs):
        self.seen = []

    def render(self, pit_data=None, **rest):
        self.seen.append(pit_data)

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return False

    def update(self, *args, **kwargs):
        pass

    start = stop = ensure_running = update_data = update_sectors = update

    def get_timing_data(self):
        return {}

    get_weather = get_session_info = get_timing_data


class Drive(Connection):
    """Hands the main loop one tick per round and then ends the program."""

    def drain_ticks(self):
        if self.pending:
            return [self.pending.pop(0)]
        if self.ended:
            return []
        self.ended = True
        raise KeyboardInterrupt

    def connect(self):
        self.ended = False

    start_reader = check_connection = refresh_session_data = shutdown = lambda self: None


def terminal(monkeypatch, tmp_path, ticks):
    """The pit window the terminal version shows after each tick."""
    sim = FakeSim({**CHANNELS, 'FuelUsePerHour': ('f', 1)})
    ring, conn, screen = BufferRing(sim.memory), Drive(), Screen()
    for n, (session, number, pct, fuel, pit) in enumerate(ticks, 1):
        sim.publish(n, sim.pack({
            'SessionTime': n / 60, 'SessionTick': n, 'SessionNum': session,
            'IsOnTrack': True, 'OnPitRoad': pit, 'FuelLevel': fuel,
            'FuelUsePerHour': 90.0, 'LapLastLapTime': 60.0,
            'CarIdxLap': [number] * CARS, 'CarIdxLapDistPct': [pct] * CARS}))
        conn.pending += ring.read_new()
    for name, value in {
            'IRacingConnection': lambda: conn, 'Renderer': lambda: screen, 'Live': Screen,
            'MapWindow': Screen, 'TimingMonitor': Screen, 'SessionMonitor': Screen,
            'get_track_key': lambda info: None, 'RACE_LOGS_DIR': str(tmp_path),
            'TICK_RATE': 0, 'DISPLAY_RATE': 0,
            'generate_session_summary': lambda *a, **k: '',
            'generate_lap_analysis': lambda *a: ''}.items():
        monkeypatch.setattr(main, name, value)
    main.main()
    shown = screen.seen[1:]  # the first call only opens the screen
    assert len(shown) == len(ticks)
    return shown


def test_terminal_shows_the_whole_laps_of_this_session(monkeypatch, tmp_path):
    shown = terminal(monkeypatch, tmp_path, PRACTICE + RACE)
    end_of_practice = shown[len(PRACTICE) - 1]
    assert end_of_practice['source'] == 'history'
    assert end_of_practice['fuel_per_lap'] == pytest.approx(2.0, abs=1e-4)
    # 90 kg/h at 0.75 kg/l are 120 l/h, that is 2.0 l in a lap of 60 s
    first_line = shown[len(PRACTICE + GRID)]
    assert (first_line['source'], first_line['fuel_per_lap']) == ('rate', pytest.approx(2.0))
    after_one = shown[len(PRACTICE + GRID) + 5]
    assert after_one['fuel_per_lap'] == pytest.approx(1.5, abs=1e-4)
    # (1.5 + 1.6) / 2 = 1.55 l; 25.4 / 1.55 = 16.387 laps
    assert shown[-1]['source'] == 'history'
    assert shown[-1]['fuel_per_lap'] == pytest.approx(1.55, abs=1e-4)
    assert shown[-1]['laps_remaining'] == pytest.approx(16.387, abs=1e-2)


def test_terminal_without_a_whole_lap_uses_the_rate(monkeypatch, tmp_path):
    ticks = [(0, 0, .05, 30.0, True), (0, 0, .9998, 29.1, False), (0, 1, .0002, 29.0, False),
             (0, 1, .5, 28.0, True)]
    last = terminal(monkeypatch, tmp_path, ticks)[-1]
    assert last['source'] == 'rate'
    assert last['fuel_per_lap'] == pytest.approx(2.0)
    assert last['laps_remaining'] == pytest.approx(14.0)
