"""Replay Monza full. Re-use frozen own ETAs, score only after writing forecasts."""
import argparse
import json
from pathlib import Path
from statistics import mean

import numpy as np

from engineer.strategy.monza_window import Entries, project
from engineer.strategy.shadow import FIELDS, OPTIONAL
from engineer.strategy.relative import BlindTraffic
from engineer.strategy.traffic import Traffic
from engineer.replay.checkpoints import passages, actual_visit
from telemetry.channel_archive import ChannelArchive


def scores(entries):
    scored = [x for x in entries.outcomes if x['label'] is not None]
    def metrics(rows):
        if not rows:
            return dict(n=0)
        return dict(n=len(rows), entries=sum(x['label'] for x in rows),
                    base=mean((x['label']-x['base'])**2 for x in rows),
                    recent=mean((x['label']-x['recent'])**2 for x in rows))
    return dict(observed_entries=sum(x['entry'] for x in entries.events),
                issued=len(entries.outcomes), censored=len(entries.outcomes)-len(scored),
                total=metrics(scored), early=metrics([x for x in scored if x['lap']<9]),
                middle=metrics([x for x in scored if 9<=x['lap']<=15]),
                late=metrics([x for x in scored if x['lap']>15]))


def read_plans(path,session):
    plans = {}
    if path:
        for record in map(json.loads,path.read_text(encoding='utf8').splitlines()):
            if record['session'] != session or not record.get('fuel_only'):
                continue
            if record['service']['track'] != 'monza full':
                raise ValueError('wrong reference')
            plans[record['tick']] = record
    return plans


def freeze(data,plans,directory):
    entries = Entries()
    traffic,blind = Traffic(),BlindTraffic()
    with (directory/'windows.jsonl').open('x') as out, (directory/'gates.jsonl').open('x') as gates:
        for i,k in enumerate(data['SessionTick']):
            tick = int(k)
            row = {name:v[i] for name,v in data.items()}
            for event in entries.feed(row):
                gates.write(json.dumps(event,allow_nan=False)+'\n')
            if not plans:
                continue
            if traffic.tick is not None and tick > traffic.tick+1:
                old,traffic = traffic,Traffic()
                traffic.feed(row)
                if tick-old.tick <= 30:
                    traffic.sectors[:] = old.sectors
                else:
                    blind = BlindTraffic()
            else:
                traffic.feed(row)
            blind.update(traffic,row)
            if tick not in plans:
                continue
            plan = plans[tick]
            ref = plan['service']
            risks = project(traffic,blind,entries,plan['fuel_only'],ref['entry'])
            record = dict(tick=tick,entry=ref['entry'],windows=risks)
            out.write(json.dumps(record,allow_nan=False)+'\n')
    entries.close()
    with (directory/'labels.jsonl').open('x') as file:
        for label in sorted(entries.outcomes,key=lambda x:x['tick']):
            file.write(json.dumps(label,allow_nan=False)+'\n')
    return scores(entries)


def evaluate(data,directory):
    own = int(data['PlayerCarIdx'][0])
    clock = data['SessionTick']/60
    cars = np.flatnonzero(((data['CarIdxClass']>=0)&(data['CarIdxLapCompleted']>=0)).any(axis=0)).tolist()
    cars.remove(own)
    passages_by_point, actual, issued = {}, {}, {}
    samples = []
    for line in (directory/'windows.jsonl').open():
        result = json.loads(line)
        tick = result['tick']
        for point,scenarios in result['windows'].items():
            for delay,scenario in enumerate(scenarios):
                if not scenario:
                    continue
                lap = int(scenario['place'])
                share = round(scenario['place']%1,10)
                if share not in passages_by_point:
                    passages_by_point[share] = [(time,i) for i in cars for _,time in passages(data,share,i)]
                observed = passages_by_point[share]
                eta = tick/60+scenario['horizon_s']
                if delay==0 and eta+2 < clock[-1]:
                    # Counterfactual at a frozen ETA. Never count lack of observations as safe.
                    for t,car in observed:
                        if abs(t-eta)<=2 and t>tick/60:
                            samples.append(dict(tick=tick,point=point,car=car,time=t,
                                                result=classify(car,scenario)))
                key = point,lap
                if key not in actual:
                    actual[key] = actual_visit(data,own,result['entry'],lap,share)
                visit = actual[key]
                if not visit or tick/60 >= visit[0]:
                    continue
                when = visit[1]
                before = min(((when-t,i) for t,i in observed if tick/60<t<=when),default=None)
                after = min(((t-when,i) for t,i in observed if when<t),default=None)
                issued[point,lap,delay] = dict(tick=tick,lap=lap,point=point,delay=delay,
                    arrival_error=eta-when, front=before,back=after,
                    critical=[dict(car=i,gap_s=t-when,result=classify(i,scenario))
                              for t,i in observed if abs(t-when)<=2],
                    shortlist=scenario['shortlist'],risk=scenario['risk'],unresolved=scenario['unresolved'],
                    outside=scenario['outside'])
    (directory/'encounters.json').write_text(json.dumps(samples,indent=2))
    return dict(checks=len(samples), distinct=len({(s['point'],s['time'],s['car']) for s in samples}),
                counts={name:sum(s['result']==name for s in samples)
                        for name in ('risk','unresolved','outside')}, actual=list(issued.values()))


def classify(car,scenario):
    if car in scenario['risk']:
        return 'risk'
    if car in scenario['outside']:
        return 'outside'
    return 'unresolved'


def replay(folder,session,directory,path=None):
    if directory.resolve().is_relative_to(folder.resolve()):
        raise ValueError('separate output required')
    meta = json.loads((folder/'session_meta.json').read_text(encoding='utf-8-sig'))
    if meta['session']['TrackName']!='monza full':
        raise ValueError('Monza full only')
    archive = ChannelArchive.find(folder)
    keep = archive['SessionNum']==session
    data = {k:archive[k][keep] for k in (*FIELDS,*OPTIONAL)}
    if not keep.any() or (np.diff(data['SessionTick'])<=0).any():
        raise ValueError('invalid session or discontinuous clock')
    plans = read_plans(path,session)
    directory.mkdir(parents=True,exist_ok=False)
    report = dict(gates=freeze(data,plans,directory))
    if plans:
        report['windows'] = evaluate(data,directory)
    (directory/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('session',type=int)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--scenarios',type=Path)
    args = parser.parse_args()
    print(replay(args.folder,args.session,args.directory,args.scenarios)['gates'])
