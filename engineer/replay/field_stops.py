"""When drivers stop, what an earlier or later stop brought, and whether the forecast of a free return holds.

    python -m engineer.replay.field_stops <folder with event results and lap charts> [series, 228 = GT Sprint]

Read are official results with their lap charts. They tell when every car crossed the line and in which laps it
was on pit road, but not what was done there. All tables are observations: who stops late may also be
the better driver. The numbers in engineer.strategy.stops come from here.
"""
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
from statistics import median
import sys
from types import SimpleNamespace

import numpy as np

from engineer.strategy import stops
from engineer.strategy.traffic import DRIVING, PIT, SECTORS, UNSEEN

SPRINT = 228
ODD = {'tow', 'discontinuity', 'interpolated crossing', 'connection meatball', 'clock smash', 'black flag'}
SPOILT = ODD | {'pitted', 'lost control', 'contact', 'car contact', 'invalid'}
HELD = 1.       # seconds behind another car, two laps running, that make a car held up


def race(args):
    """One dry race of the series: for every car the time at the line, the lap time and the events by lap."""
    path, series = args
    text = path.read_bytes()
    if b'"series_id":%d,' % series not in text.replace(b' ', b''):
        return None
    result = json.loads(text)
    result = result.get('data', result)
    if any((s.get('weather_result') or {}).get('precip_time_pct') for s in result['session_results']):
        return None
    chart = path.parent / 'laps' / path.name.replace('eventresult', 'lapchart')
    cars = defaultdict(dict)
    for row in json.loads(chart.read_text(encoding='utf-8-sig'))['data']:
        cars[row['group_id']][row['lap_number']] = (row['session_time'] / 1e4, row['lap_time'] / 1e4, set(row['lap_events'] or ()))
    return dict(track=result['track']['track_id'], name=result['track']['track_name'], layout=result['track'].get('config_name') or '', laps=result['event_laps_complete'],
                group=(result['track']['track_id'], result['season_id'], result['race_week_num']), cars=list(cars.values()))


def read(folder, series=SPRINT):
    paths = [p for p in sorted(Path(folder).glob('eventresult-*.json')) if (p.parent / 'laps' / p.name.replace('eventresult', 'lapchart')).exists()]
    with ProcessPoolExecutor(8) as pool:
        return [found for found in pool.map(race, ((p, series) for p in paths), chunksize=64) if found and found['laps']]


def visits(car):
    """The laps at whose end the car came in. The lap out of the pits is marked as well."""
    out = []
    for lap in sorted(car):
        if lap and 'pitted' in car[lap][2]:
            if out and out[-1][-1] == lap - 1 and len(out[-1]) == 1:
                out[-1].append(lap)
            else:
                out.append([lap])
    return [laps[0] for laps in out]


def pace(car, upto):
    """Seconds a lap, from the last three clean ones as in the app."""
    last = [car[n][1] for n in sorted(car) if 1 < n <= upto and car[n][1] > 0 and not car[n][2] & SPOILT
            and 'pitted' not in car.get(n - 1, (0, 0, ()))[2]][-3:]
    last = [t for t in last if t <= 1.04 * min(last)]
    return sum(i * t for i, t in enumerate(last, 1)) / sum(range(1, len(last) + 1)) if len(last) > 1 else None


def cost(car, lap):
    """Seconds of the lap in and the lap out over two normal ones."""
    usual = pace(car, lap - 1)
    if usual is None or lap - 1 not in car or lap + 1 not in car:
        return None
    value = car[lap + 1][0] - car[lap - 1][0] - 2 * usual
    return value if 15 < value < 70 else None


def single(car):
    laps = visits(car)
    return laps[0] if len(laps) == 1 and laps[0] > 3 and laps[0] + 1 in car else None


def groups(races):
    """The races of one week on one track, with the last lap at whose end the field can come in."""
    weeks = defaultdict(list)
    for found in races:
        weeks[found['group']].append(found)
    out = {}
    for key, week in weeks.items():
        first = [single(car) for r in week for car in r['cars'] if single(car) and max(car) >= r['laps'] - 1]
        if len(first) >= 60:
            out[key] = int(np.percentile(first, 98)), week
    return out


def shares(weeks, without=None):
    """Of the cars still out, how many come in so many laps before the last possible one: (share, cars)."""
    table = defaultdict(lambda: [0, 0])
    for key, (last, week) in weeks.items():
        for car in (car for r in week if key[0] != without for car in r['cars']):
            stop = next(iter(visits(car)), None)
            for lap in range(1, max(car)):
                if stop is not None and lap > stop:
                    break
                cell = table[min(max(last - lap, 0), len(stops.SHARE) - 1)]
                cell[0] += 1
                cell[1] += lap == stop
    return {left: (hits / cars, cars) for left, (cars, hits) in sorted(table.items())}


def arrivals_near(field, own, at):
    return [t[0] - at for car in field if car is not own for t in car.values() if abs(t[0] - at) < stops.CLEAR]


def held_up(weeks, track=None):
    """Cars held up by another one before either has stopped: who was ahead after both stops, by who came in first."""
    out = defaultdict(list)
    for key, (last, week) in weeks.items():
        for r in week if track in (None, key[0]) else ():
            cars = [(car, single(car)) for car in r['cars']]
            cars = [(car, stop) for car, stop in cars if stop and cost(car, stop)]
            for me, mine in cars:
                for other, his in cars:
                    before, after = min(mine, his) - 1, max(mine, his) + 1
                    if other is me or any(n not in car for car in (me, other) for n in (before - 1, before, after)):
                        continue
                    if all(0 < me[n][0] - other[n][0] < HELD for n in (before - 1, before)):
                        kind = 'first' if mine < his else 'later' if mine > his else 'same lap'
                        out[kind].append(me[after][0] < other[after][0])
    return {kind: (sum(won) / len(won), len(won)) for kind, won in out.items()}


def by_lap(weeks):
    """Seconds lost to the cars around from three laps before the last possible stop to the finish, by the lap of
    the stop and whether nobody was near at the end of the lap out. The own pace is taken off."""
    out = defaultdict(list)
    for last, week in weeks.values():
        for r in week:
            end, start = r['laps'] - 1, last - 3
            cars = [(car, single(car)) for car in r['cars'] if set(range(1, r['laps'])) <= car.keys()]
            cars = [(car, stop) for car, stop in cars if stop and stop > start and not any(car[n][2] & ODD for n in range(start, end + 1))]
            lost = {id(car): car[end][0] - car[start][0] - usual * (end - start) for car, _ in cars if (usual := pace(car, start))}
            for car, stop in cars:
                around = [lost[id(c)] for c, _ in cars if c is not car and id(c) in lost and abs(c[start][0] - car[start][0]) < 20]
                if id(car) in lost and len(around) > 3:
                    out[last - stop, not arrivals_near(r['cars'], car, car[stop + 1][0])].append(lost[id(car)] - median(around))
    return {key: (median(values), len(values)) for key, values in sorted(out.items()) if len(values) >= 100}


def picture(field, own, stop, last, laps):
    """The race as the app would see it with the own car on the back straight of the lap in: made from the times at the line."""
    me = field[own]
    now = me[stop - 1][0] + .73 * pace(me, stop - 1)
    size = len(field)
    t = SimpleNamespace(now=now, hz=60, own=own, classes=np.ones(size, int), state=np.full(size, UNSEEN), progress=np.full(size, np.nan),
                        sectors=np.full((size, SECTORS), np.nan), age=np.zeros(size), passed=[{} for _ in field])
    entries, events = {}, []
    for i, car in enumerate(field):
        done = [n for n in car if car[n][0] <= now]
        if not done or now - car[max(done)][0] > 200:
            continue
        lap = max(done)
        usual = pace(car, lap)
        if usual is None:
            t.state[i] = DRIVING
            t.progress[i] = lap + .5
            continue
        t.sectors[i] = usual / SECTORS
        ins = [n for n in visits(car) if car[n][0] - .0176 * usual <= now]
        for n in range(1, lap + 1):
            events.append(dict(car=i, lap=n, entry=n in ins))
        if ins:
            entries[i] = [(n, (car[n][0] - .0176 * usual) * 60) for n in ins]
        going = car[lap + 1][0] - car[lap][0] if lap + 1 in car and lap + 1 not in visits(car) and lap not in ins else usual
        t.progress[i], t.state[i] = lap + min((now - car[lap][0]) / going, .999), DRIVING
        if ins and ins[-1] in (lap, lap + 1):
            back = car[ins[-1] + 1][0] - .9 * usual if ins[-1] + 1 in car else now + 1
            if now < back:
                t.state[i], t.progress[i] = PIT, ins[-1] - 1 + .99
            else:
                t.progress[i] = ins[-1] + .1 + (now - back) / usual
    blind = SimpleNamespace(last={i: (now, t.progress[i], 1, True) for i in np.flatnonzero(t.state != UNSEEN)}, ranked=set())
    leader = max((car for car in field if laps in car), key=lambda car: -car[laps][0], default=None)
    clock = leader[laps][0] - .5 * (leader[laps][0] - leader[laps - 1][0]) - now if leader and laps - 1 in leader else None
    return t, blind, entries, sorted(events, key=lambda e: e['lap']), clock


def check(weeks, track=None):
    """The chance given for a free line at the end of the lap out, and whether it was: for every real stop."""
    out = []
    for key, (last, week) in weeks.items():
        usual = median(value for r in week for car in r['cars'] if single(car) and (value := cost(car, single(car))))
        for r in week if track in (None, key[0]) else ():
            for own, car in enumerate(r['cars']):
                stop = single(car)
                if not stop or not cost(car, stop):
                    continue
                t, blind, entries, events, clock = picture(r['cars'], own, stop, last, r['laps'])
                at = car[stop + 1][0]
                known = stops.Stops(0., [.0005])
                known.begun, known.drove = 0., {i: laps[-1][1] / 60 for i, laps in entries.items()}
                # The own use says one lap less than the field gets, as in the races recorded so far.
                found = known.outlook(t, blind, entries, events, [(.0005, at - t.now)], last - 1 + .2,
                                             stops.finish(t, clock, usual), [usual])
                if not found['hidden']:
                    out.append((found['chance'], not arrivals_near(r['cars'], car, at)))
    return out


def report(folder, series=SPRINT):
    races = read(folder, series)
    weeks = groups(races)
    print(f'{len(races)} races, {sum(len(week) for _, week in weeks.values())} of them in weeks with enough stops')
    print('laps before the last possible stop: share of the cars still out that come in (cars)')
    print('  ' + '  '.join(f'{left}: {share:.2f} ({cars})' for left, (share, cars) in shares(weeks).items()))
    values = [value for _, week in weeks.values() for r in week for car in r['cars'] if single(car) and (value := cost(car, single(car)))]
    print(f'a stop costs {median(values):.1f} s, {len(values)} stops')
    print('held up for two laps: ahead after both stops, by who came in first')
    print('  ' + '  '.join(f'{kind}: {share:.2f} ({cars})' for kind, (share, cars) in held_up(weeks).items()))
    print('seconds lost to the cars around, by laps before the last possible stop')
    print('  ' + '  '.join(f"{left}{' free' if free else ''}: {lost:+.2f} ({cars})" for (left, free), (lost, cars) in by_lap(weeks).items()))
    rows = np.array(check(weeks), float)
    print(f'forecast of a free return: {len(rows)} real stops, {rows[:, 1].mean():.2f} of them free')
    for low, high in ((0, .1), (.1, .3), (.3, .5), (.5, .7), (.7, .8), (.8, .9), (.9, 1.01)):
        part = rows[(rows[:, 0] >= low) & (rows[:, 0] < high)]
        if len(part):
            print(f'  given {low:.1f} to {min(high, 1):.1f}: {part[:, 1].mean():.2f} were ({len(part)})')


if __name__ == '__main__':
    if not 2 <= len(sys.argv) <= 3:
        sys.exit(__doc__)
    report(sys.argv[1], *map(int, sys.argv[2:]))
