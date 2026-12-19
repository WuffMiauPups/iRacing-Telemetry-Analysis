"""Read local SDK disk recordings and our logger's CSV. No simulator connection."""
import csv
import json
import re
import struct
from pathlib import Path
import numpy as np

from telemetry.channel_archive import ChannelArchive
from telemetry.lap_stats import ADJUSTMENTS, lap_stats

# Identify a person, so they never enter the catalogue.
PRIVATE_FIELDS = {"DriverUserID", "UserName", "AIRosterName", "TelemetryDiskFile"}


def is_setting(name):
    """False for setup entries that are readings or free text."""
    return not name.startswith(("UpdateCount", "Last", "TreadRemaining", "Notes"))


def metadata(raw):
    encoding = "utf-8" if b"Encoding: UTF8" in raw else "cp1252"
    doc = raw.decode(encoding, errors="replace").rstrip("\x00")
    # Only collect relevant scalar fields, not rosters, credentials or notes.
    header, _, setup = doc.partition("\nCarSetup:")
    info = dict(re.findall(r"^ ([A-Za-z0-9]+): *([^\r\n]*)", header, re.M))
    fields = ("TrackName TrackID TrackDisplayName TrackConfigName TrackLength "
              "TrackVersion BuildVersion DriverCarVersion DriverSetupName "
              "DriverSetupLoadTypeName DriverSetupIsModified DriverSetupPassedTech "
              "TrackSurfaceTemp TrackAirTemp TrackSkies TrackWindVel TrackWindDir "
              "TrackRelativeHumidity TrackPrecipitation IsFixedSetup")
    options = dict(re.findall(r"^  ([A-Za-z0-9]+): *([^\r\n]*)",
                              header.partition("\n WeekendOptions:")[2]
                              .partition("\n TelemetryOptions:")[0], re.M))
    info.update(options)
    result = {k: info.get(k, "").strip(' " ') for k in fields.split()}
    result["session"] = {k: v.strip(' " ') for k, v in info.items()
                         if v.strip(' " ') and k not in PRIVATE_FIELDS}
    result["splits"] = [float(v) for v in re.findall(
        r"^ +SectorStartPct: *([\d.]+)", header, re.M)]
    result["sessions"] = [s.strip(' " ') for s in re.findall(
        r"^ +SessionType: *([^\r\n]*)", header, re.M)]
    idx = info.get("DriverCarIdx", "").strip()
    # Results in SessionInfo list cars the same way, so look in DriverInfo only.
    drivers = re.split(r"^ *- CarIdx: *", header.partition("\nDriverInfo:")[2] or header, flags=re.M)
    for driver in drivers[1:]:
        if driver.partition("\n")[0].strip() == idx:
            for k in ("CarPath", "CarScreenName"):
                match = re.search(r"^ +"+k+r": *([^\r\n]*)", driver, re.M)
                if match:
                    result[k] = match[1].strip(' " ')
            break
    stack, values = [], {}
    for line in setup.lstrip("\r\n").splitlines():
        if not line.startswith(" "):
            break
        m = re.fullmatch(r"( +)(\w+): *(.*)", line)
        if not m:
            continue
        indent, k, v = len(m[1]), m[2], m[3].strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if not v:
            stack.append((indent, k))
        elif is_setting(k):
            values[" / ".join([n for _, n in stack]+[k])] = v
    result["setup"] = values
    return result


def read_ibt(path):
    # SDK Header, DiskSubHeader and VarHeader. Validate before mapping any rows.
    buf = np.memmap(path, dtype="u1", mode="r")
    if len(buf) < 144:
        raise ValueError("IBT-Kopf unvollständig")
    h = struct.unpack_from("<20i", buf)
    rate, length, start, count, base, stride, off = (h[i] for i in (2,4,5,6,7,9,13))
    rows = struct.unpack_from("<i", buf, 140)[0]
    if not (h[0] == 2 and 0 < rate <= 2000 and 0 < count <= 4096 and
            144 <= base < base+144*count <= off and 0 < length <= 16_000_000 and
            144 <= start < start+length <= off and 0 < stride <= 1048576):
        raise ValueError("Unbekanntes IBT-Format oder ungültige Offsets")
    if not (0 < rows <= 5000000 and off+stride*rows <= len(buf)):
        raise ValueError("Keine abgeschlossene Aufzeichnung oder Datei gekürzt")
    meta = metadata(bytes(buf[start:start+length]))
    meta["hz"] = rate
    data, units = {}, {}
    for j in range(count):
        kind, offset, size, _, name, _, unit = struct.unpack_from(
            "<4i32s64s32s", buf, base+144*j)
        name = name.split(b"\0")[0].decode("ascii", "replace")
        units[name] = unit.split(b"\0")[0].decode("cp1252", "replace")
        if size < 1 or kind not in range(1,6):
            continue
        dt = np.dtype(("u1","?","<i4","<u4","<f4","<f8")[kind])
        if not 0 <= offset <= stride-size*dt.itemsize:
            raise ValueError("Ungültiger Kanal "+name)
        shape, strides = (rows,), (stride,)
        if size > 1:  # e.g. six 360 Hz torque samples per tick
            shape, strides = (rows,size), (stride,dt.itemsize)
        data[name] = np.ndarray(shape, dtype=dt, buffer=buf,
                                offset=off+offset, strides=strides)
    meta["units"] = units
    meta["car"] = meta.get("CarPath") or path.name.split("_")[0]
    meta["track"] = meta["TrackName"] or path.stem
    return meta, data


def read_session(path):
    """Our own recording: the all-channel archive, or the CSV of older sessions."""
    archive = ChannelArchive.find(path.parent)
    if archive is None:
        return read_csv(path)
    meta = session_metadata(path)
    meta["units"] = {k:v["unit"] for k,v in archive.channels.items()}
    meta["hz"] = 60
    return meta, archive


def read_csv(path):
    names = {"Speed_ms":"Speed", "Incidents":"PlayerCarMyIncidentCount",
             "LonAccel":"LongAccel", "LastLapTime":"LapLastLapTime"}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        cols = {k: [] for k in reader.fieldnames or [] if k}
        for row in reader:
            for k in cols:
                v = row.get(k)
                try:
                    value = float({"True":1, "False":0}.get(v,v))
                except (TypeError, ValueError):
                    value = np.nan
                cols[k].append(value)
    data = {names.get(k,k): np.asarray(v) for k,v in cols.items() if v}
    data = {k:v for k,v in data.items() if not np.isnan(v).all()}
    if not data:
        raise ValueError("Leere CSV")
    meta = session_metadata(path)
    meta["units"] = dict.fromkeys(data,"")
    if "SessionTime" in data and len(data["SessionTime"])>1:
        step = np.nanmedian(np.diff(data["SessionTime"]))
        if step>0:
            meta["hz"] = max(1,round(1/step))
    return meta, data


def session_metadata(path):
    side = path.with_name("session_meta.json")
    info = json.loads(side.read_text(encoding="utf-8-sig")) if side.exists() else {}
    # Keep CSV names separate from verified simulator track/car keys.
    meta = dict(car=info.get("car_name") or "CSV ohne Fahrzeug",
                track=info.get("track_key") or path.parent.name,
                TrackDisplayName=info.get("track_name") or path.parent.name,
                TrackConfigName=info.get("track_config_name") or "",
                sessions=[info.get("session_type") or "CSV"],
                setup=info.get("setup") or {}, splits=info.get("splits") or [],
                session={k:str(v) for k,v in (info.get("session") or {}).items()},
                hz=10)
    for k,v in info.get("recording_context",{}).items():
        if k.startswith(("DriverSetup","Track","BuildVersion","DriverCarVersion")):
            meta[k] = str(v)
    history = path.with_name("setup_history.jsonl")
    if history.exists():
        meta["history"] = [json.loads(line) for line in history.read_text(encoding="utf-8").splitlines() if line.strip()]
    return meta


def read(path):
    path = Path(path)
    return read_ibt(path) if path.suffix.lower() == ".ibt" else read_session(path)


def summarize(meta, d):
    """Time at the interpolated start line, independent of delayed last-lap fields."""
    x = d["LapDistPct"].astype(float)
    t = d["SessionTime"].astype(float)
    lines = np.flatnonzero((x[:-1] > .97) & (x[:-1] <= 1.001) &
                           (x[1:] >= -.001) & (x[1:] < .03))+1
    # The reference coordinate can cross 1.0 shortly before it wraps to 0.
    # Interpolate against the samples bracketing the actual crossing.
    fraction = x[lines]/(1+x[lines]-x[lines-1])
    crossings = t[lines]-fraction*(t[lines]-t[lines-1])
    over = (lines>=2) & (x[lines-1]>1) & (x[lines-2]<1) & (x[lines-2]>.97)
    k = lines[over]-1
    crossings[over] = t[k] - (x[k]-1)/(x[k]-x[k-1])*(t[k]-t[k-1])
    out = []
    for n,(i,j) in enumerate(zip(lines,lines[1:])):
        seg = slice(i,j)
        elapsed = crossings[n+1]-crossings[n]
        dt = np.diff(t[i-1:j+1])
        dx = np.diff(x[seg])
        reasons = []
        if not 5 < elapsed < 3600 or not len(dx):
            continue
        if np.mean(dt==0) > .02 or not np.all((dt >= 0) & (dt <= 3.5/meta["hz"])) or not np.all(
                (dx >= -.0005) & (dx < .025)):
            reasons.append("Lücke/Reset")
        if "SessionNum" in d and d["SessionNum"][i]!=d["SessionNum"][j]:
            reasons.append("Sessionwechsel")
        if "OnPitRoad" in d and np.any(d["OnPitRoad"][seg]):
            reasons.append("Box")
        if "PlayerTrackSurface" in d and np.min(d["PlayerTrackSurface"][seg])<3:
            reasons.append("Streckenrand")
        inc = d.get("PlayerCarMyIncidentCount")
        if inc is None or not np.isfinite(inc[i]+inc[j]):
            reasons.append("Incidents unbekannt")
        elif inc[j]!=inc[i]:
            reasons.append("Incident")
        if not all(np.isfinite(d[k][seg]).all() for k in
                   ("Brake","Throttle","Speed","SteeringWheelAngle")):
            reasons.append("Messwerte fehlen")
        if "LapLastLapTime" in d and meta["hz"]>=60:
            official = d["LapLastLapTime"][min(len(x)-1,j+2*meta["hz"])]
            if abs(official-elapsed) < .01:
                elapsed = float(official)
        entry = dict(i=int(i), j=int(j), start=float(crossings[n]),
                     lap=int(d["Lap"][i+1]) if np.isfinite(d["Lap"][i+1]) else n+1,
                     time=round(float(elapsed),4), reason=", ".join(reasons))
        for key in ("FuelLevel","TrackTempCrew","AirTemp","TrackWetness",
                    "PlayerCarWeightPenalty","PlayerCarPowerAdjust",*ADJUSTMENTS):
            if key in d and np.isfinite(d[key][i]):
                entry[key] = round(float(d[key][i]),3)
        if not reasons:
            entry.update(metrics(d, seg, dt[1:]))
            if "FuelLevel" in entry and np.isfinite(d["FuelLevel"][j]):
                entry["used"] = round(float(d["FuelLevel"][i]-d["FuelLevel"][j]),3)
            split = np.interp(np.arange(1,21)/21,x[seg],t[seg]-crossings[n])
            entry["sectors"] = np.diff(np.r_[0,split,elapsed]).round(4).tolist()
            starts = [s for s in meta.get("splits",[]) if 0<s<1]
            if starts:
                split = np.interp(starts,x[seg],t[seg]-crossings[n])
                entry["official"] = np.diff(np.r_[0,split,elapsed]).round(4).tolist()
        out.append(entry)
    return out


def metrics(d, seg, dt):
    steer = np.degrees(d["SteeringWheelAngle"][seg])
    brake = d["Brake"][seg]
    gas = d["Throttle"][seg]
    overlap = (brake > .05) & (np.abs(steer)>15)
    result = dict(trail=round(float(dt[overlap].sum()),2),
                  lock=round(float(np.max(abs(steer))),1),
                  vmax=round(float(np.max(d["Speed"][seg])*3.6),1),
                  full=round(float(100*dt[gas>.95].sum()/dt.sum()),1))
    if "BrakeABSactive" in d and np.isfinite(d["BrakeABSactive"][seg]).all():
        result["abs_s"] = round(float(dt[d["BrakeABSactive"][seg]>0].sum()),2)
    for k in ("LF","RF","LR","RR"):
        if k+"rideHeight" in d:
            h = d[k+"rideHeight"][seg]
            if np.isfinite(h).all():
                result[k] = round(float(np.percentile(h,1)*1000),1)
    result.update(lap_stats(d, seg, dt))
    return result
