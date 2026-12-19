"""Several drives side by side: lap times, fuel, braking, sections, ride heights, tyres.

    python -m engineer.aero.report <.ibt file> <.ibt file> [more .ibt files]
        [--runden 2-6] [--meter 350 650 1900 3600 4850]

Laps carry the value of the channel Lap, the out lap is 0. --runden takes one
range for all recordings or one range per recording. Every time comes from the
tick counter at an interpolated place, so the sections add up to the lap time.
The figures describe what was driven; they name no winner and recommend nothing.
"""

import argparse
import re
import struct
import sys
from itertools import combinations
from pathlib import Path

import numpy as np

from engineer.aero.setups import differences
from engineer.aero.windows import (JUMP, LAP_CHANNELS, UNITS, check_units, lap_range, laps, need,
                                   windows)
from engineer.data.stops import STANDING
from telemetry.recordings import read_ibt

HZ = 60             # SessionTick counts sixty times a second
OFF_TRACK = 2.0     # seconds in one piece; running wide at a corner exit stays below
LOOSE = .5          # seconds in one piece on one of these grounds; our own setting
# The sim's list of track surfaces; asphalt, concrete, paint, kerbs and astroturf are not loose.
GROUNDS = {**dict.fromkeys(range(15, 19), 'Gras'), **dict.fromkeys(range(19, 23), 'Erde'),
           23: 'Sand', 24: 'Kies', 25: 'Kies'}
BRAKING = .05       # share of the brake pedal at which braking begins
FULL = .98          # share of the throttle above which it counts as full
APART = 100.0       # metres without a braking point that separate two zones
STRONG = 30.0       # km/h a braking has to take off, as the median of the laps
MIN_LAPS = 3        # fewer laps say nothing about their spread
LAST = 3
PIECE = 'nicht von Linie zu Linie'     # the reason laps() gives

WHEELS = {'LF': 'vorne links', 'RF': 'vorne rechts', 'LR': 'hinten links', 'RR': 'hinten rechts'}
# Per quantity: the parts whose mean it is, and the unit of the channel table.
TYRES = {'pressure': (('pressure',), 'kPa'), 'surface': (('tempL', 'tempM', 'tempR'), 'C'),
         'carcass': (('tempCL', 'tempCM', 'tempCR'), 'C')}
QUANTITIES = {
    'time': ('Rundenzeit', 's', 3), 'fuel': ('Verbrauch', 'l', 3),
    'top': ('Höchsttempo', 'km/h', 2), 'braking': ('Bremsbeginn', 'm', 1),
    'section': ('Abschnitt', 's', 3), 'speed': ('Tempo im Fenster', 'km/h', 2),
    'front': ('Höhe vorne', 'mm', 2), 'rear': ('Höhe hinten', 'mm', 2),
    'pressure': ('Reifendruck am Rundenbeginn', 'kPa', 1),
    'surface': ('Reifentemperatur Oberfläche am Rundenbeginn', '°C', 1),
    'carcass': ('Reifentemperatur Karkasse am Rundenbeginn', '°C', 1)}
RULE = ('Regel für „nicht unterscheidbar“: Der Unterschied zweier Mittel ist nicht größer als die '
        'Grenze, oder eine Seite\nhat weniger als 3 Runden. Grenze ist der größte dieser drei Werte: '
        'Streuung der einen Seite, Streuung der anderen,\n2 mal Wurzel aus (Streuung² / Runden der '
        'einen + Streuung² / Runden der anderen). Streuung ist die\nStandardabweichung der einzelnen '
        'Runden (mit n - 1). Das ist eine Faustregel und kein Signifikanztest: Bei so\nvielen Werten '
        'liegen einzelne Unterschiede auch zufällig darüber, und woher ein Unterschied kommt, sagt '
        'sie nicht.')


def read(path):
    """A recording with the track states its session text names; read_ibt drops those."""
    path = Path(path)
    meta, data = read_ibt(path)
    check_units(meta['units'])
    expected = {'FuelLevel': 'l', **{wheel + part: unit for wheel in WHEELS
                                     for parts, unit in TYRES.values() for part in parts}}
    wrong = [f"{name} in {meta['units'][name]} statt {unit}" for name, unit in expected.items()
             if meta['units'].get(name, unit) != unit]
    if wrong:
        raise ValueError('Unerwartete Einheit: ' + ', '.join(wrong))
    if meta['hz'] != HZ:
        raise ValueError(f"{path.name} hat {meta['hz']} statt {HZ} Zeilen je Sekunde")
    need(data, (*LAP_CHANNELS, *UNITS, 'FuelLevel'))
    with path.open('rb') as stream:
        size, start = struct.unpack('<16x2i', stream.read(24))
        stream.seek(start)
        text = stream.read(size).decode('latin-1')
    states = re.findall(r'^ +SessionTrackRubberState: *([^\r\n]*)', text, re.M)
    return {'name': path.name, 'meta': meta, 'data': data, 'rubber': states}


def off_track(data, begin, end):
    """(seconds, metre where it begins) of the longest stretch off the track, and the same
    with the names of the grounds for the longest one on loose ground, None without it."""
    # 3 is on track, 1 and 2 belong to the pits, 0 is off track, -1 not in the world.
    off = np.asarray(data['PlayerTrackSurface'][begin:end]) < 1

    def longest(mask):
        edges = np.flatnonzero(np.diff(np.r_[0, mask.astype(int), 0]))
        lengths = edges[1::2] - edges[::2]
        k = lengths.argmax() if len(lengths) else None
        return (0, 0) if k is None else (edges[2 * k], edges[2 * k + 1])

    start, stop = longest(off)
    whole = (float(stop - start) / HZ, float(data['LapDist'][begin + start]) if stop else None)
    if 'PlayerTrackSurfaceMaterial' not in data:
        return whole, None
    material = np.asarray(data['PlayerTrackSurfaceMaterial'][begin:end])
    start, stop = longest(off & np.isin(material, list(GROUNDS)))
    if not stop:
        return whole, None
    names = dict.fromkeys(GROUNDS[m] for m in material[start:stop].tolist())
    return whole, (float(stop - start) / HZ, '/'.join(names), float(data['LapDist'][begin + start]))


def select(data, first, last):
    """{lap number: lap} for first ... last; reason is '' for a lap that counts."""
    tick = np.asarray(data['SessionTick']).astype(np.int64)
    speed = np.asarray(data['Speed'])
    distance = np.asarray(data['LapDist'], dtype=float)
    length = track_length(data)
    result = {number: {'reason': 'nicht aufgezeichnet'} for number in range(first, last + 1)}
    for index, lap in enumerate(laps(data)):
        number, begin, end = lap['lap'], lap['begin'], lap['end']
        if number not in result:
            continue
        lap.update(index=index, off=None, loose=None)
        if not lap['reason']:
            if 'PlayerTrackSurface' in data:
                lap['off'], lap['loose'] = off_track(data, begin, end)
            # laps() does not look at the step over the line: a car put back into the
            # pits can land behind it.
            over = [distance[row] + length - distance[row - 1] for row in (begin, end)]
            if end + 2 > len(tick):
                lap['reason'] = 'Aufzeichnung endet auf der Linie'
            elif (np.diff(tick[begin - 1:end + 2]) != 1).any():
                lap['reason'] = 'Ticklücke'
            elif max(over) > JUMP:
                lap['reason'] = 'Positionssprung'
            elif (speed[begin:end] < STANDING).any():
                lap['reason'] = 'Stand'
            elif lap['off'] and lap['off'][0] > OFF_TRACK:
                lap['reason'] = 'neben der Strecke, {:.2f} s ab Meter {:.0f}'.format(*lap['off'])
            elif lap['loose'] and lap['loose'][0] >= LOOSE:
                lap['reason'] = ('neben der Strecke, {:.2f} s auf {} ab Meter {:.0f}'
                                 .format(*lap['loose']))
        known = result[number]
        if not lap['reason'] and not known['reason']:
            raise ValueError(f'Runde {number} gibt es in der Aufzeichnung zweimal')
        # A number can also stand on a piece of a lap; the whole lap or its reason counts.
        if not lap['reason'] or known['reason'] in ('nicht aufgezeichnet', PIECE):
            result[number] = lap
    return result


def track_length(data):
    position = np.asarray(data['LapDistPct'], dtype=float)
    inside = position > .5
    return float(np.median(np.asarray(data['LapDist'], dtype=float)[inside] / position[inside]))


def at(distance, values, metre):
    """The value where the distance first reaches this metre, between two rows."""
    k = int(np.argmax(distance >= metre))
    share = (metre - distance[k - 1]) / (distance[k] - distance[k - 1])
    return float(values[k - 1] + share * (values[k] - values[k - 1]))


def brakings(data, lap):
    """(metre where the brake passes 5 %, km/h lost until the next full throttle)
    for every braking that follows full throttle."""
    rows = slice(lap['begin'], lap['end'])
    distance, brake, throttle = (np.asarray(data[name][rows], dtype=float)
                                 for name in ('LapDist', 'Brake', 'Throttle'))
    speed = np.asarray(data['Speed'][rows], dtype=float) * 3.6
    full = throttle > FULL
    result, free = [], 0
    for i in np.flatnonzero((brake[1:] > BRAKING) & (brake[:-1] <= BRAKING)) + 1:
        if not full[free:i].any():
            continue
        # The pedals can overlap: the braking ends when only the throttle is left.
        ends = np.flatnonzero(full[i:] & (brake[i:] <= BRAKING))
        free = i + ends[0] if len(ends) else len(full)
        result.append((at(brake[i - 1:i + 1], distance[i - 1:i + 1], BRAKING),
                       float(speed[i] - speed[i:free].min())))
    return result


def zones(recordings):
    """Braking zones out of the brakings of every recording and lap.

    A zone ends where no braking follows within APART metres. Its fixed metre is
    the rounded median of all laps. points holds the braking point per
    (recording, lap); the strongest one if a lap brakes twice in a zone.
    """
    found = sorted((metre, lost, (r, number)) for r, driven in enumerate(recordings)
                   for number, events in driven.items() for metre, lost in events)
    groups = []
    for event in found:
        if not groups or event[0] - groups[-1][-1][0] > APART:
            groups.append([])
        groups[-1].append(event)
    result = []
    for group in groups:
        strongest = {key: (lost, metre) for metre, lost, key in sorted(group, key=lambda e: e[1])}
        lost = float(np.median([lost for lost, _ in strongest.values()]))
        if lost >= STRONG:
            result.append({'metre': round(float(np.median([m for _, m in strongest.values()]))),
                           'lost': lost, 'points': {k: m for k, (_, m) in strongest.items()}})
    return result


def tyres(data, lap):
    """First row behind the line. A channel that stands still all lap is not measured."""
    rows = slice(lap['begin'], lap['end'])
    result = {}
    for quantity, (parts, _) in TYRES.items():
        for wheel, place in WHEELS.items():
            names = [wheel + part for part in parts]
            moving = all(name in data and np.ptp(data[name][rows]) > 0 for name in names)
            result[quantity, place] = float(np.mean([float(data[name][lap['begin']])
                                                     for name in names])) if moving else None
    return result


def lap_values(data, lap, length, borders, heights):
    """{(quantity, place): value} of one lap, without the braking points."""
    begin, end = lap['begin'], lap['end']
    # One row before the line and up to two behind the next: LapDist can still be
    # slightly below zero in the first row of a lap.
    rows = slice(begin - 1, end + 2)
    distance = np.array(data['LapDist'][rows], dtype=float)
    distance[0] -= length
    distance[end - begin + 1:] += length
    tick = np.asarray(data['SessionTick'][rows], dtype=float)
    fuel = np.asarray(data['FuelLevel'][rows], dtype=float)
    times = [at(distance, tick, metre) / HZ for metre in (0, *borders, length)]
    names = ['Linie', *(f'Meter {metre}' for metre in borders), 'Linie']
    return {('time', ''): times[-1] - times[0],
            ('fuel', ''): at(distance, fuel, 0) - at(distance, fuel, length),
            ('top', ''): float(np.max(data['Speed'][begin:end])) * 3.6,
            **{('section', f'{a} bis {b}'): late - early
               for a, b, early, late in zip(names, names[1:], times, times[1:])},
            **{(name, f"Meter {e['metre']:g}"): e[name]
               for name in ('speed', 'front', 'rear') for e in heights},
            **tyres(data, lap)}


def evaluate(recordings, ranges, metres):
    """Laps, zones and {(quantity, place): [{lap: value} per recording]}."""
    if len({r['meta']['track'] for r in recordings}) > 1:
        raise ValueError('Verschiedene Strecken: '
                         + ', '.join(sorted({r['meta']['track'] for r in recordings})))
    if len({r['meta']['car'] for r in recordings}) > 1:
        raise ValueError('Verschiedene Autos: '
                         + ', '.join(sorted({r['meta']['car'] for r in recordings})))
    selected, driven = [], []
    for recording, (first, last) in zip(recordings, ranges):
        chosen = select(recording['data'], first, last)
        valid = {number: lap for number, lap in chosen.items() if not lap['reason']}
        if not valid:
            reasons = '; '.join(f"Runde {n}: {lap['reason']}" for n, lap in chosen.items())
            raise ValueError(f"Keine gültige Runde in {recording['name']}: {reasons}")
        selected.append(chosen)
        driven.append(valid)
    found = zones([{number: brakings(r['data'], lap) for number, lap in valid.items()}
                   for r, valid in zip(recordings, driven)])
    count = sum(map(len, driven))
    common = [zone for zone in found if len(zone['points']) == count]
    borders = [zone['metre'] for zone in common]
    values, gaps = {}, []
    for i, (recording, valid) in enumerate(zip(recordings, driven)):
        data = recording['data']
        length = track_length(data)
        entries = windows(data, metres)     # in the order of laps(), then of the metres
        for number, lap in valid.items():
            heights = entries[lap['index'] * len(metres):(lap['index'] + 1) * len(metres)]
            gaps += [(i, number, e['metre'], e['reason']) for e in heights if e['reason']]
            found_here = {**lap_values(data, lap, length, borders, heights),
                          **{('braking', f"Zone bei Meter {zone['metre']}"): zone['points'][i, number]
                             for zone in common}}
            for key, value in found_here.items():
                values.setdefault(key, [{} for _ in recordings])[i][number] = value
    order = list(QUANTITIES)
    return {'selected': selected, 'driven': driven, 'zones': found, 'count': count,
            'values': dict(sorted(values.items(), key=lambda item: order.index(item[0][0]))),
            'gaps': gaps}


def spread(values):
    return float(np.std(values, ddof=1)) if len(values) > 1 else None


def compared(first, second):
    """(difference of the means, limit of the rule, distinguishable); see RULE."""
    if not first or not second:
        return None, None, False
    difference = float(np.mean(second) - np.mean(first))
    if min(len(first), len(second)) < MIN_LAPS:
        return difference, None, False
    a, b = spread(first), spread(second)
    limit = max(a, b, 2 * (a ** 2 / len(first) + b ** 2 / len(second)) ** .5)
    return difference, limit, abs(difference) > limit


def conditions(recording, valid):
    """What was measured over the laps that count, and what the session text says."""
    meta, data = recording['meta'], recording['data']
    rows = np.concatenate([np.arange(lap['begin'], lap['end']) for lap in valid.values()])
    first = next(iter(valid.values()))

    def mean(name, unit):
        return f'{np.mean(data[name][rows], dtype=float):.1f} {unit}' if name in data else 'nicht gemessen'

    direction = 'nicht gemessen'
    if 'WindDir' in data:
        angle = np.asarray(data['WindDir'][rows], dtype=float)
        mean_angle = np.degrees(np.arctan2(np.sin(angle).mean(), np.cos(angle).mean()))
        direction = f'{round(float(mean_angle)) % 360}°'
    number = first['session']

    def session(texts):
        return texts[number] if 0 <= number < len(texts) else 'unbekannt'

    text = meta['session']
    return {'Tank am Anfang der Aufzeichnung': f"{float(data['FuelLevel'][0]):.1f} l",
            'Tank am Beginn der ersten gültigen Runde':
                f"{float(data['FuelLevel'][first['begin']]):.1f} l",
            'Lufttemperatur': mean('AirTemp', '°C'),
            'Streckentemperatur': mean('TrackTempCrew', '°C'),
            'Wind': mean('WindVel', 'm/s'), 'Windrichtung': direction,
            'Streckenzustand (Gummi)': session(recording['rubber']),
            'Sitzungsart': session(meta['sessions']),
            'Simulationsversion': text.get('BuildVersion', 'unbekannt'),
            'Fahrzeugversion': text.get('DriverCarVersion', 'unbekannt'),
            'Streckenversion': text.get('TrackVersion', 'unbekannt')}


def warnings(recordings, driven):
    lines, same = [], []
    found = [conditions(r, valid) for r, valid in zip(recordings, driven)]
    for name in found[0]:
        texts = [c[name] for c in found]
        if len(set(texts)) > 1:
            lines.append(f'WARNUNG {name}: '
                         + ' · '.join(f'[{i}] {text}' for i, text in enumerate(texts, 1)))
        else:
            same.append(f'{name} {texts[0]}')
    setups = [r['meta']['setup'] for r in recordings]
    for i, settings in enumerate(setups, 1):
        if not settings:
            lines.append(f'WARNUNG Setup: keine Einstellungen in [{i}], Vergleich nicht möglich')
    differing = False
    for a, b in combinations(range(len(setups)), 2):
        names = [name for name, _, _ in differences(setups[a], setups[b])]
        if setups[a] and setups[b] and names:
            differing = True
            lines.append(f'WARNUNG Setup [{a + 1}] gegen [{b + 1}]: {len(names)} verschiedene '
                         f"Einstellungen: {', '.join(names)}")
        elif setups[a] and setups[b]:
            same.append(f'Setup [{a + 1}] und [{b + 1}]')
    if differing:
        lines.append('  Höhen, Radlasten und Sturz im Setup-Teil können vom Zustand des Autos kommen; '
                     'ein Unterschied dort ist\n  nicht sicher ein anderes Setup. Die Werte zeigt '
                     'python -m engineer.aero.setups mit zwei Aufzeichnungen.')
    return lines, same


def lap_lines(recordings, result, ranges):
    lines = []
    for i, (recording, chosen, (first, last)) in enumerate(
            zip(recordings, result['selected'], ranges), 1):
        lines.append(f"[{i}] {recording['name']}: Runden {first}-{last}, "
                     f"gültig {len(result['driven'][i - 1])} von {len(chosen)}")
        if 'PlayerTrackSurface' not in recording['data']:
            lines.append('    neben der Strecke: nicht gemessen')
        elif 'PlayerTrackSurfaceMaterial' not in recording['data']:
            lines.append(f'    Untergrund: nicht gemessen, es gilt nur die Regel mit {OFF_TRACK:g} s')
        for number, lap in chosen.items():
            if lap['reason']:
                lines.append(f"    Runde {number} fehlt: {lap['reason']}")
            elif lap['off'] and lap['off'][0]:
                lines.append('    Runde {} zählt, war aber {:.2f} s neben der Strecke ab Meter {:.0f}'
                             .format(number, *lap['off'])
                             + (', auf losem Grund {:.2f} s ({}) ab Meter {:.0f}'
                                .format(*lap['loose']) if lap['loose'] else ''))
    return lines


def block(quantity, place, sides, result, ranges):
    label, unit, digits = QUANTITIES[quantity]
    title = f"{label}{', ' if place else ''}{place} ({unit})"
    used = [[v for v in side.values() if v is not None] for side in sides]
    if not any(used):
        missing = 'nicht gemessen' if quantity in TYRES else 'keine Runde erfüllt das Fenster'
        return [f'{title}: {missing}']
    late = [[v for number, v in side.items() if v is not None and number > last - LAST]
            for side, (_, last) in zip(sides, ranges)]

    def show(value, sign=''):
        return '-' if value is None else f'{value:{sign}.{digits}f}'

    def mean(values):
        return np.mean(values) if values else None

    lines = [title, f"  {'':<4}{'Runden':>7}{'Mittel':>10}{'Median':>10}{'Streuung':>10}"
                    f"  | letzte {LAST}: Runden{'Mittel':>10}{'Streuung':>10}  | einzelne Runden"]
    for i, (side, chosen, values, end) in enumerate(zip(sides, result['selected'], used, late), 1):
        if not values:
            lines.append(f"  [{i}] {'nicht gemessen' if quantity in TYRES else 'keine Runde'}")
            continue
        lines.append(f'  [{i}] {len(values):>7}{show(mean(values)):>10}{show(np.median(values)):>10}'
                     f'{show(spread(values)):>10}  |{len(end):>17}{show(mean(end)):>10}'
                     f"{show(spread(end)):>10}  |{''.join(f'{show(side.get(n)):>9}' for n in chosen)}")
    if quantity == 'time':
        best = [min(side, key=side.get) for side in sides]
        lines.append('  beste Runde: ' + ' · '.join(
            f'[{i}] {show(side[number])} (Runde {number})'
            for i, (side, number) in enumerate(zip(sides, best), 1)))
    for a, b in combinations(range(len(sides)), 2):
        parts = []
        for group in (used, late):
            difference, limit, distinguishable = compared(group[a], group[b])
            if difference is None:
                parts.append('unbekannt')
            elif distinguishable:
                parts.append(f"{show(difference, '+')} über der Grenze {show(limit)}")
            else:
                bound = 'zu wenige Runden' if limit is None else f'Grenze {show(limit)}'
                parts.append(f"{show(difference, '+')} nicht unterscheidbar ({bound})")
        lines.append(f'  [{b + 1}] minus [{a + 1}]: {parts[0]} | letzte {LAST}: {parts[1]}')
    return lines


def report(recordings, ranges, metres):
    result = evaluate(recordings, ranges, metres)
    lines, same = warnings(recordings, result['driven'])
    lines.append('Gleich in der gezeigten Rundung: ' + ' · '.join(same) if same else 'Nichts davon ist gleich.')
    lines += ['', *lap_lines(recordings, result, ranges)]
    lines += [f'Eine Runde fehlt, wenn das Auto länger als {OFF_TRACK:g} s am Stück neben der Strecke war '
              f'oder dort mindestens {LOOSE:g} s',
              'am Stück auf Gras, Erde, Sand oder Kies. Beide Grenzen sind eigene Festlegungen, '
              'keine Vorgaben der Simulation.']
    lines += ['', RULE, '',
              f'Bremszonen: Bremse über {BRAKING * 100:g} % nach Gas über {FULL * 100:g} %, im Median '
              f'mindestens {STRONG:g} km/h Tempoverlust. Gewertet, wenn in jeder gültigen Runde.']
    for zone in result['zones']:
        number = len(zone['points'])
        lines.append(f"  Meter {zone['metre']}: {zone['lost']:.0f} km/h, in {number} von "
                     f"{result['count']} Runden"
                     + ('' if number == result['count'] else ', nicht gewertet'))
    if not result['zones']:
        lines.append('  keine gefunden')
    lines += ['Fenster für Tempo und Höhen: ±10 m, alle Zeilen mit Gas über 98 %, Bremse unter 1 %, '
              'Tempo über 220 km/h.',
              'Einzelwerte stehen in der Reihenfolge der gewählten Runden, - heißt fehlt. '
              f'„Letzte {LAST}“ sind die letzten {LAST} gewählten Rundennummern.']
    lines += [f'  ohne Wert: [{i + 1}] Runde {number}, Meter {metre:g}: {reason}'
              for i, number, metre, reason in result['gaps']]
    for (quantity, place), sides in result['values'].items():
        lines += ['', *block(quantity, place, sides, result, ranges)]
    return '\n'.join(lines)


def main(argv):
    parser = argparse.ArgumentParser(prog='python -m engineer.aero.report')
    parser.add_argument('files', nargs='+')
    parser.add_argument('--runden', nargs='+', type=lap_range, default=[(2, 6)],
                        help='Werte des Kanals Lap, die Outlap ist 0; ein Bereich für alle '
                             'oder einer je Aufzeichnung')
    parser.add_argument('--meter', nargs='+', type=float, default=[350, 650, 1900, 3600, 4850])
    args = parser.parse_args(argv)
    if len(args.runden) not in (1, len(args.files)):
        parser.error('--runden braucht einen Bereich oder einen je Aufzeichnung')
    ranges = args.runden * (len(args.files) if len(args.runden) == 1 else 1)
    try:
        print(report([read(path) for path in args.files], ranges, args.meter))
    except (OSError, ValueError) as e:
        print(e)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
