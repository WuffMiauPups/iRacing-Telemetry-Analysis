"""Offline live-archive audit. python -m engineer.replay.ledger ARCHIVE NEW_DIRECTORY"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from engineer.strategy.field import Field, METHODS, HORIZONS
from engineer.strategy.traffic import CHANNELS, DRIVING, JUMP, STATES
from engineer.replay.race import RACING
from telemetry.channel_archive import ChannelArchive


def evaluate(rows, publish, observe, hz=60, hook=None):
    """Emit immutable predictions immediately, outcomes separately at passage or censoring."""
    field = Field(hz)
    pending = defaultdict(list)
    epoch, seq, before = 0, 0, None

    def close(reason):
        for items in pending.values():
            for ident, method, _, _, _ in items:
                observe(dict(id=ident, method=method, reason=reason, error=None))
        pending.clear()

    for row in rows:
        predictions = field.feed(row)
        t = field.traffic
        if hook is not None and predictions:
            hook(field)
        if epoch != field.epoch:
            close('session_or_tick_gap')
            epoch = field.epoch
            before = None
        if int(row['SessionState']) != RACING:
            close('not_racing')
        for car in list(pending):
            remaining = []
            at = t.progress[car]
            reason = None
            if t.state[car] != DRIVING:
                reason = STATES[t.state[car]]
            elif row['CarIdxLapCompleted'][car] < 0 or not np.isfinite(at) or abs(at-before[car]) >= JUMP:
                reason = 'jump'
            for ident, method, place, due, horizon in pending[car]:
                if reason:
                    observe(dict(id=ident, method=method, reason=reason, error=None))
                elif at >= place and at > before[car]:
                    moment = (t.tick-(at-place)/(at-before[car]))/hz
                    observe(dict(id=ident, method=method, reason=None, error=float(moment-due),
                                 observed_tick=t.tick, passage=float(moment)))
                elif t.now > due+horizon:
                    observe(dict(id=ident, method=method, reason='timeout', error=None))
                else:
                    remaining.append((ident, method, place, due, horizon))
            pending[car] = remaining
        for record in predictions:
            seq += 1
            record['id'] = seq
            publish(record)
            for name, place in record['predictions'].items():
                if place is None:
                    observe(dict(id=seq, method=name, reason='no_profile', error=None))
                else:
                    h = record['horizon']
                    pending[record['car']].append((seq, name, place, t.now+h, h))
        before = t.progress.copy()
    close('archive_end')


def summarize(folder, session=None):
    cases = {}
    skipped = set()
    with (folder/'forecast.jsonl').open(encoding='utf8') as f:
        for line in f:
            rec = json.loads(line)
            if session is not None and rec['session'] != session:
                skipped.add(rec['id'])
                continue
            if rec['id'] in cases:
                raise ValueError('duplicate forecast')
            cases[rec['id']] = (rec['phase'], rec['horizon'], rec['predictions'], {})
    with (folder/'outcome.jsonl').open(encoding='utf8') as f:
        for line in f:
            rec = json.loads(line)
            if rec['id'] in skipped:
                continue
            if rec['method'] in cases[rec['id']][3]:
                raise ValueError('duplicate outcome')
            cases[rec['id']][3][rec['method']] = rec['error']
    if any(set(c[3]) != set(METHODS) for c in cases.values()):
        raise ValueError('missing outcome')
    result = []
    for phase in ['all', *sorted({c[0] for c in cases.values()})]:
        for horizon in HORIZONS:
            group = [c for c in cases.values() if c[1] == horizon and phase in ('all', c[0])]
            if not group:
                continue
            common = [c for c in group if None not in c[3].values()]
            for method in METHODS:
                errors = [c[3][method] for c in common]
                observed = [c[3][method] for c in group if c[3][method] is not None]
                paired = [(abs(c[3][method]), abs(c[3]['last'])) for c in group
                          if c[3][method] is not None and c[3]['last'] is not None]
                result.append(dict(paired=len(paired),
                                   paired_median=float(np.median([v for v, _ in paired])) if paired else None,
                                   paired_last=float(np.median([v for _, v in paired])) if paired else None,
                                   session=session, phase=phase, horizon=horizon, method=method, total=len(group),
                                   available=sum(c[2][method] is not None for c in group),
                                   observed=len(observed), common=len(errors),
                                   median_all=float(np.median(np.abs(observed))) if observed else None,
                                   median=float(np.median(np.abs(errors))) if errors else None,
                                   p90=float(np.percentile(np.abs(errors), 90)) if errors else None,
                                   bias=float(np.mean(errors)) if errors else None))
    return result


def replay(folder, output, reference=None):
    folder, output = Path(folder).resolve(), Path(output).resolve()
    if output.is_relative_to(folder):
        raise ValueError('separate output directory required')
    archive = ChannelArchive.find(folder)
    if archive is None:
        raise ValueError('channel archive missing')
    names = (*CHANNELS, 'SessionNum', 'SessionState', 'SessionFlags')
    data = {n: archive[n] for n in names}
    output.mkdir(parents=True, exist_ok=False)
    rows = ({n: a[i] for n, a in data.items()} for i in range(len(data['SessionTick'])))
    with (output/'forecast.jsonl').open('x', encoding='utf8') as a, (output/'outcome.jsonl').open('x', encoding='utf8') as b:
        def sink(stream):
            return lambda obj: stream.write(json.dumps(obj, ensure_ascii=False, allow_nan=False)+'\n')
        if reference is None:
            evaluate(rows, sink(a), sink(b))
        else:
            from engineer.replay.pit_reference import scenarios
            meta = json.loads((folder/'session_meta.json').read_text(encoding='utf-8-sig'))
            with (output/'scenarios.jsonl').open('x', encoding='utf8') as file:
                write = sink(file)

                def capture(field):
                    t = field.traffic
                    options = scenarios(field, reference, meta['session']['TrackName'], meta['car_name'])
                    write(dict(session=field.session, epoch=field.epoch, tick=t.tick,
                               simulation=True, service=reference, options=options))

                evaluate(rows, sink(a), sink(b), hook=capture)
    # SessionState=4 is also seen in practice. Never pool sessions silently.
    result = [metric for number in sorted(set(map(int, data['SessionNum'])))
              for metric in summarize(output, number)]
    (output/'metrics.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive')
    parser.add_argument('output')
    parser.add_argument('--reference', type=Path, help='independent earlier pit calibration JSON')
    args = parser.parse_args()
    ref = json.loads(args.reference.read_text(encoding='utf-8-sig')) if args.reference else None
    for entry in replay(args.archive, args.output, ref):
        if entry['phase'] == 'all':
            print(entry['session'], entry['horizon'], entry['method'], entry['common'], entry['median'])

