"""Builds the files of a past month from the monthly tables of piebro/deutsche-bahn-data. Only needed once."""

import argparse
import tempfile
from calendar import monthrange
from datetime import date, datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from build import DATASET, SITE, load
from zuege import LONG_DISTANCE, Change, Event, Stop, german_time, keep_latest, station_name, write

PLAN = ["id", "xml_station_name", "train_type", "train_number", "arrival_planned_time", "departure_planned_time"]
CHANGES = [
    "id", "snapshot_timestamp", "arrival_change_time", "arrival_change_status", "departure_change_time",
    "departure_change_status",
]


def rows(kind: str, month: str, columns: list[str], column: str, values: set[str]):
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "table.parquet"
        file.write_bytes(load(f"{SITE}/datasets/{DATASET}/resolve/main/monthly_processed_data_{kind}/data-{month}.parquet"))
        accepted = pa.array(sorted(values))
        for batch in pq.ParquetFile(file).iter_batches(columns=columns):
            yield from batch.filter(pc.is_in(batch.column(column), accepted)).to_pylist()


def minute(time: datetime | None) -> datetime | None:
    return time and time.replace(tzinfo=None)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("month", help="for example 2026-11")
    parser.add_argument("--first", type=int, default=1, help="first day")
    arguments = parser.parse_args()
    stops = {
        row["id"]: Stop(
            station_name(row["xml_station_name"]), f"{row['train_type']} {row['train_number']}",
            minute(row["arrival_planned_time"]), minute(row["departure_planned_time"]),
        )
        for row in rows("plan", arguments.month, PLAN, "train_type", LONG_DISTANCE)
        if row["arrival_planned_time"] or row["departure_planned_time"]
    }
    changes: dict[str, Change] = {}
    for row in rows("change", arguments.month, CHANGES, "id", set(stops)):
        arrival, departure = (
            Event(minute(row[f"{name}_change_time"]), row[f"{name}_change_status"] == "c") for name in ("arrival", "departure")
        )
        keep_latest(changes, row["id"], Change(german_time(minute(row["snapshot_timestamp"])), arrival, departure))
    year, month = map(int, arguments.month.split("-"))
    for number in range(arguments.first, monthrange(year, month)[1] + 1):
        try:
            print(write(date(year, month, number), stops, changes, datetime.now(timezone.utc)), flush=True)
        except RuntimeError as error:
            print(error, flush=True)


if __name__ == "__main__":
    main()
