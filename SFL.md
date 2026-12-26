# SFL-Simulation für Hockenheim GP

Unter Aufzeichnungen eine abgeschlossene SFL-IBT auf Hockenheim GP mit einer gültigen Runde auswählen und **SFL simulieren** drücken. Das Programm erzeugt eine lokale, eigenständige HTML-Datei in `race_logs/simulations`. Die Simulation startet auch mit `python -m telemetry.sfl_report ziel.ibt auswertung.html`. Die Ausgabedatei muss neu sein. Die Referenzdateien müssen im gleichen Ordner mit den ursprünglichen iRacing-Dateinamen liegen.

## Versuchsaufbau

Das Ziel ist ein nachträglicher Test. Aus dem Ziel-Header werden Fahrzeug, Versionen, Layout und die Einstellungen des Aero Calculators gelesen. Die gemessenen Zielrunden werden erst im Auswertungsschritt geladen. Die Zielaufzeichnung selbst ist ausgeschlossen. Bereits bekannte Rennergebnisse machen den Versuch zu keinem Blindtest. Ein neuer, unabhängiger Stint wäre ein stärkerer Nachweis.

Die Referenz nutzt unveränderte Fixed-Dateien derselben Fahrzeug-, Strecken- und Build-Version. Bei unvollständiger Fahrerzuordnung verlangt die Ersatzprüfung eine passende Dateikennung und einen SFL-Eintrag in der Teilnehmerliste. Der Filter entfernt markierte Runden, Rennstarts, sehr langsame oder rückwärts laufende Passagen sowie Dreher und die jeweils folgende Runde. Als Dreherkriterium gilt ein Betrag des Schwimmwinkels über 30° oberhalb 4 m/s. Es erfolgt keine automatische Erkennung von Windschatten.

## Modell 0.1

- 1.891 Distanzpunkte je Runde. Die gemessenen Fixed-Linien, Profilzeiten, Gas- und Bremsverläufe bilden den Ausgangspunkt. Alle Runden haben dasselbe Gewicht.
- Bei Vollgas auf der Parabolika wird die Beziehung v · a = P/m − k · v³ über Geschwindigkeitsklassen geschätzt. Wind, Steigung und Verluste gehen in die effektiven Parameter ein.
- Die Umrechnung der Trim-Differenzen in relative Änderungen setzt gemeinsame lineare Punkteinheiten voraus. Sie ist eine Hypothese. Bei gleichen Referenzhöhen und den Verhältnissen R und R' wird D = (ΔL − R' · ΔD)/(R' − R) verwendet. Gerundete Verhältnisse können das Ergebnis stark verschieben. Gleiche Eingaben ergeben null Änderung, zu nahe unterschiedliche Verhältnisse oder unplausible Ergebnisse werden abgewiesen. Die Stufen 50/100/150 % verändern die abgeleiteten Deltas.
- Das Modell integriert die lokale Änderung der Geschwindigkeit entlang der gefahrenen Linie. In Kurven wirkt eine angenommene Lastempfindlichkeit von 0,75. Die Relaxationslängen von 35 bzw. 45 m sind Heuristiken. Das Modell skaliert Gierrate linear und Querbeschleunigung quadratisch mit der Geschwindigkeit bei festgehaltener Krümmung. Die angezeigte Rundenzeit ist der Median der simulierten Einzelzeiten.
- Die zusätzliche Ansicht mit der letzten passenden Datei desselben Tages ist explorativ. Sie verwendet dieselbe Kalibrierung. Sie ist kein zweiter unabhängiger Test.
- Die Vorhersage gilt für die relative Aerowirkung. Änderungen an Federn, Sturz, Spur, Reifen, Sprit, Bremsbalance und Fahrstil werden nicht separat simuliert. Keine Aussage über Dreherwahrscheinlichkeit oder ein optimales Setup.

[Super Formula Lights Handbuch, Aero Calculator](https://s100.iracing.com/wp-content/uploads/2024/03/Super-Formula-Lights_Manual_V1.pdf#page=12)
