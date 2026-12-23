"""Audit previously frozen pit scenarios and timed-race fuel estimates.

python -m engineer.replay.checkpoints ARCHIVE LEDGER SESSION
--stops evaluates real stops. Otherwise a hypothetical delay holds the field fixed.
"""
import argparse
import json
import math
from pathlib import Path
from statistics import median

import numpy as np

from engineer.replay.fuel import replay
from engineer.replay.race import NEEDED, RACING
from engineer.strategy.traffic import CHANNELS
from telemetry.channel_archive import ChannelArchive


def remaining_laps(clock, pace, leader_pace, since_line):
    """Own line crossings until the first one at or after the leader finishes."""
    if not all(map(math.isfinite, (clock, pace, leader_pace, since_line))):
        return None
    if min(clock, since_line) < 0 or min(pace, leader_pace) <= 0 or since_line >= leader_pace:
        return None
    leader_finish = max(1, math.ceil((clock+since_line)/leader_pace))*leader_pace-since_line
    return max(1, math.ceil(leader_finish/pace))


def leader_at(data, k):
    ids = np.flatnonzero(data['CarIdxPosition'][k] == 1)
    if len(ids) != 1:
        return None
    car = int(ids[0])
    x = data['CarIdxLapDistPct'][:k+1, car]
    crossings = np.flatnonzero((x[:-1] > .9) & (x[1:] > -.001) & (x[1:] < .1)) + 1
    if not len(crossings):
        return None
    last = crossings[-1]
    tick = data['SessionTick']
    if (tick[last]-tick[last-1] != 1 or (x[last:] <= -.001).any()
            or data['CarIdxOnPitRoad'][last:k+1, car].any()):
        return None
    pace = float(data['CarIdxLastLapTime'][k, car])
    if pace <= 0:
        return None
    return pace, (int(tick[k])-int(tick[last]))/60


def fuel_check(data, session):
    race, rows = replay(data, session)
    if not race['finish']:
        raise ValueError('no finish')
    times = []
    results = []
    for row in rows:
        k = row['index']
        times.append(int(data['SessionTick'][k])/60)
        if row['rest'] is None:
            continue
        recent = median(np.diff(times)[-3:])
        leader = leader_at(data, k)
        alternatives = dict(original=row['laps_left'],
                            recent=max(1, math.ceil(row['remaining']/recent)))
        if leader:
            alternatives['leader'] = remaining_laps(row['remaining'], recent, *leader)
        left = row['laps_left_real']
        for name, count in alternatives.items():
            if count is not None:
                est = row['fuel']-count*row['per_lap']
                results.append(dict(lap=row['lap'], method=name, predicted=count, actual=left,
                                    rest=est, error=est-race['finish']['fuel']))
    return results


def passages(data, share, car):
    """Observed crossings only. Do not interpolate a missed tick."""
    x = data['CarIdxLapDistPct'][:, car]
    n = data['CarIdxLapCompleted'][:, car]
    tick = data['SessionTick']
    ids = np.flatnonzero((x[:-1] < share) & (x[:-1] >= 0) & (x[1:] >= share)
                         & (x[1:]-x[:-1] < .1) & (np.diff(tick) == 1)
                         & (n[1:] == n[:-1]) & (n[1:] >= 0)
                         & ~data['CarIdxOnPitRoad'][1:, car].astype(bool)
                         & (data['CarIdxTrackSurface'][1:, car] == 3))+1
    return [(int(n[i]), (int(tick[i-1])+(share-float(x[i-1]))/float(x[i]-x[i-1]))/60)
            for i in ids]


def compare_neighbors(road, observed, when):
    record = {}
    for key, guess, sign in zip(('front','back'), road, (-1, 1)):
        candidates = [(sign*(t-when), c) for t, c in observed if sign*(t-when) >= 0]
        if not candidates or guess is None:
            record[key] = None
            continue
        seconds, car = min(candidates)
        same = guess[0] == car
        record[key] = dict(predicted=guess[0], observed=car, matched=same,
                           gap=seconds, error=guess[1]-seconds if same else None)
    return record


def actual_visit(data, own, entry, lap, share):
    """Match Monza's pre-line entry to the following post-line passage."""
    if not 0 < share < entry < 1:
        raise ValueError('requires pre-line A and post-line B/C')
    hits = [t for n, t in passages(data, entry, own) if n == lap-1]
    exits = [t for n, t in passages(data, share, own) if n == lap]
    if len(hits) != 1 or len(exits) != 1:
        return None
    clock = data['SessionTick'].astype(float)/60
    a, b = np.searchsorted(clock, [hits[0], exits[0]])
    road = data['CarIdxOnPitRoad'][a:b, own].astype(bool)
    if not road.any() or road[0] or road[-1]:
        return None
    if np.count_nonzero(np.diff(road.astype(int)) == 1) != 1:
        return None
    if np.any(np.diff(clock[a:b+1]) > .5) or (data['CarIdxLapDistPct'][a:b, own] < -.001).any():
        return None
    return hits[0], exits[0]


def check(data, scenarios, session, stops=False):
    """Last available forecast before A per target lap and delay, never pick by error."""
    time = data['SessionTick'].astype(float)/60
    if (np.diff(time) <= 0).any():
        raise ValueError('tick reset')
    own = int(data['PlayerCarIdx'][0])
    # A reserved slot can have a class but never participate.
    cars = np.flatnonzero(((data['CarIdxClass'] >= 0) &
                           (data['CarIdxLapCompleted'] >= 0)).any(axis=0)).tolist()
    racing = data['SessionState'] == RACING
    if own < 0 or own not in cars or not racing.any():
        raise ValueError('missing player or race')
    if not stops and data['CarIdxOnPitRoad'][racing, own].any():
        raise ValueError('requires a no-stop race')
    final = time[np.flatnonzero(racing)[-1]]
    selected = {}
    visits = {}
    for s in scenarios:
        if s['session'] != session:
            continue
        for point, forecasts in s['options'].items():
            for delay, variants in enumerate(forecasts):
                found = variants[1]
                if found is None:
                    continue
                lap = math.floor(found['place'])
                if stops:
                    if (point, lap) not in visits:
                        visits[point, lap] = actual_visit(data, own, s['service']['entry'], lap,
                                                          s['service']['points'][point]['share'])
                    visit = visits[point, lap]
                    if not visit or s['tick']/60 >= visit[0]:
                        continue
                selected[point, lap, delay] = s['tick']/60, found
    cache = {}
    results = []
    for (point, lap, delay), (issued, found) in selected.items():
        share = round(found['place']-lap, 10)
        if share not in cache:
            cache[share] = {c: passages(data, share, c) for c in cars}
        passes = cache[share]
        arrival = [t for n, t in passes[own] if n == lap and t > issued]
        if len(arrival) != 1:
            continue
        when = arrival[0] if stops else arrival[0]+found['loss']
        if when > final:
            continue
        row = np.searchsorted(time, when)
        n = data['CarIdxLapCompleted'][row]
        x = data['CarIdxLapDistPct'][row]
        rivals = [c for c in cars if c != own]
        known = [c for c in rivals if n[c]>=0 and x[c]>-.001]
        rank = 1+sum(float(n[c])+float(x[c]) >= found['place'] for c in known)
        onroad = [c for c in known if data['CarIdxTrackSurface'][row,c]==3
                  and not data['CarIdxOnPitRoad'][row,c]]
        seen = [(t,c) for c in onroad for _,t in passes[c] if t <= final]
        results.append(dict(point=point, lap=lap, delay=delay, issued=issued, loss=found['loss'],
                            measured_passage=when-visits[point,lap][0] if stops else None,
                            horizon=when-issued, arrival_error=issued+found['seconds']-when,
                            predicted_rank=found['all']['rank'], observed_rank=[rank,rank+len(rivals)-len(known)],
                            **compare_neighbors(found['road'], seen, when)))
    return sorted(results, key=lambda a: (a['point'], a['delay'], a['lap']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('ledger', type=Path)
    parser.add_argument('session', type=int)
    parser.add_argument('--stops', action='store_true')
    args = parser.parse_args()
    if args.ledger.resolve().is_relative_to(args.archive.resolve()):
        parser.error('write outside recording')
    archive = ChannelArchive.find(args.archive)
    mask = archive['SessionNum'] == args.session
    keys = set(NEEDED+CHANNELS+('CarIdxPosition','CarIdxLastLapTime','SessionTimeRemain','SessionLapsRemainEx'))
    data = {k:archive[k][mask] for k in keys}
    with (args.ledger/'scenarios.jsonl').open(encoding='utf8') as stream:
        values = check(data, map(json.loads, stream), args.session, args.stops)
    result = (dict(real_visits=values, assumed_service=True) if args.stops else
              dict(simulated=values, fuel=fuel_check(data, args.session)))
    with (args.ledger/('visits.json' if args.stops else 'audit.json')).open('x',encoding='utf8') as stream:
        json.dump(result,stream,indent=2,allow_nan=False)


if __name__ == '__main__':
    main()

