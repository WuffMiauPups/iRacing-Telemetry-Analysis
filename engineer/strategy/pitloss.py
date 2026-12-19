"""Measure what a pit stop costs against the own normal laps.

    python -m engineer.strategy.pitloss --ibt <folder or .ibt file> [--out <file.jsonl>]
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from engineer.data.stops import MIN_STAND, SLACK, STANDING, STEADY, refuelled, visits
from engineer.replay.race import RACING, clock
from telemetry.recordings import read_ibt

NEEDED = ('SessionState', 'SessionFlags')
# Metres between the points and the ends of the pit lane. Measured on the race
# stops: undamaged cars slow down for the entry from 110 to 440 m before it, with
# one exception at 880 m, the way to the pit lane begins up to 357 m before it,
# and the own normal speed is back 175 to 475 m after the exit.
BEFORE = AFTER = 500.
CLEAN = 3           # passes needed to compare with
YELLOW = 0x8 | 0x100 | 0x4000 | 0x8000  # irsdk_Flags: yellow, yellow waving, caution, caution waving
REPAIR = 0x100000   # irsdk_Flags: the car has to be repaired
PIT_WAY = 2         # irsdk_TrkLoc: on the way to or from the pit lane


class Course:
    """The way a car went, in laps, and the time at any place of it.

    A place is a share of the lap. Passing times are interpolated between the
    two samples around the place. Time counts ticks.
    """

    def __init__(self, data, meta):
        missing = [name for name in NEEDED if name not in data]
        if missing:
            raise ValueError('Der Boxenverlust ist nicht bestimmbar, es fehlt ' + ', '.join(missing))
        self.visits = visits(data, meta)  # refuses a recording without the other channels
        self.hz = meta['hz']
        self.length = float(meta['TrackLength'].split()[0]) * 1000 if self.visits else None
        self.tick = np.asarray(data['SessionTick']).astype(np.int64)
        self.speed = np.asarray(data['Speed'], dtype=float)
        self.pit = np.asarray(data['OnPitRoad']).astype(bool)
        self.session = np.asarray(data['SessionNum'])
        self.racing = np.asarray(data['SessionState']) == RACING
        self.flags = np.asarray(data['SessionFlags']).astype(np.int64)
        if not self.visits:
            return
        position = np.asarray(data['LapDistPct'], dtype=float)
        moved = (np.diff(position) + .5) % 1 - .5  # the short way across the line
        self.way = position[0] + np.r_[0, np.cumsum(moved)]
        # Both belong to the step that ends at the sample.
        self.step = np.r_[1, np.diff(self.tick)]
        reach = np.maximum(self.speed[1:], self.speed[:-1]) * self.step[1:] / self.hz
        self.leap = np.r_[False, np.abs(moved) * self.length > reach + SLACK]
        # Where the way to or from the pit lane is a road of its own, the share of
        # the lap snaps over on it while the car drives on: measured once 96 and once 196 m.
        driven = self.speed >= STANDING
        if 'PlayerTrackSurface' in data:
            driven &= np.asarray(data['PlayerTrackSurface']) == PIT_WAY
        else:
            driven[:] = False
        self.reset = self.leap & ~(driven & np.r_[False, driven[:-1]])

    def crossings(self, place):
        """First samples past the place, where the car drove over it."""
        lap = np.floor(self.way - place)
        return np.flatnonzero((np.diff(lap) > 0) & ~self.leap[1:]) + 1

    def time(self, row, place):
        before, after = self.way[row - 1], self.way[row]
        target = place + np.floor(after - place)
        share = (target - before) / (after - before)
        return (self.tick[row - 1] + share * self.step[row]) / self.hz

    def seconds(self, part, first, second):
        return float(self.time(part[1], second) - self.time(part[0], first))

    def passes(self, first, second):
        """Pairs of samples: past the first place and, next, past the second."""
        begins, ends = self.crossings(first), self.crossings(second)
        result = []
        for k, begin in enumerate(begins):
            end = ends[np.searchsorted(ends, begin, 'right'):][:1]
            if len(end) and not (k + 1 < len(begins) and begins[k + 1] < end[0]):
                result.append((int(begin), int(end[0])))
        return result

    def clean(self, first, second, session, leave_out=None):
        """Seconds of every undisturbed pass in the running race.

        Left out are passes that begin in the first lap of the race and the
        first one that begins after a visit to the pit lane. The one into the
        pit lane is no pass on the track anyway.
        """
        inside = self.session == session
        running = np.flatnonzero(inside & self.racing)
        if not len(running):
            return []
        # The grid lies before or just past the line, so the first lap ends at
        # the first line that is at least half a lap away from the start.
        line = self.crossings(0)
        home = line[(line > running[0]) & (self.way[line] >= self.way[running[0]] + .5)]
        if not len(home):
            return []
        parts = self.passes(first, second)
        begins = [part[0] for part in parts]
        follows = {int(np.searchsorted(begins, visit['end'])) for visit in self.visits}
        good = inside & self.racing & ~self.pit & (self.speed >= STANDING) & (self.flags & YELLOW == 0)
        whole = ~self.leap & (self.step == 1)
        return [self.seconds(part, first, second) for k, part in enumerate(parts)
                if part[0] >= home[0] and k not in follows and part != leave_out
                and good[part[0] - 1:part[1] + 1].all() and whole[part[0]:part[1] + 1].all()]


def usable(visit):
    """Driven in and out with service while the race was under way."""
    return bool(through(visit) and visit['standing'] >= MIN_STAND and visit['service'])


def through(visit):
    return bool(visit['under_way'] and visit['entry'] == 'hineingefahren'
                and visit['exit'] == 'herausgefahren')


def refuelling(data, visit, hz):
    """Litres, seconds from the first to the last rise and their ratio.

    None without refuelling, or if the car moved meanwhile.
    """
    if not refuelled(visit):
        return None
    # An exit at the end of the recording leaves the last sample in the lane.
    rows = slice(visit['begin'], visit['end'] + (visit['exit'] == 'Dateiende'))
    tick = np.asarray(data['SessionTick'][rows]).astype(np.int64)
    rise = np.diff(np.asarray(data['FuelLevel'][rows], dtype=float))
    steady = np.flatnonzero((rise > 0) & (rise <= STEADY * np.diff(tick)))
    first, last = steady[0], steady[-1] + 1
    if np.any(np.asarray(data['Speed'][rows])[first:last + 1] >= STANDING):
        return None
    seconds = int(tick[last] - tick[first]) / hz
    return dict(litres=visit['fuelled'], seconds=round(seconds, 3), rate=round(visit['fuelled'] / seconds, 3))


def compare(value, clean):
    """The value against the median of the clean passes, None with too few."""
    return round(value - float(np.median(clean)), 3) if len(clean) >= CLEAN else None


def loss(data, course, visit):
    """What one visit to the pit lane cost.

    `loss` is the time between the two points minus the median of the clean
    passes, `drive` is that without the standing time. Services at the same
    time are in there once, because only the standing is counted. What is lost
    after the second point is kept apart: `rest` up to the line and `next` for
    the lap that begins there. `note` says why there is no loss.
    """
    begin, end = visit['begin'], visit['end']
    open_road = 1 - (course.way[end] - course.way[begin])
    # On a very short lap the points would overtake each other.
    first = course.way[begin] - min(BEFORE / course.length, open_road / 3)
    second = course.way[end] + min(AFTER / course.length, open_road / 3)
    tank = refuelling(data, visit, course.hz) or dict(litres=visit['fuelled'], seconds=None, rate=None)
    result = dict(
        begin=begin, begin_time=visit['begin_time'], first=round(first % 1, 5), second=round(second % 1, 5),
        passage=None, clean=None, normal=None, low=None, high=None, loss=None,
        standing=visit['standing'], drive=None,
        litres=tank['litres'], fuel_seconds=tank['seconds'], rate=tank['rate'],
        tyres=visit['tyres'], repair=visit['repair'], optional_repair=visit['optional_repair'],
        damaged=bool(course.flags[begin] & REPAIR), yellow=None,
        rest=None, rest_clean=None, next=None, next_clean=None, note=None)

    starts, stops = course.crossings(first), course.crossings(second)
    starts, stops = starts[starts <= begin], stops[stops >= end]
    if not len(starts):
        return result | dict(note='erster Bezugspunkt nicht durchfahren')
    if not len(stops):
        return result | dict(note='zweiter Bezugspunkt nicht durchfahren')
    part = int(starts[-1]), int(stops[0])
    if course.reset[part[0]:part[1] + 1].any():
        return result | dict(note='Positionssprung im Abschnitt')
    if course.pit[part[0] - 1:begin].any() or course.pit[end:part[1] + 1].any():
        return result | dict(note='weiterer Boxenaufenthalt im Abschnitt')

    session = course.session[begin]
    clean = course.clean(first, second, session)
    passage = course.seconds(part, first, second)
    result.update(passage=round(passage, 3), clean=len(clean), loss=compare(passage, clean),
                  yellow=bool(np.any(course.flags[part[0] - 1:part[1] + 1] & YELLOW)))
    if result['loss'] is None:
        result['note'] = f'saubere Vergleichsdurchfahrten: {len(clean)}, nötig sind {CLEAN}'
    else:
        low, normal, high = np.percentile(clean, [25, 50, 75])
        result.update(normal=round(float(normal), 3), low=round(float(low), 3), high=round(float(high), 3),
                      drive=round(result['loss'] - visit['standing'], 3))

    for name, one, other in (('rest', second, 0), ('next', 0, 0)):
        later = next((p for p in course.passes(one, other) if p[0] >= part[1]), None)
        if later is None or not course.racing[later[0]] or course.session[later[1]] != session \
                or course.leap[part[1]:later[1] + 1].any() or course.pit[part[1]:later[1] + 1].any():
            break
        clean = course.clean(one, other, session, leave_out=later)
        result.update({name: compare(course.seconds(later, one, other), clean), name + '_clean': len(clean)})
    return result


def scan(source):
    """Stops, drives through without a stop, refuellings and what is unreadable."""
    source = Path(source)
    root = source.parent if source.is_file() else source
    paths = [source] if source.is_file() else sorted(source.rglob('*.ibt'))
    found, failed = [], []
    for path in paths:
        name = path.relative_to(root).as_posix()
        try:
            meta, data = read_ibt(path)
            course = Course(data, meta)
            for visit in course.visits:
                head = dict(recording=name, car=meta['car'], track=meta['track'])
                if usable(visit):
                    found.append(dict(kind='Stopp', **head, **loss(data, course, visit)))
                elif through(visit) and visit['standing'] < MIN_STAND:
                    found.append(dict(kind='Durchfahrt', **head, **loss(data, course, visit)))
                tank = refuelling(data, visit, meta['hz'])
                if tank:
                    found.append(dict(kind='Tanken', **head, begin=visit['begin'],
                                      session=visit['session'], **tank))
        except Exception as e:
            failed.append((name, f'{type(e).__name__}: {e}'))
    return len(paths), found, failed


def number(value, unit='', digits=2, sign=''):
    return 'unbekannt' if value is None else f'{value:{sign}.{digits}f}'.replace('.', ',') + unit


def spread(values, digits=2):
    """Smallest, median and largest, or the one value there is."""
    if len(values) == 1:
        return f'{number(values[0], digits=digits)} (Einzelwert)'
    middle = float(np.median(values))
    return (' / '.join(number(value, digits=digits) for value in (min(values), middle, max(values)))
            + f' ({len(values)} Werte)')


def line(entry):
    wheels = entry['tyres']
    wheels = 'unbekannt' if wheels is None else ' '.join(wheels) or 'keine'
    fuel = 'getankt ' + number(entry['litres'], ' l')
    if entry['rate'] is not None:
        fuel += f" in {number(entry['fuel_seconds'], ' s')} = {number(entry['rate'], ' l/s')}"
    compared = 'Vergleichsdurchfahrten ' + ('unbekannt' if entry['clean'] is None else str(entry['clean']))
    if entry['loss'] is not None:
        compared += f", mittlere Hälfte {number(entry['low'])} bis {number(entry['high'], ' s')}"
    return '  ' + ' | '.join([
        entry['recording'], f"Zeile {entry['begin']}", f"Einfahrt {clock(entry['begin_time'])}",
        f"kein Verlust, {entry['note']}" if entry['loss'] is None else f"Verlust {number(entry['loss'], ' s')}",
        f"Stand {number(entry['standing'], ' s')}", f"Durchfahrt {number(entry['drive'], ' s')}",
        fuel, f'Reifen {wheels}',
        f"Reparatur {number(entry['repair'], ' s', 1)} + wahlweise {number(entry['optional_repair'], ' s', 1)}",
        f"danach Rest der Runde {number(entry['rest'], ' s', sign='+')},"
        f" nächste Runde {number(entry['next'], ' s', sign='+')}",
        compared] + ['beschädigt eingefahren'] * entry['damaged'] + ['Gelb im Abschnitt'] * bool(entry['yellow']))


def report(count, found, failed):
    def of(kind):
        return [entry for entry in found if entry['kind'] == kind]

    def grouped(entries, *names):
        groups = {}
        for entry in entries:
            groups.setdefault(' · '.join(entry[name] for name in names), []).append(entry)
        return sorted(groups.items())

    stops, drives, tanks = of('Stopp'), of('Durchfahrt'), of('Tanken')
    measured = sum(entry['loss'] is not None for entry in stops)
    lines = [f'Aufzeichnungen: {count} · nicht auswertbar: {len(failed)}']
    lines += [f'  {name}: {error}' for name, error in failed]
    lines += [f'Stopps im laufenden Rennen: {len(stops)} · mit Verlust: {measured}']
    lines += map(line, stops)
    lines += [f'Durchfahrten mit weniger als 1 s Stand: {len(drives)}']
    lines += map(line, drives)
    lines += ['Je Auto und Layout, kleinster / mittlerer / größter Wert in Sekunden:']
    for name, entries in grouped(stops, 'car', 'track'):
        entries = [entry for entry in entries if entry['loss'] is not None]
        lines.append(f'  {name} | ' + (
            ' | '.join(f'{label} {spread([entry[key] for entry in entries])}' for label, key in (
                ('Verlust', 'loss'), ('Stand', 'standing'), ('Durchfahrt', 'drive')))
            if entries else 'kein Verlust bestimmbar'))
    lines += [f'Tankgeschwindigkeit je Auto, {len(tanks)} Tankvorgänge im Stand, '
              'kleinster / mittlerer / größter Wert in Litern je Sekunde:']
    lines += [f"  {name} | {spread([entry['rate'] for entry in entries], 3)}"
              for name, entries in grouped(tanks, 'car')]
    return '\n'.join(lines)


def main(argv):
    parser = argparse.ArgumentParser(prog='python -m engineer.strategy.pitloss')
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
            for entry in found:
                stream.write(json.dumps(entry, ensure_ascii=False) + '\n')
    print(report(count, found, failed))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
