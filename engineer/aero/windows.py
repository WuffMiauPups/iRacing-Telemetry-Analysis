"""Mean speed and ride heights at fixed places of the track, lap by lap.

    python -m engineer.aero.windows <.ibt file> [more .ibt files] --meter 650 1900
        [--runden 3-12] [--fenster 10] [--gas 98] [--bremse 1] [--tempo 220]

Laps carry the value of the channel Lap: the out lap is 0, so the third lap
after leaving the pits is 2. One recording gives the table of its laps, several give the comparison at the
same metres. The figures describe what was driven; they recommend nothing.
"""

import argparse
import sys
from itertools import combinations
from pathlib import Path

import numpy as np

from telemetry.recordings import read_ibt

# The unit texts of the sim's channel table. Its "%" is a share from 0 to 1.
UNITS = {'LapDist': 'm', 'LapDistPct': '%', 'Speed': 'm/s', 'Throttle': '%',
         'Brake': '%', 'LFrideHeight': 'm', 'RFrideHeight': 'm',
         'LRrideHeight': 'm', 'RRrideHeight': 'm'}
LAP_CHANNELS = ('SessionTick', 'SessionNum', 'Lap', 'LapDist', 'LapDistPct', 'OnPitRoad')
JUMP = 3.0  # metres per tick: 648 km/h at 60 Hz, no car does that
QUANTITIES = {'speed': ('Tempo', 'km/h'), 'front': ('Höhe vorne', 'mm'),
              'rear': ('Höhe hinten', 'mm')}


def need(data, names):
    missing = [name for name in names if name not in data]
    if missing:
        raise ValueError('Nicht auswertbar, es fehlt ' + ', '.join(missing))


def check_units(units):
    """Refuse a recording whose channel table names other units than expected."""
    wrong = [f'{name} in {units[name]} statt {unit}' for name, unit in UNITS.items()
             if units.get(name, unit) != unit]
    if wrong:
        raise ValueError('Unerwartete Einheit: ' + ', '.join(wrong))


def laps(data):
    """Every stretch between two line crossings; reason is '' for a lap driven
    completely, from line to line without the pit lane.

    The cuts come from the position, the number from the channel Lap: shortly
    after a race start that channel can fall back to 0 for about a second
    inside a lap, so the value most rows carry counts.
    """
    need(data, LAP_CHANNELS)
    tick = np.asarray(data['SessionTick']).astype(np.int64)
    session = np.asarray(data['SessionNum'])
    number = np.asarray(data['Lap'])
    distance = np.asarray(data['LapDist'], dtype=float)
    position = np.asarray(data['LapDistPct'], dtype=float)
    pit = np.asarray(data['OnPitRoad']).astype(bool)
    same = session[1:] == session[:-1]
    jump = np.abs(np.diff(distance)) > JUMP * np.maximum(1, np.diff(tick))
    lines = np.flatnonzero(same & (position[:-1] > .9) & (position[1:] < .1)) + 1
    changes = np.flatnonzero(~same) + 1
    cuts = np.unique(np.r_[0, lines, changes, len(number)])
    crossed = set(lines.tolist())
    result = []
    for begin, end in zip(cuts.tolist(), cuts[1:].tolist()):
        values, counts = np.unique(number[begin:end], return_counts=True)
        if begin not in crossed or end not in crossed:
            reason = 'nicht von Linie zu Linie'
        elif pit[begin:end].any():
            reason = 'Boxengasse'
        elif jump[begin:end - 1].any():
            reason = 'Positionssprung'
        else:
            reason = ''
        result.append({'session': int(session[begin]), 'lap': int(values[counts.argmax()]),
                       'begin': begin, 'end': end, 'reason': reason})
    return result


def windows(data, metres, half=10, throttle=98, brake=1, speed=220):
    """One entry per lap and metre with the means over the rows whose LapDist
    lies within metre ± half.

    Throttle and brake limits are in percent, the speed limit in km/h. All rows
    of the window have to keep them, otherwise the means are None and the reason
    says why. Ride heights are the mean of left and right in mm.
    """
    need(data, (*LAP_CHANNELS, *UNITS))
    position = np.asarray(data['LapDistPct'], dtype=float)
    distance = np.asarray(data['LapDist'], dtype=float)
    inside = position > .5
    length = np.median(distance[inside] / position[inside]) if inside.any() else np.inf
    for metre in metres:
        if metre - half < 0 or metre + half > length:
            raise ValueError(f'Das Fenster um Meter {metre:g} reicht über die Start-Ziel-Linie')
    tick = np.asarray(data['SessionTick']).astype(np.int64)
    kmh = np.asarray(data['Speed'], dtype=float) * 3.6
    front = (np.asarray(data['LFrideHeight'], dtype=float)
             + np.asarray(data['RFrideHeight'], dtype=float)) / 2 * 1000
    rear = (np.asarray(data['LRrideHeight'], dtype=float)
            + np.asarray(data['RRrideHeight'], dtype=float)) / 2 * 1000
    # Limits are compared in the channel's own precision: 98 % stored as a
    # 32-bit number is slightly more than .98.
    conditions = (
        (f'Gas nicht über {throttle:g} %', np.asarray(data['Throttle']) > throttle / 100),
        (f'Bremse nicht unter {brake:g} %', np.asarray(data['Brake']) < brake / 100),
        (f'Tempo nicht über {speed:g} km/h', kmh > speed))
    result = []
    for lap in laps(data):
        begin, end = lap['begin'], lap['end']
        for metre in metres:
            rows = begin + np.flatnonzero(np.abs(distance[begin:end] - metre) <= half)
            if lap['reason']:
                reasons = [lap['reason']]
            elif not len(rows):
                reasons = ['keine Messzeile im Fenster']
            else:
                reasons = [text for text, kept in conditions if not kept[rows].all()]
                # With one row on either side: a loss at the edge may belong to it.
                if (np.diff(tick[rows[0] - 1:rows[-1] + 2]) != 1).any():
                    reasons.append('Ticklücke im Fenster')
            means = {name: None if reasons else float(values[rows].mean())
                     for name, values in (('speed', kmh), ('front', front), ('rear', rear))}
            result.append({'session': lap['session'], 'lap': lap['lap'], 'metre': metre,
                           'rows': len(rows), **means, 'reason': ', '.join(reasons)})
    return result


def compare(recordings):
    """Several results of windows() at the same metres: per recording the number
    of laps with the median, smallest, largest and mean lap value, and for every
    pair the mean of the later minus the mean of the earlier one."""
    metres = [list(dict.fromkeys(e['metre'] for e in entries)) for entries in recordings]
    if any(m != metres[0] for m in metres):
        raise ValueError('Die Aufzeichnungen sind nicht an denselben Metern ausgewertet')
    result = []
    for metre in metres[0]:
        sides = []
        for entries in recordings:
            used = [e for e in entries if e['metre'] == metre and not e['reason']]
            side = {'laps': len(used)}
            for name in QUANTITIES:
                values = [e[name] for e in used]
                side[name] = {'median': float(np.median(values)), 'smallest': min(values),
                              'largest': max(values),
                              'mean': float(np.mean(values))} if used else None
            sides.append(side)
        differences = [
            {'earlier': a, 'later': b,
             **{name: sides[b][name]['mean'] - sides[a][name]['mean']
                if sides[a]['laps'] and sides[b]['laps'] else None for name in QUANTITIES}}
            for a, b in combinations(range(len(sides)), 2)]
        result.append({'metre': metre, 'recordings': sides, 'differences': differences})
    return result


def table(entries):
    lines = [f"{'Sitzung':>7}{'Runde':>7}{'Meter':>8}{'Tempo km/h':>13}"
             f"{'vorne mm':>11}{'hinten mm':>11}{'Zeilen':>8}"]
    for e in entries:
        head = f"{e['session']:>7}{e['lap']:>7}{e['metre']:>8g}"
        lines.append(f"{head}  fehlt: {e['reason']}" if e['reason'] else
                     f"{head}{e['speed']:>13.3f}{e['front']:>11.3f}{e['rear']:>11.3f}{e['rows']:>8}")
    return '\n'.join(lines)


def comparison(result, names):
    lines = [f'[{i}] {name}' for i, name in enumerate(names, 1)]
    for place in result:
        lines += ['', f"Meter {place['metre']:g}"]
        for name, (label, unit) in QUANTITIES.items():
            lines.append(f"  {label + ' ' + unit:<17}{'Runden':>7}{'Median':>10}"
                         f"{'kleinster':>11}{'größter':>10}{'Mittel':>10}")
            for i, side in enumerate(place['recordings'], 1):
                v = side[name]
                lines.append(f"  {f'[{i}]':<17}{side['laps']:>7}" + (
                    f"{v['median']:>10.3f}{v['smallest']:>11.3f}{v['largest']:>10.3f}"
                    f"{v['mean']:>10.3f}" if v else '  keine Runde erfüllt das Fenster'))
            for d in place['differences']:
                pair = f"[{d['later'] + 1}] minus [{d['earlier'] + 1}]"
                value = 'unbekannt' if d[name] is None else f'{d[name]:+.3f}'
                lines.append(f'  {pair:<17}Unterschied der Mittel {value}')
    return '\n'.join(lines)


def lap_range(text):
    first, _, last = text.partition('-')
    return int(first), int(last or first)


def main(argv):
    parser = argparse.ArgumentParser(prog='python -m engineer.aero.windows')
    parser.add_argument('files', nargs='+')
    parser.add_argument('--meter', nargs='+', type=float, required=True)
    parser.add_argument('--runden', type=lap_range,
                        help='Werte des Kanals Lap, die Outlap ist 0')
    parser.add_argument('--fenster', type=float, default=10)
    parser.add_argument('--gas', type=float, default=98)
    parser.add_argument('--bremse', type=float, default=1)
    parser.add_argument('--tempo', type=float, default=220)
    args = parser.parse_args(argv)
    names = [Path(path).name for path in args.files]
    recordings, tracks = [], set()
    try:
        for path in args.files:
            meta, data = read_ibt(Path(path))
            check_units(meta['units'])
            tracks.add(meta['track'])
            entries = windows(data, args.meter, args.fenster, args.gas, args.bremse, args.tempo)
            if args.runden:
                first, last = args.runden
                entries = [e for e in entries if first <= e['lap'] <= last]
            recordings.append(entries)
        if len(tracks) > 1:
            raise ValueError('Verschiedene Strecken: ' + ', '.join(sorted(tracks)))
        result = compare(recordings)
    except (OSError, ValueError) as e:
        print(e)
        return 1
    print(f'Fenster ±{args.fenster:g} m, alle Zeilen mit Gas über {args.gas:g} %, '
          f'Bremse unter {args.bremse:g} %, Tempo über {args.tempo:g} km/h')
    if len(recordings) == 1:
        print(table(recordings[0]))
        print()
    print(comparison(result, names))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
