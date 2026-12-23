"""Aircraft logbook: what this receiver has seen, kept in a small SQLite file.

Optional (CONFIGURE → Logbook, off by default). The coordinator hands every
poll's processed aircraft list to Logbook.observe(), which only updates
memory. Logbook.async_flush() writes the changes in the executor, once a
minute and on unload, so the poll itself never touches the disk.

Stored per ICAO hex per local day: first/last seen, callsign, registration,
type code, closest distance, lowest altitude, military/notable category,
whether the position came from MLAT/TIS-B, and the hours it was seen in.
Per type code: when and by which airframe it was first seen. Records:
furthest position (ADS-B positions only, and only once a second position
of the same aircraft confirms it) and lowest aircraft overhead.
No positions or tracks are stored, and nothing about the receiver location.

Units are the integration's storage units: statute miles and feet.

Not named logbook.py: Home Assistant's own Logbook loads a module of that
name from every integration as a platform and expects
async_describe_events() in it.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .geo import distance_and_bearing

_LOGGER = logging.getLogger(__name__)

SCHEMA_VERSION = 2  # 2 added sightings.uat

# "Lowest overhead" only counts aircraft this close (miles, ~3 km)
OVERHEAD_RADIUS_MI = 2.0
# How many of the latest new types the types-seen sensor lists
LATEST_TYPES = 10
# How many of today's most common types the unique-today sensor lists
TOP_TYPES = 5
# Units of the stored record values (statute miles and feet)
RECORD_UNITS = {"furthest": "mi", "lowest_overhead": "ft"}
# A new "furthest" record must be confirmed: the same aircraft, seen again
# within this many seconds, a believable distance from where it was. One
# wrongly decoded position puts an aircraft hundreds of miles away for a
# poll or two (the feeder repeats it until the next position arrives), and
# a record is never replaced by a smaller value.
CONFIRM_MAX_AGE_S = 120
# Fastest believable aircraft, miles per second (about 800 knots)...
CONFIRM_MAX_SPEED_MI_S = 0.26
# ...plus this much slack for rounding and position age
CONFIRM_SLACK_MI = 3.0
# readsb "type" values whose position is not the aircraft's own ADS-B report
_DERIVED_SOURCES = ("mlat", "tisb", "mode_s", "other", "adsc")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sightings (
    day TEXT NOT NULL,
    hex TEXT NOT NULL,
    first_seen INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    hours INTEGER NOT NULL,
    callsign TEXT,
    registration TEXT,
    type_code TEXT,
    min_distance_mi REAL,
    min_altitude_ft INTEGER,
    category TEXT,
    derived_position INTEGER NOT NULL DEFAULT 0,
    uat INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, hex)
);
CREATE INDEX IF NOT EXISTS sightings_hex ON sightings (hex);
CREATE TABLE IF NOT EXISTS types (
    type_code TEXT PRIMARY KEY,
    first_seen INTEGER NOT NULL,
    hex TEXT,
    registration TEXT,
    callsign TEXT,
    announced INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS records (
    name TEXT PRIMARY KEY,
    value REAL NOT NULL,
    ts INTEGER NOT NULL,
    hex TEXT,
    registration TEXT,
    callsign TEXT,
    type_code TEXT
);
"""


def position_is_derived(plane: dict[str, Any]) -> bool:
    """True when readsb/dump1090 say the position is MLAT or TIS-B, not ADS-B.

    Feeders that send neither the "type" field nor the "mlat"/"tisb" lists
    are taken at their word: ADS-B.
    """
    source = plane.get("type") or ""
    if source.startswith(_DERIVED_SOURCES):
        return True
    return "lat" in (plane.get("mlat") or ()) or "lat" in (plane.get("tisb") or ())


def _midnight_ts(now: datetime) -> int:
    """Unix time of the local midnight that started `now`'s day."""
    return int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


@dataclass
class Sighting:
    """One airframe on one local day."""

    hex: str
    first_seen: int
    last_seen: int
    hours: int = 0  # bit n = seen during local hour n
    callsign: str | None = None
    registration: str | None = None
    type_code: str | None = None
    min_distance_mi: float | None = None
    min_altitude_ft: int | None = None
    category: str | None = None
    derived_position: bool = False
    uat: bool = False  # heard on 978 MHz only, at least once that day


@dataclass
class Record:
    """A personal record: the value and the aircraft that set it."""

    value: float
    ts: int
    hex: str | None = None
    registration: str | None = None
    callsign: str | None = None
    type_code: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "hex": self.hex,
            "registration": self.registration,
            "callsign": self.callsign,
            "aircraft_type": self.type_code,
        }


@dataclass
class NewType:
    """A type code seen for the first time."""

    type_code: str
    first_seen: int
    hex: str | None
    registration: str | None
    callsign: str | None
    announced: bool = False


@dataclass
class _Loaded:
    """What async_setup reads from disk."""

    start_day: str | None = None
    today: dict[str, Sighting] = field(default_factory=dict)
    types: dict[str, NewType] = field(default_factory=dict)
    records: dict[str, Record] = field(default_factory=dict)
    day_counts: dict[str, int] = field(default_factory=dict)
    week_hexes: set[str] = field(default_factory=set)


SEARCH_FLAGGED = "flagged"
SEARCH_UAT = "uat"
SEARCH_MAX_ROWS = 100
# Most recent days listed in one airframe's history
HISTORY_DAYS = 10


class Logbook:
    """In-memory view of today plus the SQLite file behind it."""

    def __init__(self, path: str, retention_days: int, baseline_days: int) -> None:
        self.path = path
        self.retention_days = retention_days
        self.baseline_days = baseline_days
        self.start_day: date | None = None
        self.day: date | None = None
        # Unix time of local midnight that started self.day
        self._day_start_ts = 0
        self.today: dict[str, Sighting] = {}
        self.types: dict[str, NewType] = {}
        self.records: dict[str, Record] = {}
        # Unique airframes per earlier day (within retention), for
        # yesterday and the busiest day
        self.day_counts: dict[str, int] = {}
        # Hex codes of the previous six days, for the last-7-days count
        self._week_hexes: set[str] = set()
        self._dirty_hexes: set[str] = set()
        self._dirty_types: set[str] = set()
        self._dirty_records: set[str] = set()
        # Days that ended since the last successful flush (normally none or
        # one); the next flush writes them first, then prunes and reloads
        # the counts
        self._closed_days: list[tuple[str, dict[str, Sighting]]] = []
        # hex -> (time, latitude, longitude) of the last ADS-B position that
        # differed from the one before. Memory only, never written.
        self._last_position: dict[str, tuple[int, float, float]] = {}
        self.ready = False

    # -- setup ------------------------------------------------------------
    def load(self, now: datetime) -> None:
        """Create or open the database and read today's state (executor).

        `now` is Home Assistant's local time; days follow its time zone.
        """
        today = now.date()
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        loaded = _Loaded()
        with self._db() as db:
            db.executescript(_SCHEMA)
            # Files from schema 1 have no uat column
            columns = {row[1] for row in db.execute("PRAGMA table_info(sightings)")}
            if "uat" not in columns:
                db.execute(
                    "ALTER TABLE sightings ADD COLUMN uat INTEGER NOT NULL DEFAULT 0"
                )
            db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            db.execute(
                "INSERT OR IGNORE INTO meta VALUES ('start_day', ?)",
                (today.isoformat(),),
            )
            loaded.start_day = db.execute(
                "SELECT value FROM meta WHERE key = 'start_day'"
            ).fetchone()[0]
            for row in db.execute(
                "SELECT hex, first_seen, last_seen, hours, callsign, registration,"
                " type_code, min_distance_mi, min_altitude_ft, category,"
                " derived_position, uat FROM sightings WHERE day = ?",
                (today.isoformat(),),
            ):
                loaded.today[row[0]] = Sighting(
                    *row[:10], bool(row[10]), bool(row[11])
                )
            for row in db.execute(
                "SELECT type_code, first_seen, hex, registration, callsign,"
                " announced FROM types"
            ):
                loaded.types[row[0]] = NewType(*row[:5], bool(row[5]))
            for row in db.execute(
                "SELECT name, value, ts, hex, registration, callsign, type_code"
                " FROM records"
            ):
                loaded.records[row[0]] = Record(*row[1:])
        self._apply(loaded, today)
        self._day_start_ts = _midnight_ts(now)
        self.reload_history(today)
        self.ready = True

    def _apply(self, loaded: _Loaded, today: date) -> None:
        self.start_day = date.fromisoformat(loaded.start_day) if loaded.start_day else today
        self.day = today
        self.today = loaded.today
        self.types = loaded.types
        self.records = loaded.records

    def reload_history(self, today: date) -> None:
        """Prune old days and recount the earlier days (executor)."""
        cutoff = (today - timedelta(days=self.retention_days)).isoformat()
        week_start = (today - timedelta(days=6)).isoformat()
        with self._db() as db:
            db.execute("DELETE FROM sightings WHERE day < ?", (cutoff,))
            self.day_counts = dict(
                db.execute(
                    "SELECT day, COUNT(*) FROM sightings WHERE day < ? GROUP BY day",
                    (today.isoformat(),),
                ).fetchall()
            )
            self._week_hexes = {
                row[0]
                for row in db.execute(
                    "SELECT DISTINCT hex FROM sightings WHERE day >= ? AND day < ?",
                    (week_start, today.isoformat()),
                )
            }

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """One transaction on a connection that is closed again afterwards.

        sqlite3's own context manager commits or rolls back, but leaves the
        connection open.
        """
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    # -- observing (event loop, memory only) ------------------------------
    @property
    def baseline_over(self) -> bool:
        """New types are only announced after the first few days."""
        if self.start_day is None or self.day is None:
            return False
        return (self.day - self.start_day).days >= self.baseline_days

    def observe(
        self,
        aircraft_list: list[dict[str, Any]],
        now: datetime,
        *,
        own_receiver: bool = True,
    ) -> list[NewType]:
        """Log one poll. Returns the types to announce (new after the baseline).

        The furthest record is the reach of the user's own receiver, so
        only positions from it can set it: an aircraft whose
        "position_source" is not "local" (adsb.fi, in the adsb.fi, fallback
        and merged modes) is skipped for that record, and `own_receiver=False`
        does the same for a whole poll. Everything else is logged the same.
        """
        if not self.ready:
            return []
        today = now.date()
        if today != self.day:
            self._roll_over(today)
            self._day_start_ts = _midnight_ts(now)
        ts = int(now.timestamp())
        hour_bit = 1 << now.hour
        announce: list[NewType] = []
        positions: dict[str, tuple[int, float, float]] = {}
        for aircraft in aircraft_list:
            hex_code = (aircraft.get("hex") or "").lower()
            if not hex_code:
                continue
            sighting = self.today.get(hex_code)
            if sighting is None:
                sighting = self.today[hex_code] = Sighting(hex_code, ts, ts)
            sighting.last_seen = ts
            sighting.hours |= hour_bit
            sighting.callsign = aircraft.get("flight") or sighting.callsign
            tail = aircraft.get("tail")
            if tail and tail != "Unknown":
                sighting.registration = tail
            sighting.type_code = aircraft.get("aircraft_type") or sighting.type_code
            sighting.category = aircraft.get("alert_category") or sighting.category
            derived = bool(aircraft.get("position_derived"))
            sighting.derived_position = sighting.derived_position or derived
            sighting.uat = sighting.uat or bool(aircraft.get("uat"))
            distance = aircraft.get("distance_mi")
            if distance is not None and (
                sighting.min_distance_mi is None or distance < sighting.min_distance_mi
            ):
                sighting.min_distance_mi = distance
            altitude = aircraft.get("altitude_ft")
            # Barometric altitude can read 0 or below near the ground; such a
            # value would stay the "lowest" record for ever
            airborne = (
                not aircraft.get("on_ground")
                and isinstance(altitude, (int, float))
                and altitude > 0
            )
            if airborne and (
                sighting.min_altitude_ft is None or altitude < sighting.min_altitude_ft
            ):
                sighting.min_altitude_ft = int(altitude)
            self._dirty_hexes.add(hex_code)

            new_type = self._note_type(sighting, ts)
            if new_type is not None:
                announce.append(new_type)

            # Records come from the aircraft's own ADS-B position only:
            # MLAT and TIS-B positions are less precise
            lat, lon = aircraft.get("latitude"), aircraft.get("longitude")
            has_position = lat is not None
            if has_position and not derived and distance is not None:
                confirmed = False
                if lon is not None:
                    confirmed, positions[hex_code] = self._confirm_position(
                        hex_code, ts, lat, lon
                    )
                if (
                    confirmed
                    and own_receiver
                    and (aircraft.get("position_source") or "local") == "local"
                ):
                    self._note_record("furthest", distance, ts, sighting, higher=True)
                if airborne and distance <= OVERHEAD_RADIUS_MI:
                    self._note_record(
                        "lowest_overhead", altitude, ts, sighting, higher=False
                    )
        # Only aircraft in this poll are remembered
        self._last_position = positions
        return announce

    def _confirm_position(
        self, hex_code: str, ts: int, lat: float, lon: float
    ) -> tuple[bool, tuple[int, float, float]]:
        """Is this position believable, going by the aircraft's last one?

        Returns (confirmed, the position to remember). Confirmed means it
        moved, and no further than an aircraft can fly in the time between.
        An unchanged position proves nothing (the feeder repeats the last
        one it decoded), so the earlier one stays the reference.
        """
        previous = self._last_position.get(hex_code)
        current = (ts, lat, lon)
        if previous is None:
            return False, current
        prev_ts, prev_lat, prev_lon = previous
        age = ts - prev_ts
        if age > CONFIRM_MAX_AGE_S:
            return False, current
        if (prev_lat, prev_lon) == (lat, lon):
            return False, previous
        moved, _ = distance_and_bearing(prev_lat, prev_lon, lat, lon)
        return moved <= CONFIRM_SLACK_MI + CONFIRM_MAX_SPEED_MI_S * max(age, 0), current

    def _note_type(self, sighting: Sighting, ts: int) -> NewType | None:
        type_code = sighting.type_code
        if not type_code or type_code in self.types:
            return None
        announced = self.baseline_over
        entry = self.types[type_code] = NewType(
            type_code, ts, sighting.hex, sighting.registration, sighting.callsign,
            announced,
        )
        self._dirty_types.add(type_code)
        return entry if announced else None

    def _note_record(
        self, name: str, value: float, ts: int, sighting: Sighting, higher: bool
    ) -> None:
        current = self.records.get(name)
        if current is not None and (
            value <= current.value if higher else value >= current.value
        ):
            return
        self.records[name] = Record(
            value, ts, sighting.hex, sighting.registration, sighting.callsign,
            sighting.type_code,
        )
        self._dirty_records.add(name)

    def _roll_over(self, today: date) -> None:
        """A new local day: today's rows go to the next flush as the old day."""
        if self.day is not None:
            old = self.today
            self._closed_days.append((self.day.isoformat(), old))
            self.day_counts[self.day.isoformat()] = len(old)
            self._week_hexes |= set(old)
        self.day = today
        self.today = {}
        self._dirty_hexes = set()

    # -- writing (executor) -----------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        """Copy what changed since the last flush (event loop)."""
        snap = {
            "day": self.day.isoformat() if self.day else None,
            "closed": [
                (day, [Sighting(**vars(s)) for s in rows.values()])
                for day, rows in self._closed_days
            ],
            "sightings": [self.today[h] for h in self._dirty_hexes if h in self.today],
            "types": [self.types[t] for t in self._dirty_types],
            "records": [(n, self.records[n]) for n in self._dirty_records],
        }
        # Copies, so the event loop can keep updating the live objects
        snap["sightings"] = [Sighting(**vars(s)) for s in snap["sightings"]]
        self._closed_days = []
        self._dirty_hexes = set()
        self._dirty_types = set()
        self._dirty_records = set()
        return snap

    def requeue(self, snap: dict[str, Any]) -> None:
        """Put a snapshot back after its write failed (event loop).

        Without this a failed write would drop the changes for good: an
        aircraft that is not seen again would never reach the file, and a
        new type would be announced a second time after a restart.
        """
        self._closed_days[:0] = [
            (day, {s.hex: s for s in rows}) for day, rows in snap["closed"]
        ]
        if self.day is not None and snap["day"] == self.day.isoformat():
            self._dirty_hexes.update(s.hex for s in snap["sightings"])
        # else: the day changed during the write, and _roll_over() queued
        # the whole old day, which includes these rows
        self._dirty_types.update(t.type_code for t in snap["types"])
        self._dirty_records.update(name for name, _ in snap["records"])

    def write(self, snap: dict[str, Any]) -> None:
        """Write a snapshot (executor)."""
        groups = list(snap["closed"])
        if snap["day"] and snap["sightings"]:
            groups.append((snap["day"], snap["sightings"]))
        if not groups and not snap["types"] and not snap["records"]:
            return
        with self._db() as db:
            for day, rows in groups:
                db.executemany(
                    "INSERT INTO sightings (day, hex, first_seen, last_seen, hours,"
                    " callsign, registration, type_code, min_distance_mi,"
                    " min_altitude_ft, category, derived_position, uat)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(day, hex) DO UPDATE SET"
                    " last_seen=excluded.last_seen, hours=excluded.hours,"
                    " callsign=excluded.callsign, registration=excluded.registration,"
                    " type_code=excluded.type_code,"
                    " min_distance_mi=excluded.min_distance_mi,"
                    " min_altitude_ft=excluded.min_altitude_ft,"
                    " category=excluded.category,"
                    " derived_position=excluded.derived_position,"
                    " uat=excluded.uat",
                    [
                        (
                            day, s.hex, s.first_seen, s.last_seen, s.hours,
                            s.callsign, s.registration, s.type_code,
                            s.min_distance_mi, s.min_altitude_ft, s.category,
                            int(s.derived_position), int(s.uat),
                        )
                        for s in rows
                    ],
                )
            db.executemany(
                "INSERT OR REPLACE INTO types VALUES (?,?,?,?,?,?)",
                [
                    (t.type_code, t.first_seen, t.hex, t.registration, t.callsign,
                     int(t.announced))
                    for t in snap["types"]
                ],
            )
            db.executemany(
                "INSERT OR REPLACE INTO records VALUES (?,?,?,?,?,?,?)",
                [
                    (name, r.value, r.ts, r.hex, r.registration, r.callsign, r.type_code)
                    for name, r in snap["records"]
                ],
            )

    # -- search -----------------------------------------------------------
    def search(
        self,
        query: str = "",
        day_from: str | None = None,
        day_to: str | None = None,
        only: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Find per-day sightings in the file, newest first (executor).

        Reads the file, so flush first. `query` is looked for anywhere in
        the hex, callsign, registration and type code; a six-character hex
        is that one airframe. `only` is "flagged" (military or notable) or
        "uat". Days are ISO dates, both inclusive. Each row also says on how
        many days that airframe has been logged.
        """
        where, args = [], []
        text = (query or "").strip().lower()
        if text:
            like = "%" + "".join("\\" + c if c in "\\%_" else c for c in text) + "%"
            where.append(
                "(lower(hex) LIKE ? ESCAPE '\\' OR lower(ifnull(callsign, '')) LIKE ? ESCAPE '\\'"
                " OR lower(ifnull(registration, '')) LIKE ? ESCAPE '\\'"
                " OR lower(ifnull(type_code, '')) LIKE ? ESCAPE '\\')"
            )
            args += [like] * 4
        if day_from:
            where.append("day >= ?")
            args.append(day_from)
        if day_to:
            where.append("day <= ?")
            args.append(day_to)
        if only == SEARCH_FLAGGED:
            where.append("category IS NOT NULL AND category != ''")
        elif only == SEARCH_UAT:
            where.append("uat = 1")
        clause = " WHERE " + " AND ".join(where) if where else ""
        limit = max(1, min(int(limit), SEARCH_MAX_ROWS))
        offset = max(0, int(offset))
        with self._db() as db:
            total, airframes = db.execute(
                f"SELECT COUNT(*), COUNT(DISTINCT hex) FROM sightings{clause}", args
            ).fetchone()
            rows = [
                {
                    "day": row[0],
                    "hex": row[1],
                    "first_seen": row[2],
                    "last_seen": row[3],
                    "callsign": row[4],
                    "registration": row[5],
                    "aircraft_type": row[6],
                    "min_distance_mi": row[7],
                    "min_altitude_ft": row[8],
                    "category": row[9] or None,
                    "derived_position": bool(row[10]),
                    "uat": bool(row[11]),
                    "days_seen": row[12],
                }
                for row in db.execute(
                    "SELECT day, hex, first_seen, last_seen, callsign, registration,"
                    " type_code, min_distance_mi, min_altitude_ft, category,"
                    " derived_position, uat,"
                    " (SELECT COUNT(*) FROM sightings d WHERE d.hex = sightings.hex)"
                    f" FROM sightings{clause}"
                    " ORDER BY last_seen DESC, hex LIMIT ? OFFSET ?",
                    [*args, limit, offset],
                )
            ]
        return {"total": total, "airframes": airframes, "offset": offset, "rows": rows}

    def history(self, hex_code: str, days: int = HISTORY_DAYS) -> dict[str, Any] | None:
        """Everything the file holds about one airframe (executor).

        Reads the file, so flush first. None when it was never logged. The
        totals cover every day kept; `days` lists the most recent ones.
        """
        key = (hex_code or "").strip().lower()
        with self._db() as db:
            total = db.execute(
                "SELECT COUNT(*), MIN(first_seen), MAX(last_seen),"
                " MIN(min_distance_mi), MIN(min_altitude_ft), MAX(uat)"
                " FROM sightings WHERE lower(hex) = ?",
                (key,),
            ).fetchone()
            if not total[0]:
                return None
            recent = [
                {
                    "day": row[0],
                    "first_seen": row[1],
                    "last_seen": row[2],
                    "callsign": row[3],
                    "registration": row[4],
                    "aircraft_type": row[5],
                    "min_distance_mi": row[6],
                    "min_altitude_ft": row[7],
                    "category": row[8] or None,
                }
                for row in db.execute(
                    "SELECT day, first_seen, last_seen, callsign, registration,"
                    " type_code, min_distance_mi, min_altitude_ft, category"
                    " FROM sightings WHERE lower(hex) = ? ORDER BY day DESC LIMIT ?",
                    (key, max(1, int(days))),
                )
            ]
        return {
            "days_seen": total[0],
            "first_seen": total[1],
            "last_seen": total[2],
            "min_distance_mi": total[3],
            "min_altitude_ft": total[4],
            "uat": bool(total[5]),
            "days": recent,
        }

    # -- export and clear -------------------------------------------------
    def export(
        self,
        directory: str,
        name: str,
        fmt: str,
        since: date | None,
        tz: tzinfo | None,
    ) -> dict[str, Any]:
        """Write the file's contents as CSV or JSON (executor).

        Reads the file, so flush first. `since` limits the per-day rows to
        that day and later; types and records are always exported whole.
        Times are ISO timestamps in `tz`; distances are statute miles and
        altitudes feet, as stored.
        """

        def when(ts: int | None) -> str | None:
            return None if ts is None else datetime.fromtimestamp(ts, tz).isoformat()

        with self._db() as db:
            sightings = [
                {
                    "day": row[0],
                    "hex": row[1],
                    "first_seen": when(row[2]),
                    "last_seen": when(row[3]),
                    "hours": [hour for hour in range(24) if row[4] >> hour & 1],
                    "callsign": row[5],
                    "registration": row[6],
                    "aircraft_type": row[7],
                    "min_distance_mi": row[8],
                    "min_altitude_ft": row[9],
                    "category": row[10],
                    "derived_position": bool(row[11]),
                    "uat": bool(row[12]),
                }
                for row in db.execute(
                    "SELECT day, hex, first_seen, last_seen, hours, callsign,"
                    " registration, type_code, min_distance_mi, min_altitude_ft,"
                    " category, derived_position, uat FROM sightings WHERE day >= ?"
                    " ORDER BY day, first_seen, hex",
                    (since.isoformat() if since else "",),
                )
            ]
            types = [
                {
                    "aircraft_type": row[0],
                    "first_seen": when(row[1]),
                    "hex": row[2],
                    "registration": row[3],
                    "callsign": row[4],
                }
                for row in db.execute(
                    "SELECT type_code, first_seen, hex, registration, callsign"
                    " FROM types ORDER BY first_seen, type_code"
                )
            ]
            records = [
                {
                    "record": row[0],
                    "value": row[1],
                    "unit": RECORD_UNITS.get(row[0]),
                    "when": when(row[2]),
                    "hex": row[3],
                    "registration": row[4],
                    "callsign": row[5],
                    "aircraft_type": row[6],
                }
                for row in db.execute(
                    "SELECT name, value, ts, hex, registration, callsign, type_code"
                    " FROM records ORDER BY name"
                )
            ]
        tables = {"sightings": sightings, "types": types, "records": records}
        os.makedirs(directory, exist_ok=True)
        files: list[str] = []
        if fmt == "json":
            path = os.path.join(directory, f"{name}.json")
            with open(path, "w", encoding="utf-8") as out:
                json.dump(
                    {
                        "logging_since": self.start_day.isoformat()
                        if self.start_day
                        else None,
                        **tables,
                    },
                    out,
                    indent=1,
                )
            files.append(path)
        else:
            for table, table_rows in tables.items():
                path = os.path.join(directory, f"{name}_{table}.csv")
                with open(path, "w", encoding="utf-8", newline="") as out:
                    if table_rows:
                        writer = csv.DictWriter(out, fieldnames=list(table_rows[0]))
                        writer.writeheader()
                        for row in table_rows:
                            if "hours" in row:
                                row = {**row, "hours": " ".join(map(str, row["hours"]))}
                            writer.writerow(row)
                files.append(path)
        return {
            "files": files,
            "rows": {table: len(table_rows) for table, table_rows in tables.items()},
        }

    def clear_file(self, everything: bool, today: date) -> dict[str, int]:
        """Delete the per-day rows, or everything (executor).

        Returns how many rows went, per table.
        """
        removed = {"sightings": 0, "types": 0, "records": 0}
        with self._db() as db:
            removed["sightings"] = db.execute("DELETE FROM sightings").rowcount
            if everything:
                removed["types"] = db.execute("DELETE FROM types").rowcount
                removed["records"] = db.execute("DELETE FROM records").rowcount
                db.execute(
                    "INSERT OR REPLACE INTO meta VALUES ('start_day', ?)",
                    (today.isoformat(),),
                )
        return removed

    def clear_memory(self, everything: bool, today: date) -> None:
        """The same in memory, once clear_file() has succeeded (event loop).

        Types and records that still wait for the next flush stay queued
        unless everything goes.
        """
        self.today = {}
        self.day_counts = {}
        self._week_hexes = set()
        self._dirty_hexes = set()
        self._closed_days = []
        if everything:
            self.types = {}
            self.records = {}
            self._dirty_types = set()
            self._dirty_records = set()
            self._last_position = {}
            # The baseline days start again: a fresh logbook would announce
            # every type as new
            self.start_day = today

    # -- summaries (event loop) -------------------------------------------
    @property
    def unique_today(self) -> int:
        return len(self.today)

    @property
    def uat_today(self) -> int:
        """Today's airframes heard on 978 MHz (UAT) only, at least once."""
        return sum(1 for sighting in self.today.values() if sighting.uat)

    def unique_per_hour(self) -> list[int]:
        """Unique airframes per local hour of today (24 numbers)."""
        counts = [0] * 24
        for sighting in self.today.values():
            hours = sighting.hours
            for hour in range(24):
                if hours >> hour & 1:
                    counts[hour] += 1
        return counts

    def top_types(self, limit: int = TOP_TYPES) -> list[tuple[str, int]]:
        """Today's most common types: (type code, airframes), most first."""
        counts: dict[str, int] = {}
        for sighting in self.today.values():
            if sighting.type_code:
                counts[sighting.type_code] = counts.get(sighting.type_code, 0) + 1
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]

    def unique_on(self, day: date) -> int | None:
        return self.day_counts.get(day.isoformat())

    def unique_last_7_days(self) -> int:
        return len(self._week_hexes | set(self.today))

    def busiest_day(self) -> tuple[str, int] | None:
        counts = dict(self.day_counts)
        if self.day is not None:
            counts[self.day.isoformat()] = self.unique_today
        if not counts or not max(counts.values()):
            return None
        day = max(counts, key=lambda d: (counts[d], d))
        return day, counts[day]

    def new_types_today(self) -> list[NewType]:
        """Types first seen today, after the baseline, oldest first."""
        if self.day is None:
            return []
        start_ts = self._day_start_ts
        return sorted(
            (t for t in self.types.values() if t.announced and t.first_seen >= start_ts),
            key=lambda t: t.first_seen,
        )

    def latest_types(self, limit: int = LATEST_TYPES) -> list[NewType]:
        return sorted(self.types.values(), key=lambda t: t.first_seen, reverse=True)[:limit]
