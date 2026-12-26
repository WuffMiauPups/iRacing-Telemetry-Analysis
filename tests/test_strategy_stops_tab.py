"""What the strategy tab writes about new tyres and once no stop is left."""
import pytest

pytest.importorskip('PySide6')

from PySide6.QtGui import QFontDatabase

from gui import strategy_tab
from tests.test_strategy_tab import FONTS, OLD, PLAN, drawn, new

LAST = 'Kein Stopp mehr  ·  danach bliebe keine Runde'


def test_new_tyres_are_named_with_the_loss(drawn):
    before = drawn()
    assert 'Boxenverlust   35,0 s' in before
    assert drawn(tyres=None).keys() == before.keys()
    texts = drawn(tyres=21.4)
    assert new(texts, before) == ['Boxenverlust mit vier neuen Reifen   35,0 s'] and new(before, texts) == ['Boxenverlust   35,0 s']


def test_it_says_when_no_stop_is_left(drawn):
    texts = drawn(status='over', plans=[])
    assert LAST in texts and 'Sammle Abschnittszeiten' not in texts


def test_the_texts_about_tyres_and_the_end_fit(drawn):
    # The offscreen platform brings no fonts of its own.
    for name in FONTS:
        if QFontDatabase.addApplicationFont(f'C:/Windows/Fonts/{name}.ttf') < 0:
            pytest.skip('font of the display not installed')
    for text, share in {**drawn(tyres=21.4, plans=[dict(PLAN, loss=88.8)]), **drawn(status='over', plans=[])}.items():
        if 'Reifen' in text or text == strategy_tab.NOTES['over']:
            assert share < 1, text


@pytest.mark.parametrize('clicked, stops, marked', [(0, 3, 0), (2, 3, 2), (2, 2, 1), (2, 1, 0), (1, 1, 0)])
def test_when_the_list_gets_shorter_its_last_stop_is_shown(drawn, monkeypatch, clicked, stops, marked):
    boards = []

    class Clicked(strategy_tab.Board):
        def __init__(self):
            super().__init__()
            self.selected = clicked
            boards.append(self)

    monkeypatch.setattr(strategy_tab, 'Board', Clicked)
    texts = drawn(plans=[dict(PLAN, lap=9+i) for i in range(stops)])
    assert f'Verkehr   /   R{9+marked}' in texts and 'Sammle Abschnittszeiten' not in texts
    image, (scale, left, top) = boards[0].grab().toImage(), boards[0].transform_size()
    colour = lambda x, y: image.pixelColor(round(left+x*scale), round(top+y*scale)).name()
    assert [i for i in range(3) if colour(379, 203+83*i) == strategy_tab.YOU] == [marked]
