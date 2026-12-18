"""Which per-car channels of a live recording actually carry data.

The sim reports every per-car channel for all car slots, used or not. A slot
that never changes in any per-car channel is treated as empty, and the value
a channel holds in most empty slots is its fill value. A channel delivers
data in the cells of used slots that differ from it. Empty slots deliver
nothing, whatever constant they hold; those with a constant of their own are
reported separately.

    python -m engineer.data.car_channels <session folder>
"""

import sys
from pathlib import Path

import numpy as np

from telemetry.channel_archive import ChannelArchive

PREFIX = 'CarIdx'
CHUNK_TICKS = 3600


def coverage(chunks):
    """Count per channel how many cells differ from its fill value.

    `chunks()` is called twice and yields {channel: array(ticks, slots)}.
    NaN cells were not recorded and are counted on their own, never as fill
    and never as data.
    """
    first, steady, ticks = {}, {}, 0
    for chunk in chunks():
        for name, values in chunk.items():
            values = np.asarray(values, dtype=float)
            seen = ~np.isnan(values)
            if name not in first:
                first[name] = np.full(values.shape[1], np.nan)
                steady[name] = np.ones(values.shape[1], dtype=bool)
            new = np.flatnonzero(np.isnan(first[name]) & seen.any(axis=0))
            first[name][new] = values[seen.argmax(axis=0)[new], new]
            steady[name] &= ((values == first[name]) | ~seen).all(axis=0)
        ticks += len(values)
    if not first:
        raise ValueError('Keine Kanäle je Auto in der Aufzeichnung')
    empty = np.logical_and.reduce(list(steady.values()))
    if not empty.any():
        raise ValueError('Kein leerer Slot, der Füllwert ist nicht bestimmbar')

    fill, other_fills = {}, {}
    for name, value in first.items():
        known = value[empty & ~np.isnan(value)]
        candidates, counts = np.unique(known, return_counts=True)
        fill[name] = candidates[counts.argmax()] if len(known) else np.nan
        other_fills[name] = int((known != fill[name]).sum()) if len(known) else 0

    differing = {name: np.zeros(len(empty), dtype=np.int64) for name in first}
    unrecorded = dict.fromkeys(first, 0)
    for chunk in chunks():
        for name, values in chunk.items():
            values = np.asarray(values, dtype=float)
            seen = ~np.isnan(values)
            differing[name] += (seen & (values != fill[name])).sum(axis=0)
            unrecorded[name] += int((~seen).sum())

    rows = []
    for name in first:
        differing[name][empty] = 0
        cells = ticks * len(empty)
        recorded = cells - unrecorded[name]
        count = int(differing[name].sum())
        rows.append({
            'channel': name,
            'fill': fill[name],
            'cells': cells,
            'differing': count,
            'share': count / recorded if recorded else 0.0,
            'slots_with_data': int((differing[name] > 0).sum()),
            'unrecorded': unrecorded[name],
            'other_fills': other_fills[name],
            'status': ('nicht aufgezeichnet' if not recorded
                       else 'liefert Werte' if count else 'fehlend'),
        })
    return {'ticks': ticks, 'slots': len(empty),
            'empty_slots': np.flatnonzero(empty).tolist(), 'rows': rows}


def archive_chunks(archive, size=CHUNK_TICKS):
    """The per-car channels of a recording, one chunk of ticks at a time."""
    names = [name for name in archive if name.startswith(PREFIX)]
    total = len(archive['SessionTime'])

    def chunks():
        for start in range(0, total, size):
            window = archive.window(start, min(start + size, total))
            yield {name: window[name] for name in names}
    return chunks


def report(result):
    used = sorted(set(range(result['slots'])) - set(result['empty_slots']))
    lines = [
        f"Ticks: {result['ticks']} · Slots je Kanal: {result['slots']} · "
        f"leere Slots: {len(result['empty_slots'])} · belegte Slots: {len(used)}",
        'Belegte Slots: ' + ', '.join(map(str, used)),
        'abweichend: Zellen belegter Slots, die nicht den Füllwert tragen · '
        'and. Fw.: leere Slots mit einer anderen Konstante als dem Füllwert',
        'fehlend: kein belegter Slot weicht je vom Füllwert ab; ein echter Wert, '
        'der dem Füllwert gleicht, ist davon nicht zu unterscheiden',
        '',
        f"{'Kanal':<30}{'Füllwert':>9}{'Zellen':>10}{'abweichend':>12}{'Anteil':>9}"
        f"{'Slots':>7}{'unaufgez.':>11}{'and. Fw.':>10}  Status",
    ]
    for row in result['rows']:
        lines.append(
            f"{row['channel']:<30}{row['fill']:>9g}{row['cells']:>10}{row['differing']:>12}"
            f"{row['share']:>9.4f}{row['slots_with_data']:>7}{row['unrecorded']:>11}"
            f"{row['other_fills']:>10}  {row['status']}")
    return '\n'.join(lines)


def main(argv):
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    archive = ChannelArchive.find(argv[0])
    if archive is None:
        print(f'Keine Kanalaufzeichnung in {argv[0]}')
        return 1
    print(f'Aufzeichnung: {Path(argv[0]).name}')
    print(report(coverage(archive_chunks(archive))))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
