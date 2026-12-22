"""The logbook on its own: counting, records, new types, days, the file.

These tests use the Logbook class directly, with a real SQLite file in a
temporary directory and no Home Assistant.
"""
from __future__ import annotations

import csv
import json
import os
import sqlite3
from datetime import datetime, timedelta

import pytest

from custom_components.adsb_aircraft_tracker.aircraft_logbook import (
    Logbook,
    position_is_derived,
)

DAY1 = datetime(2026, 6, 1, 10, 30)


def plane(hex_code: str = "a00001", **fields) -> dict:
    """An aircraft the way the coordinator hands it to the logbook."""
    return {
        "hex": hex_code,
        "flight": "TEST1",
        "tail": "N1",
        "aircraft_type": "B738",
        "latitude": 1.0,
        "longitude": 1.0,
        "distance_mi": 10.0,
        "altitude_ft": 30000,
        "on_ground": False,
        "position_derived": False,
        "alert_category": None,
        **fields,
    }


def track(book: Logbook, when: datetime, hex_code: str = "a00001", **fields) -> None:
    """Two polls ten seconds apart with the aircraft moved a little, which
    is what it takes for a position to count towards the furthest record."""
    book.observe([plane(hex_code, **fields)], when)
    book.observe(
        [plane(hex_code, **{"latitude": 1.001, **fields})], when + timedelta(seconds=10)
    )


def rows(path, sql: str) -> list[tuple]:
    db = sqlite3.connect(path)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


@pytest.fixture
def path(tmp_path) -> str:
    return str(tmp_path / "adsb_aircraft_tracker" / "logbook.db")


@pytest.fixture
def logbook(path) -> Logbook:
    book = Logbook(path, retention_days=90, baseline_days=3)
    book.load(DAY1)
    return book


def flush(book: Logbook) -> None:
    book.write(book.snapshot())


# -- counting ---------------------------------------------------------------
def test_not_ready_before_load(path):
    book = Logbook(path, retention_days=90, baseline_days=3)
    assert book.observe([plane()], DAY1) == []
    assert book.unique_today == 0


def test_unique_aircraft_and_hours(logbook):
    logbook.observe([plane("a00001"), plane("A00002"), plane("")], DAY1)
    logbook.observe([plane("a00001")], DAY1 + timedelta(hours=1))

    assert logbook.unique_today == 2  # same hex twice, blank hex skipped
    assert "a00002" in logbook.today  # hex codes are stored in lower case
    per_hour = logbook.unique_per_hour()
    assert per_hour[10] == 2
    assert per_hour[11] == 1
    assert sum(per_hour) == 3


def test_sighting_keeps_closest_and_lowest(logbook):
    logbook.observe([plane(distance_mi=10.0, altitude_ft=30000)], DAY1)
    logbook.observe([plane(distance_mi=4.0, altitude_ft=31000)], DAY1)
    logbook.observe([plane(distance_mi=6.0, altitude_ft=12000)], DAY1)

    sighting = logbook.today["a00001"]
    assert sighting.min_distance_mi == 4.0
    assert sighting.min_altitude_ft == 12000
    assert sighting.first_seen == sighting.last_seen == int(DAY1.timestamp())


def test_unknown_tail_does_not_replace_a_known_one(logbook):
    logbook.observe([plane(tail="N1")], DAY1)
    logbook.observe([plane(tail="Unknown", flight=None, aircraft_type=None)], DAY1)

    sighting = logbook.today["a00001"]
    assert sighting.registration == "N1"
    assert sighting.callsign == "TEST1"
    assert sighting.type_code == "B738"


# -- records ----------------------------------------------------------------
def test_furthest_record(logbook):
    track(logbook, DAY1, "a00001", distance_mi=50.0)
    track(logbook, DAY1, "a00002", distance_mi=120.0, tail="N2")
    track(logbook, DAY1, "a00003", distance_mi=80.0)

    record = logbook.records["furthest"]
    assert record.value == 120.0
    assert record.hex == "a00002"
    assert record.registration == "N2"


def test_furthest_record_ignores_adsbfi_polls(logbook):
    """The record is the reach of the user's own receiver."""
    track(logbook, DAY1, "a00001", distance_mi=50.0)
    for step in (20, 30):
        logbook.observe(
            [plane("a00002", distance_mi=200.0, latitude=1.0 + step / 10000)],
            DAY1 + timedelta(seconds=step),
            own_receiver=False,
        )
    assert logbook.records["furthest"].value == 50.0
    assert logbook.records["furthest"].hex == "a00001"


def test_adsbfi_polls_are_logged_apart_from_the_furthest_record(logbook):
    when = DAY1
    for lat in (1.0, 1.001):
        new = logbook.observe(
            [plane(distance_mi=1.0, altitude_ft=1500, latitude=lat)],
            when,
            own_receiver=False,
        )
        when += timedelta(seconds=10)
    assert "furthest" not in logbook.records
    assert logbook.records["lowest_overhead"].value == 1500
    assert set(logbook.today) == {"a00001"}
    assert logbook.today["a00001"].min_distance_mi == 1.0
    assert "B738" in logbook.types
    assert new == []  # still inside the baseline days


def test_local_position_after_an_adsbfi_poll_sets_the_record(logbook):
    """Back on the feeder after a fallback: its positions count again."""
    logbook.observe([plane(distance_mi=60.0)], DAY1, own_receiver=False)
    logbook.observe(
        [plane(distance_mi=60.5, latitude=1.001)], DAY1 + timedelta(seconds=10)
    )
    assert logbook.records["furthest"].value == 60.5


def test_furthest_record_goes_by_each_aircraft_position_source(logbook):
    """A merged poll mixes the receiver's aircraft with adsb.fi's: only
    positions from the receiver can set the record."""
    when = DAY1
    for lat in (1.0, 1.001):
        logbook.observe(
            [
                plane("a00001", distance_mi=50.0, latitude=lat,
                      source="local", position_source="local"),
                # Only adsb.fi has it
                plane("a00002", distance_mi=200.0, latitude=lat,
                      source="adsbfi", position_source="adsbfi"),
                # The receiver hears it, but the position is adsb.fi's
                plane("a00003", distance_mi=150.0, latitude=lat,
                      source="local+adsbfi", position_source="adsbfi"),
                # The receiver's position, callsign filled from adsb.fi
                plane("a00004", distance_mi=70.0, latitude=lat,
                      source="local+adsbfi", position_source="local"),
            ],
            when,
        )
        when += timedelta(seconds=10)
    assert logbook.records["furthest"].value == 70.0
    assert logbook.records["furthest"].hex == "a00004"
    # Everything else is logged for all four
    assert set(logbook.today) == {"a00001", "a00002", "a00003", "a00004"}


def test_coordinator_leaves_the_source_to_each_aircraft():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from custom_components.adsb_aircraft_tracker.coordinator import (
        ADSBDataUpdateCoordinator,
    )

    book = MagicMock()
    book.observe.return_value = []
    coordinator = SimpleNamespace(logbook=book, active_source="merged", new_types=None)
    aircraft = [plane(position_source="adsbfi")]
    ADSBDataUpdateCoordinator._log(coordinator, aircraft)
    assert book.observe.call_args.args[0] is aircraft
    assert book.observe.call_args.kwargs == {}
    assert coordinator.new_types == []


def test_furthest_record_ignores_mlat_and_missing_positions(logbook):
    track(logbook, DAY1, "a00001", distance_mi=50.0)
    track(logbook, DAY1, "a00002", distance_mi=300.0, position_derived=True)
    track(logbook, DAY1, "a00003", distance_mi=200.0, latitude=None)

    assert logbook.records["furthest"].value == 50.0
    assert logbook.today["a00002"].derived_position is True


def test_furthest_record_needs_a_second_position(logbook):
    """One wrongly decoded position must not become a permanent record."""
    track(logbook, DAY1, "a00001", distance_mi=50.0)
    later = DAY1 + timedelta(minutes=1)

    # Seen once only
    logbook.observe([plane("a00002", distance_mi=900.0)], later)
    assert logbook.records["furthest"].value == 50.0

    # The feeder repeats the same position until a new one arrives
    logbook.observe([plane("a00002", distance_mi=900.0)], later + timedelta(seconds=10))
    logbook.observe([plane("a00002", distance_mi=900.0)], later + timedelta(seconds=20))
    assert logbook.records["furthest"].value == 50.0

    # It then turns up where it really is: a jump no aircraft can make
    logbook.observe(
        [plane("a00002", distance_mi=40.0, latitude=9.0)], later + timedelta(seconds=30)
    )
    assert logbook.records["furthest"].value == 50.0
    assert logbook.records["furthest"].hex == "a00001"


def test_furthest_record_is_not_confirmed_by_an_old_position(logbook):
    logbook.observe([plane(distance_mi=70.0)], DAY1)
    # Gone for a poll, so the earlier position is forgotten
    logbook.observe([], DAY1 + timedelta(seconds=10))
    logbook.observe([plane(distance_mi=70.0, latitude=1.001)], DAY1 + timedelta(seconds=20))
    assert "furthest" not in logbook.records

    logbook.observe([plane(distance_mi=70.5, latitude=1.002)], DAY1 + timedelta(seconds=30))
    assert logbook.records["furthest"].value == 70.5


def test_lowest_overhead_record(logbook):
    logbook.observe([plane("a00001", distance_mi=1.0, altitude_ft=4000)], DAY1)
    logbook.observe([plane("a00002", distance_mi=1.5, altitude_ft=2500)], DAY1)
    # Lower, but not overhead (more than 2 miles away)
    logbook.observe([plane("a00003", distance_mi=5.0, altitude_ft=500)], DAY1)

    record = logbook.records["lowest_overhead"]
    assert record.value == 2500
    assert record.hex == "a00002"


@pytest.mark.parametrize(
    "fields",
    [
        {"altitude_ft": 0},
        {"altitude_ft": -25},
        {"altitude_ft": 0, "on_ground": True},
        {"altitude_ft": 800, "on_ground": True},
        {"altitude_ft": None},
    ],
)
def test_lowest_overhead_ignores_ground_and_non_positive_altitude(logbook, fields):
    """Such a reading would otherwise stay the record for ever."""
    logbook.observe([plane("a00001", distance_mi=0.5, **fields)], DAY1)

    assert "lowest_overhead" not in logbook.records
    assert logbook.today["a00001"].min_altitude_ft is None


# -- new types --------------------------------------------------------------
def test_new_types_are_not_announced_during_the_baseline(logbook):
    assert logbook.observe([plane(aircraft_type="B738")], DAY1) == []
    assert logbook.observe(
        [plane("a00002", aircraft_type="A320")], DAY1 + timedelta(days=2)
    ) == []

    assert set(logbook.types) == {"B738", "A320"}
    assert logbook.baseline_over is False
    assert logbook.new_types_today() == []


def test_new_types_are_announced_once_after_the_baseline(logbook):
    logbook.observe([plane(aircraft_type="B738")], DAY1)
    later = DAY1 + timedelta(days=3)

    announced = logbook.observe(
        [plane("a00001"), plane("a00002", aircraft_type="C17", tail="00-0001")], later
    )

    assert logbook.baseline_over is True
    assert [t.type_code for t in announced] == ["C17"]
    assert announced[0].hex == "a00002"
    assert announced[0].registration == "00-0001"
    assert [t.type_code for t in logbook.new_types_today()] == ["C17"]
    # The same type again, even on another airframe, is not new
    assert logbook.observe([plane("a00003", aircraft_type="C17")], later) == []


def test_aircraft_without_a_type_is_not_a_new_type(logbook):
    later = DAY1 + timedelta(days=5)
    assert logbook.observe([plane(aircraft_type=None)], later) == []
    assert logbook.types == {}


def test_latest_types_newest_first(logbook):
    for minute, type_code in enumerate(["B738", "A320", "C172"]):
        logbook.observe(
            [plane(f"a0000{minute}", aircraft_type=type_code)],
            DAY1 + timedelta(minutes=minute),
        )
    assert [t.type_code for t in logbook.latest_types(2)] == ["C172", "A320"]


# -- days -------------------------------------------------------------------
def test_day_rollover(logbook, path):
    logbook.observe([plane("a00001"), plane("a00002")], DAY1)
    day2 = DAY1 + timedelta(days=1)
    logbook.observe([plane("a00002"), plane("a00003"), plane("a00004")], day2)

    assert logbook.unique_today == 3
    assert logbook.unique_on(DAY1.date()) == 2
    assert logbook.unique_last_7_days() == 4
    assert logbook.busiest_day() == (day2.date().isoformat(), 3)

    flush(logbook)
    assert rows(path, "SELECT day, COUNT(*) FROM sightings GROUP BY day") == [
        ("2026-06-01", 2),
        ("2026-06-02", 3),
    ]


def test_busiest_day_is_none_before_anything_is_seen(logbook):
    assert logbook.busiest_day() is None


def test_old_days_are_pruned_but_types_and_records_stay(path):
    book = Logbook(path, retention_days=2, baseline_days=3)
    book.load(DAY1)
    track(book, DAY1)
    flush(book)

    later = DAY1 + timedelta(days=3)
    book = Logbook(path, retention_days=2, baseline_days=3)
    book.load(later)

    assert rows(path, "SELECT COUNT(*) FROM sightings") == [(0,)]
    assert book.unique_on(DAY1.date()) is None
    assert set(book.types) == {"B738"}
    assert book.records["furthest"].value == 10.0


def test_days_within_retention_are_kept(path):
    book = Logbook(path, retention_days=2, baseline_days=3)
    book.load(DAY1)
    book.observe([plane("a00001")], DAY1)
    flush(book)

    book = Logbook(path, retention_days=2, baseline_days=3)
    book.load(DAY1 + timedelta(days=2))

    assert book.unique_on(DAY1.date()) == 1
    assert book.unique_last_7_days() == 1


# -- the file ---------------------------------------------------------------
def test_nothing_is_written_before_a_flush(logbook, path):
    logbook.observe([plane()], DAY1)
    assert rows(path, "SELECT COUNT(*) FROM sightings") == [(0,)]


def test_reload_from_disk(logbook, path):
    logbook.observe(
        [plane("a00001", distance_mi=1.0, altitude_ft=2000, alert_category="police")],
        DAY1,
    )
    track(logbook, DAY1, "a00002", distance_mi=90.0, aircraft_type="A320")
    flush(logbook)

    book = Logbook(path, retention_days=90, baseline_days=3)
    book.load(DAY1 + timedelta(hours=2))

    assert book.unique_today == 2
    assert book.today["a00001"] == logbook.today["a00001"]
    assert book.today["a00001"].category == "police"
    assert set(book.types) == {"B738", "A320"}
    assert book.records["furthest"].value == 90.0
    assert book.records["lowest_overhead"].value == 2000
    assert book.start_day == DAY1.date()


def test_the_start_day_survives_a_restart(logbook, path):
    """The baseline counts from the first day ever, not from the last restart."""
    book = Logbook(path, retention_days=90, baseline_days=3)
    book.load(DAY1 + timedelta(days=4))

    assert book.start_day == DAY1.date()
    assert book.baseline_over is True


def test_a_second_flush_updates_the_same_row(logbook, path):
    logbook.observe([plane(distance_mi=10.0)], DAY1)
    flush(logbook)
    logbook.observe([plane(distance_mi=3.0)], DAY1 + timedelta(minutes=5))
    flush(logbook)

    assert rows(path, "SELECT hex, min_distance_mi FROM sightings") == [("a00001", 3.0)]


def test_an_empty_snapshot_writes_nothing(logbook, path):
    logbook.observe([plane()], DAY1)
    flush(logbook)
    snap = logbook.snapshot()

    assert snap["sightings"] == [] and snap["types"] == [] and snap["records"] == []
    logbook.write(snap)  # must not raise or touch the file


def test_failed_write_is_kept_for_the_next_flush(logbook, path):
    track(logbook, DAY1, "a00001")
    logbook.observe([plane("a00002", aircraft_type="A320")], DAY1)
    snap = logbook.snapshot()
    # The write failed ("database is locked"): the coordinator hands it back
    logbook.requeue(snap)

    flush(logbook)

    assert rows(path, "SELECT COUNT(*) FROM sightings") == [(2,)]
    assert rows(path, "SELECT COUNT(*) FROM types") == [(2,)]
    assert rows(path, "SELECT name FROM records") == [("furthest",)]


def test_failed_write_across_midnight_keeps_the_old_day(logbook, path):
    logbook.observe([plane("a00001")], DAY1)
    snap = logbook.snapshot()
    # Midnight passes while the write is failing
    logbook.observe([plane("a00002")], DAY1 + timedelta(days=1))
    logbook.requeue(snap)

    flush(logbook)

    assert rows(path, "SELECT day, hex FROM sightings ORDER BY day") == [
        ("2026-06-01", "a00001"),
        ("2026-06-02", "a00002"),
    ]


# -- most common types ------------------------------------------------------
def test_top_types_most_common_first(logbook):
    logbook.observe(
        [
            plane("a1", aircraft_type="A320"),
            plane("a2", aircraft_type="B738"),
            plane("a3", aircraft_type="B738"),
            plane("a4", aircraft_type=None),
            plane("a5", aircraft_type="C172"),
        ],
        DAY1,
    )

    # Ties in alphabetical order; aircraft without a type are left out
    assert logbook.top_types() == [("B738", 2), ("A320", 1), ("C172", 1)]
    assert logbook.top_types(limit=1) == [("B738", 2)]


# -- export -----------------------------------------------------------------
def two_days(book: Logbook) -> None:
    """One aircraft on day one, another on day two, flushed."""
    track(book, DAY1, "a00001", distance_mi=50.0)
    track(book, DAY1 + timedelta(days=1), "a00002", aircraft_type="A320", tail="N2")
    flush(book)


def test_export_json(logbook, tmp_path):
    two_days(logbook)

    result = logbook.export(str(tmp_path / "out"), "book", "json", None, None)

    assert result["rows"] == {"sightings": 2, "types": 2, "records": 1}
    assert result["files"] == [str(tmp_path / "out" / "book.json")]
    with open(result["files"][0], encoding="utf-8") as exported:
        data = json.load(exported)
    assert data["logging_since"] == "2026-06-01"
    first = data["sightings"][0]
    assert (first["day"], first["hex"], first["aircraft_type"]) == (
        "2026-06-01", "a00001", "B738",
    )
    assert first["hours"] == [10]
    assert first["first_seen"] == DAY1.isoformat()
    assert first["min_distance_mi"] == 50.0
    assert [t["aircraft_type"] for t in data["types"]] == ["B738", "A320"]
    assert data["records"][0]["record"] == "furthest"
    assert data["records"][0]["unit"] == "mi"


def test_export_csv(logbook, tmp_path):
    two_days(logbook)

    result = logbook.export(str(tmp_path), "book", "csv", None, None)

    assert [os.path.basename(f) for f in result["files"]] == [
        "book_sightings.csv", "book_types.csv", "book_records.csv",
    ]
    with open(result["files"][0], encoding="utf-8", newline="") as exported:
        sightings = list(csv.DictReader(exported))
    assert [row["hex"] for row in sightings] == ["a00001", "a00002"]
    assert sightings[0]["hours"] == "10"
    assert sightings[1]["registration"] == "N2"


def test_export_only_the_last_days(logbook, tmp_path):
    two_days(logbook)

    result = logbook.export(
        str(tmp_path), "book", "json", (DAY1 + timedelta(days=1)).date(), None
    )

    # The per-day rows are limited; types and records are whole
    assert result["rows"] == {"sightings": 1, "types": 2, "records": 1}


def test_export_of_an_empty_logbook(logbook, tmp_path):
    result = logbook.export(str(tmp_path), "book", "csv", None, None)

    assert result["rows"] == {"sightings": 0, "types": 0, "records": 0}
    assert all(os.path.getsize(f) == 0 for f in result["files"])


# -- clear ------------------------------------------------------------------
def clear(book: Logbook, everything: bool, today) -> dict:
    removed = book.clear_file(everything, today)
    book.clear_memory(everything, today)
    return removed


def test_clear_keeps_types_and_records(logbook, path):
    two_days(logbook)
    today = (DAY1 + timedelta(days=1)).date()

    removed = clear(logbook, False, today)

    assert removed == {"sightings": 2, "types": 0, "records": 0}
    assert rows(path, "SELECT COUNT(*) FROM sightings") == [(0,)]
    assert logbook.unique_today == 0
    assert logbook.unique_last_7_days() == 0
    assert logbook.busiest_day() is None
    assert sorted(logbook.types) == ["A320", "B738"]
    assert "furthest" in logbook.records
    assert rows(path, "SELECT COUNT(*) FROM types") == [(2,)]
    assert rows(path, "SELECT COUNT(*) FROM records") == [(1,)]
    assert logbook.start_day == DAY1.date()

    # A type that is already known is not announced again
    assert logbook.observe([plane("a00009")], DAY1 + timedelta(days=5)) == []


def test_clear_keeps_a_type_that_was_not_written_yet(logbook, path):
    logbook.observe([plane()], DAY1)

    clear(logbook, False, DAY1.date())
    flush(logbook)

    assert rows(path, "SELECT type_code FROM types") == [("B738",)]
    assert rows(path, "SELECT COUNT(*) FROM sightings") == [(0,)]


def test_clear_everything_starts_over(logbook, path):
    two_days(logbook)
    today = (DAY1 + timedelta(days=5)).date()

    removed = clear(logbook, True, today)

    assert removed == {"sightings": 2, "types": 2, "records": 1}
    assert logbook.types == {}
    assert logbook.records == {}
    for table in ("sightings", "types", "records"):
        assert rows(path, f"SELECT COUNT(*) FROM {table}") == [(0,)]
    # The baseline days start again, also after a restart
    assert logbook.start_day == today
    assert not logbook.baseline_over
    assert rows(path, "SELECT value FROM meta WHERE key = 'start_day'") == [
        (today.isoformat(),)
    ]
    assert logbook.observe([plane()], DAY1 + timedelta(days=5)) == []


# -- position source --------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "derived"),
    [
        ({}, False),
        ({"type": "adsb_icao"}, False),
        ({"type": "adsr_icao"}, False),
        ({"type": "mlat"}, True),
        ({"type": "tisb_icao"}, True),
        ({"type": "mode_s"}, True),
        ({"type": "adsb_icao", "mlat": ["lat", "lon"]}, True),
        ({"tisb": ["lat", "lon"]}, True),
        # Only the speed came from MLAT; the position is the aircraft's own
        ({"type": "adsb_icao", "mlat": ["gs"], "tisb": []}, False),
    ],
)
def test_position_is_derived(raw, derived):
    assert position_is_derived(raw) is derived


# -- UAT (978 MHz) ----------------------------------------------------------
def test_uat_aircraft_are_counted_and_kept(logbook, path):
    logbook.observe([plane("a00001"), plane("a00002", uat=True)], DAY1)
    # Heard on 1090 later the same day: it still counts as heard on UAT
    logbook.observe([plane("a00002", uat=False)], DAY1 + timedelta(minutes=5))

    assert logbook.unique_today == 2
    assert logbook.uat_today == 1

    flush(logbook)
    assert rows(path, "SELECT hex, uat FROM sightings ORDER BY hex") == [
        ("a00001", 0), ("a00002", 1),
    ]
    again = Logbook(path, retention_days=90, baseline_days=3)
    again.load(DAY1 + timedelta(hours=1))
    assert again.uat_today == 1
    assert again.today["a00002"].uat is True


def test_file_from_before_the_uat_column_is_upgraded(path):
    os.makedirs(os.path.dirname(path))
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO meta VALUES ('schema_version', '1');
        INSERT INTO meta VALUES ('start_day', '2026-05-20');
        CREATE TABLE sightings (
            day TEXT NOT NULL, hex TEXT NOT NULL, first_seen INTEGER NOT NULL,
            last_seen INTEGER NOT NULL, hours INTEGER NOT NULL, callsign TEXT,
            registration TEXT, type_code TEXT, min_distance_mi REAL,
            min_altitude_ft INTEGER, category TEXT,
            derived_position INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, hex)
        );
        INSERT INTO sightings VALUES
            ('2026-06-01', 'a00009', 1, 2, 1024, 'OLD1', 'N9', 'C172', 5.0, 900, NULL, 0);
    """)
    db.commit()
    db.close()

    book = Logbook(path, retention_days=90, baseline_days=3)
    book.load(DAY1)
    assert book.ready
    assert book.start_day.isoformat() == "2026-05-20"
    assert book.today["a00009"].callsign == "OLD1"
    assert book.today["a00009"].uat is False
    assert rows(path, "SELECT value FROM meta WHERE key='schema_version'") == [("2",)]

    book.observe([plane("a00009", uat=True)], DAY1)
    flush(book)
    assert rows(path, "SELECT callsign, uat FROM sightings") == [("TEST1", 1)]
    # Loading again doesn't try to add the column twice
    Logbook(path, retention_days=90, baseline_days=3).load(DAY1)


def test_export_has_the_uat_flag(logbook, tmp_path):
    logbook.observe([plane("a00002", uat=True)], DAY1)
    flush(logbook)
    result = logbook.export(str(tmp_path / "out"), "book", "json", None, None)
    with open(result["files"][0], encoding="utf-8") as handle:
        assert json.load(handle)["sightings"][0]["uat"] is True
