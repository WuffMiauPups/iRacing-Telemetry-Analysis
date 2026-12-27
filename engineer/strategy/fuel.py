"""Fuel plan to the finish from the state at a line crossing.

    python -m engineer.strategy.fuel <.ibt file> [reserve in litres] [saving in percent]
"""

import math
import sys
from pathlib import Path

from engineer.replay.fuel import replay
from telemetry.recordings import read_ibt

EPS = 1e-6  # laps: 30 l at 3 l a lap are ten laps, not nine
# What a stop costs against driving on, by car and track: seconds without the fuel, litres per second.
# From recorded stops without a mandatory repair; a tyre change is not in it.
STOP_COST = {('Ferrari 296 GT3', 'monza full'): (21.5, 2.59),
             ('Ferrari 296 GT3', 'spa 2024 up'): (18.1, 2.59)}
# Seconds for four new tyres where the crew begins with them after the fuel, by car. The mean of six
# recorded stops, 19.9 to 22.7 s.
TYRE_TIME = {'Ferrari 296 GT3': 21.4}
# Seconds a car stands for a stop without any service, the litres a second that go in, and by how many seconds both may be
# wrong over a usual stop. Other GT3 cars lose as much as the Ferrari in official races, give or take a second.
SERVICE = {'Ferrari 296 GT3': (1.42, 2.595, 0.)}
GT3, OTHER = (1.42, 2.595, 1.), (1.5, 2.6, 4.)
FIELDS = ('range', 'rest', 'state', 'missing', 'stops', 'earliest', 'latest', 'add', 'note')


def standing(car):
    """The entry of SERVICE for a car, or what is likely for one that is not in there."""
    return SERVICE.get(car) or (GT3 if 'GT3' in car else OTHER)


def rule(refuel):
    """Why nothing is said about stops; None where filling up is allowed."""
    return None if refuel is True else 'Betankung verboten' if refuel is False else 'Reglement ungeklärt'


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
    known = None not in (fuel, per_lap, laps_left) and all(map(math.isfinite, (fuel, per_lap, laps_left)))
    if not known or per_lap <= 0 or laps_left < 1:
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
        out['note'] = rule(refuel)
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


def laps_with_stops(fuel, per_lap, laps_left, remaining, pace, cost, capacity=None, reserve=0.0, refuel=None, tyres=0.0):
    """The laps to go with the time of the stops taken off, and that time.

    `laps_left` is their number without a stop, `remaining` the seconds on the
    race clock, `pace` those of a lap and `cost` an entry of STOP_COST or None.
    `tyres` are the seconds every stop takes longer for new tyres.
    A lap more is driven as long as the laps before it and the stops they need
    fit into the clock. The number stays as it is, and the time is None, where
    no stop is needed or known to be allowed, where the cost is not known, and
    where the fuel lasts without a stop for the laps left with one, be it only
    into the reserve: a driver who leaves the stop out has more laps to do.
    """
    if not cost:
        return laps_left, None
    still, rate = cost
    for laps in range(laps_left, 0, -1):
        tried = plan(fuel, per_lap, laps, capacity, reserve, refuel)
        if not tried['stops'] or tried['state'] != 'fehlt':
            break
        seconds = tried['stops'] * (still + tyres) + tried['missing'] / rate
        if (laps - 1) * pace + seconds < remaining:
            return laps, seconds
    return laps_left, None


def saving(fuel, per_lap, laps_left, capacity=None, reserve=0.0, refuel=None, limit=None):
    """What would have to be saved per lap to get by with one stop less.

    Aimed at is one stop less than plan() gives, and none where plan() gives
    no stops. `saving` is the litres per lap and `share` the part of the fuel
    per lap that has to go for that; `stops` is what is left to do then, which
    can be fewer than aimed at. `limit` is the part the driver can save;
    `target`, the fuel per lap to aim at, is only given where `limit` is known
    and `share` is within it.
    """
    out = dict.fromkeys(('target', 'saving', 'share', 'stops', 'note'))
    now = plan(fuel, per_lap, laps_left, capacity, reserve, refuel)
    if now['state'] in (None, 'leer'):
        out['note'] = now['note']
    elif now['state'] == 'reicht':
        out['note'] = 'reicht ohne Sparen'
    elif fuel <= reserve:
        out['note'] = 'Tank unter der Reserve'
    else:
        goal = now['stops'] - 1 if now['stops'] else 0
        if goal:
            # Every length of the first stint; the rest is shared out over full tanks.
            best = max(min((fuel - reserve) / first, (capacity - reserve) / math.ceil((laps_left - first) / goal))
                       for first in range(1, laps_left - goal + 1))
        else:
            best = (fuel - reserve) / laps_left
        out.update(saving=per_lap - best, share=(per_lap - best) / per_lap,
                   stops=plan(fuel, best, laps_left, capacity, reserve, refuel)['stops'] if goal else 0)
        if limit is None:
            out['note'] = 'Sparpotenzial unbekannt'
        elif out['share'] > limit + EPS:
            out['note'] = 'über dem Sparpotenzial'
        else:
            out['target'] = best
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


def report_saving(rows, capacity, reserve, limit):
    """What one lap more would ask the driver to save, after every lap."""
    lines = [f"{'Runde':>5}{'Mittel':>8}{'Ersparnis':>11}{'Anteil':>8}{'Sparziel':>10}  Grund"]
    for row in rows:
        if row['laps_left'] is None:
            continue
        result = saving(row['fuel'], row['per_lap'], row['laps_left'] + 1, capacity, reserve, limit=limit)
        lines.append(f"{row['lap']:>5}{row['per_lap']:>8.3f}"
                     + (f"{'-':>11}{'-':>8}" if result['saving'] is None
                        else f"{result['saving']:>11.3f}{result['share'] * 100:>7.1f}%")
                     + (f"{'-':>10}" if result['target'] is None else f"{result['target']:>10.3f}")
                     + (f"  {result['note']}" if result['note'] else ''))
    return '\n'.join(lines)


def main(argv):
    try:
        reserve = float(argv[1]) if argv[1:] else 0.0
        limit = float(argv[2]) / 100 if argv[2:] else None
    except ValueError:
        reserve = -1.0
    if not 1 <= len(argv) <= 3 or reserve < 0 or (argv[2:] and not 0 <= limit <= 1):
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
    if limit is not None:
        print()
        print(f'Nötige Ersparnis je Runde, falls eine Runde dazukommt und die Reserve bleiben soll. Sparpotenzial laut Angabe: {limit * 100:.1f} %.')
        print('Wie viel sich sparen lässt, ist nicht gemessen; die Angabe kommt vom Aufruf.')
        print(report_saving(rows, capacity, reserve, limit))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
