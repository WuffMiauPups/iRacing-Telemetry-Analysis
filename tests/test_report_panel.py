"""The report on the analysis page with made-up drives: what it says, and what a click on a corner does."""
import os
import subprocess
import sys

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from PySide6.QtCore import QProcess, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from gui.analyze_tab import CHOOSE, LOADING, NO_LAP, AnalyzeTab
from gui.garage_tab import GarageTab
from gui.lap_plot_widget import FULL_LAP_LABEL, HINT_WIDTH, X_FULL, ZONE_LEAD
from gui.report_panel import NO_CORNERS, TOO_FEW, ReportPanel
from telemetry import drive, ibt_analysis, lap_data
from telemetry.race_report import measure, report
from tests.test_catalogue_import import priority, wait
from tests.test_lap_plot_zoom import _write_session
from tests.test_own_times import catalogue, lap, recording
from tests.test_race_report import braked, lifted
from tests.test_race_report import lap as driven

app = QApplication.instance() or QApplication([])


def corner(place):
    """Speed, brake and throttle: a corner between 30 and 40 % of the lap."""
    return (30., .8 if place < .33 else 0., 0.) if .3 <= place < .4 else (50., 0., 1.)


@pytest.fixture
def quiet(monkeypatch):
    errors = []  # Qt only reports exceptions from painting and slots, it does not pass them on
    monkeypatch.setattr(sys, 'excepthook', lambda kind, error, trace: errors.append(repr(error)))
    yield
    assert errors == []


@pytest.fixture
def page(tmp_path, catalogue, quiet):
    # The first lap of a practice does not count.
    for name, times in (('2026-01-02_10-00_Track_Practice', [95., 90., 88., 92., 91.]),
                        ('2026-01-03_10-00_Track_Practice', [95., 90., 88.])):
        (tmp_path / 'logs' / name).mkdir(parents=True)
        _write_session(tmp_path / 'logs' / name, times)
    recording(tmp_path, '2026-12-22 10-00-00', 'Race', [lap(20.4), lap(20.0), lap(20.6), lap(20.5)], event=1, drive=corner)
    recording(tmp_path, '2026-12-23 10-00-00', 'Race', [lap(20.4), lap(20.0), lap(20.6)], event=2)  # flat out
    catalogue()
    garage = GarageTab(tmp_path / 'logs', tmp_path / 'catalogue.sqlite3', tmp_path, auto=False)
    page = AnalyzeTab(str(tmp_path / 'logs'))
    page.bind_catalogue(garage)
    page.resize(1400, 850)
    page.show()
    yield page
    page.close()
    page.shutdown()
    garage.shutdown()
    page.deleteLater()
    garage.deleteLater()


@pytest.fixture
def panel(quiet):
    panel = ReportPanel()
    panel.resize(900, 300)
    yield panel
    panel.close()
    panel.deleteLater()


def told(panel):
    return [(card.name.text(), card.loss.text(), card.words.text()) for card in panel.cards if not card.isHidden()]


def done(page):
    wait(lambda: page.reader.process is None)
    return told(page.report)


def own(page, name):
    page.source.setCurrentIndex(1)
    page._load_session(os.path.join(page._race_logs_dir, name))


def tell(panel, *laps, zones=()):
    laps = dict(enumerate(laps, 1))
    panel.wait()
    panel.tell(report({n: measure(*one) for n, one in laps.items()}), {n: f'R{n}' for n in laps}, zones)


def test_the_report_on_an_own_recording(page):
    assert page.report.isHidden()
    own(page, '2026-01-02_10-00_Track_Practice')
    # From 19.9 to 26.1 % of the lap there is less throttle, with 100 of its 4898 m behind that it is 8.3 %:
    # as much of the 2.5 s the usual lap is slower. The second corner is as long.
    words = 'In R2 warst du hier am schnellsten: Mindesttempo 86 statt 84 km/h. Bremspunkt und Vollgas wie sonst.'
    assert sorted(done(page)) == [('Bremszone 1', '0,21 s', words), ('Bremszone 2', '0,21 s', words)]
    assert 'aus 4 Runden' in page.report.note.text() and page.report.isVisible()
    assert page.report.steady.text().startswith('Die Hälfte deiner Runden lag höchstens 1,00 s neben der typischen 1:30,500')
    assert page.report.straights.text().startswith('Dort verlierst du zusammen 2,09 s je Runde')


def test_the_report_on_an_iracing_file(page):
    page.ibt.list.setCurrentRow(1)
    (name, loss, words), = done(page)
    # The corner takes a tenth of the lap, 100 of its 960 metres behind it another. The usual lap is .45 s off the best.
    assert (name, loss) == ('Bremszone 1', '0,09 s')
    # All laps are at the same speed here, from the first metre on.
    assert words == 'In R3 warst du hier am schnellsten, vor allem am Ausgang. Bremspunkt, Mindesttempo und Vollgas wie sonst.'


def test_when_there_is_nothing_to_tell(page):
    page.ibt.list.setCurrentRow(0)
    done(page)
    assert page.report.note.text() == NO_CORNERS and not page.report.body.isVisible()
    own(page, '2026-01-03_10-00_Track_Practice')
    done(page)
    assert page.report.note.text() == TOO_FEW and not page.report.body.isVisible()
    page.reset_view()
    assert page.report.isHidden()


def shown(page):
    """What stands in the chart of the laps while there are none."""
    return [text.get_text() for text in page.plot.figure.texts]


def test_only_the_drive_chosen_last_counts(page):
    own(page, '2026-01-02_10-00_Track_Practice')
    assert page.summary_label.text() == 'Wird geladen …' and shown(page) == [LOADING]
    own(page, '2026-01-03_10-00_Track_Practice')
    for ended in (lambda: page.reader.process is None), (lambda: not page.findChildren(QProcess)):  # then the first one too
        wait(ended)
        assert page.lap_list.count() == 3 and page.summary_label.text() == 'Training   ·   2 Runden gewertet'
    own(page, '2026-01-02_10-00_Track_Practice')
    page.source.setCurrentIndex(0)
    assert page.reader.process is None and page.report.isHidden()
    wait(lambda: not page.findChildren(QProcess))
    assert page.lap_list.count() == 0 and shown(page) == [CHOOSE]


def test_the_window_neither_reads_nor_computes(page, monkeypatch):
    for module, name in (drive, 'own'), (drive, 'iracing'), (lap_data, 'load_session'), (ibt_analysis, 'read_ibt'):
        monkeypatch.setattr(module, name, None)
    own(page, '2026-01-02_10-00_Track_Practice')
    assert len(done(page)) == 2
    page.source.setCurrentIndex(0)
    page.ibt.list.setCurrentRow(1)
    assert len(done(page)) == 1


def test_a_drive_that_cannot_be_read_gives_a_reason(page, monkeypatch):
    own(page, 'gone')
    done(page)
    assert page.summary_label.text() == 'Die Aufzeichnung konnte nicht geladen werden: Keine Telemetrie gefunden'
    page.source.setCurrentIndex(0)
    os.utime(page.ibt.shown[1]['path'])  # written again since it was imported
    page.ibt.list.setCurrentRow(1)
    done(page)
    assert page.summary_label.text().endswith('geladen werden: IBT geändert. Bitte den Katalog aktualisieren.')
    monkeypatch.setattr(sys, 'executable', 'missing.exe')
    own(page, '2026-01-02_10-00_Track_Practice')
    assert page.summary_label.text().startswith('Die Aufzeichnung konnte nicht geladen werden: ')
    assert page.report.isHidden() and shown(page) == [CHOOSE]
    wait(lambda: not page.findChildren(QProcess))


def test_closing_the_window_ends_the_reading(page):
    own(page, '2026-01-02_10-00_Track_Practice')
    process = page.reader.process
    assert priority(process.processId()) == subprocess.BELOW_NORMAL_PRIORITY_CLASS  # the sim comes first
    page.shutdown()
    assert process.state() == QProcess.NotRunning


def test_a_drive_without_a_lap_that_counts(page, tmp_path):
    (tmp_path / 'logs' / '2026-01-04_10-00_Track_Practice').mkdir()
    _write_session(tmp_path / 'logs' / '2026-01-04_10-00_Track_Practice', [95.])
    own(page, '2026-01-04_10-00_Track_Practice')
    done(page)
    assert page.summary_label.text() == NO_LAP and page.report.isHidden() and page.lap_list.count() == 1
    for canvas in page.sector_canvas, page.variance_canvas, page.progress_canvas:
        assert [text.get_text() for text in canvas.figure.texts] == [NO_LAP]


def test_a_click_on_a_corner_shows_it_in_the_chart(page):
    own(page, '2026-01-02_10-00_Track_Practice')
    done(page)
    card = next(card for card in page.report.cards if card.name.text() == 'Bremszone 2')
    page.right_tabs.setCurrentIndex(3)
    QTest.mouseClick(card.words, Qt.LeftButton)  # its words belong to it
    assert page.right_tabs.currentIndex() == 0
    left, right = page.plot.x_range()
    assert left == pytest.approx(60 - ZONE_LEAD, abs=.4) and right == pytest.approx(66 + 2, abs=.4)
    assert page.plot.zone_combo.currentText().startswith('Bremszone 2, bei 60')
    page.plot.step_zone(-1)
    assert page.plot.zone_combo.currentIndex() == 1
    QTest.keyClick(card, Qt.Key_Space)
    assert page.plot.zone_combo.currentIndex() == 2 and page.plot.x_range() == (left, right)
    page.plot.step_zone(1)  # after the last the first again
    assert page.plot.zone_combo.currentIndex() == 1


def test_the_list_of_the_chart_names_a_corner_it_does_not_have(page):
    own(page, '2026-01-02_10-00_Track_Practice')
    done(page)
    plot, combo = page.plot, page.plot.zone_combo
    page.report.chosen.emit(.4, .5, 'Kurve bei 45 %')
    assert plot.x_range() == pytest.approx((40 - ZONE_LEAD, 50))
    assert combo.currentIndex() == -1 and combo.placeholderText() == 'Kurve bei 45 %'
    plot.step_zone(1)
    assert combo.currentIndex() == 2
    page.report.chosen.emit(.1, .9, 'Bremszone 1 und 2')
    assert combo.currentIndex() == -1
    combo.setCurrentIndex(0)
    assert plot.x_range() == X_FULL
    page.report.chosen.emit(.4, .5, 'Kurve bei 45 %')
    page.reset_view()
    assert combo.currentText() == FULL_LAP_LABEL


def test_the_three_worst_corners_and_no_empty_cards(panel):
    usual = [braked(500, 700, 90), lifted(1500, 1700, 100), braked(2500, 2700, 90), braked(3300, 3500, 99)]
    best = [braked(500, 700, 95), lifted(1500, 1700, 120), braked(2500, 2700, 100), braked(3300, 3500, 100)]
    tell(panel, *[driven(*usual)] * 3, driven(*best), zones=(.15, .65, .85))
    # 200 m take 7.2 s at 100 km/h, 6 s at 120, 8 s at 90 and 7.58 s at 95.
    assert [(name, loss) for name, loss, _ in told(panel)] == [
        ('Kurve bei 41 %', '1,20 s'), ('Bremszone 2', '0,80 s'), ('Bremszone 1', '0,42 s')]
    assert panel.cards[0].accessibleName().startswith('Kurve bei 41 %: 1,20 s je Runde. In R4 warst du')
    tell(panel, *[driven(*usual[:1])] * 3, driven(*best[:1]), zones=(.15,))
    assert [name for name, _, _ in told(panel)] == ['Bremszone 1']


def test_the_charts_below_keep_their_size_when_the_report_is_ready(panel):
    laps = [driven(*[braked(a, a + 200, speed) for a in (500, 1500, 2500)]) for speed in (90, 90, 100, 90)]
    for width in 1300, 2000:
        panel.resize(width, 300)
        panel.wait()
        app.processEvents()
        room = panel.heightForWidth(width)
        assert not any(card.isEnabled() for card in panel.cards)
        tell(panel, *laps, zones=(.15, .4, .65))
        assert len(told(panel)) == 3
        assert panel.heightForWidth(width) == room


def test_folded_away_it_stays_so(panel):
    laps = [driven(braked(500, 700, speed)) for speed in (90, 90, 100, 90)]
    tell(panel, *laps)
    panel.fold.click()
    assert not panel.body.isVisible() and panel.fold.isVisible()
    tell(panel, *laps)
    assert not panel.body.isVisible()
    panel.fold.click()
    assert panel.body.isVisible() and panel.cards[0].isVisible()


def test_the_page_can_be_drawn_in_every_size(page):
    own(page, '2026-01-02_10-00_Track_Practice')
    done(page)
    for width, height in (1000, 560), (1400, 850), (2200, 1200):
        page.resize(width, height)
        app.processEvents()
        assert not page.grab().isNull()
        assert page.plot.hint.isHidden() == (page.plot.width() < HINT_WIDTH)
