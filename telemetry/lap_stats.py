"""One number per lap for the channels worth comparing between laps and setups.

Every entry is optional: a car that lacks the channel simply has no value.
"""
import numpy as np

G = 9.80665
WHEELS = (("LF","VL"), ("RF","VR"), ("LR","HL"), ("RR","HR"))


def _mean(v):
    return np.mean(v)


def _peak(v):
    return np.percentile(np.abs(v), 95)


def _travel(v):
    return np.percentile(v, 99)-np.percentile(v, 1)


def _catalogue():
    """key -> (channel, reducer, factor, label)"""
    stats = {}
    for w, name in WHEELS:
        for part, side in (("L","links"), ("M","Mitte"), ("R","rechts")):
            stats[f"{w}_temp{part}"] = (f"{w}temp{part}", _mean, 1, f"{name} Lauffläche {side} · Ø °C")
        stats[f"{w}_press"] = (w+"pressure", _mean, 1, f"{name} Reifendruck · Ø kPa")
        stats[f"{w}_brake"] = (w+"brakeLinePress", np.max, 1, f"{name} Bremsdruck · max bar")
        stats[f"{w}_damper"] = (w+"shockVel", _peak, 1000, f"{name} Dämpfer · P95 mm/s")
        stats[f"{w}_travel"] = (w+"shockDefl", _travel, 1000, f"{name} Federweg · P1–P99 mm")
    for key, name in (("CF","Vorn Mitte"), ("CR","Hinten Mitte"), ("ROLLF","Roll vorn"),
                      ("ROLLR","Roll hinten"), ("LFSH","VL SH"), ("RFSH","VR SH"),
                      ("LRSH","HL SH"), ("RRSH","HR SH")):
        stats[f"{key}_damper"] = (key+"shockVel", _peak, 1000, f"{name} Dämpfer · P95 mm/s")
        stats[f"{key}_travel"] = (key+"shockDefl", _travel, 1000, f"{name} Federweg · P1–P99 mm")
    stats.update(
        splitter=("CFSRrideHeight", lambda v: np.percentile(v,1), 1000, "Splitter Bodenfreiheit · P1 mm"),
        g_lat=("LatAccel", _peak, 1/G, "Querbeschleunigung · P95 g"),
        g_brake=("LongAccel", lambda v: -np.percentile(v,1), 1/G, "Verzögerung · P99 g"),
        g_power=("LongAccel", lambda v: np.percentile(v,99), 1/G, "Beschleunigung · P99 g"),
        yaw_rate=("YawRate", _peak, 180/np.pi, "Gierrate · P95 °/s"),
        roll=("Roll", _travel, 180/np.pi, "Rollwinkel · P1–P99 °"),
        pitch=("Pitch", _travel, 180/np.pi, "Nickwinkel · P1–P99 °"),
        wheel_torque=("SteeringWheelTorque", _peak, 1, "Lenkmoment · P95 Nm"),
        rpm=("RPM", np.max, 1, "Drehzahl · max"),
        oil=("OilTemp", np.max, 1, "Öltemperatur · max °C"),
        oil_press=("OilPress", np.min, 1, "Öldruck · min bar"),
        water=("WaterTemp", np.max, 1, "Wassertemperatur · max °C"),
        fuel_press=("FuelPress", np.min, 1, "Benzindruck · min bar"),
        manifold=("ManifoldPress", np.max, 1, "Ladedruck · max bar"),
        fuel_rate=("FuelUsePerHour", _mean, 1, "Durchfluss · Ø kg/h"),
        wind=("WindVel", _mean, 3.6, "Wind · Ø km/h"),
        air_density=("AirDensity", _mean, 1, "Luftdichte · kg/m³"),
        humidity=("RelativeHumidity", _mean, 100, "Luftfeuchte · %"),
        rain=("Precipitation", _mean, 100, "Niederschlag · %"),
        ers_power=("PowerMGU_K", np.max, .001, "MGU-K Leistung · max kW"),
        ers_heat=("PowerMGU_H", np.max, .001, "MGU-H Leistung · max kW"),
        ers_torque=("TorqueMGU_K", np.max, 1, "MGU-K Drehmoment · max Nm"),
        ers_low=("EnergyERSBatteryPct", np.min, 100, "ERS-Batterie · min %"),
        ers_deploy=("EnergyMGU_KLapDeployPct", np.max, 100, "MGU-K Einsatz je Runde · max %"),
    )
    return stats


STATS = _catalogue()
# In-car adjustments, taken at the start of the lap.
ADJUSTMENTS = {
    "dcBrakeBias": "Bremsbalance · %",
    "dcBrakeBiasFine": "Bremsbalance fein",
    "dcPeakBrakeBias": "Bremsbalance Spitze",
    "dcBrakeMisc": "Bremse Zusatz",
    "dcABS": "ABS-Stufe",
    "dcTractionControl": "TC-Stufe",
    "dcTractionControl2": "TC-Stufe 2",
    "dcThrottleShape": "Gaskennlinie",
    "dcEngineBraking": "Motorbremse",
    "dcDiffEntry": "Diff Eingang",
    "dcDiffMiddle": "Diff Mitte",
    "dcDiffExit": "Diff Ausgang",
    "dcMGUKDeployMode": "MGU-K Einsatzmodus",
    "dcMGUKRegenGain": "MGU-K Rekuperation",
    "dcPowerSteering": "Servolenkung",
    "dpWingFront": "Frontflügel am Stopp",
}
DERIVED = {
    "shifts": "Schaltvorgänge",
    "coast": "Rollen ohne Pedal · %",
    "pedals": "Gas und Bremse zugleich · %",
    "lock_front": "Blockierneigung vorn · P99 %",
    "lock_rear": "Blockierneigung hinten · P99 %",
    "spin_rear": "Radschlupf hinten unter Gas · P99 %",
    "drs": "DRS · s",
    "p2p": "Push-to-Pass · s",
}
LABELS = {**ADJUSTMENTS, **{key: entry[3] for key, entry in STATS.items()}, **DERIVED}


def lap_stats(data, seg, dt):
    result = {}
    for key, (channel, reduce, factor, _) in STATS.items():
        if channel in data:
            values = np.asarray(data[channel][seg], dtype=float)
            if np.isfinite(values).all():
                result[key] = round(float(reduce(values))*factor, 4)

    gas, brake = data["Throttle"][seg], data["Brake"][seg]
    result["coast"] = _share(dt, (gas<.05) & (brake<.05))
    result["pedals"] = _share(dt, (gas>.05) & (brake>.05))
    if "Gear" in data:
        gear = data["Gear"][seg]
        gear = gear[gear!=0]  # the sim reports neutral during each shift
        result["shifts"] = int(np.count_nonzero(np.diff(gear)))
    speed = data["Speed"][seg]
    fast = speed>10
    for key, wheels, active, sign in (
            ("lock_front", ("LF","RF"), fast & (brake>.2), -1),
            ("lock_rear", ("LR","RR"), fast & (brake>.2), -1),
            ("spin_rear", ("LR","RR"), fast & (gas>.5) & (brake<.02), 1)):
        if all(w+"speed" in data for w in wheels) and active.any():
            slip = np.max([sign*(data[w+"speed"][seg][active]/speed[active]-1)
                           for w in wheels], axis=0)
            if np.isfinite(slip).all():
                result[key] = round(100*float(np.percentile(slip,99)), 2)
    for key, channel in (("drs","DRS_Status"), ("p2p","P2P_Status")):
        if channel in data:
            # DRS counts up through its stages, only the last one is "open".
            on = data[channel][seg]>(2 if key=="drs" else 0)
            result[key] = round(float(dt[on].sum()), 2)
    return result


def _share(dt, mask):
    return round(float(100*dt[mask].sum()/dt.sum()), 1)
