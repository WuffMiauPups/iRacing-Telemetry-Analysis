"""Numbers, places and mean speeds of the laps: from the ticks of a drive to the
lap list, the session summary, the position graph and the log browser."""
import csv
import json
import re
from datetime import datetime
from types import SimpleNamespace

import pytest

from gui.log_browser_model import _count_laps
from telemetry import data_logger, session_summary
from telemetry.lap_data import drop_fragments, filter_laps, load_with_metadata
from tests.test_timing_math import FakeConn

HZ = 10
LENGTH = 1000.0  # metres
ME = 2           # of four cars
GREEN, CHECKERED = 0x80000004, 0x1
BEGAN = datetime(2026, 1, 2, 23, 50).timestamp()


class Sim:
    """Collects the ticks of a drive. As in the real one the time of a lap comes
    2 s after the line and its place 4 s after it, with another one in between;
    until then both are still those of the lap before."""

    def __init__(self, kind='Race', grid=None, number=0, clock=50.0):
        self.ticks, self.now = [], BEGAN + 60
        self.anew = False  # whether the car is put into its box
        self.lap_time, self.place = -1.0, 0
        self.session(kind, grid, number, clock)

    def session(self, kind, grid=None, number=0, clock=50.0):
        """Another session, or the same one started again: the clock goes back."""
        self.clock, self.due = clock, None
        self.lap_time, self.place = -1.0, 0
        kinds = ['Practice'] * number + [kind]
        self.common = {
            'SessionNum': number,
            'SessionInfo': {'Sessions': [{'SessionNum': i, 'SessionType': k}
                                         for i, k in enumerate(kinds)]},
            'QualifyResultsInfo': grid and {'Results': [
                {'Position': i, 'CarIdx': car} for i, car in enumerate(grid)]}}
        self.run(-1, -1, -1, 1 / HZ)  # the car is put into the world

    def run(self, lap, start=0.0, end=1.0, seconds=20.0, time=None, place=0,
            stop=0.0, gears=(4,), pit=(0, 0), flag=(0, 0, 0)):
        """`seconds` with the lap counter at `lap`, `stop` of them standing in the
        middle. `time` and `place` are those of the lap when it ends here. The car
        is on pit road between two shares of the lap, and so is the flag shown."""
        n, still = round(seconds * HZ), round(stop * HZ)
        for i in range(n):
            moved = min(i, (n - still) // 2) + max(i - (n + still) // 2, 0)
            pct = start + (end - start) * (moved + .5) / (n - still)
            standing = (n - still) // 2 <= i < (n + still) // 2 or start == end
            if self.due and i == 2 * HZ:
                self.lap_time = self.due[0] or -1.0
                self.place = self.place and 9
            if self.due and i == 4 * HZ:
                self.place = self.due[1]
            anew, self.anew = self.anew, False
            self.ticks.append({
                **self.common, 'now': self.now, 'SessionTime': self.clock,
                'CarIdxLap': [7, 7, lap, 7], 'CarIdxLapDistPct': [.5, .5, pct, .5],
                'CarIdxPosition': [0, 0, self.place, 0],
                'CarIdxLastLapTime': [55.5, 55.5, self.lap_time, 55.5],
                'LapDist': pct * LENGTH, 'OnPitRoad': anew or pit[0] <= pct < pit[1],
                # the line the car takes is longer than the track
                'Speed': 0 if standing or anew else 1.03 * (end - start) * LENGTH * HZ / (n - still),
                'Gear': gears[i * len(gears) // n],
                'SessionFlags': flag[0] if flag[1] <= pct < flag[2] else 0})
            self.now += 1 / HZ
            self.clock += 1 / HZ
        self.due = (time, place)
        return self

    def lose(self, seconds):
        """The app misses the ticks of that time."""
        self.now += seconds
        self.clock += seconds
        return self

    def pause(self, seconds):
        """The driver leaves the car, and no tick is recorded."""
        self.anew = True
        return self.lose(seconds)


@pytest.fixture
def figure(monkeypatch):
    """The drawn position graph: (laps, places, texts)."""
    monkeypatch.setattr(session_summary.plt, 'close', lambda figure: None)

    def drawn():
        axes = session_summary.plt.gcf().axes[0]
        return [*map(list, axes.lines[0].get_data()), [t.get_text() for t in axes.texts]]
    yield drawn
    monkeypatch.undo()
    session_summary.plt.close('all')


@pytest.fixture
def record(tmp_path, monkeypatch):
    """Records the ticks of a drive and writes the summary of it."""
    def run(ticks, kind='Race'):
        monkeypatch.setattr(data_logger, 'time', SimpleNamespace(time=lambda: BEGAN))
        logger = data_logger.DataLogger(tmp_path)
        for tick in ticks:
            logger.log_tick(FakeConn(tick), ME, now=tick['now'])
        logger.flush_pending_lap()
        rows = logger.get_lap_data()
        logger.close()
        session_summary.generate_session_summary(tmp_path, rows, 'Ring', kind)
        return rows, Text(tmp_path)
    return run


class Text:
    """The session summary, read back."""

    def __init__(self, folder):
        self.folder = folder
        self.text = (folder / 'session_summary.txt').read_text(encoding='utf-8')

    def __getitem__(self, name):
        return re.search(rf'^  {name}: +(.*)$', self.text, re.M)[1]

    def block(self, name):
        """Heading and lines of one part."""
        heading, body = re.search(rf'^  ({name}[^\n]*)\n-+\n(.*?)\n\n(?=[-=])', self.text,
                                  re.M | re.S).groups()
        return heading, body.split('\n')

    def laps(self):
        """The table at the end: (lap, time, place, mean speed, gear shifts)."""
        cells = [line.split() for line in self.block('RUNDENDETAILS')[1][2:]]
        return [(int(c[0]), c[1], c[2], float(c[3]), int(c[-1])) for c in cells]

    def times(self):
        return [self[name] for name in ('Beste Runde', 'Schlechteste', 'Durchschnitt')]

    def moves(self):
        return [self[name] for name in ('Startposition', 'Endposition', 'Veraenderung',
                                        'Plaetze gewonnen', 'Plaetze verloren', 'Netto')]


def column(rows, name):
    return [row[name] for row in rows]


def race(sim, first_place=4):
    """Six laps. In the pace lap the counter goes up to 1 at the line and back
    after 5 s; it goes back too behind the line that is crossed after the finish."""
    sim.run(0, .6, 1, 10).run(1, 0, .25, 5).run(0, .25, 1, 15, place=first_place, gears=(2,))
    sim.run(1, seconds=20.0, place=3, flag=(GREEN, 0, .1), gears=(2, 0, 3, 0, 4))
    sim.run(2, seconds=20.5, time=20.5, place=4, gears=(4, 0, 3, 0, 4, 0, 5, 0))
    sim.run(3, seconds=21.0, time=21.0, place=4, pit=(.9, 1), gears=(0, 4))
    sim.run(4, seconds=31.0, time=31.0, place=8, pit=(0, .6), stop=10, gears=(0, 1, 0, 4))
    sim.run(5, seconds=20.1, time=20.1, place=7)
    sim.run(6, seconds=20.2, time=20.2, place=6, flag=(CHECKERED, .9, 1))
    after = dict(place=6, pit=(.8, 1), flag=(CHECKERED, 0, 1))
    return sim.run(7, seconds=24.0, **after).run(8, 0, .1, 5, **after).run(7, .1, .2, 5, **after)


GRID = [3, 0, 1, None, ME]  # fifth on the grid
RACE = race(Sim(grid=GRID, number=1)).ticks


def test_race_laps_carry_the_number_of_the_sim(record, figure):
    rows, text = record(RACE)
    # a row for every change of the counter, but only the laps of the race count
    assert column(rows, 'Lap') == ['-1', '0', '1', '0', '1', '2', '3', '4', '5', '6', '7', '8']
    assert column(rows, 'LapsDone') == ['0'] * 4 + ['1', '2', '3', '4', '5', '6', '6', '6']
    assert [lap[0] for lap in text.laps()] == [1, 2, 3, 4, 5, 6]
    assert figure()[0] == [0, 1, 2, 3, 4, 5, 6]
    assert text['Runden'] == '6' and _count_laps(text.folder) == 6


def test_every_tick_has_the_counter_of_the_sim_beside_the_running_number(record):
    _, text = record(RACE)
    with (text.folder / 'telemetry_detailed.csv').open(encoding='utf-8') as f:
        ticks = list(csv.DictReader(f))
    assert column(ticks, 'SimLap') == [str(tick['CarIdxLap'][ME]) for tick in RACE]
    assert sorted({int(n) for n in column(ticks, 'Lap')}) == list(range(13))


def test_places_belong_to_the_lap_they_were_reached_in(record, figure):
    rows, text = record(RACE)
    assert column(rows, 'Position')[4:10] == ['3', '4', '4', '8', '7', '6']
    assert column(rows, 'PositionChange') == ['0'] * 4 + ['2', '-1', '0', '-4', '1', '1', '0', '0']
    assert [lap[2] for lap in text.laps()] == ['P3', 'P4', 'P4', 'P8', 'P7', 'P6']
    assert text.moves() == ['P5', 'P6', '1 Plaetze verloren', '4', '5', '-1']
    assert figure()[1:] == [[5, 3, 4, 4, 8, 7, 6], ['P3', 'Start P5', 'Ziel P6']]


@pytest.mark.parametrize('grid', [None, [3, 0, 1]])  # nothing known, or not of this car
def test_without_a_grid_the_first_place_of_the_sim_is_the_start(record, grid):
    # in practice the car was tenth, which is no place in the race
    sim = Sim('Practice').run(0, .1, 1).run(1, time=20.0, place=10).run(2, 0, .5, 10)
    sim.session('Race', grid, 1)
    _, text = record(race(sim).ticks)
    assert text.moves() == ['P4', 'P6', '2 Plaetze verloren', '3', '5', '-2']


@pytest.mark.parametrize('seconds, time', [(1, ''), (3, '20.2')])
def test_place_not_yet_known_when_the_recording_ends(record, figure, seconds, time):
    line = next(i for i, tick in enumerate(RACE) if tick['CarIdxLap'][ME] == 7)
    rows, text = record(RACE[:line + seconds * HZ])
    # the sim still shows the seventh place of lap 5, or one in between
    assert (rows[-1]['Lap'], rows[-1]['LapTime'], rows[-1]['Position']) == ('6', time, '')
    assert text.laps()[-1][2] == '--' and text['Runden'] == '6'
    assert text.moves() == ['P5', 'P7 (nach Runde 5)', '2 Plaetze verloren', '3', '5', '-2']
    assert figure()[1:] == [[5, 3, 4, 4, 8, 7], ['P3', 'Start P5']]


def test_place_after_a_pause_may_be_that_of_a_later_lap(record):
    sim = race(Sim(grid=GRID, number=1))
    line = next(i for i, tick in enumerate(sim.ticks) if tick['CarIdxLap'][ME] == 7)
    sim.ticks = sim.ticks[:line + HZ]  # out of the car 1 s after the finish
    sim.place = 2
    rows, _ = record(sim.pause(90).run(7, .1, .3, 6).ticks)
    assert rows[-1]['Position'] == ''


def test_recording_that_begins_in_the_race(record, figure):
    middle = next(i for i, tick in enumerate(RACE) if tick['CarIdxLap'][ME] == 3) + 100
    rows, text = record(RACE[middle:])
    assert column(rows, 'Lap') == ['3', '4', '5', '6', '7', '8']
    assert text['Runden'] == '4' and _count_laps(text.folder) == 4
    assert text.moves() == ['P5', 'P6', '1 Plaetze verloren', '3', '4', '-1']
    assert figure()[:2] == [[0, 3, 4, 5, 6], [5, 4, 8, 7, 6]]
    # its first lap is not seen from the line on, but the sim times it
    assert text.laps()[0][3] == pytest.approx(LENGTH / 21.0 * 3.6, abs=.05)


def test_race_started_again_counts_from_the_start(record, figure):
    sim = race(Sim(grid=GRID, number=1))
    sim.session('Race', [0, ME, 1, 3], 1, clock=20.0)
    sim.run(0, .6, 1, 10, place=2).run(1, place=1, flag=(GREEN, 0, .1))
    sim.run(2, time=20.0, place=3, flag=(CHECKERED, .9, 1)).run(3, 0, .5, 10)
    _, text = record(sim.ticks)
    assert [lap[0] for lap in text.laps()] == [1, 2]
    assert text['Runden'] == '2' and _count_laps(text.folder) == 2
    assert text.moves() == ['P2', 'P3', '1 Plaetze verloren', '1', '2', '-1']
    assert figure()[:2] == [[0, 1, 2], [2, 1, 3]]


def test_shift_through_neutral_is_one_shift(record):
    rows, text = record(RACE)
    # 2-3-4, 4-3-4-5, over the line 5-4 with the next lap, 4-1-4
    assert column(rows, 'GearShifts')[4:9] == ['2', '3', '1', '2', '0']
    assert [lap[4] for lap in text.laps()] == [2, 3, 1, 2, 0, 0]


def test_mean_speed_is_the_track_over_the_lap_time(record):
    rows, text = record(RACE)
    seconds = [20.0, 20.5, 21.0, 31.0, 20.1, 20.2]  # lap 1 has no official time
    speeds = [float(v) for v in column(rows, 'AvgSpeed_kmh')]
    assert speeds[4:10] == pytest.approx([LENGTH / s * 3.6 for s in seconds], abs=.001)
    # other rows: the mean of the ticks, also of those standing
    assert speeds[1] == pytest.approx(1.03 * 400 / 10 * 3.6, abs=.001)
    # of the whole race that of laps 2 and 5, as a distance over a time
    assert text.block('GESCHWINDIGKEIT')[1][0].split()[1] == f'{2 * LENGTH / 40.6 * 3.6:.1f}'


def test_a_stop_in_a_lap_that_does_not_count_slows_its_mean_down(record):
    rows, _ = record(Sim('Practice').run(0, .1, 1, 40, stop=20).run(1, 0, .5, 10).ticks, 'Practice')
    assert float(rows[1]['AvgSpeed_kmh']) == pytest.approx(1.03 * 900 / 40 * 3.6, abs=.001)


def test_lap_times_only_of_the_laps_the_analysis_keeps(record):
    _, text = record(RACE)
    assert text.times() == ['0:20.100 (Runde 5)', '0:20.500 (Runde 2)', '0:20.300']
    assert text.block('RUNDENZEITEN')[0] == 'RUNDENZEITEN (ohne Start-, Box- und Zielrunde)'
    laps, meta, bounds = load_with_metadata(text.folder / 'telemetry_detailed.csv')
    kept = filter_laps(drop_fragments(laps, meta), meta, bounds, 'Race')[0]
    assert sorted(kept) == [5, 8]  # running numbers of the rows of laps 2 and 5


def test_type_of_the_session_as_the_analysis_takes_it(record, tmp_path):
    # joined after the start lights: only the type tells that lap 6 is the finish
    (tmp_path / 'session_meta.json').write_text('{"session_type": "Race"}')
    late = next(i for i, tick in enumerate(RACE) if tick['CarIdxLap'][ME] == 3)
    _, text = record(RACE[late:], 'Practice')
    assert text.times()[:2] == ['0:20.100 (Runde 5)'] * 2


def practice(places=(6, 2, 2, 2, 2)):
    """Lap 3 has no valid time. In lap 4 the driver is put back into the pits."""
    sim = Sim('Practice').run(0, .05, 1, 19, pit=(0, .1))
    sim.run(1, time=20.0, place=places[0]).run(2, seconds=19.5, time=19.5, place=places[1])
    sim.run(3, seconds=21.0, place=places[2]).run(4, 0, .5, 10).pause(30)
    sim.run(4, .05, 1, 19, pit=(0, .1), place=places[3])
    return sim.run(5, seconds=20.2, time=20.2, place=places[4]).run(6, 0, .5, 10).ticks


def test_practice_counts_the_laps_from_line_to_line(record):
    rows, text = record(practice(), 'Practice')
    assert column(rows, 'Lap') == ['-1', '0', '1', '2', '3', '4', '5']
    assert column(rows, 'LapsDone') == ['0', '0', '1', '2', '3', '3', '4']
    assert text['Runden'] == '4' and _count_laps(text.folder) == 4
    assert text.times() == ['0:19.500 (Runde 2)', '0:20.200 (Runde 5)', '0:19.900']
    assert 'erste Runde der Aufzeichnung' in text.block('RUNDENZEITEN')[0]
    assert text.laps()[2][1:4] == ('---', 'P2', 171.4)  # 1000 m in 21 s


def test_lap_with_lost_ticks_counts(record):
    sim = Sim('Practice').run(0, .05, 1, 19).run(1, 0, .4, 8).lose(3).run(1, .55, .95, 8, time=20.0)
    sim.lose(3).run(2, .1, .5, 8, pit=(0, .2)).lose(3)  # goes on in the pits
    sim.run(2, .49, 1, 10, time=21.0).run(3, 0, .5, 10)  # had rolled back a bit
    rows, text = record([{**tick, 'FuelLevel': 50 - tick['SessionTime'] / 10} for tick in sim.ticks], 'Practice')
    assert column(rows, 'LapsDone') == ['0', '0', '1', '2'] and text['Runden'] == '2'
    # what was burned meanwhile is not known to be burned
    assert [float(row['FuelUsed']) for row in rows[2:]] == pytest.approx([1.6, 1.8], abs=.03)


@pytest.mark.parametrize('end, seconds, place, pit', [
    (.5, 20, .99, 1),   # stands in its box, as far as it could have come
    (.5, 3, .99, 0),    # farther than it could have come
    (.1, 12, .7, 0),    # more than half a lap is missing
    (.5, 20, .3, 0),    # farther back
    (.005, 20, 0, 0)])  # the sim has not placed it yet
def test_car_put_on_the_track_anew_did_not_drive_there(record, end, seconds, place, pit):
    sim = Sim('Practice').run(0, .05, 1, 19).run(1, time=20.0).run(2, 0, end, 10).lose(seconds)
    sim.run(2, place, place, 3, pit=(0, pit)).run(2, .99, 1, 1).run(3, time=20.0).run(4, 0, .5, 10)
    rows, _ = record(sim.ticks, 'Practice')
    assert column(rows, 'LapsDone') == ['0', '0', '1', '1', '2']


def test_time_shown_to_a_driver_who_is_back_is_not_that_of_his_last_lap(record):
    sim = Sim('Practice').run(0, .1, 1).run(1, time=20.0).run(2, 0, .5, 10)
    sim.session('Practice', clock=20.0)  # one tick without a time
    sim.lap_time = 19.0
    rows, _ = record(sim.run(2, .1, .2, 10).ticks, 'Practice')
    assert [(row['Lap'], row['LapTime']) for row in rows[2:4]] == [('1', '20.0'), ('2', '')]


def test_lap_begun_in_the_pits_is_not_a_whole_one(record):
    # put back there from the end of lap 1, behind the line, with the counter up
    sim = Sim('Practice').run(0, .05, 1, 19).run(1, 0, .9, 18).pause(30)
    sim.run(2, .05, 1, 19).run(3, time=20.0).run(4, 0, .5, 10)
    rows, text = record(sim.ticks, 'Practice')
    assert column(rows, 'LapsDone') == ['0', '0', '0', '0', '1']
    assert [lap[0] for lap in text.laps()] == [3]


def test_place_by_best_lap_time_is_no_overtaking(record, figure):
    rows, text = record(practice(), 'Practice')
    assert column(rows, 'Position') == ['', '', '6', '2', '2', '2', '2']
    assert text.moves() == ['--', 'P2', '--', '0', '0', '+0']
    assert figure() == [[1, 2, 3, 5], [6, 2, 2, 2], ['P2', 'Ziel P2']]


def test_laps_without_any_place_still_count(record):
    _, text = record(practice(places=(0,) * 5), 'Lone Qualify')
    assert [lap[::2] for lap in text.laps()] == [(1, '--', 0), (2, '--', 0), (3, '--', 0), (5, '--', 0)]
    assert text.moves() == ['--', '--', '--', '0', '0', '+0'] and text['Runden'] == '4'


def test_race_after_practice_in_one_recording(record):
    sim = Sim('Practice')
    sim.ticks = practice()
    sim.now, sim.clock = sim.ticks[-1]['now'] + 60, 0
    sim.session('Race', GRID, 1, clock=10.0)
    _, text = record(race(sim).ticks)
    assert [lap[0] for lap in text.laps()] == [1, 2, 3, 4, 5, 6]
    assert text['Runden'] == '6' and _count_laps(text.folder) == 6
    assert text.moves()[0] == 'P5' and text.times()[1] == '0:20.500 (Runde 2)'


def test_no_lap_to_tell_the_times_of(record):
    rows, text = record(Sim('Practice').run(0, .1, 1).run(1, 0, .5, 10).ticks, 'Practice')
    assert len(rows) == 2 and text['Runden'] == '0' and _count_laps(text.folder) == 0
    assert text.block('RUNDENZEITEN')[1] == ['  Keine solche Runde mit gültiger Zeit.']
    assert 'Durchschnitt' not in text.text


def test_date_is_the_begin_of_the_recording(record, figure):
    _, text = record(RACE)
    assert text['Datum'] == '02.01.2026 23:50'
    title = session_summary.plt.gcf().axes[0].get_title(loc='left')
    assert title.endswith('02.01.2026')


@pytest.mark.parametrize('ticks, kind', [(RACE, 'Race'), (practice(), 'Practice')])
def test_summary_from_rows_sent_as_json(record, figure, ticks, kind):
    """It is made by another process, from the rows and the files alone."""
    rows, text = record(ticks, kind)
    graph = figure()
    again = json.loads(json.dumps(rows))
    assert again == rows
    session_summary.generate_session_summary(text.folder, again, 'Ring', kind)
    assert Text(text.folder).text == text.text and figure() == graph


@pytest.mark.parametrize('content, laps', [
    ('Lap,LapTime,GearShifts\n1,,4\n2,90.1,68\n3,90.2,68\n', 3),  # no LapsDone: every row
    ('Lap,LapTime,GearShifts\n', 0),
    ('Lap,LapTime,LapsDone\n', 0),
    ('Lap,LapTime,LapsDone\n-1,,0\n0,,0\n1,90.1,1\n2,,1\n', 1)])
def test_log_browser_reads_old_and_new_lap_lists(tmp_path, content, laps):
    (tmp_path / 'lap_summary.csv').write_text(content, encoding='utf-8')
    assert _count_laps(tmp_path) == laps
    assert _count_laps(tmp_path / 'none') is None
