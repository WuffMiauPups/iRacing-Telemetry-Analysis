"""Rebuild display frames from the Monza race, without reading any outcomes.

    python -m engineer.replay.driver <session folder of that race>

The marks and the car numbers belong to that one race.
"""
import json
import sys
from pathlib import Path
import numpy as np
from engineer.strategy.driver import CHANNELS, LAPS, Driver, REPLAY
from telemetry.channel_archive import ChannelArchive

MARKS = {'R9':162608,'R10':169208,'R11':175508,'Box':177300,'B':178812,'C':179269}


def export(folder,target=REPLAY):
    meta = json.loads((folder/'session_meta.json').read_text(encoding='utf-8-sig'))
    archive = ChannelArchive.find(folder)
    data = {k:archive[k] for k in (*CHANNELS,LAPS) if k in archive}
    # Verified against DriverInfo in the corresponding IBT. Specific to this field.
    info = meta['session']
    driver = Driver(info['TrackName'],meta['car_name'],{i:str(i+1) for i in range(28)},
                    tank=info['DriverCarFuelMaxLtr']*info['DriverCarMaxFuelPct'])
    frames = []
    for i in np.flatnonzero(data['SessionNum']==2):
        tick = int(data['SessionTick'][i])
        if tick>249505:
            break
        row = {k:values[i] for k,values in data.items()}
        frame = driver.feed(row,force=tick in MARKS.values() or tick==249505)
        if frame and 'tick' in frame:
            frames.append(frame)
    assert set(MARKS.values())<=set(f['tick'] for f in frames)
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(dict(marks=MARKS,frames=frames),allow_nan=False,separators=(',',':')),encoding='utf8')
    print(len(frames),target.stat().st_size)


if __name__=='__main__':
    export(Path(sys.argv[1]))
