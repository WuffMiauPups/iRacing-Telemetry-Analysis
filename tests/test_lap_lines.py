"""Lines, times and numbers of laps in the analysis pictures and in the app.

The recordings here hold what a clean drive does not: laps that end early, that
begin in the pits or that the sim does not score, and sessions in a row.
"""
import csv
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from matplotlib.figure import Figure

from telemetry.drive import own, work_out
from telemetry.lap_analysis import _delta_to_best, generate_lap_analysis
from telemetry.lap_data import get_lap_times, get_lap_times_from_ticks, lap_spread, load_with_metadata
from telemetry.mini_sectors import compute_lap_sectors, compute_theoretical_best, lap_time_curve

HZ = 20
RESTART = 1.0  # seconds after the line until the lap clock begins anew


def lap(seconds, begin=0.0, end=1.0, kmh=200.0, scored=True):
    return seconds, begin, end, kmh, scored


def speed(lap, share):
    """The same all the way, but where a lap does not begin or end at the line
    the car stands: it needs a tenth of a lap to get going or to stop."""
    _, begin, end, kmh, _ = lap
    return kmh * min(1, (share - begin) / .1 if begin else 1, (end - share) / .1 if end < 1 else 1)


def record(folder, *sessions, leave_out=(), blank=(), published=2.0):
    """Write what the logger writes for these laps. It notices a new lap one row
    late: the first tick past the line still counts to the old one. `blank`
    names (channel, lap) without values, `published` the seconds after the line
    until the sim shows the lap time."""
    rows, key = [], 0
    for session, laps in enumerate(sessions):
        now, clock, shown, coming = 0.0, 100.0, '', ''
        for number, drive in enumerate(laps, 1):
            seconds, begin, end, _, scored = drive
            before = clock
            for i in range(round((end - begin) * seconds * HZ)):
                since = (i + .5) / HZ
                share = begin + since / seconds
                clock = since if begin == 0 and since >= RESTART else before + since
                shown = coming if since >= published else shown
                rows.append({
                    'SessionNum': session, 'SessionTime': now, 'Lap': max(key - (i == 0), 0),
                    'SimLap': number, 'LapDistPct': share, 'Speed_kmh': speed(drive, share),
                    'Throttle': 1, 'Brake': 0, 'Gear': 5, 'SteeringWheelAngle': 0,
                    'LapCurrentLapTime': clock, 'LastLapTime': shown, 'LapDeltaToBestLap': -share})
                rows[-1].update({channel: '' for channel, k in blank if k == rows[-1]['Lap']})
                now += 1 / HZ
            coming = shown if end < 1 else seconds if scored else ''
            key += 1
    folder.mkdir(exist_ok=True)
    with open(folder / 'telemetry_detailed.csv', 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, [name for name in rows[0] if name not in leave_out], extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    return folder


OUT = lap(90, begin=.6, scored=False)
DRIVE = [OUT, lap(90), lap(92, kmh=190), lap(91, end=.3, kmh=220),
         lap(90, begin=.5, kmh=150, scored=False), lap(93, kmh=210), lap(90, end=.1)]


@pytest.fixture
def pictures(monkeypatch):
    """The analysis pictures by file name, as figures instead of files."""
    drawn = {}
    monkeypatch.setattr(Figure, 'savefig', lambda figure, path, **_: drawn.update({Path(path).name: figure}))
    return drawn


def lap_lines(axes):
    """(name, positions, values) of every lap drawn there, without the gaps."""
    for line in axes.get_lines():
        x, y = np.asarray(line.get_xdata(), float), np.asarray(line.get_ydata(), float)
        if line.get_label().startswith('R'):
            yield line.get_label(), x[np.isfinite(y)], y[np.isfinite(y)]


def test_spread_compares_the_laps_at_the_same_place(tmp_path, pictures):
    generate_lap_analysis(record(tmp_path / 'a_Practice', DRIVE, leave_out=['SimLap']))
    strip = pictures['lap_analysis.png'].axes[1].get_lines()[0]
    for place in (5, 15, 25, 40, 60, 99):
        there = [speed(drive, place / 100) for drive in DRIVE[1:] if drive[1] < place / 100 < drive[2]]
        assert np.interp(place, *strip.get_data()) == pytest.approx(np.std(there), abs=.1), place
    assert np.isfinite(np.interp(np.linspace(.1, 99.9, 1000), *strip.get_data())).all()
    marks = pictures['lap_analysis.png'].axes[1].collections[-1].get_paths()  # the worst 15 % of the track
    assert sum(mark.get_extents().width for mark in marks) == pytest.approx(15, abs=1)


def test_channel_missing_in_a_lap_is_drawn_for_the_others(tmp_path, pictures):
    generate_lap_analysis(record(tmp_path / 'a_Practice', DRIVE, leave_out=['SimLap'],
                                 blank=[('Gear', 2), ('LapCurrentLapTime', 5)]))
    drawn = {axes.get_ylabel().split(' [')[0]: {label.split()[0] for label, _, _ in lap_lines(axes)}
             for axes in pictures['lap_analysis.png'].axes[::2]}
    assert drawn['Gang'] == drawn['Speed'] - {'R2'}
    assert drawn['Delta zu Best'] == drawn['Speed'] - {'R4', 'R5'}  # the clock of R4 did not begin at the line


def test_pictures_show_no_lap_where_it_was_not_driven(tmp_path, pictures):
    generate_lap_analysis(record(tmp_path / 'a_Practice', DRIVE, leave_out=['SimLap']))
    for name in ('lap_analysis.png', 'lap_delta_analysis.png'):
        for label, x, _ in lap_lines(pictures[name].axes[0]):
            _, begin, end, _, _ = DRIVE[int(label[1:].split()[0])]
            assert begin <= x.min() / 100 and x.max() / 100 <= end, (name, label)


def test_delta_to_best_is_the_difference_of_the_lap_times(tmp_path, pictures):
    generate_lap_analysis(record(tmp_path / 'a_Practice', DRIVE, leave_out=['SimLap']))
    axes, = [a for a in pictures['lap_analysis.png'].axes if a.get_ylabel().startswith('Delta zu Best')]
    lines = {label.split()[0]: (x, y) for label, x, y in lap_lines(axes)}
    assert not lines['R1'][1].any()
    for name, behind in ('R1', 0), ('R2', 2), ('R5', 3):
        x, y = lines[name]
        assert (x[0], x[-1], y[0], y[-1]) == pytest.approx((0, 100, 0, behind), abs=.05), name


def test_delta_is_silent_where_the_best_lap_lost_its_ticks():
    whole, late = np.linspace(.0005, .9995, 1800), np.linspace(.1, .9995, 1600)
    places, seconds = _delta_to_best({1: ticks(whole, 90 * whole), 2: ticks(late, 88 * late)}, {1: 90, 2: 88}, 2)[1]
    assert places[0] >= .1 and seconds[-1] == pytest.approx(2)


TWICE = [OUT, lap(90), lap(91)], [OUT, lap(92), lap(89), lap(90, end=.1)]
NUMBERS = ['R1', 'R2', 'R3', 'R1 #2', 'R2 #2', 'R3 #2', 'R4']


@pytest.mark.parametrize('leave_out, names', [((), NUMBERS), (['SimLap'], [f'R{i}' for i in range(7)])])
def test_pictures_show_the_sims_lap_numbers(tmp_path, pictures, leave_out, names):
    generate_lap_analysis(record(tmp_path / 'a_Practice', *TWICE, leave_out=leave_out))
    for name in ('lap_analysis.png', 'lap_delta_analysis.png'):
        shown = {label.split('   ')[0] for label, _, _ in lap_lines(pictures[name].axes[0])}
        assert shown | {names[5]} == set(names[1:]), name  # the best lap is the zero line of the delta
    delta, sectors = pictures['lap_delta_analysis.png'], pictures['mini_sectors.png']
    assert delta._suptitle.get_text().endswith(f' {names[5]}')
    assert f'{names[5]}   beste Runde' in [line.get_label() for line in delta.axes[0].get_lines()]
    assert [row.get_text().split('   ')[0] for row in sectors.axes[0].get_yticklabels()] == names[1:]
    assert [column.get_text() for column in sectors.axes[0].get_xticklabels()] == [f'{i}\n{names[5]}' for i in range(1, 22)]


UNSCORED = [OUT, lap(92, scored=False), lap(91, scored=False), lap(90, end=.2)]


@pytest.mark.parametrize('leave_out', [[], ['SessionTime']])
@pytest.mark.parametrize('sessions, times', [
    ([UNSCORED], {}),                                     # driving on after it
    ([UNSCORED, [lap(90, begin=.6, end=.9)]], {}),        # then a session without a lap
    ([[OUT, lap(90), lap(91, scored=False), lap(90, end=.2)], [OUT, lap(88), lap(90, end=.1)]], {1: 90, 5: 88}),
])
def test_unscored_lap_has_no_time_before_a_new_session_either(tmp_path, sessions, times, leave_out):
    record(tmp_path, *sessions, leave_out=leave_out)
    assert get_lap_times_from_ticks(tmp_path / 'telemetry_detailed.csv') == times


@pytest.mark.parametrize('last', [
    [lap(91, end=.995)],                                  # stopped before the line
    [lap(91, scored=False), lap(90, end=2.5 / 90)],       # declared invalid, then the end
])
def test_unscored_lap_has_no_time_at_the_end_of_the_recording_either(tmp_path, last):
    record(tmp_path, [OUT, lap(90), *last])
    assert get_lap_times_from_ticks(tmp_path / 'telemetry_detailed.csv') == {1: 90}


def test_time_shown_on_the_very_tick_past_the_line_counts(tmp_path):
    record(tmp_path, [OUT, lap(90), lap(91), lap(90, end=.1)], published=0)
    assert get_lap_times_from_ticks(tmp_path / 'telemetry_detailed.csv') == {1: 90, 2: 91}


def test_unscored_lap_gives_no_sector_to_the_theoretical_best(tmp_path):
    record(tmp_path, [OUT, lap(90), lap(85, scored=False), lap(90, end=.1)])
    laps, times = load_with_metadata(tmp_path / 'telemetry_detailed.csv')[0], get_lap_times(tmp_path)
    total, donors = compute_theoretical_best({n: compute_lap_sectors(laps[n], times.get(n)) for n in (1, 2)})
    assert total == pytest.approx(90, abs=.05) and set(donors) == {1}


def test_tick_past_the_line_stays_only_with_a_whole_lap(tmp_path):
    laps, _, _ = load_with_metadata(record(tmp_path, DRIVE) / 'telemetry_detailed.csv')
    assert len(laps[1]) == 90 * HZ and laps[1][0][0] < .001
    assert laps[4][0][0] > .5


def ticks(places, clock):
    return sorted(((p, {'LapCurrentLapTime': t}) for p, t in zip(places, clock)), key=lambda tick: tick[0])


def test_clock_of_a_spin_counts_the_first_time_at_each_place():
    # 40 s forwards, two backwards, then on to the line.
    places = np.concatenate([np.linspace(.0005, .4, 800), np.linspace(.4, .38, 40), np.linspace(.38, .9995, 1200)])
    curve = lap_time_curve(ticks(places, np.arange(1, 2041) / HZ), lap_time=102)
    assert np.interp([0, .2, .39, .5, 1], *curve) == pytest.approx([0, 20, 39, 42 + 60 * .12 / .62, 102], abs=.1)
    assert (np.diff(curve[0]) > 0).all()


def test_clock_that_ran_past_the_lap_time_ends_with_it():
    clock = np.append(np.linspace(.09, 89.9, 1797), [90.1, 90.15, 90.2])
    places, seconds = lap_time_curve(ticks(np.linspace(.001, .9995, 1800), clock), lap_time=90)
    assert (places[-1], seconds[-1]) == (1, 90)


def test_clock_that_begins_anew_late_still_counts_from_the_line():
    # A lap of an oval: the clock of the lap before runs on for a tenth of it.
    places, clock = np.linspace(.001, .999, 340), np.linspace(.017, 16.98, 340)
    curve = lap_time_curve(ticks(places, clock + 17 * (places < .1)), lap_time=17)
    assert np.interp([0, .05, .5, 1], *curve) == pytest.approx([0, .85, 8.5, 17], abs=.05)


@pytest.mark.parametrize('place, clock', [(.03, .05), (.001, 100)])  # begun past the line; clock not begun anew
def test_clock_that_did_not_begin_at_the_line_is_not_counted_from_it(place, clock):
    places, seconds = lap_time_curve(ticks(np.linspace(place, .4, 400), clock + np.arange(400) / HZ))
    assert (places[0], seconds[0]) == (place, clock)


def test_spread_is_right_between_the_ticks_too():
    places = np.r_[.0001, np.linspace(.0004, .9999, 3000)]
    past_the_line = np.where(places < .0002, 80, 200 + 20 * np.sin(9 * places))  # with the speed of the lap's end
    crash = np.where(places < places[1500], 190, 60)                              # and on from the same place
    early = np.linspace(210, 5, 1200)
    wall = places[699] + 1e-6                                                     # stops within millimetres
    laps = [(places, past_the_line), (places[:1200], early),
            (np.insert(places, 1500, places[1500])[:2800], np.insert(crash, 1500, 190)[:2800]),
            (np.insert(places[:900], 700, wall), np.where(np.arange(901) < 700, 190, 20))]
    at = np.concatenate([np.random.default_rng(0).uniform(places[0], places[-1], 20000), np.linspace(.0001, .001, 2000),
                         np.linspace(places[1499], places[1501], 2000), np.linspace(places[1198], places[1200], 2000),
                         np.linspace(places[699], wall, 2000)])
    there = np.array([np.interp(at, *drive, left=np.nan, right=np.nan) for drive in laps])
    own = np.where(np.isfinite(there).sum(axis=0) > 1, np.nanstd(there, axis=0), np.nan)  # a lap alone has none
    np.testing.assert_allclose(np.interp(at, *lap_spread(laps)), own, atol=.1)


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    widgets = pytest.importorskip('PySide6.QtWidgets')
    return widgets.QApplication.instance() or widgets.QApplication([])


def test_lap_view_shows_no_lap_where_it_was_not_driven(app, tmp_path):
    from gui.lap_plot_widget import LapPlotWidget
    view = LapPlotWidget()
    view.show_drive(own(record(tmp_path, DRIVE, leave_out=['SimLap'])))
    view.canvas.draw()
    for axes in view.figure.axes:
        for label, x, _ in lap_lines(axes):
            _, begin, end, _, _ = DRIVE[int(label[1:].split()[0])]
            assert begin - 1e-3 <= x.min() / 100 and x.max() / 100 <= end, (axes.get_ylabel(), label)
    laps, _, _ = load_with_metadata(tmp_path / 'telemetry_detailed.csv')
    names = {n: f'R{n}' for n in laps}
    view.show_drive(work_out(laps, {}, {}, names, None))  # none of them has a time
    view.canvas.draw()
    assert {label.split()[0] for axes in view.figure.axes for label, _, _ in lap_lines(axes)} == {*names.values()}
    view.deleteLater()  # a view that lives on can crash Python at its end


def test_app_shows_the_sims_lap_numbers(app, tmp_path, monkeypatch):
    from gui.analyze_tab import AnalyzeTab
    from gui.compare_tab import CompareTab
    from tests.test_catalogue_import import wait
    folder = record(tmp_path / '2026-01-02_10-00_Track_Practice', *TWICE)
    before = record(tmp_path / '2026-01-01_10-00_Track_Practice', *TWICE, leave_out=['SimLap'])

    def names(count, text):  # of entries like 'R5   1:30.000'
        return [text(i).split('   ')[0] for i in range(count)]

    export = tmp_path / 'sectors.csv'
    monkeypatch.setattr('gui.analyze_tab.QFileDialog', SimpleNamespace(getSaveFileName=lambda *_: (export, '')))
    analysis = AnalyzeTab(tmp_path)
    for session, expected in (folder, NUMBERS), (before, [f'R{i}' for i in range(7)]):
        analysis._load_session(session)
        wait(lambda: analysis.reader.process is None)
        analysis.plot.canvas.draw()
        laps = analysis.lap_list
        assert names(laps.count(), lambda i: laps.item(i).text()) == expected
        named, time = analysis.figures[0]
        assert named.text() == f'Beste Runde, {expected[5]}' and time.text().startswith('1:29')
        lines = {name.split('   ')[0] for axes in analysis.plot.figure.axes for name, _, _ in lap_lines(axes)}
        assert lines == set(expected)
        analysis._on_export_theoretical()
        assert export.read_text(encoding='utf-8').splitlines()[1].split(',')[2] == expected[5]
        analysis.progress_canvas.draw()
        progress, = analysis.progress_canvas.figure.axes
        assert progress.texts[0].get_text().startswith(f'{expected[5]}  1:29')
        axis = progress.xaxis
        shown = dict(zip(axis.get_ticklocs(), (text.get_text() for text in axis.get_ticklabels())))
        assert [shown[i].removesuffix('.0') for i in (2, 5)] == [expected[2][1:], expected[5][1:]]

    compare = CompareTab(tmp_path)
    for left, right, shown in (before, folder, ['A · R5', 'B · R3 #2']), (folder, before, ['A · R3 #2', 'B · R5']):
        compare._load_side('A', left)
        compare._load_side('B', right)
        wait(lambda: compare.side_a.session and compare.side_b.session)
        compare.plot_widget.canvas.draw()
        assert [line.get_label() for line in compare.plot_widget.figure.axes[0].get_lines()][:2] == shown
    assert names(compare.side_a.lap.count(), compare.side_a.lap.itemText) == NUMBERS[1:]
    assert names(compare.side_b.lap.count(), compare.side_b.lap.itemText) == [f'R{i}' for i in range(1, 7)]
    for side, name in (compare.side_a, 'R3 #2'), (compare.side_b, 'R5'):
        assert side.lap.currentText().startswith(f'{name}   1:29') and side.time.text().startswith('1:29')
    analysis.deleteLater()
    compare.deleteLater()
