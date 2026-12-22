"""Monza virtual stops. No changes to the recorded field or driver controls."""
import argparse
import copy
import json
from pathlib import Path
from statistics import mean

import numpy as np

from engineer.strategy.monza_window import Entries, window
from engineer.strategy.relative import BlindTraffic
from engineer.strategy.traffic import Traffic
from engineer.strategy.shadow import FIELDS, OPTIONAL
from engineer.replay.checkpoints import passages
from engineer.replay.monza_window import classify
from telemetry.channel_archive import ChannelArchive


def simulate(data, reference, output):
    """One hypothetical 38 l stop per observed crossing of A.

    Use the recording player's past sector profile as track reference for
    every same-class car. For a virtual player include the actual player
    among the other cars. The pit clock is fixed by the prior experiment.
    """
    t, blind, entries = Traffic(), BlindTraffic(), Entries()
    point = reference['entry']
    past = None
    attempts = 0
    with output.open('x') as stream:
        for i,k in enumerate(data['SessionTick']):
            tick = int(k)
            row = {name:v[i] for name,v in data.items()}
            entries.feed(row)
            if t.tick is not None and tick > t.tick+1:
                old,t = t,Traffic()
                past = None
                t.feed(row)
                if tick-old.tick <= 30:
                    t.sectors[:] = old.sectors
                else:
                    blind = BlindTraffic()
            else:
                t.feed(row)
            blind.update(t,row)
            if row['SessionState'] != 4 or t.own < 0:
                past = None
                continue
            x = row['CarIdxLapDistPct']
            if past is not None:
                crossed = (past>=0)&(past<point)&(x>=point)&(x-past<.01)
                for car in np.flatnonzero(crossed).tolist():
                    if (t.classes[car]!=t.classes[t.own] or row['CarIdxOnPitRoad'][car]
                            or row['CarIdxTrackSurface'][car]!=3 or row['CarIdxLapCompleted'][car]<0):
                        continue
                    attempts += 1
                    view = copy.copy(t)
                    view.own = car
                    view.sectors = t.sectors.copy()
                    view.sectors[car] = t.sectors[t.own]
                    if not np.all(np.isfinite(view.sectors[car])):
                        continue
                    for name,ref in reference['points'].items():
                        delta = (38.-reference['litres'])/reference['rate']
                        option = dict(place=int(row['CarIdxLapCompleted'][car])+1+ref['share'],
                                      seconds=ref['passage']+delta,loss=ref['loss']+delta,clear=2.,unknown={})
                        forecast = window(view,blind,entries,option,point)
                        if forecast is None:
                            continue
                        # Store both policies without recomputing after observing outcomes.
                        forecast['without_optional_stop'] = [
                            c['car'] for c in forecast['choices']
                            if (c['stop'] if c['in_lane'] else c['stay'])['conflict']]
                        rec = dict(tick=tick,car=car,point=name,**forecast)
                        stream.write(json.dumps(rec,allow_nan=False)+'\n')
            past = x
    return attempts


def score(data,source,output):
    """Only score positive encounters or clearly observed non-conflicts."""
    cars = np.flatnonzero(((data['CarIdxClass']>=0)&(data['CarIdxLapCompleted']>=0)).any(axis=0)).tolist()
    final = data['SessionTick'][np.flatnonzero(data['SessionState']==4)[-1]]/60
    cache, examples = {}, []
    predictions = 0
    with source.open() as stream:
        for raw in stream:
            case = json.loads(raw)
            predictions += 1
            eta = case['tick']/60 + case['horizon_s']
            if eta+2 > final:
                continue
            share = round(case['place']%1,10)
            if share not in cache:
                cache[share] = {c:[stamp for _,stamp in passages(data,share,c)] for c in cars}
            nearby = [(car,stamp) for car,times in cache[share].items() if car!=case['car']
                      for stamp in times if abs(stamp-eta)<=2]
            examples.append(dict(tick=case['tick'], point=case['point'],car=case['car'],
                risk=len(case['risk']),unresolved=len(case['unresolved']),
                outside=len(case['outside']),baseline=len(case['without_optional_stop']),
                actual=[dict(car=c,gap_s=stamp-eta,passage=stamp,state=classify(c,case),
                             top={k:c in v for k,v in case['shortlist'].items()},
                             flagged_without_stop=c in case['without_optional_stop'])
                        for c,stamp in nearby]))
    output.write_text(json.dumps(examples,indent=2))
    hits = [h for x in examples for h in x['actual']]
    return dict(predictions=predictions,checked=len(examples),close=len(hits),
                distinct_passages=len({(h['car'],h['passage']) for h in hits}),
                flagged_without_stop=sum(h['flagged_without_stop'] for h in hits),
                top3={key:sum(h['top'][key] for h in hits) for key in ('stay','either','weighted')},
                counts={name:sum(h['state']==name for h in hits)
                        for name in ('risk','unresolved','outside')},
                average={k:mean(x[k] for x in examples) for k in ('risk','unresolved','outside','baseline')}
                if examples else {})


def run(folder,session,reference,output):
    if output.resolve().is_relative_to(folder.resolve()):
        raise ValueError('separate output required')
    spec = json.loads(reference.read_text(encoding='utf-8-sig'))
    meta = json.loads((folder/'session_meta.json').read_text(encoding='utf-8-sig'))
    if (spec['track']!='monza full' or meta['session']['TrackName']!=spec['track']
            or meta['car_name']!=spec['car']):
        raise ValueError('wrong layout or car')
    archive = ChannelArchive.find(folder)
    keep = archive['SessionNum']==session
    data = {k:archive[k][keep] for k in (*FIELDS,*OPTIONAL)}
    if not (data['SessionState']==4).any() or (np.diff(data['SessionTick'])<=0).any():
        raise ValueError('invalid session')
    output.mkdir(parents=True,exist_ok=False)
    frozen = output/'virtual.jsonl'
    attempts = simulate(data,spec,frozen)
    summary = score(data,frozen,output/'encounters.json')
    summary['attempts'] = attempts
    (output/'summary.json').write_text(json.dumps(summary,indent=2))
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('session',type=int)
    parser.add_argument('reference',type=Path)
    parser.add_argument('directory',type=Path)
    args = parser.parse_args()
    print(run(args.folder,args.session,args.reference,args.directory))
