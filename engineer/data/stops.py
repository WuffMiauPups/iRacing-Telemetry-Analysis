"""Find the visits to the pit lane and tell the real pit stops of a race.

    python -m engineer.data.stops --ibt <folder or .ibt file> [--out <file.jsonl>]
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from engineer.replay.race import RACING, clock, race
from telemetry.recordings import read_ibt

NEEDED = ('SessionTick', 'SessionNum', 'OnPitRoad', 'LapDistPct', 'Speed',
          'FuelLevel', 'PitstopActive')
# Litres per tick. Measured over the whole stock: refuelling rises by at most
# 0.179, the smallest jump seen in a pit stall is 0.924.
STEADY = .25
# Metres a driven car's position may move beyond speed times time. Measured on
# entering and leaving the pit lane: driven at most 0.10, set at least 1.36.
SLACK = 1.
STANDING = .5   # m/s, below this the car stands
MIN_STAND = 1.  # seconds
MIN_FUEL = .2   # litres
WHEELS = ('LF', 'RF', 'LR', 'RR')
TYRES = {'dpTireChange': WHEELS, 'dpLTireChange': ('LF', 'LR'), 'dpRTireChange': ('RF', 'RR'),
         **{f'dp{wheel}TireChange': (wheel,) for wheel in WHEELS}}
STOP = 'Rennstopp'
LISTED = 5


def tyres(data, row):
    """The wheels a change is requested for, None without a request channel."""
    known = [name for name in TYRES if name in data]
    if not known:
        return None
    wanted = {wheel for name in known if data[name][row] for wheel in TYRES[name]}
    return [wheel for wheel in WHEELS if wheel in wanted]


def visits(data, meta):
    """One entry per connected stretch on pit road.

    `begin` is the first sample in the pit lane, `end` the first one past it,
    or the last sample if the recording ends in the lane. Seconds count ticks
    from the first sample of the recording, because the session clock repeats
    and skips values. A state lasts from its sample to the next one.
    """
    missing = [name for name in NEEDED if name not in data]
    if missing:
        raise ValueError('Boxenaufenthalte sind nicht bestimmbar, es fehlt ' + ', '.join(missing))
    pit = np.asarray(data['OnPitRoad']).astype(bool)
    edges = np.flatnonzero(np.diff(np.r_[False, pit, False]))
    if not len(edges):
        return []
    if not meta.get('TrackLength'):
        raise ValueError('Boxenaufenthalte sind nicht bestimmbar, es fehlt die Streckenlänge')
    length = float(meta['TrackLength'].split()[0]) * 1000
    hz, last = meta['hz'], len(pit) - 1
    tick = np.asarray(data['SessionTick']).astype(np.int64)
    step = np.diff(tick)
    speed = np.asarray(data['Speed'], dtype=float)
    service = np.asarray(data['PitstopActive']).astype(bool)
    moved = np.diff(np.asarray(data['LapDistPct'], dtype=float))
    moved = np.abs((moved + .5) % 1 - .5) * length  # the short way across the line
    leap = moved > np.maximum(speed[1:], speed[:-1]) * step / hz + SLACK
    rise = np.diff(np.asarray(data['FuelLevel'], dtype=float))
    steady = (rise > 0) & (rise <= STEADY * step)
    jump = (rise > 0) & ~steady

    def most(name, begin, stop):
        return round(float(np.max(data[name][begin:stop])), 3) if name in data else None

    result = []
    for begin, stop in edges.reshape(-1, 2).tolist():
        end = min(stop, last)
        number = int(data['SessionNum'][begin])
        kind = meta['sessions'][number] if 0 <= number < len(meta['sessions']) else None

        def lasting(state):
            return round(int(step[begin:end][state[begin:end]].sum()) / hz, 3)

        if begin == 0:
            entry = 'hineingesetzt: Dateianfang'
        elif 'PlayerCarTowTime' in data and np.any(data['PlayerCarTowTime'][begin:stop] > 0):
            entry = 'hineingesetzt: Abschleppen'
        elif leap[begin - 1]:
            entry = 'hineingesetzt: Positionssprung'
        else:
            entry = 'hineingefahren'
        if stop > last:
            leaving = 'Dateiende'
        else:
            leaving = 'Sprung' if leap[stop - 1] else 'herausgefahren'

        where = under_way = None
        if kind == 'Race':
            cut = race(data, number, hz)
            under_way = bool(data['SessionState'][begin] == RACING)
            if cut['start'] is None or begin < cut['start']['index']:
                where = 'vor dem Start'
            elif cut['finish'] and begin >= cut['finish']['index']:
                where = 'nach dem eigenen Ziel'
            else:
                where = 'im Rennen'

        # A request is cleared once it is done, so it counts where the service
        # begins; it is unknown if the recording begins later than that.
        served = np.flatnonzero(service[begin:stop])
        asked = begin + int(served[0]) if len(served) else begin
        result.append(dict(
            begin=begin, begin_time=round(int(tick[begin] - tick[0]) / hz, 3),
            end=end, end_time=round(int(tick[end] - tick[0]) / hz, 3),
            entry=entry, exit=leaving,
            duration=round(int(tick[end] - tick[begin]) / hz, 3),
            standing=lasting(speed < STANDING), service=lasting(service),
            fuelled=round(float(rise[begin:stop - 1][steady[begin:stop - 1]].sum()), 3),
            jumped=round(float(rise[begin:stop - 1][jump[begin:stop - 1]].sum()), 3),
            session=kind, position=where, under_way=under_way,
            tyres=None if service[begin] else tyres(data, asked),
            repair=most('PitRepairLeft', begin, stop),
            optional_repair=most('PitOptRepairLeft', begin, stop)))
    return result


def verdict(visit):
    """'Rennstopp', or the first reason why the visit is none."""
    if visit['session'] != 'Race':
        return 'keine Rennsitzung'
    if visit['entry'] != 'hineingefahren':
        return visit['entry']
    if visit['exit'] != 'herausgefahren':
        return 'nicht herausgefahren: ' + visit['exit']
    if visit['position'] == 'vor dem Start':
        # The start is the first crossing counted in the running race. A car
        # that starts beyond the line first crosses it a whole lap later.
        return ('Einfahrt vor der ersten gezählten Linienüberfahrt, Rennen lief schon'
                if visit['under_way'] else 'Einfahrt vor dem Start')
    if visit['position'] != 'im Rennen':
        return 'Einfahrt nach dem eigenen Ziel'
    if visit['standing'] < MIN_STAND:
        return 'Stand unter 1 s'
    if not visit['service']:
        return 'kein Service'
    return STOP


def refuelled(visit):
    return visit['fuelled'] >= MIN_FUEL


def scan(source):
    """Every visit in a recording or in a folder of them, and what is unreadable."""
    source = Path(source)
    root = source.parent if source.is_file() else source
    paths = [source] if source.is_file() else sorted(source.rglob('*.ibt'))
    found, failed = [], []
    for path in paths:
        name = path.relative_to(root).as_posix()
        try:
            meta, data = read_ibt(path)
            found += [dict(recording=name, car=meta['car'], track=meta['track'],
                           **visit, verdict=verdict(visit)) for visit in visits(data, meta)]
        except Exception as e:
            failed.append((name, f'{type(e).__name__}: {e}'))
    return len(paths), found, failed


def report(count, found, failed):
    def number(value, digits=2):
        return 'unbekannt' if value is None else f'{value:.{digits}f}'.replace('.', ',')

    stops = [visit for visit in found if visit['verdict'] == STOP]
    fuelled = sum(refuelled(visit) for visit in stops)
    lines = [f'Aufzeichnungen: {count} · nicht auswertbar: {len(failed)}']
    lines += [f'  {name}: {error}' for name, error in failed[:LISTED]]
    if len(failed) > LISTED:
        lines.append(f'  … und {len(failed) - LISTED} weitere')
    lines += [f'Aufenthalte in der Boxengasse: {len(found)}',
              f'Rennstopps: {len(stops)} · mit Tanken: {fuelled} · '
              f'ohne Tanken: {len(stops) - fuelled}',
              'Kein Rennstopp, erster zutreffender Grund:']
    reasons = Counter(visit['verdict'] for visit in found if visit['verdict'] != STOP)
    lines += [f'  {reason}: {n}' for reason, n in sorted(reasons.items(), key=lambda r: (-r[1], r[0]))]
    lines.append('Rennstopps einzeln:')
    for visit in stops:
        wheels = visit['tyres']
        wheels = 'unbekannt' if wheels is None else ' '.join(wheels) or 'keine'
        lines.append(
            f"  {visit['recording']} | Zeilen {visit['begin']}–{visit['end']}"
            f" | Einfahrt {clock(visit['begin_time'])} | Boxengasse {number(visit['duration'])} s"
            f" | Stand {number(visit['standing'])} s | Service {number(visit['service'])} s"
            f" | getankt {number(visit['fuelled'])} l | Sprünge {number(visit['jumped'])} l"
            f" | Reifen {wheels} | Reparatur {number(visit['repair'], 1)} s"
            f" + wahlweise {number(visit['optional_repair'], 1)} s")
    return '\n'.join(lines)


def main(argv):
    parser = argparse.ArgumentParser(prog='python -m engineer.data.stops')
    parser.add_argument('--ibt', required=True)
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    source = Path(args.ibt).resolve()
    if not source.exists():
        print(f'Nicht gefunden: {source}')
        return 1
    out = Path(args.out).resolve() if args.out else None
    if out and out.is_relative_to(source.parent if source.is_file() else source):
        print(f'Ausgabe liegt im Quellordner, nichts geschrieben: {out}')
        return 2
    count, found, failed = scan(source)
    if out:
        with out.open('w', encoding='utf-8', newline='\n') as stream:
            for visit in found:
                stream.write(json.dumps(visit, ensure_ascii=False) + '\n')
    print(report(count, found, failed))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
