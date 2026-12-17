"""Tyre signals and observed snapshots from completed disk recordings."""
from pathlib import Path
import numpy as np
from telemetry.recordings import read
from telemetry.garage import stamp

WHEELS = (("LF","VL"), ("RF","VR"), ("LR","HL"), ("RR","HR"))


def tyre_report(item, lap):
    path = Path(item["path"])
    if stamp(path) != item["stamp"]:
        raise ValueError("Datei geändert. Bitte aktualisieren.")
    _, data = read(path)
    return (*analyse(data, lap), dynamics(data, lap) if lap else [])


def analyse(data, lap):
    """Use only recorded changes as evidence of new pit readings."""
    seg = slice(lap["i"],lap["j"]) if lap else None
    wheels, events = [], []
    def stat(key, pct=None, factor=1):
        if not lap or key not in data:
            return None
        values = data[key][seg]
        values = values[np.isfinite(values)]
        if not values.size:
            return None
        return float(np.mean(values) if pct is None else np.percentile(values,pct))*factor

    for key, name in WHEELS:
        if lap:
            wheels.append((name, stat(key+"pressure"),stat(key+"tempM"),
                           stat(key+"tempM",95),stat(key+"rideHeight",1,1000),
                           stat(key+"shockVel",5,1000),stat(key+"shockVel",95,1000)))
        for suffix, unit, scale in (("wearM","Restprofil %",100),("tempCM","Karkasse °C",1)):
            values = data.get(key+suffix)
            if values is None:
                continue
            indices = np.flatnonzero((values[1:]!=values[:-1]) &
                                      np.isfinite(values[1:]) & np.isfinite(values[:-1]))+1
            if len(indices)>1000:
                raise ValueError("Hochfrequenter Reifenkanal. Bitte unter Kanäle prüfen.")
            for i in indices:
                pit = "—" if "OnPitRoad" not in data else ("Box" if data["OnPitRoad"][i] else "Strecke")
                events.append((float(data["SessionTime"][i]),int(data["Lap"][i]),pit,name,
                               unit,float(values[i])*scale))
    return wheels, sorted(events)


def dynamics(data,lap):
    """Peak magnitudes after suppressing isolated spikes. No grip estimate."""
    result = []
    for key,scale,title in (("LatAccel",1/9.80665,"Quer g"),("YawRate",180/np.pi,"Gieren °/s"),
                            ("SteeringWheelAngle",180/np.pi,"Lenken °")):
        if key in data:
            v = np.abs(data[key][lap["i"]:lap["j"]])*scale
            if np.isfinite(v).any():
                result.append((title,float(np.nanpercentile(v,95))))
    return result
