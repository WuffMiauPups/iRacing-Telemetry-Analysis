"""What the race engineer would have said in a recorded race, and whether it was right.

    python -m engineer.replay.calls <session folder> [number of the race session]

Every tick goes through the code of the live display in the order it was recorded in. The cars are called by their index in the
recording, which does not hold their numbers.
"""
import json
from pathlib import Path
import sys

import numpy as np

from engineer.strategy.driver import CHANNELS, LAPS, Driver
from engineer.strategy.pitlane import find
from telemetry.channel_archive import ChannelArchive


def replay(folder, session=None, numbers=None):
    """All calls and checks of the race as (race clock in seconds, call)."""
    folder = Path(folder)
    meta = json.loads((folder / 'session_meta.json').read_text(encoding='utf-8-sig'))
    archive, info = ChannelArchive.find(folder), meta['session']
    of = np.asarray(archive['SessionNum'])
    rows = np.flatnonzero(of == (of.max() if session is None else session))
    data = {name: np.asarray(archive[name])[rows] for name in (*CHANNELS, LAPS) if name in archive}
    driver = Driver(info['TrackName'], meta['car_name'], numbers or {i: str(i) for i in range(64)},
                    tank=info['DriverCarFuelMaxLtr'] * info['DriverCarMaxFuelPct'], lane=find(info, info.get('DriverPitTrkPct')))
    out = []
    for i in range(len(rows)):
        frame = driver.feed({name: values[i] for name, values in data.items()})
        for call in (frame or {}).get('calls', ()):
            out.append((float(data['SessionTime'][i]), call))
        if driver.key and driver.engineer.error:
            raise RuntimeError(driver.engineer.error)
    return out


def main(argv):
    if not 1 <= len(argv) <= 2:
        sys.exit(__doc__)
    checks = {True: 0, False: 0, None: 0}
    for at, call in replay(argv[0], *map(int, argv[1:])):
        if call['kind'] == 'check':
            checks[call['right']] += 1
            print(f"{'':>8}      {call['lap']:>3}  said {call['said'] or 'nothing'}, was {call['was'] or 'open'}, nearest {call['near']}")
        else:
            print(f"{at:8.1f}  lap {call['lap']:>3}  {call.get('text', '(silent)')}  {({k: v for k, v in call.items() if k not in ('text', 'lap')})}")
    print(f'{checks[True]} right, {checks[False]} wrong, {checks[None]} without a verdict')


if __name__ == '__main__':
    main(sys.argv[1:])
