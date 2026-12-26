"""The canvas that builds and draws its chart in helpings: the same picture as in one go, and nothing in between."""
import os

import numpy as np
import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from matplotlib.backend_bases import MouseEvent
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtWidgets import QApplication

from gui.analyze_tab import progress_chart
from gui.chart_style import Canvas, Toolbar
from gui.lap_plot_widget import LapPlotWidget
from telemetry import drive, theme
from telemetry.mini_sectors import sector_chart
from telemetry.variance_analysis import cluster_events_across_laps, variance_chart
from tests.test_catalogue_import import wait
from tests.test_lap_plot_zoom import _write_session

app = QApplication.instance() or QApplication([])


@pytest.fixture
def canvas():
    canvas = Canvas(Figure())
    canvas.resize(700, 500)
    yield canvas
    canvas.close()
    canvas.deleteLater()


def driven(folder, *times):
    _write_session(folder, times)
    return drive.own(folder)


def chart(figure, built=None):
    """A chart in four parts; built counts them."""
    built = [] if built is None else built
    theme.empty(figure)
    ax = theme.axes(figure.add_subplot())
    for part in range(4):
        built.append(part)
        ax.plot([0, 1], [part, 0])
        yield


def pixels(canvas):
    return np.array(canvas.buffer_rgba())


def all_at_once(canvas):
    """The picture matplotlib itself draws of it."""
    FigureCanvasAgg.draw(canvas)
    return pixels(canvas)


@pytest.mark.parametrize('size', [(900, 600), (1500, 420)])
def test_the_pictures_are_those_matplotlib_draws(canvas, tmp_path, size):
    laps = driven(tmp_path, 95., 90., 88., 92., 91.)
    spread = [cluster_events_across_laps({n: [a + b * n for a, b in corners] for n in range(5)}) for corners in (
        [(.2, .001), (.6, .002)], [], [(.25, -.002)])]
    canvas.resize(*size)
    canvas.show()
    app.processEvents()
    for build in (lambda figure: sector_chart(figure, laps.sectors, laps.times, laps.fastest, laps.possible,
                                              laps.donors, laps.labels),
                  lambda figure: variance_chart(figure, *spread), lambda figure: progress_chart(figure, laps)):
        canvas.build(build(canvas.figure))
        canvas.draw()
        # On a figure of its own: every time matplotlib draws one it moves the axes a little.
        plain = FigureCanvasAgg(Figure(canvas.figure.get_size_inches()))
        for _ in build(plain.figure):
            pass
        plain.draw()
        assert len(np.unique(pixels(canvas))) > 50
        np.testing.assert_array_equal(pixels(canvas), pixels(plain))


def test_the_curves_are_those_matplotlib_draws(tmp_path):
    view = LapPlotWidget()
    view.resize(1000, 700)
    view.show_drive(driven(tmp_path, 95., 90., 88., 92., 91.))
    for change in (lambda: None, lambda: view.set_x_range(18, 27), lambda: view.set_lap_visible(2, False)):
        change()
        view.canvas.draw()
        np.testing.assert_array_equal(pixels(view.canvas), all_at_once(view.canvas))
    view.show_drive(driven(tmp_path, 90., 88., 92.)._replace(delta=None))  # a legend, and no clock for the best lap
    view.canvas.draw()
    assert view.canvas.figure.axes[0].get_legend() and view.canvas.figure.axes[-1].texts
    np.testing.assert_array_equal(pixels(view.canvas), all_at_once(view.canvas))
    view.deleteLater()


def test_the_old_picture_stays_until_the_new_one_is_complete(canvas):
    canvas.message('Eine Zeile')
    canvas.show()
    wait(lambda: canvas.work is None)
    before, helpings = canvas.picture, 0
    canvas.build(chart(canvas.figure))
    while canvas.work:
        assert canvas.picture is before
        canvas.go_on(0)
        helpings += 1
    assert canvas.picture is not before and helpings > 20
    np.testing.assert_array_equal(pixels(canvas), all_at_once(canvas))


def test_nothing_is_done_for_a_chart_nobody_sees(canvas):
    canvas.show()
    canvas.message('Eine Zeile')
    wait(lambda: canvas.picture is not None)
    canvas.hide()
    built = []
    canvas.build(chart(canvas.figure, built))
    app.processEvents()
    assert built == [] and canvas.picture is None  # nor is the chart before shown any longer
    canvas.show()
    wait(lambda: canvas.picture is not None)
    assert built == [0, 1, 2, 3]


def test_changes_wait_for_the_picture_under_way(canvas):
    canvas.show()
    canvas.build(chart(canvas.figure))
    while not canvas.drawing:
        canvas.go_on(0)
    done, first = [], canvas.work
    for number in 1, 2, 3:
        canvas.change('range', lambda number=number: done.append(number))
        canvas.go_on(0)
    canvas.change('laps', lambda: done.append('laps'))
    while canvas.work is first:
        assert done == []
        canvas.go_on(0)
    wait(lambda: canvas.work is None)
    assert done == [3, 'laps']


def test_in_a_new_size_the_picture_begins_anew_but_not_the_chart(canvas):
    canvas.show()
    built = []
    canvas.build(chart(canvas.figure, built))
    while not canvas.drawing:
        canvas.go_on(0)
    first = canvas.work
    canvas.resize(500, 300)
    app.processEvents()
    assert canvas.work is not first
    wait(lambda: canvas.work is None)
    assert built == [0, 1, 2, 3] and canvas.picture.deviceIndependentSize().toSize() == canvas.size()
    np.testing.assert_array_equal(pixels(canvas), all_at_once(canvas))


def test_a_chart_that_fails_does_not_stop_the_next(canvas):
    canvas.build(1 / part for part in (1, 0))
    with pytest.raises(ZeroDivisionError):
        canvas.draw()
    canvas.build(chart(canvas.figure))
    canvas.draw()
    assert canvas.work is None and len(canvas.figure.axes[0].get_lines()) == 4


def test_the_move_button_ends_where_the_mouse_was_released():
    def moved(canvas):
        toolbar = Toolbar(canvas)
        ax = canvas.figure.add_subplot()
        ax.plot([0, 100], [0, 1])
        canvas.draw()
        toolbar.pan()
        for name, x, buttons in (('button_press_event', 300, None), ('motion_notify_event', 250, {1}),
                                 ('motion_notify_event', 200, {1}), ('button_release_event', 200, None)):
            canvas.callbacks.process(name, MouseEvent(name, canvas, x, 200, button=None if buttons else 1, buttons=buttons))
        canvas.draw()
        toolbar.home()
        home = ax.get_xlim()
        toolbar.forward()
        canvas.close()
        return *ax.get_xlim(), *home

    assert moved(Canvas(Figure())) == moved(FigureCanvasQTAgg(Figure()))


def test_saving_does_not_disturb_the_picture_under_way(canvas, tmp_path):
    canvas.show()
    canvas.build(chart(canvas.figure))
    while not canvas.drawing:
        canvas.go_on(0)
    canvas.go_on(0)
    canvas.figure.savefig(tmp_path / 'chart.png')
    wait(lambda: canvas.work is None)
    np.testing.assert_array_equal(pixels(canvas), all_at_once(canvas))
