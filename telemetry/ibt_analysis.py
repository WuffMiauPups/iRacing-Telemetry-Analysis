"""Lightweight race-result index and lazy IBT adapter for the Analyze tab."""
from pathlib import Path
import re
import struct

import numpy as np

from telemetry.recordings import read_ibt


def qualifying(raw):
    """Use only the player's timed entry in the race's zero-based qualifying grid."""
    head, sep, grid = raw.partition(b"\nQualifyResultsInfo:")
    player = re.search(rb"^ +DriverCarIdx: *(\d+)\s*$",raw,re.M)
    if not sep or not player:
        return None
    grid = re.split(rb"\n[^ \r\n]",grid,1)[0]
    entries = re.split(rb"^ +- Position: *",grid,flags=re.M)[1:]
    if len(entries)<2:
        return None
    for entry in entries:
        fields = dict(re.findall(rb"^ +(CarIdx|FastestTime): *([^\s]+)",entry,re.M))
        if fields.get(b"CarIdx")==player[1]:
            try:
                pos = int(entry.splitlines()[0])
                valid = float(fields.get(b"FastestTime",b"-1"))>0
                return pos+1 if valid and 0<=pos<len(entries) else None
            except (IndexError, ValueError):
                return None
    return None


def finish(d):
    """Checkered flag and actual S/F crossing, never the running leader or a pit reset."""
    required = ("SessionState","SessionFlags","PlayerCarPosition","LapDistPct","SessionTime","Speed")
    if not all(k in d for k in required):
        return None,None
    x = d["LapDistPct"]
    t = d["SessionTime"]
    racing = d["SessionState"]
    flags = d["SessionFlags"]
    edges = np.flatnonzero((x[:-1]>.99)&(x[1:]>=0)&(x[1:]<.01)&(d["Speed"][1:]>2))+1
    for i in edges:
        if not (flags[i] & 1 and racing[i] in (5,6) and 0 < t[i]-t[i-1] < .25):
            continue
        if "SessionNum" in d and d["SessionNum"][i]!=d["SessionNum"][0]:
            continue
        # The scoring channels can lag the line. Require a short post-line window.
        end = min(len(t)-1, i+600)
        if t[end]-t[i]<1:
            return None,None
        def position(key):
            if key not in d:
                return None
            vals = d[key][i:end+1]
            valid = vals[vals>0]
            return int(valid[-1]) if len(valid) else None
        return position("PlayerCarPosition"),position("PlayerCarClassPosition")
    return None,None


def index_races(db, stop):
    """Backfill existing catalogues without reimporting every lap."""
    from telemetry.garage import stamp
    rows = db.execute("""SELECT f.path,f.stamp FROM files f
        LEFT JOIN race_results r ON r.path=f.path AND r.stamp=f.stamp
        WHERE f.kind='IBT' AND f.mode='Race' AND f.error='' AND r.path IS NULL""").fetchall()
    for path,sig in rows:
        if stop():
            return
        try:
            path = Path(path)
            if stamp(path)!=sig:
                continue
            m,d = read_ibt(path)
            with path.open('rb') as file:
                h = struct.unpack('<20i',file.read(80))
                file.seek(h[5])
                grid = qualifying(file.read(h[4]))
            pos,cls = finish(d)
            if int(m["session"].get("NumStarters") or 0)<2:
                grid = pos = cls = None
            if stamp(path)==sig:
                with db:
                    db.execute("INSERT OR REPLACE INTO race_results VALUES (?,?,?,?,?)",
                               (str(path),sig,grid,pos,cls))
        except (OSError,ValueError,struct.error):
            # A changed or unavailable file is retried at the next scan.
            continue
        finally:
            d = None
    with db:
        db.execute("DELETE FROM race_results WHERE path NOT IN (SELECT path FROM files)")


def catalogue(db):
    result = []
    for row in db.execute("""SELECT f.path, f.stamp, f.date, f.car, f.track, f.mode, f.setup,
        f.best, f.clean, f.total, r.grid, r.finish, r.class_finish,
        json_extract(f.payload,'$.meta.IsFixedSetup') AS fixed,
        json_extract(f.payload,'$.meta.CarScreenName') AS display_car,
        json_extract(f.payload,'$.meta.TrackDisplayName') AS display_track,
        json_extract(f.payload,'$.meta.session.Official') AS official,
        json_extract(f.payload,'$.meta.session.SubSessionID') AS event
        FROM files f LEFT JOIN race_results r ON r.path=f.path AND r.stamp=f.stamp
        WHERE f.kind='IBT' AND f.error='' ORDER BY f.date DESC,f.path"""):
        item = dict(row)
        item["rules"] = {"1":"Fixed","0":"Open"}.get(item["fixed"],"Unbekannt")
        result.append(item)
    def key(r):
        return r["event"], r["car"], r["track"]

    poles = {key(r) for r in result if r["mode"] == "Race" and r["grid"] == 1
             and r["event"] not in (None, "", "0", "-1")}
    for r in result:
        r["pole_qualifying"] = "Qualify" in r["mode"] and key(r) in poles
    return result



def match(item, setup="Alle Setups", mode="Alle Sessions", result="Alle Ergebnisse",
          official=False, clean=False, query=""):
    if (official and item["official"]!="1") or (clean and not item["clean"]):
        return False
    if setup!="Alle Setups" and item["rules"]!=setup:
        return False
    category = item["mode"]
    if mode!="Alle Sessions" and not {
        "Rennen":category=="Race", "Qualifying":"Qualify" in category,
        "Training":"Practice" in category, "Test":category=="Offline Testing",
        "Warm-up":category=="Warmup"}.get(mode,False):
        return False
    pos = item["finish"]
    if result!="Alle Ergebnisse" and not {
        "Siege":pos==1, "Podium":pos in (1,2,3), "Top 5":pos in range(1,6),
        "Klassen-P1":item["class_finish"]==1, "Pole":item["grid"]==1 or (mode=="Qualifying" and item["pole_qualifying"]),
        "Pole-Quali":item["pole_qualifying"],
        "Pole + Sieg":item["grid"]==1 and pos==1,
        "Ziel erfasst":pos is not None, "Ziel offen":category=="Race" and pos is None
    }.get(result,False):
        return False
    search = " ".join(str(item.get(k) or "") for k in (
        "date","car","display_car","track","display_track","rules","mode","setup")).casefold()
    if "superformulalights" in search:
        search += " sfl"
    return all(word in search for word in query.casefold().split())


def analysis_data(item):
    """Adapt only the selected recording to the logger plot format. No CSV conversion."""
    from telemetry.garage import stamp
    path = Path(item["path"])
    if stamp(path)!=item["stamp"]:
        raise ValueError("IBT geändert. Bitte den Katalog aktualisieren.")
    _, d = read_ibt(path)
    channels = {
        "Speed_kmh":("Speed",3.6), "Throttle":("Throttle",100), "Brake":("Brake",100),
        "Gear":("Gear",1), "SteeringWheelAngle":("SteeringWheelAngle",1),
        "SteeringWheelTorque":("SteeringWheelTorque",1), "LatAccel":("LatAccel",1),
        "LonAccel":("LongAccel",1)}
    laps, times, skipped = {}, {}, {}
    pct = d["LapDistPct"]
    segments = list(item["laps"])
    # Include start/out/in laps as explicitly unscored fragments.
    start = segments[0]["i"] if segments else len(pct)
    tail = segments[-1]["j"] if segments else len(pct)
    for i,j in ((0,start),(tail,len(pct))):
        cuts = np.flatnonzero(np.diff(pct[i:j])<-.8)+i+1
        for a,b in zip([i,*cuts],[*cuts,j]):
            if b-a<10:
                continue
            moving = np.flatnonzero(d["Speed"][a:b]>2)
            if not len(moving):
                continue
            number = int(d["Lap"][a+moving[len(moving)//2]])
            segments.append(dict(i=a,j=b,lap=number,reason="Teilrunde"))
    for segment in segments:
        i,j = segment["i"],segment["j"]
        n = segment["lap"]
        while n in laps:
            n += 1
        section = slice(i,j)
        x = pct[section].astype(float)
        valid = np.isfinite(x) & (x>=0) & (x<=1)
        if "time" not in segment:
            valid &= d["Speed"][section]>2
        # A reversal must not fabricate a second pass over the same coordinates.
        valid &= np.diff(np.maximum.accumulate(np.where(valid,x,-1)),prepend=-1)>0
        if valid.sum()<10:
            continue
        columns = {key:d[name][section][valid].astype(float)*scale
                   for key,(name,scale) in channels.items() if name in d}
        if "time" in segment:
            times[n] = segment["time"]
            columns["LapCurrentLapTime"] = d["SessionTime"][section][valid]-segment["start"]
        if segment["reason"]:
            skipped[n] = segment["reason"]
        laps[n] = [(pos,dict(zip(columns,values))) for pos,*values in
                   zip(x[valid].tolist(),*(col.tolist() for col in columns.values()))]
    return laps,times,skipped
