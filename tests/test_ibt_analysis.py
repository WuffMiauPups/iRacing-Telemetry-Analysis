import json

import numpy as np
import pytest

from telemetry import ibt_analysis as ibt
from telemetry.garage import connect, stamp


def test_timed_grid_for_player():
    raw = (b"\nQualifyResultsInfo:\n Results:\n - Position: 0\n   CarIdx: 7\n   FastestTime: 90.1\n"
           b" - Position: 1\n   CarIdx: 3\n   FastestTime: 91\nDriverInfo:\n DriverCarIdx: 7\n")
    assert ibt.qualifying(raw) == 1
    assert ibt.qualifying(raw[:-2] + b"3\n") == 2
    assert ibt.qualifying(raw.replace(b"90.1", b"-1")) is None
    assert ibt.qualifying(b"") is None


def test_finish_needs_flag_line_and_delayed_scoring():
    t = np.arange(120)
    d = dict(SessionTime=t/60, SessionFlags=t*0, SessionState=t*0+5, Speed=t*0+40,
             PlayerCarPosition=np.where(t < 35, 1, 2), LapDistPct=np.where(t < 10, .999, .001))
    assert ibt.finish(d) == (None, None)
    d["SessionFlags"][:] = 1
    assert ibt.finish(d) == (2, None)
    assert ibt.finish({k: v[:20] for k, v in d.items()}) == (None, None)
    d["Speed"][:] = 0
    assert ibt.finish(d) == (None, None)


def test_pole_link_and_combined_filters(tmp_path):
    db = connect(tmp_path / "test.db")
    for mode, event in [("Race", "23"), ("Lone Qualify", "23"), ("Qualify", "24")]:
        payload = json.dumps({"meta": {"IsFixedSetup": "0", "session": {
            "Official": "1", "SubSessionID": event}}})
        db.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (mode, "v", "IBT", "", "superformulalights", "spa", mode, "fixed",
                    90, 2, 3, payload, ""))
    db.execute("INSERT INTO race_results VALUES ('Race','v',1,1,1)")
    rows = {r["mode"]: r for r in ibt.catalogue(db)}
    db.close()
    assert ibt.match(rows["Race"], "Open", "Rennen", "Pole + Sieg", True, True, "SFL spa")
    assert not ibt.match(rows["Race"], setup="Fixed")
    assert ibt.match(rows["Lone Qualify"], result="Pole-Quali")
    assert not ibt.match(rows["Qualify"], result="Pole-Quali")


def test_lap_adapter(tmp_path, monkeypatch):
    path = tmp_path / "lap.ibt"
    path.write_bytes(b"test")
    t = np.arange(120)
    d = dict(SessionTime=t/60+120, LapDistPct=t/120, Speed=t*0+10, Brake=t*0+.25)
    monkeypatch.setattr(ibt, "read_ibt", lambda _: ({}, d))
    item = dict(path=str(path), stamp=stamp(path),
                laps=[dict(i=0, j=120, lap=3, start=120, time=2, reason="")])
    laps, times, skipped = ibt.analysis_data(item)
    assert times == {3: 2} and not skipped
    assert laps[3][60][1] == dict(Speed_kmh=36, Brake=25, LapCurrentLapTime=1)
    path.write_bytes(b"updated")
    with pytest.raises(ValueError):
        ibt.analysis_data(item)
