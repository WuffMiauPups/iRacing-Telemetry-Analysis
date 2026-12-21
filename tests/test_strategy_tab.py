"""What the strategy tab writes on the screen."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from PySide6.QtGui import QFontDatabase, QFontMetricsF, QPainter
from PySide6.QtWidgets import QApplication

from gui import strategy_tab

PLAN = dict(lap=11, rank=[8, 9], front=['15', 2.5], back=None, loss=35., eta=60., unknown=1, top_b=['15'],
            top_c=['4'], risk=1, left=3.2)
# A frame as the first replay files have it, without the later fields.
OLD = dict(status='running', review=None, tick=600, lap=10, share=.5, pos=8, own='26', remaining=900., fuel=20.,
           added=38., use=3.6, front=['15', 1.5], back=['4', 2.5], missing=2, plans=[PLAN], issued=600)
REVIEW = dict(plan=PLAN, actual={'B': dict(front=['15', 2.1], back=None)})


@pytest.fixture
def drawn(monkeypatch):
    app = QApplication.instance() or QApplication([])
    texts = {}

    class Painter(QPainter):
        def drawText(self, box, flags, text):
            texts[text] = QFontMetricsF(self.font()).horizontalAdvance(text) / box.width()
            super().drawText(box, flags, text)

    monkeypatch.setattr(strategy_tab, 'QPainter', Painter)

    def draw(**change):
        board = strategy_tab.Board()
        board.resize(1200, 650)
        board.frame = dict(OLD, **change)
        texts.clear()
        board.grab()
        app.processEvents()
        return dict(texts)
    return draw


def new(now, before):
    return sorted(now.keys() - before.keys())


def test_an_old_frame_is_drawn_without_the_new_notes(drawn):
    before = drawn()
    assert 'BOXENFENSTER' in before and '2 Gegner ohne Position' in before
    assert not any('GELB' in text or 'neben der Strecke' in text for text in before)
    assert not any('Reparatur' in text for text in drawn(status='pit', plans=[], review=REVIEW))


def test_the_notes_are_written(drawn):
    before = drawn()
    assert new(drawn(yellow=False, beside_front=None, beside_back=None), before) == []
    assert new(drawn(yellow=True), before) == ['GELB  ·  NICHT EINGERECHNET']
    assert new(drawn(beside_front=['77', 'off']), before) == ['#77 neben der Strecke']
    assert new(drawn(beside_back=['78', 'pit']), before) == ['#78 an der Boxengasse']


@pytest.mark.parametrize('status, note', [('repair', 'Pflichtreparatur  ·  Dauer offen, keine Prognose'),
                                          ('caution', 'Gelbphase  ·  keine Prognose'),
                                          ('black', 'Black Flag  ·  Art der Strafe offen, keine Prognose'),
                                          ('disqualified', 'Disqualifiziert  ·  keine Prognose')])
def test_the_reason_for_no_plan_is_written(drawn, status, note):
    # Where there is no plan, nothing says that yellow is missing from it.
    texts = drawn(status=status, plans=[], yellow=True)
    assert note in texts and not any('GELB' in text for text in texts)


def test_a_repair_is_written_under_the_comparison(drawn):
    texts = drawn(status='pit', plans=[], review=dict(REVIEW, repair=True))
    assert 'Reparatur in der Box gemeldet   ·   nicht in der Prognose' in texts
    assert not any('bleiben offen' in text for text in texts)
    assert any('bleiben offen' in text for text in drawn(status='pit', plans=[], review=dict(REVIEW, repair=False)))


def test_yellow_is_written_over_the_comparison(drawn):
    for yellow in (False, True):
        # What counts is yellow during the stop, not the flag of the moment.
        texts = drawn(status='pit', plans=[], yellow=not yellow, review=dict(REVIEW, repair=False, yellow=yellow))
        assert ('GELB  ·  NICHT EINGERECHNET' in texts) is yellow


def test_the_new_notes_fit(drawn):
    # The offscreen platform brings no fonts of its own.
    for name in ('segoeui', 'segoeuib', 'seguisb'):
        if QFontDatabase.addApplicationFont(f'C:/Windows/Fonts/{name}.ttf') < 0:
            pytest.skip('font of the display not installed')
    for change in (dict(yellow=True, beside_front=['777', 'off'], beside_back=['777', 'pit']), dict(status='repair', plans=[]),
                   dict(status='caution', plans=[]), dict(status='black', plans=[]), dict(status='disqualified', plans=[]),
                   dict(status='pit', plans=[], review=dict(REVIEW, repair=True))):
        for text, share in drawn(**change).items():
            if any(word in text for word in ('GELB', 'neben der', 'an der', 'Reparatur', 'reparatur', 'Gelbphase', 'Black', 'Disq')):
                assert share < 1, text
