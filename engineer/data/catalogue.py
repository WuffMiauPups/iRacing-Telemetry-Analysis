"""A catalogue of every recording: car, track, sessions, setup, conditions,
duration and which channels change.

Fields come from a fixed list without the names and numbers of drivers,
teams, customers and leagues; the event enters only as a hash. A setup is
called by its file name, not by its folder, which may be a person's name.

    python -m engineer.data.catalogue --ibt <folder> --logs <folder> --out <file.jsonl>
"""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

import config
from telemetry.channel_archive import FOLDER, INDEX
from telemetry.recordings import read

CSV = 'telemetry_detailed.csv'
CONDITIONS = ('TrackSurfaceTemp', 'TrackAirTemp', 'TrackSkies', 'TrackWindVel',
              'TrackWindDir', 'TrackRelativeHumidity', 'TrackPrecipitation')
SHOWN_CHANNELS = ('Speed', 'FuelLevel', 'OnPitRoad', 'LapDistPct', 'CarIdxLapDistPct',
                  'CarIdxOnPitRoad', 'LFwearL', 'LFshockDefl', 'SessionTime',
                  'SessionNum', 'SessionState', 'SessionTimeRemain')
BLOCK_BYTES = 1 << 26
LISTED = 15
ERRORS = 5


def short_hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]


def flag(value):
    return {'1': True, '0': False}.get(value)


def has_archive(folder):
    channels = folder / FOLDER
    return (channels / INDEX).exists() and any(channels.glob('part_*.npz'))


def empty(kind, name, date, error):
    return dict(kind=kind, name=name, date=date, car='', car_name='', track='',
                track_name='', layout='', track_length='', event=None, listed=[],
                driven=[], hz=0, rows=0, seconds=0,
                setup=dict(name='', fixed=None, modified=None, settings=0, hash=None),
                conditions={}, channels={}, error=error)


def ibt_changes(data):
    """Compare the raw bytes of every row with the first row, block by block,
    and map the bytes that ever differ back to the channels."""
    views = list(data.values())
    buffer = views[0].base
    rows, stride = len(views[0]), views[0].strides[0]
    start = {k: v.__array_interface__['data'][0] for k, v in data.items()}
    low = min(start.values())
    spans = {k: (start[k] - low, start[k] - low + v.itemsize * (v.size // rows))
             for k, v in data.items()}
    width = max(stop for _, stop in spans.values())
    raw = np.ndarray((rows, width), dtype='u1', buffer=buffer,
                     offset=low - buffer.__array_interface__['data'][0],
                     strides=(stride, 1))
    changed = np.zeros(width, dtype=bool)
    step = max(1, BLOCK_BYTES // width)
    for i in range(1, rows, step):
        changed |= (raw[i:i + step] != raw[0]).any(axis=0)
    return {k: bool(changed[a:b].any()) for k, (a, b) in spans.items()}


def value_changes(blocks):
    """Whether any value differs from the first row; NaN equals NaN."""
    first, changed = {}, {}
    for block in blocks:
        for name, values in block.items():
            values = np.asarray(values)
            if not len(values):
                continue
            if name not in first:
                first[name], changed[name] = values[0], False
            if changed[name]:
                continue
            same = values == first[name]
            if values.dtype.kind == 'f':
                same |= np.isnan(values) & np.isnan(first[name])
            changed[name] = not same.all()
    return changed


def archive_blocks(archive, rows):
    step = config.ARCHIVE_PART_TICKS
    for i in range(0, rows, step):
        yield archive.window(i, min(rows, i + step))


def driven(values, listed, hz):
    """One entry per session number, in the order it first appears."""
    numbers, first, counts = np.unique(np.asarray(values), return_index=True,
                                       return_counts=True)
    out = []
    for n in np.argsort(first, kind='stable'):
        num = int(numbers[n]) if np.isfinite(numbers[n]) else None
        rows = int(counts[n])
        out.append(dict(num=num,
                        type=listed[num] if num is not None and 0 <= num < len(listed) else None,
                        rows=rows, seconds=round(rows / hz, 3)))
    return out


def entry(path, root):
    """The catalogue entry of a disk recording or of a session folder."""
    path = Path(path)
    if path.suffix.lower() == '.ibt':
        kind = 'ibt'
        name = path.relative_to(root).as_posix()
        date = path.stem[-19:]
        source = path
    else:
        kind = 'archive' if has_archive(path) else 'csv'
        name = path.name
        date = path.name[:16].replace('_', ' ')
        source = path / CSV
    try:
        meta, data = read(source)
        return described(kind, name, date, path, meta, data)
    except Exception as e:
        # The text of an OSError holds the whole path and with it the user's name.
        reason = (e.strerror or 'ohne Text') if isinstance(e, OSError) else e
        return empty(kind, name, date, f'{type(e).__name__}: {reason}')


def described(kind, name, date, path, meta, data):
    session = meta.get('session', {})

    def text(key):
        return str(meta.get(key) or session.get(key) or '').strip()

    if kind == 'ibt':
        rows = len(next(iter(data.values())))
        channels = ibt_changes(data)
        car, car_name = meta.get('CarPath', ''), meta.get('CarScreenName', '')
        track_name = text('TrackDisplayName')
        listed = list(meta['sessions'])
    else:
        rows = len(data['SessionTime']) if 'SessionTime' in data else len(next(iter(data.values())))
        blocks = archive_blocks(data, rows) if kind == 'archive' else [data]
        changed = value_changes(blocks)
        channels = {k: changed.get(k, False) for k in data}
        # The session reader puts placeholders where a field is unknown, and
        # its track is the app's key; the sim's own names are in the session.
        car = ''
        car_name = '' if meta['car'] == 'CSV ohne Fahrzeug' else meta['car']
        shown = str(session.get('TrackDisplayName') or meta['TrackDisplayName']).strip()
        track_name = '' if shown == path.name else shown
        listed = [] if meta['sessions'] == ['CSV'] else list(meta['sessions'])
    hz = meta['hz']
    event = text('SubSessionID')
    settings = meta.get('setup') or {}
    return dict(
        kind=kind, name=name, date=date, car=car, car_name=car_name,
        track=text('TrackName'), track_name=track_name, layout=text('TrackConfigName'),
        track_length=text('TrackLength'),
        event=None if event in ('', '0', '-1') else short_hash(event),
        listed=listed,
        driven=driven(data['SessionNum'], listed, hz) if 'SessionNum' in data else [],
        hz=hz, rows=rows, seconds=round(rows / hz, 3),
        setup=dict(name=re.split(r'[\\/]', text('DriverSetupName'))[-1], fixed=flag(text('IsFixedSetup')),
                   modified=flag(text('DriverSetupIsModified')), settings=len(settings),
                   hash=short_hash(json.dumps(sorted(settings.items()))) if settings else None),
        conditions={k: text(k) for k in CONDITIONS if text(k)},
        channels=dict(sorted(channels.items())), error='')


def build(ibt_folder, logs_folder):
    """One entry per disk recording and per session folder with a recording."""
    entries = []
    if ibt_folder is not None:
        root = Path(ibt_folder)
        entries += [entry(p, root) for p in root.rglob('*.ibt')]
    if logs_folder is not None:
        logs = Path(logs_folder)
        entries += [entry(p, logs) for p in logs.iterdir()
                    if p.is_dir() and ((p / CSV).is_file() or has_archive(p))]
    return sorted(entries, key=lambda e: (e['kind'], e['name']))


def summary(entries):
    lines = []

    def listed(title, table):
        """table: {label: (count, hours)}, largest count first."""
        lines.append(title)
        ranked = sorted(table.items(), key=lambda item: (-item[1][0], item[0]))
        for label, (count, hours) in ranked[:LISTED]:
            lines.append(f'  {label}: {count} Aufzeichnungen, {hours:.1f} h')
        if len(ranked) > LISTED:
            lines.append(f'  … und {len(ranked) - LISTED} weitere')

    kinds = Counter(e['kind'] for e in entries)
    lines.append(f'Einträge: {len(entries)} (' + ', '.join(
        f'{k} {kinds[k]}' for k in ('ibt', 'archive', 'csv')) + ')')
    failed = [e for e in entries if e['error']]
    lines.append(f'Fehler: {len(failed)}')
    lines += [f"  {e['name']}: {e['error']}" for e in failed[:ERRORS]]
    if len(failed) > ERRORS:
        lines.append(f'  … und {len(failed) - ERRORS} weitere')
    good = [e for e in entries if not e['error']]

    def table(key):
        result = defaultdict(lambda: [0, 0.0])
        for e in good:
            result[key(e)][0] += 1
            result[key(e)][1] += e['seconds'] / 3600
        return result

    listed('Nach Auto:', table(lambda e: e['car'] or e['car_name'] or 'unbekannt'))
    listed('Nach Strecke und Layout:', table(lambda e: ' / '.join(
        x for x in (e['track'] or e['track_name'] or 'unbekannt', e['layout']) if x)))
    types = defaultdict(lambda: [0, 0.0])
    for e in good:
        for kind in {d['type'] or 'unbekannt' for d in e['driven']}:
            types[kind][0] += 1
        for d in e['driven']:
            types[d['type'] or 'unbekannt'][1] += d['seconds'] / 3600
    listed('Gefahrene Sitzungstypen (Aufzeichnungen mit dem Typ, Stunden darin):', types)
    lines.append(f"Setups: {sum(bool(e['setup']['name']) for e in good)} mit Namen, "
                 f"{sum(e['setup']['fixed'] is True for e in good)} fest")
    disk = [e for e in good if e['kind'] == 'ibt']
    lines.append(f'Kanäle in {len(disk)} Platten-Aufzeichnungen (vorhanden / ändert sich):')
    for name in SHOWN_CHANNELS:
        present = sum(name in e['channels'] for e in disk)
        changing = sum(e['channels'].get(name, False) for e in disk)
        lines.append(f'  {name}: {present} / {changing}')
    return '\n'.join(lines)


def main(argv):
    parser = argparse.ArgumentParser(prog='python -m engineer.data.catalogue')
    parser.add_argument('--ibt')
    parser.add_argument('--logs')
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    out = Path(args.out).resolve()
    for source in (args.ibt, args.logs):
        if source is not None and out.is_relative_to(Path(source).resolve()):
            print(f'Ausgabe liegt in einem Quellordner, nichts geschrieben: {out}')
            return 2
    entries = build(args.ibt, args.logs)
    with out.open('w', encoding='utf-8', newline='\n') as stream:
        for e in entries:
            stream.write(json.dumps(e, ensure_ascii=False) + '\n')
    print(summary(entries))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
