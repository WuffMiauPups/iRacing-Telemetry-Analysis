"""The driver's own times per car and layout, worked out like those of the levels in stufenzeiten.py.

Per qualifying session the fastest lap, per race the fastest lap and the median of the clean
laps, then the median of the sessions. Besides, the fastest lap of all. A lap with an incident
does not count, nor one the sim gave no time. Results and recordings name cars and layouts
differently, so both go by the sim's numbers. Only iRacing's own recordings have the car's.
"""
import json
import re
import struct
from collections import defaultdict
from pathlib import Path
from statistics import median

from telemetry.recordings import read_ibt

SCHEMA = """CREATE TABLE IF NOT EXISTS own_laps (
    path TEXT PRIMARY KEY, stamp TEXT, car INTEGER, track INTEGER, event TEXT, laps TEXT);"""
NOT_COUNTED = {"Incident", "Incidents unbekannt", "Kontaktverdacht ≥4x", "Rennstart", "Box", "Sessionwechsel",
               "Lücke/Reset", "Rückwärts/Reset", "Messwerte fehlen"}
MIN_LAPS = 3    # clean laps a race pace takes
LIMIT = 1.07    # sessions slower than this share of the fastest lap do not count


def numbers(path):
    """The sim's numbers of the player's car and of the layout, from the head of a recording."""
    with open(path, "rb") as file:
        head = struct.unpack("<20i", file.read(80))
        file.seek(head[5])
        raw = file.read(head[4])
    track = re.search(rb"^ TrackID: *(\d+)", raw, re.M)
    info = raw.partition(b"\nDriverInfo:")[2]
    own = re.search(rb"^ DriverCarIdx: *(\d+)", info, re.M)
    for driver in re.split(rb"^ *- CarIdx: *", info, flags=re.M)[1:]:
        if own and driver.partition(b"\n")[0].strip() == own[1]:
            car = re.search(rb"^ +CarID: *(\d+)", driver, re.M)
            return car and int(car[1]), track and int(track[1])
    return None, track and int(track[1])


def counted(laps, data, hz, sessions):
    """[session, its kind, time, whether it was dry] of each lap that counts, with the sim's own time."""
    clock, official, session = data["SessionTime"], data.get("LapLastLapTime"), data.get("SessionNum")
    result = []
    for lap in laps:
        if NOT_COUNTED & set(lap["reason"].split(", ")):
            continue
        time, line = lap["time"], lap["j"]
        later = min(len(clock)-1, line+3*hz)  # the sim's time comes up to 2 s after the line
        if official is not None and clock[later]-clock[line] > 2.5 and (
                session is None or session[later] == session[line]):
            if official[later] <= 0:
                continue
            if abs(official[later]-time) < .5:
                time = round(float(official[later]), 4)
        number = int(lap.get("session_num") or 0)
        name = sessions[number] if number < len(sessions) else ""
        kind = "race" if name == "Race" else "quali" if "Qualify" in name else "other"
        dry = lap.get("TrackWetness", 1) <= 1 and not lap.get("WeatherDeclaredWet")
        result.append([number, kind, time, int(dry)])
    return result


def index(db):
    """Backfill existing catalogues without reimporting every lap."""
    from telemetry.garage import stamp
    todo = db.execute("""SELECT f.path, f.stamp FROM files f LEFT JOIN own_laps o ON o.path=f.path AND o.stamp=f.stamp
        WHERE f.kind='IBT' AND f.error='' AND f.total>0 AND o.path IS NULL""").fetchall()
    for path, sig in todo:
        data = None  # a mapped file cannot be replaced
        try:
            if stamp(Path(path)) != sig:
                continue
            item = json.loads(db.execute("SELECT payload FROM files WHERE path=?", (path,)).fetchone()[0])
            meta, data = read_ibt(path)
            laps = counted(item["laps"], data, meta["hz"], meta["sessions"])
            car, track = numbers(path)
        except (OSError, ValueError, struct.error):
            continue  # tried again at the next scan
        with db:
            db.execute("INSERT OR REPLACE INTO own_laps VALUES (?,?,?,?,?,?)",
                       (path, sig, car, track, meta["session"].get("SubSessionID"), json.dumps(laps)))
    with db:
        db.execute("DELETE FROM own_laps WHERE path NOT IN (SELECT path FROM files)")


def sessions(db):
    """Every session with laps that count, {(car, track): [dict(kind, date, laps)]}, by date."""
    found = {}
    for path, car, track, event, laps, date in db.execute("""SELECT o.path, o.car, o.track, o.event, o.laps, f.date
            FROM own_laps o JOIN files f ON f.path=o.path AND f.stamp=o.stamp
            WHERE o.car IS NOT NULL AND o.track IS NOT NULL AND o.laps!='[]' ORDER BY f.date"""):
        for number, kind, time, dry in json.loads(laps):
            # Whoever leaves the car and comes back has several recordings of one session.
            key = car, track, event if event not in (None, "", "0", "-1") else path, number
            found.setdefault(key, dict(kind=kind, date=date[:10], laps=[]))["laps"].append((time, dry))
    result = defaultdict(list)
    for (car, track, *_), session in found.items():
        result[car, track].append(session)
    return dict(result)


def tracks(db):
    """The catalogue's name of each layout by the sim's number."""
    return dict(db.execute("""SELECT o.track, f.track FROM own_laps o JOIN files f ON f.path=o.path
        WHERE o.track IS NOT NULL"""))


def times(own):
    """The driver's times from a list of sessions: quali, beste and pace as the levels have them,
    rekord is the fastest lap of all. zeit is None where there is none."""
    laps = [(time, s["date"], s["kind"]) for s in own for time, _ in s["laps"]]
    if not laps:
        return None
    fastest = min(laps)

    def typical(values):
        values = [v for v in values if v and v <= LIMIT*fastest[0]]
        return dict(zeit=median(values) if values else None, n=len(values))

    dry = {kind: [[time for time, dry in s["laps"] if dry] for s in own if s["kind"] == kind]
           for kind in ("quali", "race")}
    return dict(rekord=dict(zeit=fastest[0], n=len(laps), date=fastest[1], kind=fastest[2]),
                quali=typical(min(s, default=None) for s in dry["quali"]),
                beste=typical(min(s, default=None) for s in dry["race"]),
                pace=typical(median(s) for s in dry["race"] if len(s) >= MIN_LAPS))
