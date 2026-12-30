import json
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from build import is_due, read_changes, read_stops
from zuege import Change, Event, Stop, content, german_time, keep_latest, station_name

DAY = date(2026, 12, 27)
NOW = datetime(2026, 12, 28, 10, 41, tzinfo=timezone.utc)


def at(hour: int, minute: int = 0, day: int = 27) -> datetime:
    return datetime(2026, 12, day, hour, minute)


def day_of(stops: dict, changes: dict | None = None, day: date = DAY) -> dict:
    return content(day, stops, changes or {}, NOW)


class DayTests(unittest.TestCase):
    stops = {
        "7-2612271602-1": Stop("Stuttgart Hbf", "ICE 570", None, at(16, 2)),
        "7-2612271602-2": Stop("Frankfurt(Main)Hbf", "ICE 570", at(17, 44), at(18, 2)),
        "7-2612271602-3": Stop("Hamburg Hbf", "ICE 570", at(21, 45), None),
    }

    def test_result_forecast_cancellation_and_silence_differ(self):
        result = day_of(self.stops, {
            "7-2612271602-1": Change(at(20), None, Event(at(16, 29), False)),
            "7-2612271602-2": Change(at(20), Event(None, True), Event(at(18, 20), True)),
            "7-2612271602-3": Change(at(20), Event(at(22, 8), False), None),
        })
        self.assertEqual(result["stations"], ["Frankfurt(Main)Hbf", "Hamburg Hbf", "Stuttgart Hbf"])
        self.assertEqual(result["trains"], [{
            "name": "ICE 570",
            "stops": [2, 0, 1],
            "arrival": [None, 1064, 1305],
            "arrivalDelay": [None, None, 23],
            "departure": [962, 1082, None],
            "departureDelay": [27, None, None],
            "forecastFrom": [None, None, 1200],
            "cancelled": [0, 3, 0],
        }])
        silent = day_of(self.stops)["trains"][0]
        self.assertEqual(silent["arrivalDelay"], [None, None, None])
        self.assertEqual(silent["cancelled"], [0, 0, 0])

    def test_a_train_of_the_night_is_listed_on_every_day_it_can_be_boarded(self):
        stops = {
            "9-2612272230-1": Stop("Hamburg Hbf", "NJ 401", None, at(22, 30)),
            "9-2612272230-2": Stop("Hannover Hbf", "NJ 401", at(0, 10, 28), at(0, 15, 28)),
            "9-2612272230-3": Stop("München Hbf", "NJ 401", at(7, 0, 28), None),
        }
        self.assertEqual(day_of(stops)["trains"][0]["arrival"], [None, 1450, 1860])
        next_day = day_of(stops, day=date(2026, 12, 28))
        self.assertEqual(next_day["stations"], ["Hannover Hbf", "München Hbf"])
        self.assertEqual(next_day["trains"][0]["departure"], [15, None])
        self.assertEqual(day_of(stops, day=date(2026, 12, 26))["trains"], [])

    def test_a_delay_survives_the_change_of_the_clocks(self):
        stops = {"3-2610250030-1": Stop("Fulda", "ICE 1", None, datetime(2026, 10, 25, 0, 30))}
        change = Change(datetime(2026, 10, 25, 6), None, Event(datetime(2026, 10, 25, 3, 30), False))
        result = day_of(stops, {"3-2610250030-1": change}, date(2026, 10, 25))
        self.assertEqual(result["trains"][0]["departureDelay"], [240])

    def test_the_latest_answer_counts(self):
        changes = {}
        for hour, delay in ((20, 5), (16, 40)):
            keep_latest(changes, "1-1-1", Change(at(hour), Event(at(15, delay), False), None))
        self.assertEqual(changes["1-1-1"].seen, at(20))

    def test_requests_are_stamped_in_utc(self):
        self.assertEqual(german_time(datetime(2026, 12, 27, 9, 1)), at(10, 1))
        self.assertEqual(german_time(datetime(2026, 7, 10, 17, 11)), datetime(2026, 7, 10, 19, 11))

    def test_a_group_of_tracks_belongs_to_its_station(self):
        self.assertEqual(station_name("München Hbf Gl.27-36"), "München Hbf")
        self.assertEqual(station_name("Köln Messe/Deutz Gl.11-12"), "Köln Messe/Deutz")
        self.assertEqual(station_name("Glauchau(Sachs)"), "Glauchau(Sachs)")


class SourceTests(unittest.TestCase):
    def test_reads_plan_and_changes(self):
        file = table([
            ("timetables/v1/plan", "plan/08000105/261227/17", "200", (
                "<timetable station='Frankfurt(Main)Hbf'>"
                '<s id="-7-2612271602-6"><tl c="ICE" n="570"/><ar pt="2612271744"/><dp pt="2612271802"/></s>'
                '<s id="5-2612271700-1"><tl c="RE" n="4"/><dp pt="2612271700"/></s></timetable>'
            )),
            ("timetables/v1/fchg", "fchg/08000105", "200", (
                '<timetable station="Frankfurt(Main)Hbf" eva="8000105">'
                '<s id="-7-2612271602-6" eva="8000105"><ar clt="2612271500" cs="c"/><dp ct="2612271820"/></s>'
                '<s id="5-2612271700-1" eva="8000105"><dp ct="2612271820"/></s></timetable>'
            )),
            ("timetables/v1/fchg", "fchg/08000001", "200", "<timetable/>"),
            ("timetables/v1/fchg", "fchg/08000105", None, None),
        ])
        found = read_stops(file)
        self.assertEqual(found, {
            "-7-2612271602-6": ("08000105", Stop("Frankfurt(Main)Hbf", "ICE 570", at(17, 44), at(18, 2))),
        })
        changes = read_changes(file, {"08000105"}, {key: stop for key, (_, stop) in found.items()})
        self.assertEqual(changes, {
            "-7-2612271602-6": Change(at(20), Event(None, True), Event(at(18, 20), False)),
        })

    def test_a_day_is_built_in_the_morning_and_once_more_when_it_is_final(self):
        night, morning, noon, later = (datetime(2026, 12, 28, hour, 41, tzinfo=timezone.utc) for hour in (2, 6, 10, 12))
        with TemporaryDirectory() as folder, patch("zuege.FOLDER", Path(folder)):
            file = Path(folder) / "2026-12-27.json"
            self.assertEqual([is_due(DAY, night), is_due(DAY, morning)], [False, True])
            file.write_text(json.dumps({"updated": "2026-12-28T04:41:00Z"}))
            self.assertEqual([is_due(DAY, morning), is_due(DAY, noon)], [False, True])
            file.write_text(json.dumps({"updated": "2026-12-28T10:41:00Z"}))
            self.assertFalse(is_due(DAY, later))


def table(rows: list[tuple]) -> bytes:
    import io

    import pyarrow as pa
    import pyarrow.parquet as pq

    columns = {
        "timestamp": [at(19)] * len(rows),
        "api_name": [row[0] for row in rows],
        "url": ["https://apis.deutschebahn.com/db-api-marketplace/apis/timetables/v1/" + row[1] for row in rows],
        "status_code": [row[2] for row in rows],
        "response_data": [row[3] for row in rows],
    }
    buffer = io.BytesIO()
    pq.write_table(pa.table(columns), buffer)
    return buffer.getvalue()


if __name__ == "__main__":
    unittest.main()
