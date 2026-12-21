"""Post-race comparison around observed pit entries, never fed to live strategy."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
from telemetry.channel_archive import ChannelArchive
from engineer.replay.checkpoints import passages


def finish(data,car):
    x = data['CarIdxLapDistPct'][:,car]
    tick = data['SessionTick']
    observed = ((x[:-1]>.98)&(x[1:]>=-.001)&(x[1:]<.02)&
                (data['SessionState'][1:]==5)&(np.diff(tick)==1)&
                ~data['CarIdxOnPitRoad'][1:,car].astype(bool))
    for k in np.flatnonzero(observed)+1:
        distance = 1-float(x[k-1])
        return (int(data['CarIdxLapCompleted'][k,car]),
                (int(tick[k-1])+distance/(distance+float(x[k])))/60,
                int(data['CarIdxPosition'][k,car]))
    return None


def comparison(own,other,first,second,visits,marks):
    """Same completed lap at each end. Positive gaps favour the player."""
    start = min(first,second)-1
    end = max(first,second)
    if any(sum(start < lap <= end for lap in visits[i])!=1 for i in [own,other]):
        return None
    def gap(point,lap):
        return marks[other][point][lap]-marks[own][point][lap]
    def lane(i,lap):
        return marks[i]['B'][lap]-marks[i]['A'][lap-1]
    try:
        initial = gap('A',start)
        after = gap('B',end)
        player = lane(own,first)
        rival = lane(other,second)
    except KeyError:
        return None
    if min(player,rival)<=0:
        return None
    extra = {}
    for key,point,lap in [('later','C',end),('one_lap_on','B',end+1)]:
        if all(lap in marks[i][point] for i in [own,other]):
            extra[key] = gap(point,lap)
    return dict(car=other,own_stop=first,other_stop=second,initial=initial,after=after,
                swing=after-initial,own_passage=player,rival_passage=rival,
                other_sections=after-initial-(rival-player),**extra)


def analyze(folder,session,gates,reference):
    archive = ChannelArchive.find(folder)
    keep = archive['SessionNum']==session
    data = {k:archive[k][keep] for k in ('CarIdxLapDistPct','CarIdxLapCompleted','CarIdxPosition',
            'SessionTick','CarIdxTrackSurface','CarIdxOnPitRoad','PlayerCarIdx','SessionState')}
    own = int(data['PlayerCarIdx'][-1])
    spec = json.loads(reference.read_text(encoding='utf-8-sig'))
    if spec['track']!='monza full':
        raise ValueError('Monza full only')
    visits = defaultdict(list)
    for event in map(json.loads,gates.read_text().splitlines()):
        if event['session']==session and event['kind']=='gate' and event['entry']:
            visits[event['car']].append(event['lap'])
    pit = data['CarIdxOnPitRoad'][:,own].astype(bool)
    for k in np.flatnonzero(pit[1:] & ~pit[:-1])+1:
        if data['SessionState'][k]==4:
            visits[own].append(int(data['CarIdxLapCompleted'][k,own])+1)
    places = dict(A=spec['entry'],B=spec['points']['B']['share'],C=spec['points']['C']['share'])
    marks = {i:{p:dict(passages(data,x,i)) for p,x in places.items()} for i in visits}
    ours = finish(data,own)
    pairs = []
    for first in visits[own]:
        for car,stops in visits.items():
            if car==own:
                continue
            for second in stops:
                item = comparison(own,car,first,second,visits,marks)
                if item is None:
                    continue
                theirs = finish(data,car)
                if ours and theirs and ours[0]==theirs[0]:
                    item['finish_gap'] = theirs[1]-ours[1]
                    item['positions_at_line'] = [ours[2],theirs[2]]
                pairs.append(item)
    return sorted(pairs,key=lambda p:abs(p['initial']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('session',type=int)
    parser.add_argument('gates',type=Path)
    parser.add_argument('reference',type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.folder,args.session,args.gates,args.reference),indent=2))
