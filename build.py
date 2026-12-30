"""Builds the files of the last days from the raw answers that piebro/deutsche-bahn-data collects."""

import argparse
import io
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from time import sleep

import pyarrow.compute as pc
import pyarrow.parquet as pq

from zuege import (
    LONG_DISTANCE, Change, Event, Stop, FOLDER, german_time, keep_latest, next_day, path, station_name, write,
)

DATASET = "piebro/deutsche-bahn-data"
SITE = "https://huggingface.co"
ATTEMPTS = 5
DAYS_BACK = 5
DAYS_KEPT = 400
# The source asks around 3 UTC, when nearly all trains of the day before have arrived.
FIRST_HOUR = time(4, tzinfo=timezone.utc)
# From then on the trains of the night have arrived and the source has asked again.
FINAL_HOUR = time(10, tzinfo=timezone.utc)
IS_LONG_DISTANCE = re.compile(' c="(?:' + "|".join(sorted(LONG_DISTANCE)) + ')"')


def load(url: str) -> bytes:
    """Waits when the site is busy, as long as it asks for."""
    request = urllib.request.Request(url, headers={"User-Agent": "fernzuege-je-tag"})
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == ATTEMPTS:
                raise
            asked = error.headers.get("Retry-After", "")
            sleep(min(int(asked) if asked.isdigit() else 20 * attempt, 300))
    raise AssertionError


def raw_files(day: date) -> list[str]:
    folder = f"raw_data/year={day.year}/month={day.month}/day={day.day}"
    try:
        entries = json.loads(load(f"{SITE}/api/datasets/{DATASET}/tree/main/{folder}"))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return []
        raise
    return [entry["path"] for entry in entries if entry["path"].endswith(".parquet")]


def answers(file: bytes, api: str):
    """Yields when a station was asked, its number and the answer."""
    table = pq.read_table(io.BytesIO(file), columns=["timestamp", "api_name", "url", "response_data", "status_code"])
    table = table.filter(pc.and_(pc.equal(table["api_name"], api), pc.equal(table["status_code"], "200")))
    for requested, url, text in zip(*(table[name].to_pylist() for name in ("timestamp", "url", "response_data"))):
        if text:
            yield german_time(requested), url.split(f"{api}/")[1].split("/")[0], text


def german_minute(text: str | None) -> datetime | None:
    return datetime.strptime(text, "%y%m%d%H%M") if text else None


def read_stops(file: bytes) -> dict[str, tuple[str, Stop]]:
    stops = {}
    for _, station, text in answers(file, "timetables/v1/plan"):
        if not IS_LONG_DISTANCE.search(text):
            continue
        timetable = ElementTree.fromstring(text)
        for entry in timetable.iter("s"):
            label = entry.find("tl")
            if label is None or label.get("c") not in LONG_DISTANCE:
                continue
            arrival, departure = (
                german_minute(event.get("pt")) if (event := entry.find(tag)) is not None else None for tag in ("ar", "dp")
            )
            if arrival or departure:
                train = f"{label.get('c')} {label.get('n')}"
                stops[entry.get("id")] = (station, Stop(station_name(timetable.get("station")), train, arrival, departure))
    return stops


def read_changes(file: bytes, stations: set[str], stops: dict[str, Stop]) -> dict[str, Change]:
    def event(entry: ElementTree.Element, tag: str) -> Event | None:
        found = entry.find(tag)
        return None if found is None else Event(german_minute(found.get("ct")), found.get("cs") == "c")

    changes = {}
    for seen, station, text in answers(file, "timetables/v1/fchg"):
        if station not in stations:
            continue
        for entry in ElementTree.fromstring(text).iter("s"):
            if entry.get("id") in stops:
                keep_latest(changes, entry.get("id"), Change(seen, event(entry, "ar"), event(entry, "dp")))
    return changes


def build(day: date, now: datetime) -> str:
    # The trains of the night arrive on the next day.
    names = raw_files(day) + raw_files(next_day(day))
    if not names:
        raise RuntimeError(f"The source has nothing on {day}")
    with ThreadPoolExecutor(2) as pool:
        files = list(pool.map(lambda name: load(f"{SITE}/datasets/{DATASET}/resolve/main/{name}"), names))
    found = {}
    for file in files:
        found |= read_stops(file)
    stops = {identifier: stop for identifier, (_, stop) in found.items()}
    stations = {station for station, _ in found.values()}
    changes: dict[str, Change] = {}
    for file in files:
        for identifier, change in read_changes(file, stations, stops).items():
            keep_latest(changes, identifier, change)
    return write(day, stops, changes, now)


def first_time(day: date) -> datetime:
    return datetime.combine(next_day(day), FIRST_HOUR)


def final_time(day: date) -> datetime:
    return datetime.combine(next_day(day), FINAL_HOUR)


def is_due(day: date, now: datetime) -> bool:
    """Until there is a file, and once more when it can be final."""
    if not path(day).exists():
        return first_time(day) <= now
    updated = datetime.fromisoformat(json.loads(path(day).read_text(encoding="utf-8"))["updated"])
    return updated < final_time(day) <= now


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("days", nargs="*", type=date.fromisoformat, help="default: the last days that are due")
    arguments = parser.parse_args()
    now = datetime.now(timezone.utc)
    recent = [now.date() - timedelta(days=back) for back in range(DAYS_BACK, 0, -1)]
    problems = 0
    for day in arguments.days or [day for day in recent if is_due(day, now)]:
        try:
            print(build(day, now), flush=True)
        except (OSError, RuntimeError, ElementTree.ParseError) as error:
            problems += 1
            print(f"{day}: {error}", file=sys.stderr, flush=True)
    for file in FOLDER.glob("*.json"):
        if date.fromisoformat(file.stem) < now.date() - timedelta(days=DAYS_KEPT):
            file.unlink()
    # GitHub sends a mail about a failed run. The source may be late in the morning, and older gaps do not count.
    yesterday = recent[-1]
    return 1 if problems and now >= final_time(yesterday) and not path(yesterday).exists() else 0


if __name__ == "__main__":
    sys.exit(main())
