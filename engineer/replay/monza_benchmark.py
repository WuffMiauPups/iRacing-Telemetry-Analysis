"""Exercise the passive Monza logger without connecting to a running sim."""
import argparse
import io
import json
from pathlib import Path
from time import perf_counter

import numpy as np

from engineer.replay.ledger import evaluate
from engineer.replay.pit_reference import scenarios
from engineer.strategy.monza_window import Entries, project, watch
from engineer.strategy.relative import record_relative
from engineer.strategy.shadow import FIELDS, OPTIONAL
from telemetry.channel_archive import ChannelArchive


def benchmark(folder, session, reference):
    archive = ChannelArchive.find(folder)
    data = {k:archive[k] for k in (*FIELDS,*OPTIONAL,'PitSvFuel','IsOnTrack','OnPitRoad','LapDistPct')}
    spec = json.loads(reference.read_text(encoding='utf-8-sig'))
    meta = json.loads((folder/'session_meta.json').read_text(encoding='utf-8-sig'))
    if spec['track']!='monza full' or (spec['track'],spec['car'])!=(meta['session']['TrackName'],meta['car_name']):
        raise ValueError('wrong layout or car')
    durations, stalls = [], []
    counts = dict(scenarios=0, events=0)
    entries,stream = Entries(),io.StringIO()
    current = {}

    def rows():
        previous = None
        for i in np.flatnonzero(data['SessionNum']==session):
            started = perf_counter()
            current.update({k:v[i] for k,v in data.items()})
            yield current
            elapsed = (perf_counter()-started)*1000
            durations.append(elapsed)
            # Backlog in an ideal single worker at 60 Hz with no other workload.
            stalls.append(max(0.,(stalls[-1] if stalls else 0)+elapsed-1000/60))
            share = current['LapDistPct']
            if (current['SessionState']>=5 and current['SessionFlags']&1 and
                    previous is not None and .9<previous<=1 and -.001<=share<.1):
                return
            previous = share

    def write(item):
        json.dumps(item,allow_nan=False)
        counts['events'] += 1

    def capture(field):
        if not current['IsOnTrack'] or current['OnPitRoad']:
            return
        base = scenarios(field,spec,spec['track'],spec['car'])
        fuel = float(current['PitSvFuel'])
        adjusted = {}
        if fuel>0:
            adjusted = scenarios(field,spec,spec['track'],spec['car'],(fuel-spec['litres'])/spec['rate'])
        choices = project(field.traffic,field.blind,entries,adjusted or base,spec['entry'])
        write(dict(options=base,fuel_only=adjusted,traffic_windows=choices))
        counts['scenarios'] += 1

    evaluate(watch(record_relative(rows(),stream),entries,write),write,write,hook=capture)
    return dict(**counts,ticks=len(durations),mean_ms=float(np.mean(durations)),
                p50_p95_p99_max_ms=np.percentile(durations,[50,95,99,100]).tolist(),
                over_frame=int(np.sum(np.array(durations)>1000/60)),max_ideal_backlog_ms=max(stalls))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('session',type=int)
    parser.add_argument('reference',type=Path)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.folder,args.session,args.reference),indent=2))
