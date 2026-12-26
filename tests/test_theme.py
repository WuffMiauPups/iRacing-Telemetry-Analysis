"""Colours and writing every page and picture shares."""
import re
from pathlib import Path

from telemetry import theme

ROOT = Path(__file__).parents[1]


def test_mixing_two_colours():
    assert theme.mix('#ff8000', '#000000', .5) == '#804000'
    assert theme.mix('#123456', '#ffffff', 1) == '#123456' and theme.mix('#123456', '#ffffff', 0) == '#ffffff'


def test_lap_times():
    assert [theme.clock(t) for t in (95.6744, 59.9996, 605.0, 0.0405, None)] == [
        '1:35,674', '1:00,000', '10:05,000', '0:00,040', '—']
    assert theme.lap('R3', 95.674, 'beste Runde') == 'R3   1:35,674   beste Runde'
    assert theme.lap('R3') == 'R3'


def test_each_lap_has_a_colour_of_its_own():
    assert len(set(theme.laps(30))) == 30 and len(theme.laps(1)) == 1


def test_the_colours_of_old_are_gone():
    """Every colour of the first versions of the app, and of the pictures it saved."""
    old = re.compile('#(?:1a1a2e|16213e|10161e|151d27|63dccc|ffac75|c0f55b|69ceff|8190a3|0d1117)', re.I)
    found = [f'{path.name}: {match}' for path in [*ROOT.glob('gui/*.py'), *ROOT.glob('telemetry/*.py')]
             for match in old.findall(path.read_text(encoding='utf-8'))]
    assert found == []
