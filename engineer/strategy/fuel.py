"""Fuel plan to the finish from the state at a line crossing.

    python -m engineer.strategy.fuel <.ibt file> [reserve in litres]
"""

import math
import sys
from pathlib import Path

from engineer.replay.fuel import replay
from telemetry.recordings import read_ibt

EPS = 1e-6  # laps: 30 l at 3 l a lap are ten laps, not nine
FIELDS = ('range', 'rest', 'state', 'missing', 'stops', 'earliest', 'latest', 'add', 'note')


def plan(fuel, per_lap, laps_left, capacity=None, reserve=0.0, refuel=None):
    """What the fuel in the tank means for the laps to go.

    The reserve is to be in the tank at every line where the car stops and
    at the finish. A stop is made at the end of a lap, the next lap at the
    earliest and the lap before the last at the latest. `refuel` is True
    where filling up is allowed, False where it is forbidden and None where
    the rules are not known; only True gives stops. `earliest` and `latest`
    are the laps, counted from now, of the first stop with the fewest stops;
    `add` is what goes in at the latest one.
    """
    out = dict.fromkeys(FIELDS)
    if None in (fuel, per_lap, laps_left) or per_lap <= 0 or laps_left < 1:
        out['note'] = 'Daten fehlen'
        return out
    if fuel <= 0:
        out.update(state='leer', note='Tank leer')
        return out
    kept = (fuel - reserve) / per_lap + EPS  # laps that leave the reserve
    out.update(range=fuel / per_lap, rest=fuel - laps_left * per_lap,
               missing=max(0.0, laps_left * per_lap + reserve - fuel),
               state='reicht' if kept >= laps_left else 'Reserve' if fuel / per_lap + EPS >= laps_left else 'fehlt')
    if out['state'] == 'reicht':
        out.update(missing=0.0, stops=0)
    elif refuel is not True:
        out['note'] = 'Betankung verboten' if refuel is False else 'Reglement ungeklärt'
    elif capacity is None:
        out['note'] = 'Tankvolumen fehlt'
    else:
        first = math.floor(kept)
        stint = math.floor((capacity - reserve) / per_lap + EPS)
        if first < 1 or stint < 1:
            out['note'] = 'kein Stopp hält die Reserve'
        else:
            # first is below laps_left here, and the stops to come fit behind it:
            # there are at most laps_left - first of them.
            stops = math.ceil((laps_left - first) / stint)
            out.update(stops=stops, latest=first, earliest=max(1, laps_left - stops * stint),
                       add=min(out['missing'], capacity - (fuel - first * per_lap)))
    return out


def table(rows, capacity, reserve):
    """The plan after every lap of a fuel replay, as is and with one lap more."""
    return [(row, plan(row['fuel'], row['per_lap'], row['laps_left'], capacity, reserve),
             plan(row['fuel'], row['per_lap'], row['laps_left'] + 1, capacity, reserve))
            for row in rows if row['laps_left'] is not None]


def report(entries):
    def number(value, width, places=3):
        return f"{'-':>{width}}" if value is None else f'{value:>{width}.{places}f}'

    def cells(result):
        return number(result['rest'], 9) + f"{result['state'] or '-':>9}" + number(result['missing'], 8)

    lines = [f"{'Runde':>5}{'Tank':>9}{'Mittel':>8}{'noch':>6}{'Reichw.':>9}"
             f"{'Rest':>9}{'Zustand':>9}{'fehlt':>8}   +1 Runde:{'Rest':>9}{'Zustand':>9}{'fehlt':>8}"]
    for row, now, more in entries:
        lines.append(f"{row['lap']:>5}{row['fuel']:>9.3f}{row['per_lap']:>8.3f}{row['laps_left']:>6}"
                     f"{number(now['range'], 9, 2)}{cells(now)}{'':>12}{cells(more)}")
    return '\n'.join(lines)


def main(argv):
    try:
        reserve = float(argv[1]) if argv[1:] else 0.0
    except ValueError:
        reserve = -1.0
    if not 1 <= len(argv) <= 2 or reserve < 0:
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    try:
        meta, data = read_ibt(Path(argv[0]))
        if 'Race' not in meta['sessions']:
            raise ValueError('Die Aufzeichnung enthält kein Rennen')
        whole, rows = replay(data, meta['sessions'].index('Race'), meta['hz'])
    except (OSError, ValueError) as e:
        print(e)
        return 1
    info = meta.get('session', {})
    capacity = float(info.get('DriverCarFuelMaxLtr') or 0) * float(info.get('DriverCarMaxFuelPct') or 0) or None
    print(f'Aufzeichnung: {Path(argv[0]).name}')
    print(f'Reserve: {reserve:.3f} l · Tankvolumen: ' + (f'{capacity:.3f} l' if capacity else 'unbekannt'))
    print('Betankung: Reglement ungeklärt, deshalb keine Stopp-Angaben.')
    print('Zustand: reicht, wenn im Ziel mindestens die Reserve bleibt; Reserve, wenn weniger, aber nicht unter 0; sonst fehlt.')
    print(report(table(rows, capacity, reserve)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
