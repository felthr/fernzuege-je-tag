# Fernzüge je Tag

Für jeden Tag eine kleine Datei: Welche Fernzüge fuhren in Deutschland, wie viel später kamen sie an, welche Halte fielen aus? Die Dateien entstehen jeden Morgen für den Vortag und reichen etwa 13 Monate zurück.

Dies ist ein privates Projekt. Es steht in keiner Verbindung zur Deutschen Bahn. Alle Angaben sind ohne Gewähr.

## Herkunft und Lizenz

Die Daten stammen aus der Timetables API der Deutschen Bahn und werden von [piebro/deutsche-bahn-data](https://github.com/piebro/deutsche-bahn-data) gesammelt. Sie stehen unter [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), das gilt auch für die Dateien in `v1`. Änderungen gegenüber der Quelle: nur Fernzüge, nur der letzte bekannte Stand je Halt, eine Datei je Tag.

## Aufbau einer Datei

`v1/2026-12-27.json` enthält alle Züge, die an diesem Tag einen deutschen Bahnhof verlassen haben, ab diesem Tag bis zu ihrem letzten Halt in Deutschland. Ein Nachtzug steht deshalb in zwei Dateien.

| Feld | Bedeutung |
|---|---|
| `day`, `updated` | Tag und Zeitpunkt der Erstellung (UTC) |
| `stations` | Namen der Bahnhöfe |
| `trains[].name` | Zug, zum Beispiel `ICE 570` |
| `stops` | Halte als Stelle in `stations` |
| `arrival`, `departure` | geplante Zeit in Minuten seit Mitternacht deutscher Zeit, am nächsten Tag über 1440 |
| `arrivalDelay`, `departureDelay` | Abweichung in Minuten, `null` ohne Angabe |
| `forecastFrom` | Zeitpunkt der letzten Abfrage in Minuten seit Mitternacht, wenn der Zug den Halt da noch nicht erreicht hatte. Die Abweichung ist dann nur eine Prognose. |
| `cancelled` | 1 Ankunft, 2 Abfahrt, 3 beides ausgefallen |

`null` heißt nie "pünktlich". Halte im Ausland, zusätzliche Halte und Ersatzzüge fehlen.

## Befehle

```bash
pip install -r requirements.txt
python -m unittest
python build.py                # die letzten Tage, soweit sie noch nicht fertig sind
python build.py 2026-12-27     # ein bestimmter Tag
python backfill.py 2026-11     # ein ganzer Monat aus den Monatstabellen der Quelle
```

`daily.yml` startet `build.py` stündlich, weil GitHub viele geplante Läufe auslässt und andere erst Stunden später startet. Die Datei für den Vortag entsteht beim ersten Lauf nach 4 Uhr UTC und noch einmal nach 10 Uhr UTC, wenn auch die Nachtzüge angekommen sind. Fehlt sie dann immer noch, schlägt der Lauf fehl, und GitHub schickt eine Mail.
