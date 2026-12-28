"""Turns planned stops and their changes into one small file per day."""

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

GERMANY = ZoneInfo("Europe/Berlin")
FOLDER = Path(__file__).parent / "v1"
LONG_DISTANCE = {"ICE", "IC", "EC", "ECE", "RJ", "RJX", "NJ", "EN", "TGV", "EST", "FLX"}
ARRIVAL_CANCELLED, DEPARTURE_CANCELLED = 1, 2


@dataclass(frozen=True)
class Stop:
    """A planned stop. All times are German time without an offset."""

    station: str
    train: str
    arrival: datetime | None
    departure: datetime | None

    @property
    def time(self) -> datetime:
        return self.departure or self.arrival


@dataclass(frozen=True)
class Event:
    time: datetime | None
    is_cancelled: bool


@dataclass(frozen=True)
class Change:
    """What the DB last said about a stop, and when it was asked."""

    seen: datetime
    arrival: Event | None
    departure: Event | None


def german_time(requested: datetime) -> datetime:
    """The requests are stamped in UTC, everything inside the answers is German time."""
    return requested.replace(tzinfo=timezone.utc).astimezone(GERMANY).replace(tzinfo=None)


def keep_latest(changes: dict[str, Change], stop: str, change: Change) -> None:
    if stop not in changes or changes[stop].seen < change.seen:
        changes[stop] = change


def delay(planned: datetime | None, event: Event | None) -> int | None:
    """Minutes, or `None` when the DB said nothing. Silence never means that a train was on time."""
    if planned is None or event is None or event.is_cancelled or event.time is None:
        return None
    return round((event.time.replace(tzinfo=GERMANY).timestamp() - planned.replace(tzinfo=GERMANY).timestamp()) / 60)


def forecast_time(change: Change | None) -> datetime | None:
    """When the DB was asked, if the train had not reached the stop by then. `None` for a result."""
    event = change and (change.arrival or change.departure)
    if not event or event.is_cancelled or event.time is None or change.seen >= event.time:
        return None
    return change.seen


def content(day: date, stops: dict[str, Stop], changes: dict[str, Change], updated: datetime) -> dict:
    """All trains that leave a German station on that day, from that day on until their last stop."""
    midnight = datetime.combine(day, datetime.min.time())
    trips = defaultdict(list)
    for identifier, stop in stops.items():
        trip, number = identifier.rsplit("-", 1)
        if stop.time >= midnight:
            trips[trip].append((int(number), identifier, stop))
    trips = [
        sorted(trip, key=lambda entry: entry[0]) for trip in trips.values()
        if any(stop.departure and stop.departure.date() == day for _, _, stop in trip)
    ]
    trips.sort(key=lambda trip: (trip[0][2].train, trip[0][2].time))
    stations = sorted({stop.station for trip in trips for _, _, stop in trip})
    index = {name: position for position, name in enumerate(stations)}

    def minute(time: datetime | None) -> int | None:
        return None if time is None else int((time - midnight).total_seconds() // 60)

    trains = []
    for trip in trips:
        train = {"name": trip[0][2].train}
        columns = defaultdict(list)
        for _, identifier, stop in trip:
            change = changes.get(identifier)
            arrival, departure = (change.arrival, change.departure) if change else (None, None)
            columns["stops"].append(index[stop.station])
            columns["arrival"].append(minute(stop.arrival))
            columns["arrivalDelay"].append(delay(stop.arrival, arrival))
            columns["departure"].append(minute(stop.departure))
            columns["departureDelay"].append(delay(stop.departure, departure))
            columns["forecastFrom"].append(minute(forecast_time(change)))
            columns["cancelled"].append(
                (ARRIVAL_CANCELLED if stop.arrival and arrival and arrival.is_cancelled else 0)
                | (DEPARTURE_CANCELLED if stop.departure and departure and departure.is_cancelled else 0)
            )
        trains.append(train | columns)
    return {
        "day": day.isoformat(),
        "updated": updated.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stations": stations,
        "trains": trains,
    }


def path(day: date) -> Path:
    return FOLDER / f"{day.isoformat()}.json"


def write(day: date, stops: dict[str, Stop], changes: dict[str, Change], updated: datetime) -> str:
    result = content(day, stops, changes, updated)
    if not result["trains"]:
        raise RuntimeError(f"No trains on {day}")
    FOLDER.mkdir(exist_ok=True)
    path(day).write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    arrivals = [
        "cancelled" if cancelled & ARRIVAL_CANCELLED else "unknown" if late is None else "forecast" if asked is not None else "result"
        for train in result["trains"]
        for planned, late, asked, cancelled in zip(*(train[key] for key in ("arrival", "arrivalDelay", "forecastFrom", "cancelled")))
        if planned is not None
    ]
    shares = ", ".join(f"{name} {100 * count / len(arrivals):.1f} %" for name, count in Counter(arrivals).most_common())
    return f"{day}: {len(result['trains'])} trains, arrivals: {shares}"


def station_name(name: str) -> str:
    """`München Hbf Gl.27-36` is a part of `München Hbf`."""
    return re.sub(r" Gl\.\s?[\d-]+$", "", name)


def next_day(day: date) -> date:
    return day + timedelta(days=1)
