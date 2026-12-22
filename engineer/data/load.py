"""Frame rate and load of the machine over the time on track, per recording.

FrameRate is described by the sim as "Average frames per second". It changes in
nearly every row, and most files hold a block of 0 near their start. Its 1 % and 0.1 %
values are therefore values of an average, over a span that is not known; they
do not replace a measurement of single frame times.

    python -m engineer.data.load <recording.ibt> [<recording.ibt> ...]
"""

import argparse
import sys
from pathlib import Path

import numpy as np

from telemetry.recordings import read_ibt

FPS = 'FrameRate'
LOADS = ('CpuUsageFG', 'CpuUsageBG', 'GpuUsage')
MOVING_KMH = 10
WIDTH = 14


def below(values, per_mille):
    """The value with per_mille / 1000 of the sorted rows below it."""
    ranked = np.sort(values)
    return float(ranked[min(len(ranked) - 1, len(ranked) * per_mille // 1000)])


def on_track(data):
    """Rows on track and the rule that chose them. IsOnTrack is used where it
    changes; the disk recordings keep it at 1 all the time, there the car has
    to move faster than MOVING_KMH."""
    track = data.get('IsOnTrack')
    if track is not None and (track != track[0]).any():
        return np.asarray(track, dtype=bool), 'IsOnTrack'
    if 'Speed' not in data:
        raise ValueError('Weder IsOnTrack (ändert sich) noch Speed vorhanden')
    return np.asarray(data['Speed'], dtype=float) * 3.6 > MOVING_KMH, 'Speed'


def stat(values, unit, *marks):
    if not len(values):
        return dict(unit=unit, median=None, **{name: None for name, _ in marks})
    return dict(unit=unit, median=float(np.median(values)),
                **{name: below(values, per_mille) for name, per_mille in marks})


def measure(meta, data):
    selected, rule = on_track(data)
    result = dict(hz=meta['hz'], rows=len(selected), selected=int(selected.sum()),
                  rule=rule, seconds=round(int(selected.sum()) / meta['hz'], 3),
                  fps_changes=None, zero_file=0, zero_rows=0, channels={})
    units = meta.get('units', {})
    if FPS in data:
        fps = np.asarray(data[FPS], dtype=float)
        result['fps_changes'] = float((fps[1:] != fps[:-1]).mean()) if len(fps) > 1 else 0.0
        result['zero_file'] = int((fps == 0).sum())
        chosen = fps[selected & np.isfinite(fps)]
        # 0 is the build-up of the average, not a measurement.
        result['zero_rows'] = int((chosen == 0).sum())
        result['channels'][FPS] = stat(chosen[chosen != 0], units.get(FPS, ''),
                                       ('low1', 10), ('low01', 1))
    for name in LOADS:
        if name in data:
            values = np.asarray(data[name], dtype=float)[selected]
            result['channels'][name] = stat(values[np.isfinite(values)], units.get(name, ''),
                                            ('p99', 990))
    return result


def load(path):
    meta, data = read_ibt(Path(path))
    try:
        return measure(meta, data)
    finally:
        del meta, data   # the recording stays mapped while they live


def number(value, digits=2):
    return '-' if value is None else f'{value:.{digits}f}'


def table(names, results):
    columns = [chr(65 + i) for i in range(len(results))]
    lines = ['Aufzeichnungen:'] + [f'  {c}: {n}' for c, n in zip(columns, names)]

    def row(label, cell):
        lines.append(f'{label:<34}' + ''.join(f'{cell(r):>{WIDTH}}' for r in results))

    lines.append(f'{"":<34}' + ''.join(f'{c:>{WIDTH}}' for c in columns))
    row('Zeilen gesamt', lambda r: str(r['rows']))
    row('Zeilen auf der Strecke', lambda r: str(r['selected']))
    row('Auswahl nach', lambda r: r['rule'])
    row('Sekunden auf der Strecke', lambda r: number(r['seconds'], 1))
    row('FrameRate ändert sich (Zeilen)', lambda r: '-' if r['fps_changes'] is None
        else f"{100 * r['fps_changes']:.1f} %")
    row('0-Werte in der Datei (Zeilen)', lambda r: str(r['zero_file']))
    row('0-Werte ausgeschlossen (Zeilen)', lambda r: str(r['zero_rows']))
    for name in (FPS, *LOADS):
        marks = ('median', 'low1', 'low01') if name == FPS else ('median', 'p99')
        labels = dict(median='Median', low1='1-%-Wert', low01='0,1-%-Wert', p99='99-%-Wert')
        for mark in marks:
            def cell(r, name=name, mark=mark):
                found = r['channels'].get(name)
                return '-' if found is None else number(found[mark], 3 if name != FPS else 2)
            unit = next((r['channels'][name]['unit'] for r in results if name in r['channels']), '')
            row(f'{name} {labels[mark]} [{unit}]', cell)
    shares = [r['fps_changes'] for r in results if r['fps_changes'] is not None]
    if shares and min(shares) > .5:
        lines += ['',
                  'FrameRate ändert sich in fast jeder Zeile: es ist kein Wert, der etwa einmal pro Sekunde',
                  'aktualisiert wird, sondern laut Simulation ein Mittel („Average frames per second").',
                  'Der 1-%-Wert ist der Wert, unter dem 1 % der Zeilen auf der Strecke liegen, der 0,1-%-Wert',
                  '0,1 %, jeweils von diesem Mittel. Über welche Spanne gemittelt wird, ist nicht bekannt;',
                  'eine Messung einzelner Bildzeiten ersetzt das nicht.']
    elif shares:
        lines += ['', 'FrameRate ändert sich nicht in jeder Zeile; die 1-%-Werte sind Werte einer',
                  'seltener aktualisierten Zahl.']
    medians = [r['channels'][n]['median'] for r in results for n in LOADS if n in r['channels']]
    if any(m is not None and m < 1 for m in medians):
        lines.append('Last-Kanäle: die Tabelle der Aufzeichnung nennt die Einheit, Mediane hier liegen aber unter 1 '
                     '(Anteil statt Prozent, nicht verifiziert).')
    return '\n'.join(lines)


def main(argv):
    parser = argparse.ArgumentParser(prog='python -m engineer.data.load')
    parser.add_argument('recordings', nargs='+')
    args = parser.parse_args(argv)
    results = []
    for path in args.recordings:
        try:
            results.append(load(path))
        except Exception as e:
            print(f'{path}: {type(e).__name__}: {e}')
            return 1
    print(table([Path(p).name for p in args.recordings], results))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
