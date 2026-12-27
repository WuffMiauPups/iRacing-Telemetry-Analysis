"""The page Vergleich with made-up drives: who reads them, what stands there meanwhile, and what comes of it."""
import os
import subprocess
import sys

import numpy as np
import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from matplotlib.colors import to_hex
from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QApplication

from gui.compare_plot_widget import CHOOSE
from gui.compare_tab import NOT_CHOSEN, CompareTab
from gui.drive_reader import LOADING
from telemetry import session_compare, theme
from tests.test_canvas import all_at_once, pixels
from tests.test_catalogue_import import priority, wait
from tests.test_lap_plot_zoom import _write_session
from tests.test_report_panel import quiet

app = QApplication.instance() or QApplication([])
# The first lap of a practice does not count.
FAST, SLOW = '2026-01-02_10-00_Track_Practice', '2026-01-03_10-00_Track_Practice'
OUT_LAP, ELSEWHERE = '2026-01-04_10-00_Track_Practice', '2026-01-05_10-00_Other_Practice'


@pytest.fixture
def page(tmp_path, quiet):
    for name, times in (FAST, (95., 90., 88., 92.)), (SLOW, (95., 91., 90.)), (OUT_LAP, (95.,)), (ELSEWHERE, (95., 91.)):
        (tmp_path / name).mkdir()
        _write_session(tmp_path / name, times)
    page = CompareTab(str(tmp_path))
    page.resize(1400, 850)
    page.show()
    yield page
    page.close()
    page.shutdown()
    page.deleteLater()


def load(page, a=None, b=None):
    for side, name in ('A', a), ('B', b):
        if name:
            page._load_side(side, os.path.join(page._race_logs_dir, name))


def done(page):
    wait(lambda: not page.findChildren(QProcess))
    page.plot_widget.canvas.draw()


def told(page):
    """What stands in the chart while there are no laps in it."""
    return [text.get_text() for text in page.plot_widget.figure.texts]


def laps(side):
    return [side.lap.itemText(i).split('   ')[0] for i in range(side.lap.count())]


def test_two_drives_side_by_side(page):
    a, b = page.side_a, page.side_b
    assert a.about.text() == b.about.text() == NOT_CHOSEN and told(page) == [*CHOOSE]
    load(page, FAST, SLOW)
    assert a.about.text() == b.about.text() == LOADING and told(page) == [LOADING]
    done(page)
    assert (a.name.text(), a.about.text()) == ('Track', 'Training') and told(page) == []
    assert (laps(a), laps(b)) == (['R1', 'R2', 'R3'], ['R1', 'R2'])
    assert (a.lap.currentIndex(), b.lap.currentIndex()) == (1, 1)  # the best ones
    assert (a.time.text(), b.time.text()) == ('1:28,000', '1:30,000')
    assert page.summary_label.text() == 'B ist 2,000 s langsamer als A'
    table = page.table_model
    assert table.rowCount() == 25 and [table.item(0, i).text() for i in range(5)] == [
        'Runde', '88,000', '90,000', '+2,000', 'A']
    *channels, delta = page.plot_widget.figure.axes
    assert [[line.get_label() for line in ax.get_lines()] for ax in channels] == [['A · R2', 'B · R2']] * 6
    places, seconds = delta.get_lines()[-1].get_data()
    assert (places[1000], places[2000]) == (50, 100) and seconds[[1000, 2000]] == pytest.approx([1, 2], abs=.01)
    # B loses time all the way.
    assert [to_hex(area.get_facecolor()[0]) for area in delta.collections if area.get_paths()] == [to_hex(theme.LOSS)]


def test_another_lap(page):
    load(page, FAST, SLOW)
    done(page)
    page.side_a.lap.setCurrentIndex(2)
    page.plot_widget.canvas.draw()
    assert page.side_a.time.text() == '1:32,000' and page.table_model.item(0, 3).text() == '-2,000'
    assert page.summary_label.text() == 'B ist 2,000 s schneller als A'
    assert [line.get_label() for line in page.plot_widget.figure.axes[0].get_lines()] == ['A · R3', 'B · R2']


def test_only_the_drive_chosen_last_counts(page):
    load(page, FAST, SLOW)
    load(page, a=ELSEWHERE)
    load(page, a=OUT_LAP)
    load(page, a=SLOW)
    done(page)
    assert laps(page.side_a) == laps(page.side_b) == ['R1', 'R2']  # B was not disturbed
    assert page.summary_label.text() == 'Beide Runden sind gleich schnell'


def test_nothing_is_left_of_the_drive_before(page):
    load(page, FAST, SLOW)
    done(page)
    load(page, a=ELSEWHERE)
    assert (page.side_a.name.text(), page.side_a.time.text(), laps(page.side_a)) == ('Fahrt A', '—', [])
    assert told(page) == [LOADING] and page.table_model.rowCount() == 0 and page.summary_label.text() == ''
    assert page.side_b.time.text() == '1:30,000'


def test_the_window_neither_reads_nor_computes(page, monkeypatch):
    for name in 'load_compare_session', 'load_session', 'resample_lap', 'position_times', 'compute_lap_sectors':
        monkeypatch.setattr(session_compare, name, None)
    load(page, FAST, SLOW)
    done(page)
    assert page.summary_label.text() == 'B ist 2,000 s langsamer als A'


def test_what_cannot_be_compared_gives_a_reason(page):
    load(page, FAST, ELSEWHERE)
    done(page)
    assert told(page) == [page.summary_label.text()] == ['Verschiedene Strecken: Track vs Other']
    load(page, b=OUT_LAP)
    done(page)
    assert told(page) == [page.summary_label.text()] == ['Fahrt B hat keine Runde, die zählt']
    assert page.side_b.name.text() == 'Track' and laps(page.side_b) == []


def test_a_drive_that_cannot_be_read_gives_a_reason(page, monkeypatch):
    load(page, FAST, 'gone')
    done(page)
    assert page.side_b.about.text() == 'Die Fahrt konnte nicht geladen werden: Keine Telemetrie gefunden'
    assert told(page) == [*CHOOSE] and page.side_a.time.text() == '1:28,000'
    monkeypatch.setattr(sys, 'executable', 'missing.exe')
    load(page, b=SLOW)
    assert page.side_b.about.text().startswith('Die Fahrt konnte nicht geladen werden: ')
    done(page)


def test_closing_the_window_ends_the_reading(page):
    load(page, FAST, SLOW)
    processes = [side.reader.process for side in (page.side_a, page.side_b)]
    for process in processes:  # the sim comes first
        assert priority(process.processId()) == subprocess.BELOW_NORMAL_PRIORITY_CLASS
    page.shutdown()
    assert [process.state() for process in processes] == [QProcess.NotRunning] * 2


def test_the_chart_is_the_one_matplotlib_draws(page):
    load(page, FAST, SLOW)
    done(page)
    canvas = page.plot_widget.canvas
    np.testing.assert_array_equal(pixels(canvas), all_at_once(canvas))
    page.side_a.session.clocks[2] = None
    page.side_a.lap.setCurrentIndex(0)
    page.side_a.lap.setCurrentIndex(1)
    canvas.draw()
    assert [text.get_text() for text in canvas.figure.axes[-1].texts] == ['Keine vergleichbaren Zeitdaten']
    np.testing.assert_array_equal(pixels(canvas), all_at_once(canvas))
