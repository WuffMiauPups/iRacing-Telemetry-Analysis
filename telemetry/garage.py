"""Transactional local catalogue. Raw files stay in place, notes survive reindexing.

    python -m telemetry.garage <catalogue> <iRacing folder> <race_logs>

imports what is new or changed. It may be killed at any time: every file read is stored.
"""
import ctypes
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from statistics import median

from telemetry.lap_stats import LABELS
from telemetry.recordings import read, summarize

from telemetry.calibration import enrich
from telemetry.ibt_analysis import index_races
from telemetry import names, own_times

VERSION = 6
WRITING = 5  # seconds since the last change up to which a recording counts as under way


def connect(file):
    file = Path(file)
    file.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(file, timeout=10)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS files (
        path TEXT PRIMARY KEY, stamp TEXT, kind TEXT, date TEXT,
        car TEXT, track TEXT, mode TEXT, setup TEXT, best REAL,
        clean INTEGER, total INTEGER, payload TEXT, error TEXT);
    CREATE TABLE IF NOT EXISTS tyre_images (
        path TEXT, hash TEXT, name TEXT, image BLOB, PRIMARY KEY(path,hash));
    CREATE INDEX IF NOT EXISTS by_track ON files(car,track,kind);
    CREATE TABLE IF NOT EXISTS race_results (
        path TEXT PRIMARY KEY, stamp TEXT, grid INTEGER, finish INTEGER, class_finish INTEGER);
    CREATE TABLE IF NOT EXISTS notes (path TEXT PRIMARY KEY, note TEXT);
    """+own_times.SCHEMA+names.SCHEMA)
    db.row_factory = sqlite3.Row
    return db


def stamp(path):
    stat = path.stat()
    key = f"{VERSION}:{stat.st_size}:{stat.st_mtime_ns}"
    if path.suffix.lower()==".csv":
        for name in ("session_meta.json","setup_history.jsonl","channels/index.json","channels"):
            side = path.parent/name
            if side.exists():
                key += ":" + str(side.stat().st_mtime_ns)
    return key


def under_way(path):
    """Whether the file is being written."""
    return abs(time.time()-os.stat(path).st_mtime) < WRITING


def outdated(known, root, logs):
    """Whether scan() would find a file new, changed or gone. `known` is what the
    catalogue holds, {path: stamp}.

    Goes by the folders and opens no file: the window waits for the answer.
    """
    root = Path(root).absolute()
    todo = [(f,name) for f,name in ((root/"telemetry",".ibt"),(root/"setups",".sto")) if f.is_dir()]
    try:
        seen = {str(p):p.stat() for p in Path(logs).absolute().glob("*/telemetry_detailed.csv")}
        for folder,name in todo:
            for e in os.scandir(folder):
                if e.is_dir(follow_symlinks=False):
                    todo.append((e.path,name))
                elif e.name.lower().endswith(name):
                    seen[e.path] = e.stat()
        # For a file being written the folder may still show an old state.
        return bool(known.keys()-seen.keys()) or any(
            not known.get(p,"").startswith(f"{VERSION}:{s.st_size}:{s.st_mtime_ns}") and not under_way(p)
            for p,s in seen.items())
    except OSError:  # gone meanwhile
        return True


def describe(path, kind):
    if kind == "STO":
        with path.open("rb") as stream:
            hasher = hashlib.sha256()
            for chunk in iter(lambda:stream.read(65536), b""):
                hasher.update(chunk)
            digest = hasher.hexdigest()
        return ("","","","",path.name,None,0,0,dict(hash=digest))
    m, data = read(path)
    laps = summarize(m, data)
    extra = enrich(m,data,laps)
    clean = [l["time"] for l in laps if not l["reason"]]
    date = path.stem[-19:] if kind=="IBT" else path.parent.name[:16].replace("_"," ")
    sessions = m["sessions"]
    num = int(data["SessionNum"][0]) if "SessionNum" in data else 0
    mode = sessions[num] if 0<=num<len(sessions) else "–"
    m["samples"] = len(data["SessionTime"])
    return (date,m["car"],m["track"],mode,m.get("DriverSetupName",""),
            min(clean,default=None),len(clean),len(laps),dict(meta=m,laps=laps,**extra))


def scan(dbfile, root, logs, progress=lambda *_:None):
    root, logs = Path(root),Path(logs)
    if not (root/"telemetry").is_dir():
        raise FileNotFoundError(f"Ordner fehlt: {root / 'telemetry'}")
    inputs = [(p,"IBT") for p in (root/"telemetry").rglob("*.ibt")]
    inputs += [(p,"CSV") for p in logs.glob("*/telemetry_detailed.csv")]
    inputs += [(p,"STO") for p in (root/"setups").rglob("*.sto")]
    inputs.sort(key=lambda pair:(pair[1]!="STO","ferrari296gt3" not in pair[0].name,
                                 "spa " not in pair[0].name,pair[0].name))
    db = connect(dbfile)
    try:
        old = dict(db.execute("SELECT path,stamp FROM files WHERE error=''"))
        seen = set()
        told = time.monotonic()
        for n,(path,kind) in enumerate(inputs):
            key = str(path)
            seen.add(key)
            if time.monotonic()-told >= .5:  # each time the window of the app wakes up
                told = time.monotonic()
                progress(n,len(inputs))
            sig = ""
            try:
                sig = stamp(path)
                if old.get(key) == sig or kind!="STO" and under_way(path):
                    continue
                if kind=="CSV" and not path.stat().st_size and not (path.parent/"channels/index.json").exists():
                    raise ValueError("CSV noch leer")
                date,car,track,mode,name,best,clean,total,obj = describe(path,kind)
                if kind=="STO":
                    car = path.relative_to(root/"setups").parts[0]
                if sig!=stamp(path):
                    raise ValueError("Datei wird gerade geschrieben")
                payload = json.dumps(obj,ensure_ascii=False,allow_nan=False)
                err = ""
            except Exception as e:
                if key in old and (not path.exists() or str(e)=="Datei wird gerade geschrieben"):
                    continue
                date,car,track,mode,name,best,clean,total,payload = ("","","","","",None,0,0,"{}")
                err = f"{type(e).__name__}: {e}"
            db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (key,sig,kind,date,car,track,mode,name,best,clean,total,payload,err))
            # Never keep the writer lock while decoding the next large file.
            db.commit()
        stale = set(r[0] for r in db.execute("SELECT path FROM files"))-seen
        db.executemany("DELETE FROM files WHERE path=?",[(p,) for p in stale])
        db.commit()
        index_races(db)
        own_times.index(db)
        names.index(db)
        progress(len(inputs),len(inputs))
    finally:
        db.close()


def detail(db, path):
    r = db.execute("SELECT * FROM files WHERE path=?",(path,)).fetchone()
    if r is None:
        return None
    return dict(json.loads(r["payload"]),path=path,stamp=r["stamp"],kind=r["kind"],
                date=r["date"],mode=r["mode"],error=r["error"])


def comparable(a,b):
    if not a or not b or any(x.get("kind")!="IBT" for x in (a,b)):
        return False
    return all(a["meta"].get(k) and a["meta"][k]==b["meta"].get(k)
               for k in ("car","track","TrackID"))


def pace(laps, skip=0):
    clean = [l for l in laps[skip:] if not l["reason"]]
    if not clean:
        return {}
    keys = ("time","vmax","trail","full","abs_s","FuelLevel","used","TrackTempCrew",
            "LF","RF","LR","RR",*LABELS)
    result = {k:median(l[k] for l in clean) for k in keys if all(k in l for l in clean)}
    result["best"] = min(l["time"] for l in clean)
    result["mad"] = median(abs(l["time"]-result["time"]) for l in clean)
    result["n"] = len(clean)
    return result


def set_priority(pid, priority):
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    process = ctypes.c_void_p(kernel.OpenProcess(0x200,False,pid))  # PROCESS_SET_INFORMATION
    kernel.SetPriorityClass(process,priority)
    kernel.CloseHandle(process)


def main(dbfile, root, logs):
    for stream in (sys.stdout,sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        scan(dbfile,root,logs,lambda n,total: print(f"{n}/{total}",flush=True))
    except Exception as e:
        sys.exit(str(e))


if __name__=="__main__":
    main(*sys.argv[1:])
