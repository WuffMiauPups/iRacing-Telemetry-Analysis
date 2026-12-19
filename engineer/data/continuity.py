"""Count what a recording lost: gaps, repeated samples and resets.

The count follows the sim's tick counter. Its session clock repeats a value
and then skips one now and then without any tick being lost, so the clock
alone would report gaps that are none.

    python -m engineer.data.continuity <session folder or .ibt file>
"""

import json
import sys
from pathlib import Path

import numpy as np

from telemetry.channel_archive import ChannelArchive
from telemetry.recordings import read_ibt

NEEDED = ('SessionTick', 'SessionTime', 'SessionNum')
SHOWN = 20


def continuity(data):
    """Where consecutive samples do not follow each other.

    Every position is the index of the later sample. A change of session is
    not a gap: the ticks between two sessions are not part of either.
    """
    missing = [name for name in NEEDED if name not in data]
    if missing:
        raise ValueError('Lücken sind nicht zählbar, es fehlt ' + ', '.join(missing))
    tick = np.asarray(data['SessionTick']).astype(np.int64)
    time = np.asarray(data['SessionTime'], dtype=float)
    session = np.asarray(data['SessionNum'])
    step = np.diff(tick)
    same = session[1:] == session[:-1]

    def positions(mask):
        return (np.flatnonzero(mask) + 1).tolist()

    gaps = np.flatnonzero(same & (step > 1))
    return {
        'samples': len(tick),
        'session_changes': positions(~same),
        'gaps': [(int(i) + 1, int(step[i]) - 1) for i in gaps],
        'lost_ticks': int((step[gaps] - 1).sum()),
        'duplicate_ticks': positions(same & (step == 0)),
        'resets': positions(same & (step < 0)),
        'duplicate_times': positions(same & (np.diff(time) == 0)),
    }


def load(path):
    """The channels of a disk recording or of a session folder's archive."""
    path = Path(path)
    if path.suffix.lower() == '.ibt':
        return read_ibt(path)[1]
    archive = ChannelArchive.find(path)
    if archive is None:
        raise ValueError(f'Keine Kanalaufzeichnung in {path.name}')
    return archive


def report(result):
    def listed(values):
        more = f' … und {len(values) - SHOWN} weitere' if len(values) > SHOWN else ''
        return (', '.join(map(str, values[:SHOWN])) or '–') + more

    return '\n'.join([
        f"Samples: {result['samples']} · Sessionwechsel: {len(result['session_changes'])}",
        f"Lücken: {len(result['gaps'])} · verlorene Ticks: {result['lost_ticks']}",
        f"doppelte Ticks: {len(result['duplicate_ticks'])} · "
        f"doppelte Zeitstempel: {len(result['duplicate_times'])} · "
        f"Resets: {len(result['resets'])}",
        'Positionen sind der Index des späteren Samples.',
        'Sessionwechsel bei: ' + listed(result['session_changes']),
        'Lücken (Index: verlorene Ticks): '
        + listed([f'{index}: {lost}' for index, lost in result['gaps']]),
        'doppelte Ticks bei: ' + listed(result['duplicate_ticks']),
        'doppelte Zeitstempel bei: ' + listed(result['duplicate_times']),
        'Resets bei: ' + listed(result['resets']),
    ])


def held(folder):
    """What the live reader itself noted as lost, from tick_losses.json."""
    path = Path(folder) / 'tick_losses.json'
    if not path.exists():
        return 'Vom Leser nicht festgehalten (Aufzeichnung ohne tick_losses.json)'
    try:
        losses = json.loads(path.read_text(encoding='utf-8'))
        return (f"Vom Leser festgehalten: {int(losses['lost'])} verlorene Ticks "
                f"in {len(losses['gaps'])} Lücken")
    except (OSError, ValueError, KeyError, TypeError):
        return 'Vom Leser festgehalten: nicht lesbar (tick_losses.json)'


def main(argv):
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    try:
        result = continuity(load(argv[0]))
    except (OSError, ValueError) as e:
        print(e)
        return 1
    print(f'Aufzeichnung: {Path(argv[0]).name}')
    print(report(result))
    if Path(argv[0]).suffix.lower() != '.ibt':
        print(held(argv[0]))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
