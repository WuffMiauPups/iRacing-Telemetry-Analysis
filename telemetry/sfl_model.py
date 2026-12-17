"""Hockenheim SFL: local perturbation simulator, not a full vehicle model."""
from pathlib import Path
import struct
import numpy as np

from telemetry.recordings import metadata, read, summarize

GRID = np.linspace(0, 1, 21 * 90 + 1)
PREFIX = "TiresAero / AeroCalculator / "
IDENTITY = ("TrackName", "TrackID", "TrackVersion", "CarPath",
            "DriverCarVersion", "BuildVersion")
CAR = "superformulalights324"
TRACK = "hockenheim gp"


def header(path):
    """Read only the session header. No lap or result fields enter the model."""
    with Path(path).open("rb") as stream:
        h = struct.unpack("<20i", stream.read(80))
        if not (h[0] == 2 and 0 < h[4] <= 16000000 and 144 <= h[5] < h[13]):
            raise ValueError("Invalid IBT header")
        stream.seek(h[5])
        raw = stream.read(h[4])
        m = metadata(raw)
        # Some large fields have a truncated driver roster. Require both
        # the file prefix and an SFL entry before using the fallback.
        if (not m.get("CarPath") and Path(path).name.startswith(CAR+"_")
                and b" CarPath: superformulalights324" in raw):
            m["CarPath"] = CAR
        return m


def eligible(m, target):
    return (m.get("DriverSetupLoadTypeName") == "fixed"
            and m.get("DriverSetupIsModified") == "0"
            and all(m.get(k) and m[k] == target.get(k) for k in IDENTITY))


def aero(m):
    s = m["setup"]
    return np.array([float(s[PREFIX + k].split(":")[0].split()[0])
                     for k in ("DragTrim", "DownforceTrim", "DownforceToDrag")])


def aero_delta(fixed, target):
    """Assume linear offsets in common point units at equal calculator heights."""
    d, l, ratio = fixed
    td, tl, tr = target
    if np.array_equal(fixed, target):
        return 0., 0.
    if abs(tr-ratio) < .005:
        raise ValueError("Aero ratios too close to resolve offsets")
    # L0=ratio*D0, L0+deltaL=tr*(D0+deltaD)
    base = ((tl-l)-tr*(td-d))/(tr-ratio)
    if base <= 0 or min(ratio, tr) <= 0:
        raise ValueError("Inconsistent calculator points")
    delta = ((td-d)/base, (tl-l)/(ratio*base))
    if max(map(abs, delta)) > .2:
        raise ValueError("Outside local model range")
    return delta


def profiles(path):
    """One row per flying lap; reject spins and the first lap after each spin."""
    m, data = read(path)
    mode = m["sessions"][int(data["SessionNum"][0])]
    laps = summarize(m, data)
    blocked = set()
    for r in laps:
        sl = slice(r["i"], r["j"])
        beta = np.degrees(np.arctan2(data["VelocityY"][sl], data["VelocityX"][sl]))
        if np.any((np.abs(beta) > 30) & (data["Speed"][sl] > 4)):
            blocked.update((r["i"], r["j"]))
    for r in laps:
        if r["reason"] or r["i"] in blocked or (mode == "Race" and r["lap"] <= 1):
            continue
        sl = slice(r["i"], r["j"])
        x = data["LapDistPct"][sl]
        if np.min(data["Speed"][sl]) < 5 or np.any(np.diff(x) < 0):
            continue
        def curve(key):
            return np.interp(GRID, x, data[key][sl])
        time = curve("SessionTime")-r["start"]
        time[0], time[-1] = 0, r["time"]
        arr = np.array([time, curve("Speed"), np.degrees(curve("YawRate")),
                        curve("LatAccel")/9.80665, curve("Throttle"), curve("Brake")])
        if np.isfinite(arr).all() and np.all(np.diff(time) >= 0):
            yield r["lap"], arr


def fixed_runs(root, target_path, target):
    if target.get("TrackName") != TRACK or target.get("CarPath") != CAR:
        raise ValueError("Expected Super Formula Lights, Hockenheim GP")
    sessions = []
    ref = None
    previous = -1
    for p in sorted(Path(root).glob(CAR+"_"+TRACK+" *.ibt")):
        if p.resolve() == target_path.resolve():
            continue
        m = header(p)
        if not eligible(m, target):
            continue
        laps = [arr for _, arr in profiles(p)]
        if not laps:
            continue
        if ref is None:
            ref = m
        if not np.array_equal(aero(ref), aero(m)):
            raise ValueError("Mixed Fixed aero settings")
        # Secondary diagnostic only. Never use target pace to choose a subset.
        day = target_path.stem[-19:-9]
        if (p.stem[-19:-9] == day and p.stem < target_path.stem
                and "Race" in m["sessions"] and len(laps) >= 3):
            previous = len(sessions)
        sessions.append(np.stack(laps))
    if len(sessions) < 2:
        raise ValueError("At least two matching Fixed sessions required")
    for k in ("FrontRhAtSpeed", "RearRhAtSpeed"):
        if ref["setup"][PREFIX+k] != target["setup"][PREFIX+k]:
            raise ValueError("Calculator heights differ")
    return ref, sessions, previous


def drag_fit(runs):
    # Parabolika only. Fit v*a = P/m - k*v^3 on full throttle.
    # This effective drag includes losses, gradient and wind.
    time, speed, _, _, gas, _ = np.moveaxis(runs, 1, 0)
    acc = ((speed[:,10:]-speed[:,:-10]) /
           np.maximum(time[:,10:]-time[:,:-10], .01))
    v = speed[:,5:-5]
    keep = ((GRID[5:-5] > .21) & (GRID[5:-5] < .43)
            & (gas[:,5:-5] > .98))
    points = []
    for low in range(44,68,2):
        ok = keep & (v >= low) & (v < low+2)
        if ok.sum() >= 10:
            points.append((np.median(v[ok]**3), np.median((v*acc)[ok])))
    if len(points) < 6:
        raise ValueError("Insufficient full throttle data")
    slope, power = np.polyfit(*np.array(points).T,1)
    if not (0 < -slope < .005 and 0 < power < 600):
        raise ValueError("Invalid full throttle fit")
    return float(-slope), float(power)


def simulate(runs, k, power, ratio, drag_change, load_change):
    """Propagate speed change in distance, replaying the measured Fixed line."""
    time, v, yaw, lat, gas, brake = np.moveaxis(runs, 1, 0)
    dt = np.diff(time,axis=1)
    ds = dt*(v[:,:-1]+v[:,1:])/2
    # Linearised corner limit: v²/R proportional to (g+downforce)^elasticity.
    # 0.75 load sensitivity is a scenario assumption, not measured tyre data.
    f = .75 * k*ratio*v**2 / (9.80665+k*ratio*v**2)
    limit = .5 * f/(1-f) * load_change*v
    # Approach corner limit only under lateral load. Braking sheds excess speed.
    corner = np.clip((np.abs(lat)-.55)/1.7,0,1)**2
    braking = np.clip(brake/.65,0,1)
    # Derivative of dv/ds = P/v² - k*v at unchanged engine power.
    decay = 2*power*gas/v**3 + k*(1+drag_change)
    relax = corner/35 + braking/45
    source = -k*drag_change*v + relax*limit
    change = np.zeros_like(v)
    # Two passes carry the last straight across the timing line.
    for _ in range(2):
        change[:,0] = change[:,-1]
        for j in range(len(GRID)-1):
            rate = decay[:,j] + relax[:,j]
            step = -np.expm1(-rate*ds[:,j])
            change[:,j+1] = change[:,j]*(1-step)+step*source[:,j]/rate
    scale = 1+change/v
    elapsed = np.zeros_like(time)
    elapsed[:,1:] = np.cumsum(dt*2/(scale[:,1:]+scale[:,:-1]),axis=1)
    return np.stack((elapsed,v*scale,yaw*scale,lat*scale**2),axis=1)


def forecast(root, target_path):
    target = header(target_path)
    ref, sessions, previous = fixed_runs(root, target_path, target)
    data = np.concatenate(sessions)
    k, power = drag_fit(data)
    for key in ("TiresAero / AeroSetup / AeroPackage", "Chassis / BrakesInCarMisc / GearStack"):
        if ref["setup"].get(key) != target["setup"].get(key):
            raise ValueError("Different aero package or gearing")
    delta = aero_delta(aero(ref),aero(target))
    ratio = aero(ref)[2]
    models = [simulate(data,k,power,ratio,*(np.array(delta)*factor))
              for factor in (0., .5, 1., 1.5)]
    return dict(reference=ref, models=np.stack(models), previous=previous, counts=np.array(list(map(len,sessions))),
                params=np.array([k,power,*delta]), grid=GRID)
