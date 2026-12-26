# Aufzeichnungen · Kalibrierung

Die Seite Aufzeichnungen scannt beim Start und alle 45 Sekunden, solange die Anwendung läuft. Beim nächsten Start holt sie verpasste Aufzeichnungen nach. Unter „iRacing-Ordner“ den Ordner mit telemetry und setups auswählen. IBTs in Unterordnern werden ebenfalls erfasst. Unter „Hinweise“ stehen unter anderem leere CSV-Dateien und noch nicht abgeschlossene IBTs. Ein späterer Scan versucht sie erneut. Originale bleiben am Speicherort.

## Vergleich

1. IBT und Runde auswählen, dann „Kalibrierung“ öffnen.
2. Unter „Passende Runden“ steht je anderer Datei die ähnlichste gewertete Runde. Doppelklick öffnet sie als A im Kurvenvergleich mit der aktuellen Runde B.
3. „Setup-Verlauf“ vergleicht mit der zeitlich letzten früheren IBT derselben Fahrzeug-, Layout- und Versionskennung. Diese kann von der besten Rundenzuordnung abweichen. „Setup“ enthält die Rohfelder. Der Vergleich lässt Rechnerausgaben, Radlasten und abgeleitete Federwege weg.
4. Unter „Vorfälle“ sind auch Ereignisse außerhalb vollständiger Runden zu sehen. S in der Rundenliste bezeichnet einen von 21 gleich langen Abschnitten. Eine Markierung zeigt den Ort des Signals. Verschobene Incident-Meldungen und Rückwärtsfahrt können Fehlalarme auslösen.

Gleiche Fahrzeug- und Streckenschlüssel sowie TrackID, TrackVersion, DriverCarVersion und BuildVersion sind Pflicht. Nassstatus, Mischung, Leistungsanpassung und Zusatzgewicht müssen übereinstimmen. Maximaler Abstand bei Startbenzin 5 l, Asphalt und Luft je 4 °C, Luftfeuchte 20 Prozentpunkte, Niederschlag 2 Prozentpunkte, Windstärke 2 m/s und Windvektor 2,5 m/s. Die Summe der quadrierten, durch den jeweiligen Grenzwert geteilten Abstände bestimmt die Reihenfolge. Rundenzeiten entscheiden die Auswahl nicht. Fehlende Pflichtwerte schließen den Vergleich aus. Die Grenzen sind Heuristiken. Verkehr, Reifenalter und Gummiauftrag sind nicht kontrolliert.

## Aufzeichnung und Reifen

Eine IBT enthält einen Setup-Stand. Bei laufendem eigenem Logger prüft der Recorder zusätzlich bei Session- und Streckenstatuswechseln sowie etwa alle zwei Sekunden den verfügbaren CarSetup-Stand. Änderungen landen mit Sessionnummer und Simulationszeit in setup_history.jsonl neben der CSV. Kurze Zwischenstände können fehlen. Das Programm erfasst verfügbare Einstellwerte ohne freie Notizen. Änderungen unterstützter Cockpitregler stehen an den jeweiligen Runden. Alte Dateien ohne Angaben lassen sich nicht rückwirkend vervollständigen.

„Reifen & Bilder“ zeigt Änderungen der Verschleiß- oder Karkassenkanäle in der Box und bis zehn Sekunden danach. Ein Stand kann bereits neue Reifen betreffen. Druck ist der aktuelle Kanalwert. Konstante Werte sind keine neuen Messungen. „Bild zuordnen“ speichert eine lokale Bildkopie zur gewählten Aufzeichnung. Keine automatische Texterkennung. Entfernen löscht nur die Zuordnung mit ihrer lokalen Kopie.

## Datensatz

„Alle Aufzeichnungen als JSONL“ exportiert pro lesbarer Aufzeichnung eine Zeile mit Kontext, Setup, Runden, Vorfällen, Reifenständen und Bild-IDs. Keine Originalpfade, Bildinhalte oder Fahrerlisten. Die lokale Datenbank und race_logs bleiben außerhalb von Git.

Für Modelle zunächst nur source IBT und laps mit eligible gleich true verwenden. CSV und Kanalarchive können dieselbe Fahrt enthalten. Zum Prüfen zusammengehörige Sessions als Gruppe zurückhalten. Keine zufällige Aufteilung einzelner Messpunkte derselben Runde. Die Eignung ist ein Qualitätsfilter, kein Nachweis eines Setup-Effekts.

- i einschließlich, j ausschließlich, jeweils nullbasierte Messzeilen der Quelle. Zeiten in Sekunden. start_pct und end_pct in Prozent.
- Temperatur °C, Tank Liter, WindVel m/s, WindDir Radiant, RelativeHumidity und Precipitation als Anteile. setup enthält die vom Simulator gelieferten Einheiten.
- wear_pct und carcass_C jeweils außen, Mitte, innen. Fehlende Messwerte bleiben leer oder null.
- Dreherverdacht ab etwa 0,15 s mit absolutem Schwimmwinkel über 30° bei über 4 m/s. Auch die nächste vollständige direkt anschließende Runde wird ausgeschlossen. Ein Anstieg um mindestens vier Incident-Punkte ist ein Kontaktverdacht.
