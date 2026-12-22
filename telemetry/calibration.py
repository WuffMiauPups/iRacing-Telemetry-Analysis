"""Local engineering data. Never infer fresh tyre readings from constant channels."""
import hashlib
import json
from pathlib import Path

import numpy as np

from telemetry.lap_stats import ADJUSTMENTS

IDENTITY = ("car", "track", "TrackID", "TrackVersion", "DriverCarVersion", "BuildVersion")
WHEELS = ("LF", "RF", "LR", "RR")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def settings(meta):
    # Preserve the complete original snapshot separately, including calculator outputs.
    return {k: v for k, v in meta["setup"].items()
            if "Calc" not in k and k.split(" / ")[-1] not in
            {"CornerWeight", "ShockDefl", "SpringDefl", "HeaveSpringDefl", "HeaveDamperDefl"}}


def changes(a, b):
    return [(k, a.get(k), b.get(k)) for k in sorted(a.keys() | b.keys())
            if a.get(k) != b.get(k)]


def value(d, key, i):
    if key in d and np.isfinite(d[key][i]):
        return round(float(d[key][i]), 5)


def tyre_updates(d, hz):
    """Snapshot all wheels at a changed wear/carcass reading in or just after pit lane."""
    if "OnPitRoad" not in d:
        return []
    pit = d["OnPitRoad"] == 1
    recent = np.maximum.accumulate(np.where(pit, np.arange(len(pit)), -1))
    changed = np.zeros(len(pit), dtype=bool)
    fields = [w + s + side for w in WHEELS for s in ("wear", "tempC") for side in "LMR"]
    for k in fields:
        if k in d:
            a = d[k]
            changed[1:] |= np.isfinite(a[1:]) & np.isfinite(a[:-1]) & (a[1:] != a[:-1])
    indices = np.flatnonzero(changed & (recent >= 0) & (np.arange(len(pit))-recent <= hz*10))
    updates = []
    for group in np.split(indices, np.where(np.diff(indices) > max(1, hz//4))[0]+1):
        if not len(group):
            continue
        i = int(group[-1])
        if "SessionNum" in d and d["SessionNum"][i] != d["SessionNum"][recent[i]]:
            continue
        update = dict(index=i, time=value(d,"SessionTime",i), lap=value(d,"Lap",i),
                      session=value(d,"SessionNum",i), pit=bool(pit[i]), wheels={})
        for w in WHEELS:
            sides = "LMR" if w.startswith("L") else "RML"
            update["wheels"][w] = {
                "wear_pct": [round(v*100,3) if v is not None else None
                             for v in (value(d,w+"wear"+s,i) for s in sides)],
                "carcass_C": [value(d,w+"tempC"+s,i) for s in sides],
                "pressure_kPa": value(d,w+"pressure",i)}
        updates.append(update)
    return updates


def flags(d, hz):
    """Sample intervals including incomplete laps. Approximate locations, not fault attribution."""
    events = []
    t = d["SessionTime"]
    x = d["LapDistPct"]

    def add(mask, label, minimum=1):
        edges = np.flatnonzero(np.diff(np.r_[False, mask, False]))
        for i, j in edges.reshape(-1,2):
            if j-i < minimum or not np.isfinite(x[i]+x[j-1]):
                continue
            events.append(dict(i=int(i), j=int(j), type=label, lap=value(d,"Lap",i),
                               session=value(d,"SessionNum",i), time=value(d,"SessionTime",i),
                               start_pct=round(float(x[i])*100,3), end_pct=round(float(x[j-1])*100,3)))

    if "VelocityX" in d and "VelocityY" in d:
        angle = np.degrees(np.arctan2(d["VelocityY"],d["VelocityX"]))
        add((np.abs(angle)>30) & (d["Speed"]>4), "Dreherverdacht", max(1,int(.15*hz)))
    for k,label in (("OnPitRoad","Box"),("PlayerTrackSurface","Streckenrand")):
        if k in d:
            add(d[k]==1 if k=="OnPitRoad" else d[k]<3, label)
    if "PlayerCarMyIncidentCount" in d:
        diff = np.diff(d["PlayerCarMyIncidentCount"].astype(float),prepend=0)
        diff[0] = 0
        if "SessionNum" in d:
            diff[1:][np.diff(d["SessionNum"])!=0] = 0
        add(diff>=4, "Kontaktverdacht ≥4x")
        add((diff>0)&(diff<4), "Incident")
    add(np.r_[False,(np.diff(t)>3.5/hz)|(np.diff(t)<0)], "Lücke/Reset")
    add(np.r_[False,(np.diff(x)<-.0005)&(np.diff(x)>-.9)], "Rückwärts/Reset")
    return sorted(events,key=lambda e:e["i"])


def enrich(m, d, laps):
    events = flags(d,m["hz"])
    m["setup_id"] = digest(settings(m)) if settings(m) else ""
    history = m.get("history",[])
    after_spin = set()
    for lap in laps:
        i,j = lap["i"],lap["j"]
        lap["session_num"] = value(d,"SessionNum",i)
        active = [r for r in history if r["session"]==lap["session_num"] and
                  r["time"]<=lap["start"]]
        lap["setup_id"] = active[-1]["id"] if active else ("" if history else m["setup_id"])
        reasons = lap["reason"].split(", ") if lap["reason"] else []
        if any(r["session"]==lap["session_num"] and lap["start"]<r["time"]<lap["start"]+lap["time"]
               and r["id"]!=lap["setup_id"] for r in history):
            reasons.append("Setupwechsel")
        marked = set()
        if i in after_spin:
            reasons.append("Folgerunde nach Dreherverdacht")
        session = lap["session_num"]
        if (session is not None and 0<=int(session)<len(m.get("sessions",[]))
                and m["sessions"][int(session)]=="Race" and lap["lap"]<=1):
            reasons.append("Rennstart")
        for e in events:
            if e["i"]>=j or e["j"]<=i:
                continue
            if e["type"]=="Dreherverdacht":
                after_spin.add(j)
            if e["type"] not in reasons:
                reasons.append(e["type"])
            a,b = max(e["i"],i),min(e["j"],j)
            section = d["LapDistPct"][a:b]
            marked.update(int(k) for k in np.unique(np.clip(section[np.isfinite(section)]*21,0,20).astype(int)+1))
        lap["affected"] = sorted(marked)
        lap["reason"] = ", ".join(reasons)
        for key in ("WindDir","WindVel","RelativeHumidity","Precipitation","TrackTemp","TrackWetness",
                    "WeatherDeclaredWet","PlayerTireCompound"):
            if key not in d:
                continue
            vals = d[key][i:j]
            if not np.isfinite(vals).all():
                continue
            if key=="WindDir":
                v = np.arctan2(np.sin(vals).mean(),np.cos(vals).mean()) % (2*np.pi)
            else:
                v = np.max(vals) if key in ("TrackWetness","WeatherDeclaredWet") else np.mean(vals)
            lap[key] = round(float(v),5)
        lap["adjustments"] = {}
        for key in ADJUSTMENTS:
            if key in d:
                vals = d[key][i:j]
                ix = np.flatnonzero(np.diff(vals)!=0)+i+1
                if len(ix):
                    lap["adjustments"][key] = [[int(k),value(d,key,k)] for k in ix if np.isfinite(d[key][k])]
    return dict(events=events, pit_updates=tyre_updates(d,m["hz"]))



# Deliberately independent of lap time. Limits are engineering choices, not causal controls.
LIMITS = {"FuelLevel":5, "TrackTempCrew":4, "AirTemp":4, "RelativeHumidity":.20,
          "Precipitation":.02, "WindVel":2}
EXACT = ("TrackWetness","WeatherDeclaredWet","PlayerTireCompound",
         "PlayerCarWeightPenalty","PlayerCarPowerAdjust")


def distance(a, b):
    if a["reason"] or b["reason"] or not a.get("setup_id") or not b.get("setup_id"):
        return None
    if any(a.get(k) is None or a[k]!=b.get(k) for k in EXACT):
        return None
    score = 0.
    for k, limit in LIMITS.items():
        if k not in a or k not in b:
            return None
        delta = abs(a[k]-b[k])/limit
        if delta>1:
            return None
        score += delta**2
    if "WindDir" not in a or "WindDir" not in b:
        return None
    # Compare wind vectors even across the 360° boundary.
    wind = abs(a["WindVel"]*np.exp(1j*a["WindDir"])-b["WindVel"]*np.exp(1j*b["WindDir"]))
    if wind>2.5:
        return None
    return float(score+(wind/2.5)**2)


def candidates(db, item, lap):
    """Nearest clean lap from each other compatible IBT, and latest setup reference."""
    if item["kind"]!="IBT":
        return None, []
    m = item["meta"]
    previous, hits = None, []
    for row in db.execute("""SELECT path,date,payload FROM files
            WHERE kind='IBT' AND error='' AND car=? AND track=? AND path<>?
            ORDER BY date DESC,path""", (m["car"],m["track"],item["path"])):
        other = json.loads(row["payload"])
        ref = other["meta"]
        if any(not m.get(k) or m[k]!=ref.get(k) for k in IDENTITY):
            continue
        diff = changes(settings(ref),settings(m))
        if previous is None and row["date"]<item["date"] and settings(ref) and settings(m):
            previous = (row["date"],diff)
        if not lap:
            continue
        pairs = [(score,n) for n,b in enumerate(other["laps"]) if (score:=distance(lap,b)) is not None]
        if pairs:
            score,n = min(pairs)
            hits.append((score,row["path"],row["date"],other["laps"][n],diff))
    return previous, sorted(hits,key=lambda h:h[0])


def attach(db, path, source):
    source = Path(source)
    raw = source.read_bytes()
    if not raw or len(raw)>25*1024**2:
        raise ValueError("Bild muss zwischen 1 Byte und 25 MB groß sein.")
    with db:
        db.execute("INSERT OR IGNORE INTO tyre_images VALUES (?,?,?,?)",
                   (path,hashlib.sha256(raw).hexdigest(),source.name,raw))


def export_sessions(db, destination):
    """One unit per session file for grouped validation. No raw paths, images or roster."""
    count = 0
    with Path(destination).open("x", encoding="utf-8") as out:
        for row in db.execute("""SELECT path,date,mode,kind,payload FROM files
                WHERE kind IN ('IBT','CSV') AND error='' ORDER BY date,path"""):
            obj = json.loads(row["payload"])
            m = obj.pop("meta")
            obj["context"] = {k:m[k] for k in (*IDENTITY,"TrackLength","hz","setup",
                "setup_id","history","DriverSetupIsModified","DriverSetupLoadTypeName",
                "TrackSkies","TrackRelativeHumidity","TrackPrecipitation") if k in m}
            obj.update(schema=1, source=row["kind"], date=row["date"], mode=row["mode"],
                       recording=digest(row["path"]), image_ids=[r[0] for r in db.execute(
                           "SELECT hash FROM tyre_images WHERE path=? ORDER BY hash",(row["path"],))])
            for lap in obj["laps"]:
                lap["eligible"] = bool(row["kind"]=="IBT" and distance(lap,lap) is not None
                                       and all(m.get(k) for k in IDENTITY))
            out.write(json.dumps(obj,ensure_ascii=False,allow_nan=False)+"\n")
            count += 1
    return count
