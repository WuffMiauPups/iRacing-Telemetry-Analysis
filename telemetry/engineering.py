"""Distance-based comparison; no inference of tyre state or grip from controls."""
import numpy as np
from telemetry.channel_archive import ChannelArchive
from telemetry.recordings import read
from telemetry.garage import stamp
from pathlib import Path


def lap_data(item, lap):
    p = Path(item["path"])
    if stamp(p)!=item["stamp"]:
        raise ValueError("Aufzeichnung wurde verändert. Bitte erneut einlesen.")
    _, d = read(p)
    seg = slice(lap["i"],lap["j"])
    if isinstance(d,ChannelArchive):
        return d.window(lap["i"],lap["j"])
    return {k:v[seg] for k,v in d.items()}


def exits(data):
    """First throttle application after a distinct braking zone. Merge pedal taps."""
    t = data["SessionTime"]
    gas = data["Throttle"]
    brake = data["Brake"]
    angle = np.abs(np.degrees(data["SteeringWheelAngle"]))
    speed = data["Speed"]*3.6
    mask = brake>.05
    edges = np.diff(np.r_[0,mask,0])
    zones = []
    for a,b in zip(np.flatnonzero(edges==1),np.flatnonzero(edges==-1)):
        if zones and t[a]-t[zones[-1][1]-1]<.35:
            zones[-1][1] = b
        else:
            zones.append([a,b])
    for n,(a,b) in enumerate(zones):
        if t[b-1]-t[a]<.28 or max(brake[a:b])<.2:
            continue
        end = min(zones[n+1][0] if n+1<len(zones) else len(t),
                  np.searchsorted(t,t[b-1]+6))
        if end<=b or np.max(angle[a:end])<15:
            continue
        low = a+np.argmin(speed[a:end])
        launch = np.flatnonzero(gas[low:end]>.30)
        if not len(launch):
            continue
        launch = low+launch[0]
        full = np.flatnonzero(gas[launch:end]>.95)
        window = gas[launch:min(end,np.searchsorted(t,t[launch]+1.5))]
        drop = np.max(np.maximum.accumulate(window)-window)
        yield dict(pct=100*data["LapDistPct"][a],speed=speed[low],
                   trail=np.diff(t[a:b+1])[(angle[a:b]>15)&mask[a:b]].sum(),
                   lock=angle[launch], drop=100*drop,
                   delay=t[launch+full[0]]-t[low] if len(full) else None)


def aligned(data,lap):
    x = data["LapDistPct"]
    grid = np.linspace(0,1,6001)
    # Avoid non-increasing interpolation positions at low speed.
    good = np.r_[True, x[1:]>np.maximum.accumulate(x[:-1])]
    xx = x[good]
    def series(k):
        if k not in data or data[k].ndim>1:
            return None
        return np.interp(grid,xx,data[k][good])
    t = series("SessionTime")-lap["start"]
    t[0], t[-1] = 0, lap["time"]
    return grid*100,t,series


def subsamples(data,key):
    """Position in % and value of a channel with several samples per tick."""
    values = data[key]
    per_tick = values.shape[1]
    ticks = np.arange(len(values))
    # The last sample belongs to the tick itself, the others lead up to it.
    when = (ticks[:,None]+(np.arange(per_tick)+1-per_tick)/per_tick).ravel()
    return 100*np.interp(when,ticks,data["LapDistPct"]),values.ravel()


def warnings_for(a,b):
    warnings = []
    for key,label in (("BuildVersion","Build"),("DriverCarVersion","Fahrzeugversion"),
                      ("TrackVersion","Streckenversion"),("TrackConfigName","Layout"),
                      ("TrackSkies","Himmel"),("DriverSetupLoadTypeName","Setup-Modus")):
        if a["meta"].get(key)!=b["meta"].get(key):
            warnings.append(label)
    if a["mode"]!=b["mode"]:
        warnings.append("Sessiontyp")
    if "Race" in (a["mode"],b["mode"]):
        warnings.append("Verkehr möglich")
    return warnings



def pair_exits(reference, current, tolerance=.55):
    """Match only unambiguous zones by braking point in percentage points."""
    for zone in current:
        near = [a for a in reference if abs(a["pct"]-zone["pct"])<=tolerance]
        if len(near)==1 and sum(abs(b["pct"]-near[0]["pct"])<=tolerance for b in current)==1:
            yield near[0],zone
        else:
            yield None,zone
