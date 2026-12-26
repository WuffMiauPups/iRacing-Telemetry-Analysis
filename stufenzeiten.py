"""Zeiten je Fahrerstufe aus den heruntergeladenen Rennen.

    python stufenzeiten.py                     neue Rennen einlesen, eventresults/Stufenzeiten.csv schreiben
    python stufenzeiten.py SF23 Silverstone    zusätzlich passende Klassen, Strecken und Autos anzeigen
    python stufenzeiten.py --einlesen ORDNER   nur einlesen, so startet es der Reiter Splitzeiten der App

Rechnung: je Fahrer und Rennen drei Zeiten, je Fahrer der Median seiner Rennen, je Stufe der Median der
Fahrer. Nur trockene Rennen. Jede Saison zählt für sich, denn dieselbe Strecke ist bei Hitze oft über eine
Sekunde langsamer. Eingelesenes liegt in eventresults/_stufen, mit Kundennummern, aber ohne Namen.
"""
import csv, json, os, pathlib, re, sqlite3, sys, time
from collections import Counter, defaultdict
from functools import lru_cache
from statistics import fmean, median, median_low, quantiles

ORDNER = pathlib.Path(__file__).resolve().parent / "eventresults"
VERSION = 1          # erhöhen, wenn sich Einlesen oder Rechnung ändern: dann wird alles neu gelesen
STUFEN = [("Anfänger", 0, 1300), ("Average", 1300, 2400), ("Fortgeschritten", 2400, 3600),
          ("Elite", 3600, 5200), ("Alien", 5200, 10**9)]
ARTEN = [("quali", "Quali"), ("beste", "Beste Rennrunde"), ("pace", "Renn-Pace")]
RUECKSTAND = [1.033, 1.020, 1.009, 1.005, 1]     # üblich auf Alien, nur zum Erkennen nasser Rennen
GRENZE = 1.07        # langsamere Zeiten als 107 % der schnellsten zählen nicht
NASS = 1.04          # langsamere Rennen waren nass: trockene lagen bis 103,8 %, abtrocknende ab 104,4, nasse ab 105,9
MIN_RUNDEN = 3       # so viele saubere Runden braucht eine Renn-Pace
MIN_ZEITEN = 5       # darunter gilt eine Stufe als unsicher
MIN_SPLIT = 8        # so viele Fahrer der Klasse braucht ein Split für die Top 5
MIN_FAHRER = 60      # weniger Fahrer ergeben keine brauchbare Kombination
ALLE = "alle"        # Name für alle Saisons zusammen
# Klassen mit mehreren angeglichenen Autos und die Kürzel aus weekend_scope.py. Sonst zählt das Auto.
KLASSEN = {4049: "SFL", 4033: "SF23", 3188: "F4", 2523: "LMP2", 4018: "LMP3", 4029: "GTP",
           2708: "GT3", 4091: "GT3", 4011: "GT3", 4098: "GT3", 4109: "GT3",
           2268: "GT4", 4100: "GT4", 4111: "GT4", 3189: "TCR", 4101: "TCR"}
TABELLEN = """
CREATE TABLE IF NOT EXISTS rennen (
    sub INTEGER PRIMARY KEY, stand TEXT, gelesen INTEGER, fehler TEXT, nass INTEGER, saison TEXT,
    start TEXT, serie TEXT, strecke TEXT, layout TEXT, luft REAL);
CREATE INDEX IF NOT EXISTS rennen_strecke ON rennen (strecke, layout);
CREATE TABLE IF NOT EXISTS fahrer (
    sub INTEGER, id INTEGER, klasse TEXT, auto TEXT, ir INTEGER, platz INTEGER,
    quali REAL, beste REAL, pace REAL, PRIMARY KEY (sub, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS stufen (
    klasse TEXT, strecke TEXT, layout TEXT, saison TEXT, stand TEXT, daten TEXT,
    PRIMARY KEY (klasse, strecke, layout, saison));
CREATE TABLE IF NOT EXISTS nummern (
    art TEXT, name TEXT, layout TEXT, nummer INTEGER, PRIMARY KEY (art, name, layout)) WITHOUT ROWID;
"""


# --- Ein Rennen lesen ---

def saubere_pace(runden):
    """Median je Fahrer, ohne Startrunde, Vorfälle, Boxenstopps und andere Ereignisse."""
    zeiten = defaultdict(list)
    for r in runden:
        if r["lap_number"] > 1 and r["lap_time"] > 0 and not r["incident"] and not r["lap_events"]:
            zeiten[r["cust_id"]].append(r["lap_time"] / 10000)
    return {fahrer: median(z) for fahrer, z in zeiten.items() if len(z) >= MIN_RUNDEN}


def nass(d):
    """Regen in einer Sitzung oder in den zwei Stunden davor."""
    wetter = [s.get("weather_result") or {} for s in d["session_results"]]
    return any(w.get("precip_time_pct") or w.get("precip_mm2hr_before_session") for w in wetter)


def luft(d):
    """Mittlere Lufttemperatur des Rennens in °C."""
    for s in d["session_results"]:
        wetter = s.get("weather_result") or {}
        if s["simsession_name"] == "RACE" and wetter.get("avg_temp") is not None:
            grad = wetter["avg_temp"]
            return grad if wetter.get("temp_units") == 1 else (grad - 32) / 1.8
    return None


def lies_rennen(d, runden):
    """Eine Zeile je Fahrer."""
    fahrer = {}
    for s in d["session_results"]:
        for eintrag in s["results"]:
            # Teamzeilen haben keine cust_id, die Fahrer stehen darunter.
            for r in [eintrag] if "cust_id" in eintrag else eintrag.get("driver_results") or []:
                if r.get("ai"):
                    continue
                f = fahrer.setdefault(r["cust_id"], dict(id=r["cust_id"], ir=r["oldi_rating"], platz=999,
                                                         quali=None, beste=None, pace=None))
                f["auto"] = r["car_name"]
                f["klasse"] = KLASSEN.get(r["car_class_id"], r["car_name"])
                if s["simsession_name"] == "QUALIFY" and r["best_qual_lap_time"] > 0:
                    f["quali"] = r["best_qual_lap_time"] / 10000
                elif s["simsession_name"] == "RACE":
                    f["platz"] = eintrag.get("finish_position_in_class", 999)
                    if r["best_lap_time"] > 0:
                        f["beste"] = r["best_lap_time"] / 10000
    for id_, pace in saubere_pace(runden).items():
        if id_ in fahrer:
            fahrer[id_]["pace"] = pace
    return [f for f in fahrer.values() if f["ir"] > 1]


# --- Stufen berechnen ---

def mitte(werte):
    werte = [w for w in werte if w]
    return median(werte) if werte else None


def verteilung(werte):
    """Median, Zahl der Fahrer und die Grenzen für die mittleren 50 und 80 %."""
    werte = [w for w in werte if w]
    if not werte:
        return dict(zeit=None, n=0)
    q = quantiles(werte, n=20, method="inclusive") if len(werte) > 1 else werte * 19
    return dict(zeit=median(werte), n=len(werte), p10=q[1], p25=q[4], p75=q[14], p90=q[17])


def nur_trockene(rennen):
    """Lässt nasse Rennen weg, zu denen die Daten keinen Regen nennen: dort stehen ganze Millimeter, wenig
    Regen ist 0. War nur die Qualifikation nass, fallen nur deren Zeiten weg. rennen: Rennen einer Saison."""
    def nasse(art):
        tempo = {}
        for i, feld in enumerate(rennen):
            werte = [f[art] / next(r for (_, von, bis), r in zip(STUFEN, RUECKSTAND) if von <= f["ir"] < bis)
                     for f in feld if f[art]]
            if len(werte) >= MIN_ZEITEN:
                tempo[i] = median(werte)
        return {i for i, t in tempo.items() if t > NASS * median_low(tempo.values())}
    weg = nasse("beste") | nasse("pace")
    rennen = [feld for i, feld in enumerate(rennen) if i not in weg] or rennen
    weg = nasse("quali")
    return [[dict(f, quali=None) for f in feld] if i in weg else feld for i, feld in enumerate(rennen)]


def stufen(rennen):
    """rennen: je Split die Fahrer einer Klasse. Ergibt eine Zeile je Stufe."""
    alle = [f for feld in rennen for f in feld]
    limit = {a: GRENZE * min((f[a] for f in alle if f[a]), default=0) for a, _ in ARTEN}
    gueltig = lambda f, a: f[a] if f[a] and f[a] <= limit[a] else None
    aus = []
    for name, von, bis in STUFEN:
        je_fahrer = defaultdict(list)
        for f in alle:
            if von <= f["ir"] < bis:
                je_fahrer[f["id"]].append(f)
        splits = [[f for f in feld if f["platz"] < 5] for feld in rennen
                  if len(feld) >= MIN_SPLIT and von <= fmean(f["ir"] for f in feld) < bis]
        z = dict(stufe=name, fahrer=len(je_fahrer), splits=len(splits),
                 ir=mitte(f["ir"] for fs in je_fahrer.values() for f in fs))
        for a, _ in ARTEN:
            z[a] = verteilung(mitte(gueltig(f, a) for f in fs) for fs in je_fahrer.values())
            z[a]["top5"] = mitte(mitte(gueltig(f, a) for f in top) for top in splits)
        aus.append(z)
    return aus


# --- Zwischenspeicher: nur neue Dateien lesen, nur geänderte Kombinationen rechnen ---

def speicher(ordner):
    return ordner / "_stufen" / f"v{VERSION}.sqlite3"


def dateien(ordner):
    """Rennnummer und Kennung aus Größe und Änderungszeit von Ergebnis und Rundenverlauf."""
    def finde(pfad, name):
        muster = re.compile(name + r"-(\d+)\.json")
        return {int(m[1]): e.stat() for e in (os.scandir(pfad) if pfad.is_dir() else ())
                if (m := muster.fullmatch(e.name))}
    kennung = lambda s: f"{s.st_size}.{s.st_mtime_ns}" if s else "fehlt"
    verlauf = finde(ordner / "laps", "lapchart")
    return {sub: f"{kennung(s)} {kennung(verlauf.get(sub))}" for sub, s in finde(ordner, "eventresult").items()}


def lies_datei(db, ordner, sub, stand):
    kopf, zeilen, nr = dict(sub=sub, stand=stand, gelesen=time.time_ns(), fehler=None), [], []
    try:
        d = json.loads((ordner / f"eventresult-{sub}.json").read_bytes())
        d = d.get("data", d)
        if d["subsession_id"] != sub:
            raise ValueError("Inhalt gehört zu einem anderen Rennen")
        kopf.update(nass=int(nass(d)), saison=f"{d['season_year']} S{d['season_quarter']}", start=d["start_time"],
                    serie=d["series_name"], strecke=d["track"]["track_name"], luft=luft(d),
                    layout=(d["track"].get("config_name") or "").replace("N/A", ""))
        nr = nummern_aus(d)
        verlauf = ordner / "laps" / f"lapchart-{sub}.json"
        if not kopf["nass"]:
            zeilen = lies_rennen(d, json.loads(verlauf.read_bytes())["data"] if verlauf.exists() else [])
    except (KeyError, TypeError, ValueError, AttributeError, OSError) as e:
        kopf["fehler"] = f"{type(e).__name__}: {e}"
    db.execute("DELETE FROM fahrer WHERE sub=?", (sub,))
    db.execute(f"INSERT OR REPLACE INTO rennen ({','.join(kopf)}) VALUES ({','.join('?' * len(kopf))})",
               list(kopf.values()))
    db.executemany("INSERT INTO fahrer VALUES (?,?,?,?,?,?,?,?,?)",
                   [(sub, *(f[k] for k in ("id", "klasse", "auto", "ir", "platz", "quali", "beste", "pace")))
                    for f in zeilen])
    db.executemany("INSERT OR REPLACE INTO nummern VALUES (?,?,?,?)", nr)


def nummern_aus(d):
    """iRacings Nummern der Strecke und der Autos. Aufzeichnungen nennen beide oft anders als die Ergebnisse."""
    autos = {r["car_name"]: r.get("car_id") for s in d["session_results"] for eintrag in s["results"]
             for r in ([eintrag] if "cust_id" in eintrag else eintrag.get("driver_results") or [])}
    return [("strecke", d["track"]["track_name"], (d["track"].get("config_name") or "").replace("N/A", ""),
             d["track"].get("track_id")), *(("auto", name, "", nummer) for name, nummer in autos.items())]


def nummern_nachtragen(db, ordner):
    """Früher Eingelesenes kennt die Nummern nicht: je Strecke und Auto ein Rennen nachlesen."""
    for sub, in db.execute("""SELECT MAX(r.sub) FROM rennen r LEFT JOIN nummern n
                                 ON n.art='strecke' AND n.name=r.strecke AND n.layout=r.layout
                             WHERE r.fehler IS NULL AND n.name IS NULL GROUP BY r.strecke, r.layout
                             UNION SELECT MAX(f.sub) FROM fahrer f LEFT JOIN nummern n ON n.art='auto' AND n.name=f.auto
                             WHERE n.name IS NULL GROUP BY f.auto""").fetchall():
        try:
            d = json.loads((ordner / f"eventresult-{sub}.json").read_bytes())
            db.executemany("INSERT OR REPLACE INTO nummern VALUES (?,?,?,?)", nummern_aus(d.get("data", d)))
        except (KeyError, TypeError, ValueError, AttributeError, OSError):
            pass    # beim nächsten Mal wieder
    db.commit()


def einlesen(ordner=ORDNER, fortschritt=lambda n, gesamt: None):
    """Neue und geänderte Rennen lesen. Darf jederzeit abbrechen, der nächste Lauf macht dort weiter."""
    speicher(ordner).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(speicher(ordner), timeout=30)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(TABELLEN)
        soll, ist = dateien(ordner), dict(db.execute("SELECT sub, stand FROM rennen"))
        for tabelle in ("rennen", "fahrer"):
            db.executemany(f"DELETE FROM {tabelle} WHERE sub=?", [(sub,) for sub in ist.keys() - soll.keys()])
        neu = sorted((sub for sub in soll if soll[sub] != ist.get(sub)), reverse=True)
        for n, sub in enumerate(neu):
            if n % 20 == 0:
                db.commit()
                fortschritt(n, len(neu))
            lies_datei(db, ordner, sub, soll[sub])
        db.commit()
        nummern_nachtragen(db, ordner)
        fortschritt(len(neu), len(neu))
        berechne(db)
    finally:
        db.close()


def berechne(db):
    """Stufen je Klasse, Strecke, Layout und Saison, nur wo sich Rennen geändert haben."""
    soll = {}
    for *kombi, saison, n, pace, summe, gelesen in db.execute(
            """SELECT f.klasse, r.strecke, r.layout, r.saison, COUNT(*), COUNT(f.pace), SUM(f.sub), MAX(r.gelesen)
               FROM fahrer f JOIN rennen r USING (sub) GROUP BY 1, 2, 3, 4"""):
        soll.setdefault(tuple(kombi), {})[saison] = f"{n} {pace} {summe} {gelesen}"
    for saisons in soll.values():
        if len(saisons) > 1:
            saisons[ALLE] = " + ".join(saisons.values())
    ist = {tuple(k): stand for *k, stand in db.execute("SELECT klasse, strecke, layout, saison, stand FROM stufen")}
    soll = {(*kombi, saison): stand for kombi, saisons in soll.items() for saison, stand in saisons.items()}
    db.executemany("DELETE FROM stufen WHERE klasse=? AND strecke=? AND layout=? AND saison=?", ist.keys() - soll.keys())
    db.commit()     # sonst bliebe der Lesestand offen und das Schreiben scheitert, wenn ein zweites Programm einliest
    for k, stand in soll.items():
        if ist.get(k) != stand:
            db.execute("INSERT OR REPLACE INTO stufen VALUES (?,?,?,?,?,?)",
                       (*k, stand, json.dumps(auswerten(db, *k), ensure_ascii=False)))
            db.commit()
    db.commit()


def auswerten(db, klasse, strecke, layout, saison):
    rennen, saisons = {}, defaultdict(lambda: defaultdict(list))
    for sub, start, serie, luft_, jahr, id_, auto, ir, platz, quali, beste, pace in db.execute(
            """SELECT r.sub, r.start, r.serie, r.luft, r.saison, f.id, f.auto, f.ir, f.platz, f.quali, f.beste, f.pace
               FROM rennen r JOIN fahrer f USING (sub)
               WHERE r.strecke=? AND r.layout=? AND f.klasse=? AND ? IN (r.saison, ?)""",
            (strecke, layout, klasse, saison, ALLE)):
        rennen[sub] = start[:10], serie, luft_
        saisons[jahr][sub].append(dict(sub=sub, id=id_, auto=auto, ir=ir, platz=platz,
                                       quali=quali, beste=beste, pace=pace))
    felder = [feld for je_rennen in saisons.values() for feld in nur_trockene(list(je_rennen.values()))]
    tage, serien, grad = zip(*(rennen[feld[0]["sub"]] for feld in felder))
    grad = [g for g in grad if g is not None]
    return dict(rennen=len(felder), nass=len(rennen) - len(felder),
                fahrer=len({f["id"] for feld in felder for f in feld}),
                von=min(tage), bis=max(tage), luft=fmean(grad) if grad else None,
                serien=dict(Counter(serien).most_common()),
                autos=dict(Counter(f["auto"] for feld in felder for f in feld).most_common()),
                stufen=stufen(felder))


# --- Ergebnisse für App, Konsole und CSV ---

@lru_cache(4000)
def daten_aus(text):
    """Behält, was unverändert ist: sonst räumt Python beim Auffrischen der App spürbar lange auf."""
    return json.loads(text)


def ergebnisse(ordner=ORDNER):
    """Fertige Stufen als {(Klasse, Strecke, Layout): {Saison: Daten}} und die Zahl der Rennen."""
    tabelle, zahl = defaultdict(dict), dict(trocken=0, nass=0, fehler=[])
    if not speicher(ordner).exists():
        return {}, zahl
    db = sqlite3.connect(speicher(ordner), timeout=30)
    try:
        db.executescript(TABELLEN)
        for *kombi, saison, daten in db.execute("""SELECT klasse, strecke, layout, saison, daten FROM stufen
                                                   ORDER BY klasse, strecke, layout, saison DESC"""):
            tabelle[tuple(kombi)][saison] = daten_aus(daten)
        for sub, fehler, ist_nass in db.execute("SELECT sub, fehler, nass FROM rennen ORDER BY sub"):
            if fehler:
                zahl["fehler"].append(f"eventresult-{sub}.json: {fehler}")
            else:
                zahl["nass" if ist_nass else "trocken"] += 1
    finally:
        db.close()
    return dict(tabelle), zahl


def nummern(ordner=ORDNER):
    """Zum Finden eigener Fahrten: iRacings Nummer je (Strecke, Layout) und je Auto, dazu der erste Tag jeder Saison."""
    if not speicher(ordner).exists():
        return {}, {}, {}
    db = sqlite3.connect(speicher(ordner), timeout=30)
    try:
        db.executescript(TABELLEN)
        zeilen = db.execute("SELECT art, name, layout, nummer FROM nummern WHERE nummer IS NOT NULL").fetchall()
        saisons = db.execute("SELECT saison, MIN(start) FROM rennen WHERE saison IS NOT NULL GROUP BY saison")
        return ({(name, layout): nr for art, name, layout, nr in zeilen if art == "strecke"},
                {name: nr for art, name, _, nr in zeilen if art == "auto"},
                {saison: start[:10] for saison, start in saisons})
    finally:
        db.close()


def neueste(saisons):
    """Die neueste Saison mit genug Fahrern, sonst alle zusammen. None, wenn auch das zu wenig ist."""
    for saison in [*sorted(saisons.keys() - {ALLE}, reverse=True), ALLE]:
        if saison in saisons and saisons[saison]["fahrer"] >= MIN_FAHRER:
            return saison
    return None


def zeit(s):
    if s is None:
        return ""
    ms = round(s * 1000)
    return f"{ms // 60000}:{ms % 60000 / 1000:06.3f}"


def schreibe(tabelle, pfad):
    kopf = ["Klasse", "Strecke", "Layout", "Saison", "Rennen", "Luft °C", "Stufe", "Fahrer"]
    for _, titel in ARTEN:
        kopf += [titel, "n " + titel]
    kopf += ["Splits"] + ["Top 5 " + titel for _, titel in ARTEN] + ["unsicher"]
    with open(pfad, "w", newline="", encoding="utf-8-sig") as h:
        w = csv.writer(h, delimiter=";")
        w.writerow(kopf)
        for kombi, saisons in tabelle.items():
            for saison, d in saisons.items():
                if d["fahrer"] < MIN_FAHRER:
                    continue
                grad = "" if d["luft"] is None else f"{d['luft']:.1f}".replace(".", ",")
                for z in d["stufen"]:
                    zeile = [*kombi, saison, d["rennen"], grad, z["stufe"], z["fahrer"]]
                    for a, _ in ARTEN:
                        zeile += [zeit(z[a]["zeit"]), z[a]["n"]]
                    w.writerow(zeile + [z["splits"]] + [zeit(z[a]["top5"]) for a, _ in ARTEN]
                               + [int(z["beste"]["n"] < MIN_ZEITEN)])


def zeige(kombi, saison, d):
    print(f"\n{', '.join(t for t in kombi if t)}   |   {saison}, {d['rennen']} Rennen")
    print(f"{'':16}" + "".join(f"{titel:>17}" for _, titel in ARTEN) + f"{'Top 5 Rennrunde':>17}{'Fahrer':>8}")
    for z in d["stufen"]:
        werte = [zeit(z[a]["zeit"]) + ("*" if 0 < z[a]["n"] < MIN_ZEITEN else " ") for a, _ in ARTEN]
        print(f"{z['stufe']:16}" + "".join(f"{w:>17}" for w in werte)
              + f"{zeit(z['beste']['top5']):>16} {z['fahrer']:>8}")


def nachrangig():
    """Simulation und Live-Ansicht haben beim Rechnen Vorrang."""
    if os.name == "nt":
        import ctypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = ctypes.c_void_p, ctypes.c_uint32
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)     # BELOW_NORMAL_PRIORITY_CLASS


def main(argumente):
    sys.stdout.reconfigure(encoding="utf-8")
    if argumente[:1] == ["--einlesen"]:
        nachrangig()
        return einlesen(pathlib.Path(argumente[1]), lambda n, gesamt: print(f"{n}/{gesamt}", flush=True))
    einlesen(fortschritt=lambda n, gesamt: print(f"\r{n} / {gesamt} Rennen eingelesen", end="", flush=True))
    tabelle, zahl = ergebnisse()
    print(f"\n{zahl['trocken']} trockene Rennen, {zahl['nass']} mit Regen weggelassen")
    print("\n".join(zahl["fehler"]))
    tabelle = {k: s for k, s in tabelle.items() if neueste(s)}
    if argumente:
        treffer = 0
        for kombi, saisons in tabelle.items():
            d = saisons[neueste(saisons)]
            text = " ".join([*kombi, *d["autos"]]).casefold()
            if all(wort.casefold() in text for wort in argumente):
                treffer += 1
                zeige(kombi, neueste(saisons), d)
        print(f"\n* weniger als {MIN_ZEITEN} Fahrer, unsicher" if treffer else "\nNichts gefunden. Vorhanden sind:\n"
              + "\n".join("  " + ", ".join(t for t in k if t) for k in tabelle))
    pfad = ORDNER / "Stufenzeiten.csv"
    try:
        schreibe(tabelle, pfad)
    except PermissionError:
        sys.exit(f"\n{pfad.name} ist gesperrt. Bitte in Excel schließen und neu starten.")
    print(f"\n{len(tabelle)} Kombinationen in {pfad}")


if __name__ == "__main__":
    main(sys.argv[1:])
