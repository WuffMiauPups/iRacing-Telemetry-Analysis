"""The report on the analysis page with made-up drives: what it says, and what a click on a corner does."""
import os
import sys

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from gui import report_panel
from gui.analyze_tab import AnalyzeTab
from gui.garage_tab import GarageTab
from gui.lap_plot_widget import FULL_LAP_LABEL, HINT_WIDTH, X_FULL, ZONE_LEAD
from gui.report_panel import NO_CORNERS, TOO_FEW, ReportPanel
from tests.test_catalogue_import import wait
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


def done(panel):
    wait(lambda: not panel.timer.isActive())
    return [(card.name.text(), card.loss.text(), card.words.text()) for card in panel.cards if not card.isHidden()]


def own(page, name):
    page.source.setCurrentIndex(1)
    page._load_session(os.path.join(page._race_logs_dir, name))


def start(panel, *laps, zones=()):
    laps = dict(enumerate(laps, 1))
    panel.start({n: ticks for n, (ticks, _) in laps.items()}, {n: seconds for n, (_, seconds) in laps.items()},
                {n: f'R{n}' for n in laps}, zones)


def test_the_report_on_an_own_recording(page):
    assert page.report.isHidden()
    own(page, '2026-01-02_10-00_Track_Practice')
    # From 19.9 to 26.1 % of the lap there is less throttle, with 100 of its 4898 m behind that it is 8.3 %:
    # as much of the 2.5 s the usual lap is slower. The second corner is as long.
    words = 'In R2 warst du hier am schnellsten: Mindesttempo 86 statt 84 km/h. Bremspunkt und Vollgas wie sonst.'
    assert sorted(done(page.report)) == [('Bremszone 1', '0,21 s', words), ('Bremszone 2', '0,21 s', words)]
    assert 'aus 4 Runden' in page.report.note.text() and page.report.isVisible()
    assert page.report.steady.text().startswith('Die Hälfte deiner Runden lag höchstens 1,00 s neben der typischen 1:30,500')
    assert page.report.straights.text().startswith('Dort verlierst du zusammen 2,09 s je Runde')


def test_the_report_on_an_iracing_file(page):
    page.ibt.list.setCurrentRow(1)
    (name, loss, words), = done(page.report)
    # The corner takes a tenth of the lap, 100 of its 960 metres behind it another. The usual lap is .45 s off the best.
    assert (name, loss) == ('Bremszone 1', '0,09 s')
    # All laps are at the same speed here, from the first metre on.
    assert words == 'In R3 warst du hier am schnellsten, vor allem am Ausgang. Bremspunkt, Mindesttempo und Vollgas wie sonst.'


def test_when_there_is_nothing_to_tell(page):
    page.ibt.list.setCurrentRow(0)
    done(page.report)
    assert page.report.note.text() == NO_CORNERS and not page.report.body.isVisible()
    own(page, '2026-01-03_10-00_Track_Practice')
    assert page.report.note.text() == TOO_FEW and not page.report.timer.isActive()
    page.reset_view()
    assert page.report.isHidden()


def test_another_recording_stops_the_work_on_the_one_before(page):
    own(page, '2026-01-02_10-00_Track_Practice')
    assert page.report.timer.isActive()
    page.source.setCurrentIndex(0)
    assert page.report.isHidden() and not page.report.timer.isActive()
    own(page, '2026-01-02_10-00_Track_Practice')
    page.report.step()
    own(page, '2026-01-03_10-00_Track_Practice')
    app.processEvents()
    assert page.report.note.text() == TOO_FEW


def test_a_click_on_a_corner_shows_it_in_the_chart(page):
    own(page, '2026-01-02_10-00_Track_Practice')
    done(page.report)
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
    start(panel, *[driven(*usual)] * 3, driven(*best), zones=(.15, .65, .85))
    # 200 m take 7.2 s at 100 km/h, 6 s at 120, 8 s at 90 and 7.58 s at 95.
    assert [(name, loss) for name, loss, _ in done(panel)] == [
        ('Kurve bei 41 %', '1,20 s'), ('Bremszone 2', '0,80 s'), ('Bremszone 1', '0,42 s')]
    assert panel.cards[0].accessibleName().startswith('Kurve bei 41 %: 1,20 s je Runde. In R4 warst du')
    start(panel, *[driven(*usual[:1])] * 3, driven(*best[:1]), zones=(.15,))
    assert [name for name, _, _ in done(panel)] == ['Bremszone 1']


def test_one_lap_at_a_time(panel, monkeypatch):
    seen = []
    real = report_panel.race_report.measure
    monkeypatch.setattr(report_panel.race_report, 'measure', lambda *a: seen.append(a) or real(*a))
    start(panel, *[driven(braked(500, 700, 90))] * 4)
    assert seen == [] and not any(card.isEnabled() for card in panel.cards)
    for count in 1, 2, 3, 4, 4:
        panel.step()
        assert len(seen) == count


def test_the_charts_below_keep_their_size_when_the_report_is_ready(panel):
    laps = [driven(*[braked(a, a + 200, speed) for a in (500, 1500, 2500)]) for speed in (90, 90, 100, 90)]
    for width in 1300, 2000:
        panel.resize(width, 300)
        start(panel, *laps, zones=(.15, .4, .65))
        panel.show()
        app.processEvents()
        room = panel.heightForWidth(width)
        assert len(done(panel)) == 3
        assert panel.heightForWidth(width) == room


def test_folded_away_it_stays_so(panel):
    laps = [driven(braked(500, 700, speed)) for speed in (90, 90, 100, 90)]
    start(panel, *laps)
    panel.show()
    done(panel)
    panel.fold.click()
    assert not panel.body.isVisible() and panel.fold.isVisible()
    start(panel, *laps)
    done(panel)
    assert not panel.body.isVisible()
    panel.fold.click()
    assert panel.body.isVisible() and panel.cards[0].isVisible()


def test_the_page_can_be_drawn_in_every_size(page):
    own(page, '2026-01-02_10-00_Track_Practice')
    done(page.report)
    for width, height in (1000, 560), (1400, 850), (2200, 1200):
        page.resize(width, height)
        app.processEvents()
        assert not page.grab().isNull()
        assert page.plot.hint.isHidden() == (page.plot.width() < HINT_WIDTH)
