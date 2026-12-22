"""Rebuild display frames from the Monza race, without reading any outcomes.

    python -m engineer.replay.driver <session folder of that race>

The marks and the car numbers belong to that one race.
"""
import json
import sys
from pathlib import Path
import numpy as np
from engineer.strategy.driver import CHANNELS, Driver, REPLAY
from telemetry.channel_archive import ChannelArchive

MARKS = {'R9':162608,'R10':169208,'R11':175508,'Box':177300,'B':178812,'C':179269}


def export(folder):
    meta = json.loads((folder/'session_meta.json').read_text(encoding='utf-8-sig'))
    archive = ChannelArchive.find(folder)
    data = {k:archive[k] for k in CHANNELS}
    # Verified against DriverInfo in the corresponding IBT. Specific to this field.
    driver = Driver(meta['session']['TrackName'],meta['car_name'],{i:str(i+1) for i in range(28)})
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
    REPLAY.parent.mkdir(parents=True,exist_ok=True)
    REPLAY.write_text(json.dumps(dict(marks=MARKS,frames=frames),allow_nan=False,separators=(',',':')),encoding='utf8')
    print(len(frames),REPLAY.stat().st_size)


if __name__=='__main__':
    export(Path(sys.argv[1]))
