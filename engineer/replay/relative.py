"""Replay a selected session and optionally audit a separate frozen scenario log."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

import numpy as np

from engineer.strategy.relative import record_relative, guard_rejoin, BlindTraffic
from engineer.strategy.traffic import Traffic
from telemetry.channel_archive import ChannelArchive


def audit(rows, scenarios, session, checks):
    """Apply the same guard to archived predictions at their exact issue tick."""
    plans = defaultdict(list)
    with scenarios.open(encoding='utf8') as file:
        for record in map(json.loads, file):
            if record['session'] != session:
                continue
            for point, options in (record.get('fuel_only') or {}).items():
                if options and options[0][1]:
                    plans[record['tick']].append((point, options[0][1]))

    def save(tick, point, result, blind=None, traffic=None):
        raw = dict(result, unknown={int(k):v for k,v in result['unknown'].items()})
        forecast = blind.guard(traffic, raw) if blind else guard_rejoin(raw)
        checks.append(dict(tick=tick, point=point, coverage=forecast['coverage'],
                           share=forecast['place'] % 1, seconds=forecast['seconds'],
                           raw=forecast['raw_free'], guarded=forecast['free'],
                           unknown=list(forecast['unknown']), blind=forecast.get('blind')))

    blind, traffic = BlindTraffic(), Traffic()
    for row in rows:
        tick = int(row['SessionTick'])
        if traffic.tick is not None and tick != traffic.tick + 1:
            if tick == traffic.tick:
                continue
            previous, traffic = traffic, Traffic()
            traffic.feed(row)
            if 1 < tick-previous.tick <= 30:
                traffic.sectors[:] = previous.sectors
            else:
                blind = BlindTraffic()
        else:
            traffic.feed(row)
        blind.update(traffic,row)
        for point, result in plans.pop(tick, []):
            save(tick, point, result, blind, traffic)
        yield row
    for tick, options in plans.items():
        for point, result in options:
            save(tick, point, result)


def assess(checks, data):
    """Only now access later crossings. Pair by car, point and intended lap."""
    from engineer.replay.checkpoints import passages
    cache = {}
    errors = []
    groups = defaultdict(list)
    count = defaultdict(int)
    for check in checks:
        count['assessed'] += 1
        if check['raw'] == 0:
            count['raw_open'] += 1
            count['withheld'] += int(check['guarded'] is None)
        if check['blind'] is None:
            continue
        count['replayed'] += 1
        count['stress_conflicts'] += int(any(c['possible_conflict'] for c in check['blind']))
        count['pace_conflicts'] += int(any(c['pace_conflict'] for c in check['blind']))
        for c in check['blind']:
            count['projections'] += 1
            key = (check['point'], c['car'], round(check['share'],8))
            if key not in cache:
                cache[key] = dict(passages(data,check['share'],c['car']))
            at = cache[key].get(c['target_lap'])
            if at is None or at < check['tick']/60:
                continue
            count['observed'] += 1
            actual = at - check['tick']/60 - check['seconds']
            c['observed_delta_s'] = actual
            if c['pace_delta_s'] is not None:
                errors.append([abs(c[k]-actual) for k in ('delta_s','pace_delta_s')])
                lo,hi = np.searchsorted(data['SessionTick'], [check['tick']-c['age_s']*60, at*60])
                seen_pit = bool(data['CarIdxOnPitRoad'][lo:hi,c['car']].any())
                c['pit_observed'] = seen_pit
                groups['pit' if seen_pit else 'no_pit_seen'].append(errors[-1])
    count['paired'] = len(errors)
    if errors:
        count['median_abs_s'] = np.median(errors,axis=0).tolist()
        count['p90_abs_s'] = np.percentile(errors,90,axis=0).tolist()
    for group, values in groups.items():
        count[group] = dict(n=len(values), median=np.median(values,axis=0).tolist(),
                            p90=np.percentile(values,90,axis=0).tolist())
    return dict(count)


def pace_summary(output):
    with (output/'relative.jsonl').open() as stream:
        laps = [r['pace'] for r in map(json.loads,stream) if 'pace' in r]
    groups = defaultdict(list)
    errors = []
    for lap in laps:
        if lap['phase'] != 'normal':
            continue
        groups[lap['group']].append(lap['elapsed'])
        if lap['previous']:
            errors.append([abs(lap['elapsed']-lap['previous'][k]) for k in ('last','median','conditional')])
    return dict(laps=laps, groups={k:dict(n=len(v),median_s=median(v)) for k,v in groups.items()},
                compared=len(errors), specialized=sum(bool(lap['previous'].get('specialized')) for lap in laps
                                                      if lap['phase']=='normal'),
                mae_s=np.mean(errors,axis=0).tolist() if errors else None)


def replay(folder, output, session, checkpoints=(), scenarios=None):
    if output.resolve().is_relative_to(folder.resolve()):
        raise ValueError('use separate output')
    a = ChannelArchive.find(folder)
    names = ('SessionNum','SessionState','SessionFlags','SessionTick','PlayerCarIdx','CarIdxClass',
             'CarIdxLapDistPct','CarIdxOnPitRoad','CarIdxTrackSurface','Lap','LapDistPct','CarIdxLapCompleted','SessionTime','CarIdxLastLapTime','CarIdxPosition')
    data = {n: a[n] for n in names}
    ids = np.flatnonzero(data['SessionNum'] == session)
    if not len(ids):
        raise ValueError('empty session')
    output.mkdir(parents=True, exist_ok=False)
    rows = ({n: values[i] for n, values in data.items()} for i in ids)
    checks = []
    if scenarios:
        rows = audit(rows, scenarios, session, checks)
    laps = defaultdict(list)
    selected = {}
    with (output/'relative.jsonl').open('x') as stream, (output/'neighbors.csv').open('x',newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['tick','lap','share','own_state','front_idx','front_s','back_idx',
                         'back_s','traffic','close_s','missing','lost_ticks'])

        def observe(row, result):
            tick = result['tick']
            if tick in checkpoints:
                selected[tick] = result
            lap = int(row['Lap'])
            front = next(iter(result['ahead']), {})
            back = next(iter(result['behind']), {})
            writer.writerow([tick, lap, row['LapDistPct'], result['state'], front.get('car'),
                             front.get('seconds'), back.get('car'), back.get('seconds'),
                             result['traffic'],result['close_s'],len(result['missing_age_s']),
                             result['lost_ticks']])
            if tick % 30 == 0 and result['state'] == 'road':
                laps[lap].append((float(row['LapDistPct']), front.get('car'), front.get('seconds'),
                                  back.get('seconds'), result['close_s']))

        for _ in record_relative(rows, stream, extra_ticks=checkpoints, observe=observe):
            pass

    def summary(samples):
        gaps = [s[2] for s in samples if s[2] is not None]
        return dict(samples=len(samples), timed=len(gaps), median_s=median(gaps) if gaps else None,
                    close=sum(g < 1 for g in gaps), back_timed=sum(s[3] is not None for s in samples),
                    longest_close_s=max((s[4] for s in samples), default=0))
    stats = dict(laps={k: summary(v) for k,v in laps.items()}, all_road=summary(sum(laps.values(), [])),
                 checkpoints=selected, pace=pace_summary(output))
    if scenarios:
        stats['coverage'] = assess(checks, {k:v[ids] for k,v in data.items()})
        stats['decisions'] = [c for c in checks if c['tick'] in checkpoints]
        (output/'coverage.json').write_text(json.dumps(checks,indent=2))
    (output/'summary.json').write_text(json.dumps(stats,indent=2,allow_nan=False))
    return stats


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('session', type=int)
    parser.add_argument('--ticks', type=int, nargs='*', default=[])
    parser.add_argument('--scenarios', type=Path)
    args = parser.parse_args()
    print(replay(args.folder, args.output, args.session, set(args.ticks), args.scenarios)['all_road'])
