"""Undercut and overcut against one opponent, as scenarios.

    python -m engineer.strategy.undercut --help

The model. Time is counted in whole laps from now, at one place of the lap. A
car that stops after `n` of them (0 is now) loses its whole `loss` there. All
its laps take `lap_time`, the pace on the old tyres. Where they are known, each
of the first `hold` laps after the stop is `gain` seconds faster, and the
first one `cold` seconds slower. Both cars go by the same rule.

The cars are compared right after the later of the two stops, and not before:
while only one has stopped the gap says nothing. Until then only the car that
stopped first has driven on fresh tyres, so only its gain counts. Where that is
not known it is left out, nobody is ahead for certain, and `break_even` says
what it would have to be. Stops in the same lap need no gain.

An input can be a Value with a half width. The gap is a range then: all inputs
at the ends that are good for the own car, and all at the bad ones. Gaps are
positive where the opponent is ahead. Traffic, wear and further stops are not
in it, and a stop the opponent has already made is part of the gap now.
"""

import argparse
import math
import sys
from dataclasses import dataclass
from numbers import Integral

from engineer.strategy.plans import SAME, Value, end, known, number

MINE = (0, 1, 2)      # laps from now after which the own car may stop
UNDERCUT, OVERCUT, LEVEL = 'Undercut', 'Overcut', 'Stopp in derselben Runde'
OWN, OTHER, TIE = 'eigenes Auto', 'Gegner', 'gleichauf'


def _settle(item, name, what, least=-math.inf):
    """Make an input a Value, or say what is wrong with it."""
    value = known(getattr(item, name))
    if value is None:
        raise ValueError(f'{what} fehlt oder ist keine Zahl')
    if value.half < 0 or end(value, -1) < least:
        raise ValueError(f'{what} ist zu klein, auch am unteren Ende, oder hat eine negative Halbbreite')
    object.__setattr__(item, name, value)


def _count(value, least, what):
    if not isinstance(value, Integral) or value < least:
        raise ValueError(f'{what} muss eine ganze Zahl ab {least} sein')


@dataclass(frozen=True)
class Car:
    lap_time: object          # seconds, on the old tyres
    loss: object              # seconds per stop
    gain: object = None       # seconds per lap on fresh tyres; None where it is not measured
    hold: int = None          # laps the gain lasts

    def __post_init__(self):
        _settle(self, 'lap_time', 'Rundenzeit', SAME)
        _settle(self, 'loss', 'Verlust je Stopp', 0)
        if self.gain is not None:
            _settle(self, 'gain', 'Reifenvorteil')
        if self.hold is not None:
            _count(self.hold, 1, 'Dauer des Reifenvorteils')


@dataclass(frozen=True)
class Duel:
    gap: object               # seconds now, positive where the opponent is ahead
    me: Car
    opponent: Car
    laps_left: int
    cold: object = None       # seconds lost in the first lap after a stop; None is not included

    def __post_init__(self):
        _settle(self, 'gap', 'Abstand')
        _count(self.laps_left, 1, 'Zahl der Runden bis ins Ziel')
        if self.cold is not None:
            _settle(self, 'cold', 'Verlust auf kalten Reifen', 0)


def _seconds(car, cold, stop, laps, side):
    """Seconds for that many laps with the stop in them, all inputs at their
    slow (1) or fast (-1) ends or in the middle (0)."""
    seconds = laps * end(car.lap_time, side) + end(car.loss, side)
    if laps > stop:
        if cold is not None:
            seconds += end(cold, side)
        if car.gain is not None and car.hold is not None:
            seconds -= min(laps - stop, car.hold) * end(car.gain, -side)
    return seconds


def compare(duel, mine, theirs):
    """The scenario in which the cars stop after `mine` and `theirs` laps from
    now, `theirs` None for an opponent that does not stop.

    `certain` is None where the gain it depends on is missing. `break_even` is
    (middle, low, high) of the seconds per lap over `laps` laps that fresh
    tyres have to bring the car that stops first to draw level; arithmetic, not
    a forecast. Without a gap `reason` says why.
    """
    _count(mine, 0, 'Eigene Stopprunde')
    if theirs is not None:
        _count(theirs, 0, 'Stopprunde des Gegners')
    out = dict(mine=mine, theirs=theirs, kind=None, gap=None, low=None, high=None, ahead=None, certain=None,
               missing=None, laps=None, break_even=None, reason=None)
    if mine >= duel.laps_left:
        out['reason'] = 'eigene Stopprunde nicht mehr möglich'
    elif theirs is None:
        out['reason'] = 'der Gegner stoppt nicht, einen Abstand nach beiden Stopps gibt es nicht'
    elif theirs >= duel.laps_left:
        out['reason'] = 'Stopprunde des Gegners nicht mehr möglich'
    if out['reason']:
        return out

    later = max(mine, theirs)
    gap, low, high = (end(duel.gap, side) + _seconds(duel.me, duel.cold, mine, later, side)
                      - _seconds(duel.opponent, duel.cold, theirs, later, -side) for side in (0, -1, 1))
    out.update(kind=UNDERCUT if mine < theirs else OVERCUT if mine > theirs else LEVEL, gap=gap, low=low, high=high,
               ahead=TIE if abs(gap) <= SAME else OTHER if gap > 0 else OWN, certain=low > SAME or high < -SAME)
    if mine != theirs:
        first, sign = (duel.me, 1) if mine < theirs else (duel.opponent, -1)
        if first.gain is None or first.hold is None:
            laps = min(abs(mine - theirs), first.hold or math.inf)
            out.update(certain=None, missing='Reifenvorteil' if first.gain is None else 'Dauer des Reifenvorteils',
                       laps=laps, break_even=(sign * gap / laps, *sorted((sign * low / laps, sign * high / laps))))
    return out


def scenarios(duel, theirs, mine=MINE):
    """Every own stop lap against every assumed one of the opponent."""
    if not theirs:
        raise ValueError('keine Stopprunde des Gegners angenommen')
    return [compare(duel, own, other) for other in theirs for own in mine]


def _number(value):
    return number(round(value, 2) + 0.0, 2)       # no -0,00


def _value(value):
    return _number(value.value) + (f' ± {_number(value.half)}' if value.half else '') + ' s'


def _gap(seconds):
    return TIE if abs(seconds) <= SAME else f'{OTHER if seconds > 0 else OWN} {_number(abs(seconds))} s vorn'


def _laps(count):
    return f'{count} Runde' + ('' if count == 1 else 'n')


def _when(stop):
    return 'nie' if stop is None else f'nach {_laps(stop)}' if stop else 'jetzt'


def _scenario(found):
    lines = [f"Simulation{' ' + found['kind'] if found['kind'] else ''}: eigener Stopp {_when(found['mine'])}, "
             f"Gegner {_when(found['theirs'])}"]
    if found['reason']:
        return lines + [f"  Kein Vergleich: {found['reason']}"]
    first = OWN if found['mine'] < found['theirs'] else OTHER
    if found['kind'] != LEVEL:
        lines.append(f'  Solange nur einer gestoppt hat ({first}): noch nicht vergleichbar')
    lines.append(f"  Nach beiden Stopps{' ohne Reifenvorteil' if found['missing'] else ''}: {_gap(found['gap'])}"
                 + (f" (von {_gap(found['low'])} bis {_gap(found['high'])})" if found['high'] - found['low'] > SAME else ''))
    if not found['missing']:
        return lines + ['  Wer vorn ist, ist in diesem Szenario ' + ('sicher' if found['certain'] else 'nicht sicher: die Spanne enthält 0')]
    middle, low, high = map(_number, found['break_even'])
    return lines + [
        f"  Wer vorn ist, bleibt offen. Es fehlt: {found['missing']} ({first}), nicht gemessen und deshalb weggelassen",
        f'  Break-even, reine Rechnung und keine Vorhersage: der Undercut ({first}) '
        + ('geht auf, wenn' if found['break_even'][0] >= -SAME else 'geht schon ohne Reifenvorteil auf, solange')
        + f" frische Reifen mehr als {middle} s je Runde bringen"
        + (f' (Spanne {low} bis {high})' if low != high else '') + f", {_laps(found['laps'])} lang"]


def report(duel, found):
    """The scenarios as text, with everything that is assumed in them."""
    def car(name, its):
        gain = 'unbekannt' if its.gain is None else f'{_value(its.gain)} je Runde'
        if its.gain is not None or its.hold is not None:
            gain += ', Dauer ' + ('unbekannt' if its.hold is None else _laps(its.hold))
        return f'  {name}: {_value(its.lap_time)} je Runde auf alten Reifen, {_value(its.loss)} Verlust je Stopp, Reifenvorteil {gain}'

    return '\n'.join([
        'Simulation: nichts davon wurde gefahren, die Stopprunden des Gegners sind angenommen.',
        'Annahmen:',
        f'  Abstand jetzt: {_gap(duel.gap.value)}' + (f' ± {_number(duel.gap.half)} s' if duel.gap.half else '')
        + f', noch {_laps(duel.laps_left)}',
        car('Eigenes Auto', duel.me),
        car('Gegner', duel.opponent),
        '  Kalte Reifen in der ersten Runde nach dem Stopp: '
        + ('nicht enthalten' if duel.cold is None else f'{_value(duel.cold)} Verlust, für beide Autos gleich.\n'
           '  Wer zuerst stoppt, hat ihn im Abstand, auch wenn sein Reifenvorteil fehlt.'),
        '  Verkehr nach dem Stopp und gelbe Flaggen: nicht enthalten',
        '  Die Rundenzeiten bleiben gleich, weiterer Abbau der alten Reifen ist nicht enthalten.',
        '  Jeder stoppt ab jetzt höchstens einmal und bekommt dabei frische Reifen.',
        '  Gezählt in ganzen Runden ab jetzt, „jetzt“ heißt an der nächsten Boxeneinfahrt. Der Verlust zählt ganz beim Stopp.',
        '  Verglichen wird direkt nach dem späteren Stopp. Was frische oder kalte Reifen danach ausmachen, ist nicht enthalten.',
        '  Spannen: alle Werte zugleich am günstigen und alle am ungünstigen Ende. Werte ohne ± gelten als genau.',
        '  Ein Undercut geht auf, wenn nach beiden Stopps vorn ist, wer zuerst gestoppt hat.',
    ] + [line for scenario in found for line in _scenario(scenario)])


def main(argv):
    def value(text):
        return Value(*map(float, text.split(':')))

    def stop(text):
        return None if text == 'nie' else int(text)

    parser = argparse.ArgumentParser(
        prog='python -m engineer.strategy.undercut',
        description='Undercut und Overcut als Simulation. Messwerte als Zahl oder Zahl:Halbbreite, etwa 1.5:0.2.')
    parser.add_argument('--gap', type=value, required=True,
                        help='Abstand jetzt in s, positiv: der Gegner ist vorn. Negativ mit =, etwa --gap=-1.5:0.2')
    parser.add_argument('--lap-time', type=value, required=True, help='eigene Rundenzeit auf alten Reifen in s')
    parser.add_argument('--their-lap-time', type=value, required=True, help='Rundenzeit des Gegners in s')
    parser.add_argument('--loss', type=value, required=True, help='eigener Verlust je Stopp in s')
    parser.add_argument('--their-loss', type=value, required=True, help='Verlust des Gegners je Stopp in s')
    parser.add_argument('--laps-left', type=int, required=True, help='Runden bis ins Ziel')
    parser.add_argument('--their-stops', type=stop, nargs='+', required=True, metavar='RUNDE',
                        help='angenommene Stopprunden des Gegners ab jetzt, 0 ist jetzt, oder nie')
    parser.add_argument('--gain', type=value, help='eigener Reifenvorteil in s je Runde, ohne Angabe unbekannt')
    parser.add_argument('--hold', type=int, help='Runden, die er hält, ohne Angabe unbekannt')
    parser.add_argument('--their-gain', type=value, help='Reifenvorteil des Gegners in s je Runde')
    parser.add_argument('--their-hold', type=int, help='Runden, die er hält')
    parser.add_argument('--cold', type=value, help='Verlust auf kalten Reifen in der ersten Runde nach dem Stopp in s, '
                                                   'soweit nicht schon im Verlust je Stopp')
    given = parser.parse_args(argv)
    try:
        duel = Duel(given.gap, Car(given.lap_time, given.loss, given.gain, given.hold),
                    Car(given.their_lap_time, given.their_loss, given.their_gain, given.their_hold), given.laps_left, given.cold)
        print(report(duel, scenarios(duel, given.their_stops)))
    except ValueError as error:
        parser.error(str(error))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
