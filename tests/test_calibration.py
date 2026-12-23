import json
import os
from pathlib import Path

import numpy as np
import pytest

from telemetry.calibration import (IDENTITY, attach, candidates, changes, distance,
    enrich, export_sessions, flags, settings, tyre_updates)
from telemetry.garage import connect, scan, stamp
from telemetry.recordings import session_metadata, summarize
from telemetry.session_meta import capture_setup
from tests.test_garage import sample


def clean():
    return dict(reason="",setup_id="x", TrackWetness=1,WeatherDeclaredWet=0,PlayerTireCompound=0,
                PlayerCarWeightPenalty=0,PlayerCarPowerAdjust=0,WindDir=.01,WindVel=4,FuelLevel=20,
                AirTemp=22,TrackTempCrew=28,RelativeHumidity=.5,Precipitation=0)


def test_matching_conditions():
    a = clean()
    assert distance(a, dict(a,WindDir=6.28)) < .1
    assert distance(a,dict(a,time=100,setup_id="y")) == 0
    for k,v in (("WindDir",3),("FuelLevel",26),("TrackTempCrew",33),("AirTemp",31),
                ("PlayerTireCompound",1),("TrackWetness",2),("reason","Incident"),
                ("RelativeHumidity",.9),("Precipitation",.2),("setup_id","")):
        assert distance(a,dict(a,**{k:v})) is None
    del a["WindVel"]
    assert distance(a,clean()) is None


def test_pit_requires_update_and_reverses_right_wheel():
    d=sample()
    for k,v in zip("LMR",[.4,.5,.7]):
        d["RFwear"+k]=np.ones(1220)
        d["RFwear"+k][30:]=v
    assert tyre_updates(d,60)==[]
    d["OnPitRoad"][20:24]=1
    e,=tyre_updates(d,60)
    assert e["wheels"]["RF"]["wear_pct"] == [70,50,40]
    assert not e["pit"]
    d["SessionNum"]=(np.arange(1220)>25).astype(int)
    assert tyre_updates(d,60)==[]


def test_spin_and_contact_exclude_following_lap():
    d=sample()
    d["VelocityX"]=d["Speed"]
    d["VelocityY"]=np.zeros(1220)
    d["VelocityY"][200:230]=20
    d["PlayerCarMyIncidentCount"][201:]=4
    m={"hz":60,"setup":{"Wing":"4"}}
    laps=summarize(m,d)
    obj=enrich(m,d,laps)
    assert "Dreherverdacht" in laps[0]["reason"] and "Folgerunde" in laps[1]["reason"]
    assert laps[0]["affected"] and any("Kontakt" in e["type"] for e in obj["events"])


def test_live_changes_and_reimport(tmp_path):
    class Source:
        car_setup={"Rear":{"Wing":"5","Notes":"private","LastPressure":100}}
        def get(self,k):
            return {"SessionTime":2,"SessionNum":1}[k]
    conn=Source()
    path=tmp_path/"telemetry_detailed.csv"
    path.touch()
    sig=stamp(path)
    token=capture_setup(tmp_path,conn)
    assert token and stamp(path)!=sig
    capture_setup(tmp_path,conn,token)
    conn.car_setup["Rear"]["Wing"]="7"
    capture_setup(tmp_path,conn,token)
    a,b=session_metadata(path)["history"]
    assert changes(settings(a),settings(b))==[("Rear / Wing","5","7")]
    assert "private" not in str(a)
    sig=stamp(path)
    (tmp_path/"channels").mkdir()
    assert stamp(path)!=sig


def test_index_selection_and_private_export(tmp_path,monkeypatch):
    folder=tmp_path/"telemetry"/"nested"
    folder.mkdir(parents=True)
    file=tmp_path/"catalog.db"
    db=connect(file)
    meta=dict.fromkeys(IDENTITY,"a")
    meta.update(setup={"Wing":"5"},session={"private":"hidden"})
    def describe(path,kind):
        m=dict(meta, BuildVersion="old" if path.stem=="old" else "a")
        return ("2026","a","a","Race","",90,1,1,dict(meta=m,laps=[clean()]))
    monkeypatch.setattr("telemetry.garage.describe",describe)
    for name in ("ok","old"):
        (folder/f"{name}.ibt").touch()
        os.utime(folder/f"{name}.ibt",(0,0))  # not being written any more
    scan(file,tmp_path,tmp_path)
    item=dict(kind="IBT",path="test",date="2027",meta=dict(meta,setup={"Wing":"6"}))
    prev,hits=candidates(db,item,clean())
    assert len(hits)==1 and prev[1]==[("Wing","5","6")]
    img=tmp_path/"image.png"
    img.write_bytes(b"private screenshot")
    attach(db,hits[0][1],img)
    attach(db,hits[0][1],img)
    assert db.execute("SELECT COUNT(*) FROM tyre_images").fetchone()[0]==1
    scan(file,tmp_path,tmp_path)
    dest=tmp_path/"set.jsonl"
    assert export_sessions(db,dest)==2
    raw=dest.read_text(encoding="utf-8")
    assert "private" not in raw and "hidden" not in raw and "ok.ibt" not in raw
    assert sum(len(json.loads(s)["image_ids"]) for s in raw.splitlines())==1
    with pytest.raises(FileExistsError):
        export_sessions(db,dest)
    db.close()
