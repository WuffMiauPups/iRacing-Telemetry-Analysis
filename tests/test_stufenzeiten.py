"""Every expected value is worked out by hand from the made-up races below."""
import json
import os
import sqlite3

import pytest

import stufenzeiten as sz


def runde(nr, zeit, vorfall=False, ereignisse=(), fahrer=1):
    return dict(cust_id=fahrer, lap_number=nr, lap_time=round(zeit * 10000), incident=vorfall, lap_events=list(ereignisse))


def fahrer(id_, ir, beste, platz=0, quali=None, pace=None):
    return dict(id=id_, ir=ir, platz=platz, quali=quali, beste=beste, pace=pace)


def test_pace_nur_aus_sauberen_runden():
    runden = [runde(0, -0.0001), runde(1, 98.9), runde(2, 96.4), runde(3, 96.2),
              runde(4, 99.8, vorfall=True), runde(5, 120, ereignisse=["pitted"]), runde(6, 96.6)]
    assert sz.saubere_pace(runden) == {1: 96.4}
    assert sz.saubere_pace(runden[:4]) == {}


def test_vielfahrer_zaehlt_einmal_und_ausreisser_nicht():
    rennen = [[fahrer(1, 1500, 100.0)], [fahrer(1, 1500, 100.0)], [fahrer(1, 1500, 100.0)],
              [fahrer(2, 1500, 104.0), fahrer(3, 1500, 108.0)]]
    average = sz.stufen(rennen)[1]
    assert (average["fahrer"], average["beste"]["n"], average["beste"]["zeit"]) == (3, 2, 102.0)


def test_top5_nach_schnitt_des_feldes():
    feld = [fahrer(i, 6000 if i == 0 else 1500, 100.0 + i / 10, platz=i) for i in range(8)]
    z = {x["stufe"]: x for x in sz.stufen([feld])}
    assert z["Average"]["splits"] == 1 and z["Average"]["beste"]["top5"] == 100.2
    assert z["Alien"]["splits"] == 0 and z["Alien"]["beste"]["zeit"] == 100.0


def test_streuung():
    # 21 Zeiten in gleichen Schritten: jeder Schritt sind genau 5 %.
    v = sz.verteilung([100 + i for i in range(21)])
    assert (v["p10"], v["p25"], v["zeit"], v["p75"], v["p90"]) == (102, 105, 110, 115, 118)
    assert sz.verteilung([None, 90.0]) == dict(zeit=90.0, n=1, p10=90.0, p25=90.0, p75=90.0, p90=90.0)
    assert sz.verteilung([]) == dict(zeit=None, n=0)


def feld(tempo, quali=100.0):
    return [fahrer(i, 6000, tempo + i / 100, quali=quali, pace=tempo + 1) for i in range(5)]


def test_nasses_rennen_wird_an_den_zeiten_erkannt():
    # Trockene Rennen lagen höchstens 3,8 % zurück, abtrocknende ab 4,4 %.
    a, b, heiss, nass = feld(100), feld(100), feld(103.8), feld(104.4)
    assert sz.nur_trockene([a, nass, b, heiss]) == [a, b, heiss]
    assert sz.nur_trockene([nass]) == [nass]


def test_nur_die_quali_war_nass():
    a, b, c = feld(100), feld(100), feld(100, quali=107.0)
    aus = sz.nur_trockene([a, b, c])
    assert [f["quali"] for f in aus[2]] == [None] * 5 and [f["beste"] for f in aus[2]] == [f["beste"] for f in c]
    assert aus[:2] == [a, b] and c[0]["quali"] == 107.0


def test_schwaechere_fahrer_machen_kein_nasses_rennen():
    # Anfänger liegen üblicherweise 3,3 % zurück, 105 s sind für sie also normal.
    schwach = [fahrer(i, 1000, 105.0) for i in range(5)]
    assert sz.nur_trockene([feld(100), schwach]) == [feld(100), schwach]


def test_klassen_wie_im_import():
    scope = pytest.importorskip("weekend_scope")
    assert {k: sz.KLASSEN.get(k) for k in scope.CLASS_LABELS} == scope.CLASS_LABELS


def test_zeitformat():
    assert (sz.zeit(59.9996), sz.zeit(96.45), sz.zeit(None)) == ("1:00.000", "1:36.450", "")


# --- Dateien einlesen ---

def ergebnis(ordner, sub, saison=(2027, 1), klasse=(2708, "Ferrari 296 GT3"), wetter=None, zeiten=(100.0,), ir=1500,
             strecke="Monza", nummern=(None, None), tag="2026-12-22"):
    zeile = lambda i, t, **mehr: dict(cust_id=sub * 100 + i, oldi_rating=ir, car_class_id=klasse[0], car_name=klasse[1], car_id=nummern[1],
                                      best_qual_lap_time=-1, best_lap_time=round(t * 10000),
                                      finish_position_in_class=i, display_name="Geheim", **mehr)
    d = dict(subsession_id=sub, season_year=saison[0], season_quarter=saison[1], start_time=f"{tag}T10:00:00Z",
             series_name="Serie", track=dict(track_name=strecke, config_name="Grand Prix", track_id=nummern[0]),
             session_results=[
                 dict(simsession_name="QUALIFY", weather_result=dict(avg_temp=99),
                      results=[dict(zeile(i, t), best_qual_lap_time=round(t * 10000) - 5000) for i, t in enumerate(zeiten)]),
                 dict(simsession_name="RACE", weather_result=dict(dict(avg_temp=20, temp_units=1), **(wetter or {})),
                      # Teamrennen: die Fahrer stehen unter der Teamzeile.
                      results=[dict(team_id=-1, finish_position_in_class=i, driver_results=[zeile(i, t)])
                               for i, t in enumerate(zeiten)])])
    (ordner / f"eventresult-{sub}.json").write_text(json.dumps(dict(type="event_result", data=d)), encoding="utf-8-sig")


def verlauf(ordner, sub, zeit):
    (ordner / "laps").mkdir(exist_ok=True)
    runden = [runde(n, zeit, fahrer=sub * 100) for n in range(1, 6)]
    (ordner / "laps" / f"lapchart-{sub}.json").write_text(json.dumps(dict(data=runden)))


MONZA = ("GT3", "Monza", "Grand Prix")


def average(ordner, saison="2027 S1", kombi=MONZA):
    return sz.ergebnisse(ordner)[0][kombi][saison]["stufen"][1]


def test_liest_neue_und_geaenderte_dateien(tmp_path, monkeypatch):
    gelesen = []
    echt = sz.lies_datei
    monkeypatch.setattr(sz, "lies_datei", lambda db, ordner, sub, stand: (gelesen.append(sub), echt(db, ordner, sub, stand)))
    ergebnis(tmp_path, 1, zeiten=(100.0, 101.0))
    sz.einlesen(tmp_path)
    z = average(tmp_path)
    assert (z["quali"]["zeit"], z["beste"]["zeit"], z["pace"]["zeit"]) == (100.0, 100.5, None)

    ergebnis(tmp_path, 2, zeiten=(103.0,))
    sz.einlesen(tmp_path)
    assert average(tmp_path)["beste"]["zeit"] == 101.0

    verlauf(tmp_path, 1, 102.0)     # der Rundenverlauf kommt erst nach dem Ergebnis
    sz.einlesen(tmp_path)
    assert average(tmp_path)["pace"] == dict(sz.verteilung([102.0]), top5=None)

    os.remove(tmp_path / "eventresult-2.json")
    sz.einlesen(tmp_path)
    assert average(tmp_path)["beste"]["zeit"] == 100.5
    sz.einlesen(tmp_path)
    assert gelesen == [1, 2, 1]


def test_abbruch_zwischen_lesen_und_rechnen_wird_nachgeholt(tmp_path, monkeypatch):
    ergebnis(tmp_path, 1)
    with monkeypatch.context() as m:
        m.setattr(sz, "berechne", lambda db: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            sz.einlesen(tmp_path)
    assert sz.ergebnisse(tmp_path)[0] == {}
    sz.einlesen(tmp_path)
    assert average(tmp_path)["beste"]["zeit"] == 100.0


def test_zwei_programme_lesen_gleichzeitig_ein(tmp_path, monkeypatch):
    ergebnis(tmp_path, 1)
    echt = sz.auswerten

    def waehrend_ein_anderes_programm_schreibt(db, *k):
        aus = echt(db, *k)
        anderes = sqlite3.connect(sz.speicher(tmp_path), timeout=0)
        anderes.execute("INSERT INTO rennen (sub, fehler) VALUES (99, 'x')")
        anderes.commit()
        anderes.close()
        return aus
    monkeypatch.setattr(sz, "auswerten", waehrend_ein_anderes_programm_schreibt)
    sz.einlesen(tmp_path)
    assert average(tmp_path)["beste"]["zeit"] == 100.0


def test_saisons_einzeln_und_zusammen(tmp_path):
    ergebnis(tmp_path, 1, zeiten=(100.0,))
    ergebnis(tmp_path, 2, saison=(2026, 3), zeiten=(103.0,), wetter=dict(avg_temp=86, temp_units=0))
    sz.einlesen(tmp_path)
    saisons = sz.ergebnisse(tmp_path)[0][MONZA]
    assert {s: (d["stufen"][1]["beste"]["zeit"], d["rennen"], d["luft"]) for s, d in saisons.items()} == {
        "2027 S1": (100.0, 1, 20), "2026 S3": (103.0, 1, 30), "alle": (101.5, 2, 25)}


def test_neueste_saison_mit_genug_fahrern():
    saisons = lambda **n: {k.replace("_", " "): dict(fahrer=v) for k, v in n.items()}
    assert sz.neueste(saisons(S2027_1=59, S2026_4=60, alle=119)) == "S2026 4"
    assert sz.neueste(saisons(S2027_1=59, S2026_4=59, alle=118)) == "alle"
    assert sz.neueste(saisons(S2027_1=59)) is None


def test_gt3_heisst_in_jeder_serie_gt3(tmp_path):
    ergebnis(tmp_path, 1, zeiten=(100.0,))
    ergebnis(tmp_path, 2, klasse=(4011, "BMW M4 GT3 EVO"), zeiten=(102.0,))
    ergebnis(tmp_path, 3, klasse=(74, "Global Mazda MX-5 Cup"), zeiten=(120.0,))
    sz.einlesen(tmp_path)
    assert average(tmp_path)["beste"]["zeit"] == 101.0
    assert average(tmp_path, kombi=("Global Mazda MX-5 Cup", "Monza", "Grand Prix"))["beste"]["zeit"] == 120.0


@pytest.mark.parametrize("wetter", [dict(precip_time_pct=12), dict(precip_mm2hr_before_session=1)])
def test_regen_und_nasse_strecke_zaehlen_nicht(tmp_path, wetter):
    ergebnis(tmp_path, 1, wetter=wetter)
    sz.einlesen(tmp_path)
    assert sz.ergebnisse(tmp_path) == ({}, dict(trocken=0, nass=1, fehler=[]))


def test_kaputte_datei_haelt_nichts_auf(tmp_path):
    ergebnis(tmp_path, 1)
    (tmp_path / "eventresult-2.json").write_text("{")
    ergebnis(tmp_path, 3)
    (tmp_path / "eventresult-3.json").rename(tmp_path / "eventresult-4.json")
    sz.einlesen(tmp_path)
    tabelle, zahl = sz.ergebnisse(tmp_path)
    assert list(tabelle) == [MONZA] and zahl["trocken"] == 1
    assert [f.split(":")[0] for f in zahl["fehler"]] == ["eventresult-2.json", "eventresult-4.json"]


def test_keine_namen_im_speicher(tmp_path):
    ergebnis(tmp_path, 1)
    sz.einlesen(tmp_path)
    assert b"Geheim" not in b"".join(p.read_bytes() for p in (tmp_path / "_stufen").iterdir())


def test_nummern_zum_finden_eigener_fahrten(tmp_path):
    assert sz.nummern(tmp_path) == ({}, {}, {})
    ergebnis(tmp_path, 1, nummern=(239, 169), tag="2026-12-22")
    ergebnis(tmp_path, 2, nummern=(239, 169), tag="2026-12-16")
    ergebnis(tmp_path, 3, nummern=(14, 163), strecke="Spa", klasse=(1, "SFL"), saison=(2026, 4), tag="2026-10-01")
    ergebnis(tmp_path, 4, strecke="Ohne Nummer")
    sz.einlesen(tmp_path)
    strecken, autos, saisons = sz.nummern(tmp_path)
    assert strecken == {("Monza", "Grand Prix"): 239, ("Spa", "Grand Prix"): 14}
    assert autos == {"Ferrari 296 GT3": 169, "SFL": 163}
    assert saisons == {"2027 S1": "2026-12-16", "2026 S4": "2026-10-01"}


def test_nummern_werden_fuer_frueher_eingelesenes_nachgetragen(tmp_path):
    ergebnis(tmp_path, 1, nummern=(239, 169))
    sz.einlesen(tmp_path)
    db = sqlite3.connect(sz.speicher(tmp_path))
    with db:
        db.execute("DELETE FROM nummern")
    db.close()
    assert sz.nummern(tmp_path)[0] == {}
    sz.einlesen(tmp_path)
    assert sz.nummern(tmp_path)[:2] == ({("Monza", "Grand Prix"): 239}, {"Ferrari 296 GT3": 169})
