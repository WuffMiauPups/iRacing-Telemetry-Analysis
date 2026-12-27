"""Make engineer/data/pit_lanes.json: where pit road is on every track seen so far, and what a stop costs there.

    python -m engineer.replay.pit_lanes <folder with .ibt files> <folder with live recordings> <folder with event results>

Pit road begins and ends at the same place for every car, to less than a metre, so one that drove in and one that drove
out are enough. What the way through costs comes from the own stops in GT3 cars, else from the official races over 40
minutes on half a tank, else from the own stops in other cars. One or two stops say nothing: many of them were made with
a damaged car.
"""
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import re
from statistics import median
import sys

import numpy as np

from engineer.data.stops import visits
from engineer.replay.field_stops import cost, read, single
from engineer.strategy.fuel import GT3
from engineer.strategy.pitlane import BEFORE, BETWEEN, FAR, INSIDE, KNOWN, NEAR, road_course
from engineer.strategy.pitloss import Course
from telemetry.channel_archive import ChannelArchive
from telemetry.recordings import read_ibt

PLACE = ('TrackID', 'TrackName', 'TrackDisplayName', 'TrackConfigName', 'TrackLength', 'TrackPitSpeedLimit', 'TrackType')
# In the official races the GT3 cars start with 52 litres and use 56 on the laps up to the last possible stop: on five
# tracks the own consumption was 1.08 times what the 52 would allow for. RESERVE litres go in on top of what is
# missing, and TAIL seconds are lost behind C. With these the stops of Monza, Spa and Road America agree with the own ones to a second.
START, USED, RESERVE, TAIL = 52., 56., 1.5, .5
ENOUGH, OWN = 100, 3    # stops needed on a track, official and own ones
OFF = 15.               # metres by which the end of pit road can be somewhere else in a recording of the same track


def place(info):
    """What the directory says about a track itself."""
    number = lambda text: float(str(text).split()[0])
    return dict(id=int(info['TrackID']), track=info['TrackName'], name=[info['TrackDisplayName'], info.get('TrackConfigName') or ''],
                length=round(number(info['TrackLength']) * 1000, 1), limit=number(info['TrackPitSpeedLimit']))


def lost(course, visit, metres):
    """Seconds one visit cost up to so many metres behind pit road, without the time the car stood. None if that cannot be told."""
    first, second = course.way[visit['begin']] - BEFORE / course.length, course.way[visit['end']] + metres / course.length
    starts, ends = course.crossings(first), course.crossings(second)
    starts, ends = starts[starts <= visit['begin']], ends[ends >= visit['end']]
    if not len(starts) or not len(ends) or course.reset[starts[-1]:ends[0] + 1].any():
        return None
    usual = [course.seconds(part, first, second) for part in course.passes(first, second) if not course.pit[part[0]:part[1] + 1].any()]
    return course.seconds((starts[-1], ends[0]), first, second) - visit['standing'] - median(usual) if usual else None


def own(path):
    """The track of one recording, the ends of pit road that were driven over, and what the stops cost: (car, up to B, up to C)."""
    try:
        info = header(path)
        where = place(info)
        if not road_course(info):
            return None
        meta, data = read_ibt(path)
        found = visits(data, meta)
        share = np.asarray(data['LapDistPct'], dtype=float) % 1
        long = [v for v in found if v['duration'] >= INSIDE]
        enter = [float(share[v['begin']]) for v in long if v['entry'] == 'hineingefahren']
        leave = [float(share[v['end']]) for v in long if v['exit'] == 'herausgefahren']
        stops = [v for v in long if (v['entry'], v['exit']) == ('hineingefahren', 'herausgefahren') and v['standing'] >= 1 and not v['repair']]
        course = Course(data, meta) if stops else None
        costs = [(meta['car'], lost(course, v, NEAR), lost(course, v, FAR)) for v in stops]
    except (OSError, ValueError, KeyError, IndexError):  # cut off, or an old file without all channels
        return None
    return where, enter, leave, [c for c in costs if None not in c and 0 < c[1] < c[2] < 60]


def header(path):
    """The WeekendInfo of a recording."""
    with open(path, 'rb') as file:
        head = np.frombuffer(file.read(48), '<i4')
        file.seek(head[5])
        text = file.read(head[4]).split(b'\0')[0]
    try:
        text = text.decode('utf8')
    except UnicodeDecodeError:
        text = text.decode('cp1252', 'replace')
    found = {key: re.search(rf'^ *{key}: *"?(.*?)"?\s*$', text, re.M) for key in PLACE}
    return {key: match[1] for key, match in found.items() if match}


def field(folder):
    """The same for a live recording, from all cars in it, without the costs."""
    archive = ChannelArchive.find(folder)
    info = json.loads((folder / 'session_meta.json').read_text(encoding='utf-8-sig'))['session']
    names = 'CarIdxLapDistPct', 'CarIdxOnPitRoad', 'CarIdxClass', 'SessionNum', 'SessionTick'
    if archive is None or any(name not in archive for name in names) or 'TrackID' not in info or not road_course(info):
        return None
    share, pit, classes, number, tick = (np.asarray(archive[name]) for name in names)
    enter, leave = [], []
    for car in np.flatnonzero((classes >= 0).any(axis=0)):
        x, inside = share[:, car].astype(float), pit[:, car].astype(bool)
        step = np.diff(x)
        driven = (x[1:] > -.5) & (x[:-1] > -.5) & (np.diff(tick) == 1) & (np.diff(number) == 0) & (np.abs((step + .5) % 1 - .5) < .003)
        begin, since = None, 0
        for row in np.flatnonzero(inside[1:] != inside[:-1]):
            if inside[row + 1]:
                begin, since = x[row + 1] % 1 if driven[row] else None, tick[row + 1]
            elif tick[row + 1] - since >= INSIDE * 60:
                enter += [begin] if begin is not None else []
                leave += [x[row + 1] % 1] if driven[row] else []
    return place(info), enter, leave, []


def official(races):
    """Seconds the way through the pits costs up to C, by the number of the track: (seconds, stops)."""
    tracks, out = defaultdict(list), {}
    for race in races:
        tracks[race['track']].append(race)
    for number, week in tracks.items():
        stops = [(lap, value) for race in week for car in race['cars'] if (lap := single(car)) and (value := cost(car, lap))]
        if len(stops) >= ENOUGH:
            use = USED / (np.percentile([lap for lap, _ in stops], 97) + .6)
            litres = max(0., median(race['laps'] for race in week) * use - START) + RESERVE
            out[number] = float(median(value for _, value in stops) - GT3[0] - litres / GT3[1] - TAIL), len(stops)
    return out


def middle(shares):
    """The median of shares of a lap, some of which may be just before the line and some behind it."""
    return float((median((share - shares[0] + .5) % 1 - .5 for share in shares) + shares[0]) % 1)


def directory(recordings, races, names):
    """All entries by the number of the track. `names` are track and layout in the official results."""
    tracks, ends, costs, left = {}, defaultdict(lambda: ([], [])), defaultdict(list), defaultdict(list)
    for where, _, leave, _ in recordings:
        left[where['id']].extend(leave)
    for where, enter, leave, stops in recordings:
        number = where['id']
        tracks[number] = where
        # A recording that goes on under the name of the track before has the end of its pit road somewhere else.
        if leave and abs((middle(leave) - middle(left[number]) + .5) % 1 - .5) * where['length'] > OFF:
            continue
        ends[number][0].extend(enter)
        ends[number][1].extend(leave)
        costs[number].extend(stops)
    for number, where in tracks.items():
        where.update({end: round(middle(shares), 5) for end, shares in zip(('enter', 'leave'), ends[number]) if shares})
    for where in tracks.values():
        # Another layout of the same place with the same pit road: it ends as far behind the line.
        for other in tracks.values() if 'leave' in where and 'enter' not in where else ():
            if (other['track'].split()[0] == where['track'].split()[0] and 'leave' in other and other.get('enter', 0) > .5 and len(ends[other['id']][0])
                    and abs(other['leave'] * other['length'] - where['leave'] * where['length']) < 2):
                where['enter'] = round(1 - (1 - other['enter']) * other['length'] / where['length'], 5)
    found = official(races)
    for number in found.keys() - tracks.keys():
        tracks[number] = dict(id=number, name=names[number])
    for number, where in tracks.items():
        gt3, rest = ([c[1:] for c in costs[number] if ('gt3' in c[0]) is kind] for kind in (True, False))
        stops = gt3 if len(gt3) >= OWN else rest if number not in found else []
        if len(stops) >= OWN:
            where.update(loss=[round(median(c[k] for c in stops), 1) for k in (0, 1)], stops=len(stops),
                         doubt=2. if stops is rest else 0. if len(stops) > OWN + 1 else 1.)
        elif number in found:
            seconds, count = found[number]
            where.update(loss=[round(seconds - BETWEEN, 1), round(seconds, 1)], stops=count, doubt=1.5)
    return {str(number): tracks[number] for number in sorted(tracks)}


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    telemetry, logs, results = map(Path, argv)
    folders = [f for f in sorted(logs.iterdir()) if (f / 'session_meta.json').exists() and (f / 'channels').is_dir()]
    with ProcessPoolExecutor(8) as pool:
        recordings = [*pool.map(own, sorted(telemetry.rglob('*.ibt')), chunksize=8), *pool.map(field, folders)]
    races = read(results)
    names = {race['track']: [race['name'], race['layout']] for race in races}
    out = directory([found for found in recordings if found], races, names)
    KNOWN.write_text('{\n' + ',\n'.join(f'"{key}": {json.dumps(entry, ensure_ascii=False)}' for key, entry in out.items()) + '\n}\n', encoding='utf8')
    for entry in out.values():
        print(entry)


if __name__ == '__main__':
    main(sys.argv[1:])
