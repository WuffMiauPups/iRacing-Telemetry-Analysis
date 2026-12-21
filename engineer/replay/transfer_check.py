"""Event-disjoint, chronological transfer check for next clean lap fuel and time."""
import json
import sys
from pathlib import Path
from collections import Counter
import numpy as np
from telemetry.recordings import read_ibt
from telemetry.channel_archive import ChannelArchive

CUTOFF = '2026-12-01'
OUT = Path('AI_Development/LS07')
WEIGHTS = np.array([1.,2.,3.])/6
NAMES = ['litres','seconds']


def samples(data, num):
    x = data['LapDistPct']
    t = data['SessionTick'].astype('int64')
    f = data['FuelLevel'].astype(float)
    eligible = (data['SessionNum']==num) & (data['SessionState']==4)
    lines = np.flatnonzero((x[:-1]>.95)&(x[1:]>=-.001)&(x[1:]<.05)&eligible[1:]&eligible[:-1])+1
    hist = []
    for a,b in zip(lines,lines[1:]):
        lap = slice(a,b+1)
        fuel = f[a]-f[b]
        seconds = (t[b]-t[a])/60
        if (data['Lap'][a]<2 or not eligible[lap].all() or data['OnPitRoad'][lap].any()
                or not .05<fuel<60 or not 30<seconds<1200 or (np.diff(f[lap])>.05).any()
                or (np.diff(t[lap])!=1).any() or (np.abs(np.diff(x[a:b]))>.1).any()
                or not np.isfinite(f[lap]).all()):
            hist.clear()
            continue
        row = np.array([fuel,seconds,np.mean(data['Throttle'][lap]>.98),
                        np.mean((data['Throttle'][lap]<.05)&(data['Brake'][lap]<.05))])
        if len(hist)>=3:
            history = np.array(hist[-3:])
            ref = WEIGHTS @ history[:,:2]
            features = np.r_[(history[:,:2]/ref-1).ravel(),history[:,2:].ravel()]
            yield features,ref,row[:2],history[-1,:2],np.median(history[:,:2],axis=0)
        hist.append(row)


def validate(items):
    fit = np.array([v[0]=='train' for v in items])
    groups = np.array([v[1] for v in items])
    assert not set(groups[fit]) & set(groups[~fit])
    x,base,y,last,med = [np.stack(v) for v in zip(*(v[2] for v in items))]
    center,scale = x[fit].mean(0),x[fit].std(0).clip(1e-6)
    x = (x-center)/scale
    x = np.column_stack((x,np.ones(len(x))))
    # One fixed regularization, no model selection on the evaluation period.
    residual = np.clip(y[fit]/base[fit]-1,-.1,.1)
    coefs = np.linalg.solve(x[fit].T@x[fit]+10*np.eye(x.shape[1]), x[fit].T@residual)
    pred = base*(1+np.clip(x@coefs,-.1,.1))
    np.savez(OUT/'transfer.npz',mean=center,scale=scale,coefficients=coefs)
    report = {}
    for name,p in [('weighted',base),('last',last),('median',med),('ridge',pred)]:
        rel = np.abs(p/y-1)*100
        report[name]=dict(median_pct=np.median(rel[~fit],axis=0).tolist(),
                          mean_pct=rel[~fit].mean(0).tolist(),
                          macro_pct=np.mean([rel[groups==g].mean(0) for g in set(groups[~fit])],axis=0).tolist())
    return dict(train_events=len(set(groups[fit])),test_events=len(set(groups[~fit])),
                train_laps=int(fit.sum()),test_laps=int((~fit).sum()), metrics=report)


def main():
    root = Path.home()/'Documents/iRacing/telemetry'
    listing = Path('docs/auto/evidence/run36_katalog.jsonl')
    paths = sorted(root.glob('*.ibt'))
    missing = [name for name,found in ((listing.as_posix(),listing.is_file()),
                                       ('Documents/iRacing/telemetry/*.ibt',paths),
                                       ('race_logs',Path('race_logs').is_dir())) if not found]
    if missing:
        sys.exit(f"Lokal fehlt: {', '.join(missing)}.")
    OUT.mkdir(exist_ok=True,parents=True)
    catalog = {r['name']:r for r in map(json.loads,listing.read_text(encoding='utf8').splitlines()) if r['kind']=='ibt'}
    counts = Counter()
    items = []
    seen = set()
    for path in paths:
        try:
            meta,data = read_ibt(path)
        except (ValueError, OSError):
            counts['unreadable']+=1
            continue
        counts['readable']+=1
        counts['opponents']+=int('CarIdxLapDistPct' in data)
        counts['fuel']+=int('FuelLevel' in data)
        r = catalog.get(path.name)
        if not r or not r.get('event') or meta['hz']!=60 or r.get('error'):
            continue
        if r['track'] in ('monza full','barcelona historic') or not r['date']:
            continue
        if not all(k in data for k in ('Throttle','Brake','FuelLevel','SessionTick','OnPitRoad','Lap','LapDistPct','SessionState','SessionNum')):
            continue
        for session in r['driven']:
            if session.get('type')!='Race':
                continue
            split = 'train' if r['date'][:10]<CUTOFF else 'test'
            for sample in samples(data,session['num']):
                key = (r['event'],tuple(sample[2]),tuple(sample[1]))
                if key in seen:
                    continue
                seen.add(key)
                items.append((split,r['event'],sample))
    folders = [p for p in Path('race_logs').iterdir() if p.is_dir()]
    archives = []
    for p in folders:
        a = ChannelArchive.find(p)
        if a is not None and 'CarIdxLapDistPct' in a:
            archives.append(p.name)
    report=dict(ibt=len(paths),counts=dict(counts),archives=archives,cutoff=CUTOFF,
                order=NAMES, result=validate(items))
    (OUT/'transfer.json').write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf8')
    print(report)

if __name__=='__main__':
    main()
