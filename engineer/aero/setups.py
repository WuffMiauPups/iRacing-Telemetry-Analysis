"""Which settings differ between two recordings, and which setup each recording had.

    python -m engineer.aero.setups <.ibt file> <.ibt file>
    python -m engineer.aero.setups <folder> --auto <CarPath> --strecke <TrackName>
"""

import argparse
import json
import sys
from pathlib import Path

from engineer.aero.windows import laps
from engineer.data.catalogue import short_hash
from telemetry.recordings import read_ibt


def differences(first, second):
    """(setting, first value, second value) wherever they differ; None stands
    for a setting the recording does not have."""
    return [(name, first.get(name), second.get(name)) for name in {**first, **second}
            if first.get(name) != second.get(name)]


def setup_hash(settings):
    """The same hash as in the catalogue."""
    return short_hash(json.dumps(sorted(settings.items()))) if settings else None


def assignment(folder, car, track):
    """One entry per disk recording of this car and track, sorted by name."""
    result = []
    for path in sorted(Path(folder).rglob('*.ibt')):
        name = path.relative_to(folder).as_posix()
        try:
            meta, data = read_ibt(path)
            if (meta.get('CarPath'), meta['TrackName']) != (car, track):
                continue
            result.append({'name': name, 'setup': meta['session'].get('DriverSetupName', ''),
                           'hash': setup_hash(meta['setup']),
                           'laps': sum(not lap['reason'] for lap in laps(data)), 'error': ''})
        except (OSError, ValueError) as e:
            result.append({'name': name, 'setup': '', 'hash': None, 'laps': None,
                           'error': str(e)})
    return result


def compared(paths):
    settings = [read_ibt(Path(path))[0]['setup'] for path in paths]
    for path, values in zip(paths, settings):
        if not values:
            raise ValueError(f'Keine Einstellungen in {Path(path).name}')
    found = differences(*settings)
    lines = [f'[{i}] {Path(path).name}' for i, path in enumerate(paths, 1)]
    lines.append(f'Verschiedene Einstellungen: {len(found)}')
    lines += [f"  {name}: [1] {'fehlt' if a is None else a} · [2] {'fehlt' if b is None else b}"
              for name, a, b in found]
    return '\n'.join(lines)


def listed(entries):
    lines = [f"{'Setup-Hash':<14}{'volle Runden':>12}  Setup · Aufzeichnung"]
    for e in entries:
        lines.append(f"nicht lesbar: {e['name']}: {e['error']}" if e['error'] else
                     f"{e['hash'] or 'ohne':<14}{e['laps']:>12}  "
                     f"{e['setup'] or 'ohne Namen'} · {e['name']}")
    good = [e for e in entries if not e['error']]
    lines.append(f"Aufzeichnungen: {len(good)} · verschiedene Setups: "
                 f"{len({e['hash'] for e in good if e['hash']})} · "
                 f"volle Runden: {sum(e['laps'] for e in good)}")
    return '\n'.join(lines)


def main(argv):
    parser = argparse.ArgumentParser(prog='python -m engineer.aero.setups')
    parser.add_argument('paths', nargs='+')
    parser.add_argument('--auto')
    parser.add_argument('--strecke')
    args = parser.parse_args(argv)
    try:
        if len(args.paths) == 1 and Path(args.paths[0]).is_dir():
            if not (args.auto and args.strecke):
                parser.error('Ein Ordner braucht --auto und --strecke')
            print(listed(assignment(args.paths[0], args.auto, args.strecke)))
        elif len(args.paths) == 2:
            print(compared(args.paths))
        else:
            parser.error('Zwei Aufzeichnungen oder ein Ordner')
    except (OSError, ValueError) as e:
        print(e)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
