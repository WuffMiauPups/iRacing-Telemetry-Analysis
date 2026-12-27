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
YELLOW = 'Gelb, nicht eingerechnet'
FONTS = 'segoeui', 'segoeuib', 'seguisb', 'bahnschrift'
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


def fonts():
    """The offscreen platform brings no fonts of its own."""
    for name in FONTS:
        if QFontDatabase.addApplicationFont(f'C:/Windows/Fonts/{name}.ttf') < 0:
            pytest.skip('font of the display not installed')


def new(now, before):
    return sorted(now.keys() - before.keys())


def test_an_old_frame_is_drawn_without_the_new_notes(drawn):
    before = drawn()
    assert 'Boxenfenster' in before and '2 Gegner ohne Position' in before
    assert not any(YELLOW in text or 'neben der Strecke' in text for text in before)
    assert not any('Reparatur' in text for text in drawn(status='pit', plans=[], review=REVIEW))


def test_the_track_of_the_race_is_named(drawn):
    fonts()
    where = dict(title='Road America', key='Road America - Full Course', about=True, marks=dict(B=.067, C=.129))
    texts = drawn(where=where)
    assert 'Road America' in texts and not any('Monza' in text for text in texts)
    # What the way through the pits costs was not measured with this car here.
    assert 'Boxenverlust ca. 35,0 s' in texts
    assert 'Boxenverlust   35,0 s' in drawn(where=dict(where, about=False))
    assert 'Monza   /   GT3' in drawn() and 'Boxenverlust   35,0 s' in drawn()  # the example race
    long = [text for text in drawn(where=dict(where, title='Circuit de Barcelona-Catalunya Historic')) if text.startswith('Circ')]
    assert len(long) == 1 and long[0].endswith('…')


def test_the_notes_are_written(drawn):
    before = drawn()
    assert new(drawn(yellow=False, beside_front=None, beside_back=None), before) == []
    assert new(drawn(yellow=True), before) == [YELLOW]
    assert new(drawn(beside_front=['77', 'off']), before) == ['#77 neben der Strecke']
    assert new(drawn(beside_back=['78', 'pit']), before) == ['#78 an der Boxengasse']


@pytest.mark.parametrize('status, note', [('repair', 'Pflichtreparatur  ·  Dauer offen, keine Prognose'),
                                          ('caution', 'Gelbphase  ·  keine Prognose'),
                                          ('black', 'Black Flag  ·  Art der Strafe offen, keine Prognose'),
                                          ('disqualified', 'Disqualifiziert  ·  keine Prognose')])
def test_the_reason_for_no_plan_is_written(drawn, status, note):
    # Where there is no plan, nothing says that yellow is missing from it.
    texts = drawn(status=status, plans=[], yellow=True)
    assert note in texts and YELLOW not in texts


def test_a_repair_is_written_under_the_comparison(drawn):
    texts = drawn(status='pit', plans=[], review=dict(REVIEW, repair=True))
    assert 'Reparatur in der Box gemeldet   ·   nicht in der Prognose' in texts
    assert not any('bleiben offen' in text for text in texts)
    assert any('bleiben offen' in text for text in drawn(status='pit', plans=[], review=dict(REVIEW, repair=False)))


def test_yellow_is_written_over_the_comparison(drawn):
    for yellow in (False, True):
        # What counts is yellow during the stop, not the flag of the moment.
        texts = drawn(status='pit', plans=[], yellow=not yellow, review=dict(REVIEW, repair=False, yellow=yellow))
        assert (YELLOW in texts) is yellow


def test_the_new_notes_fit(drawn):
    fonts()
    texts = drawn(where=dict(title='x', marks={}, about=True), tyres=21.4)
    assert texts['Boxenverlust mit vier neuen Reifen ca. 35,0 s'] < 1
    for change in (dict(yellow=True, beside_front=['777', 'off'], beside_back=['777', 'pit']), dict(status='repair', plans=[]),
                   dict(status='caution', plans=[]), dict(status='black', plans=[]), dict(status='disqualified', plans=[]),
                   dict(status='pit', plans=[], review=dict(REVIEW, repair=True))):
        for text, share in drawn(**change).items():
            if any(word in text for word in ('Gelb', 'neben der', 'an der', 'Reparatur', 'reparatur', 'Black', 'Disq')):
                assert share < 1, text
