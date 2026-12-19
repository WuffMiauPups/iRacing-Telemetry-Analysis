import numpy as np
import pytest
import json
from telemetry.recordings import summarize,read_ibt,metadata,read_csv
from telemetry.garage import connect,scan,pace,comparable
from telemetry.engineering import aligned,exits
from telemetry.session_meta import write_session_meta


def sample():
    t = np.arange(1220)/60
    x = ((np.arange(1220)-10)%600)/600
    return {"SessionTime":t,"LapDistPct":x,"Speed":20+x,"Lap":t//10,
            "Brake":((x>.2)&(x<.3))*.75,"Throttle":(x>.35)*1.,
            "SteeringWheelAngle":((x>.25)&(x<.4))*.5,
            "PlayerCarMyIncidentCount":t*0,"OnPitRoad":t*0}


def test_crossing_and_trail():
    laps = summarize({"hz":60},sample())
    assert len(laps)==2
    assert laps[0]["trail"]==.48
    assert sum(laps[0]["sectors"])==pytest.approx(10,abs=.002)
    assert pace(laps)["time"]==10
    assert "abs_s" not in laps[0]


def test_short_negative_crossing_and_repeated_time():
    d=sample()
    d["LapDistPct"][610]=-.00001
    d["SessionTime"][47]=d["SessionTime"][46]
    laps=summarize({"hz":60},d)
    assert len(laps)==2 and not any(l["reason"] for l in laps)


@pytest.mark.parametrize("channel,value,reason",[
    ("OnPitRoad",1,"Box"),("PlayerCarMyIncidentCount",1,"Incident"),
    ("SessionTime",500,"Reset"),("Brake",np.nan,"fehlen")])
def test_bad_laps(channel,value,reason):
    d=sample()
    d[channel][200:]=value
    assert reason in summarize({"hz":60},d)[0]["reason"]


def test_separate_car_layout():
    a=dict(meta=dict(car="gt",track="spa",TrackID="5"),kind="IBT")
    assert comparable(a,a)
    assert not comparable(a,dict(a,kind="CSV"))
    for name in ("car","track","TrackID"):
        assert not comparable(a,dict(a,meta=dict(a["meta"],**{name:"other"})))


def test_driver_signals():
    d=sample()
    l=summarize({"hz":60},d)[0]
    part={k:v[l["i"]:l["j"]] for k,v in d.items()}
    assert len(list(exits(part)))==1
    grid,t,get=aligned(part,l)
    assert (grid[0],grid[-1],t[-1])==(0,100,10)
    assert get("YawRate") is None


def test_own_car_is_read_from_the_driver_list_not_from_a_result():
    # A result of the session names the own car with the same "- CarIdx:" line and stands first.
    text=(b"\n TrackID: 8\nSessionInfo:\n Sessions:\n - SessionNum: 0\n   ResultsFastestLap:\n"
          b"   - CarIdx: 1\n     FastestLap: 3\nDriverInfo:\n DriverCarIdx: 1\n Drivers:\n"
          b" - CarIdx: 0\n   CarPath: pace\n   CarScreenName: Pace Car\n"
          b" - CarIdx: 1\n   CarPath: abc\n   CarScreenName: Abc GT\nCarSetup:\n")
    m=metadata(text)
    assert (m["CarPath"],m["CarScreenName"])==("abc","Abc GT")


def test_metadata_no_roster():
    m=metadata(b"\n TrackID: 8\n DriverCarIdx: 1\n - CarIdx: 1\n   CarPath: abc\n   UserName: PRIVATE\nCarSetup:\n Rear:\n  Wing: 10\n  LastHotPressure: 200\n...\n")
    assert m["CarPath"]=="abc"
    assert m["setup"]=={"Rear / Wing":"10"}
    assert "PRIVATE" not in str(m)


def test_corrupt_file(tmp_path):
    p=tmp_path/"bad.ibt"
    p.write_bytes(b"a"*200)
    with pytest.raises(ValueError):
        read_ibt(p)


def test_inventory_duplicate_and_incremental(tmp_path):
    (tmp_path/"telemetry").mkdir()
    setups=tmp_path/"setups"/"ferrari"
    setups.mkdir(parents=True)
    file=tmp_path/"cache.db"
    db=connect(file)
    for k in ("a","b"):
        (setups/f"{k}.sto").write_bytes(b"test")
    scan(file,tmp_path,tmp_path/"logs")
    assert db.execute("select count(distinct payload) from files").fetchone()[0]==1
    (setups/"a.sto").write_bytes(b"test 2")
    scan(file,tmp_path,tmp_path/"logs")
    assert db.execute("select count(distinct payload) from files").fetchone()[0]==2
    db.close()


def test_csv_new_metadata(tmp_path):
    class Source:
        weekend_info={"TrackID":23,"BuildVersion":"v1"}
        driver_info={"DriverSetupName":"a.sto","UserName":"private"}
    write_session_meta(tmp_path,Source(),"spa","Spa","Race")
    p=tmp_path/"telemetry_detailed.csv"
    p.write_text("Speed_ms,BrakeABSactive,dcABS\n10,False,\n12,True,\n")
    m,d=read_csv(p)
    assert m["DriverSetupName"]=="a.sto" and m["TrackID"]=="23"
    assert list(d["BrakeABSactive"])==[0,1] and "dcABS" not in d
    assert "private" not in json.dumps(m)



def test_pair_exits_avoids_ambiguous_chicanes():
    from telemetry.engineering import pair_exits
    a = [{"pct":3.0},{"pct":8.0},{"pct":8.6}]
    b = [{"pct":3.2},{"pct":8.3},{"pct":18.0}]
    assert list(pair_exits(a,b))==[(a[0],b[0]),(None,b[1]),(None,b[2])]


def test_logger_optional_channels(tmp_path):
    from telemetry.data_logger import DataLogger
    import csv
    log=DataLogger(tmp_path)
    log.log_tick({"YawRate":.8,"CarIdxLap":[2],"Speed":10,"LongAccel":.5},0)
    log.close()
    with (tmp_path/"telemetry_detailed.csv").open() as f:
        row=next(csv.DictReader(f))
    assert row["YawRate"]=="0.8" and row["LongAccel"]=="0.5" and row["dcABS"]==""


def test_finish_coordinate_fractionally_above_one():
    data = sample()
    data["LapDistPct"][9] = 1.0000024
    laps = summarize({"hz":60}, data)
    assert len(laps) == 2 and not laps[0]["reason"]
    assert abs(laps[0]["start"] - data["SessionTime"][9]) < .001
