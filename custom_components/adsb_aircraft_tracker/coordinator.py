"""Data update coordinator for ADSB Aircraft Tracker."""
from __future__ import annotations

import asyncio
import bisect
import gzip
import io
import json
import logging
import re
import math
import os
from array import array
from functools import partial
from datetime import datetime, timedelta
from collections.abc import Iterable
from typing import Any, NamedTuple

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfLength
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util, slugify

from . import notable
from .aircraft_logbook import Logbook, NewType, position_is_derived
from .geo import distance_and_bearing
from . import online_client as online_module
from .online_client import FETCHED_AT, OnlineClient, OnlineSourceError
from .units import NM_TO_MI, UnitSystem, resolve as resolve_units

# Route lookups are batched: the first unknown callsign starts a timer, and
# every callsign that turns up until it expires goes out in one routeset
# request. adsb.im (a one-person hobby service) asked for "a minute or
# three" of collection per request (hook-365/adsb-aircraft-tracker#7).
ROUTE_LOOKUP_BATCH_WINDOW = timedelta(minutes=2)
from .receiver_stats import (
    RECEIVER_STATS_INTERVAL,
    parse_receiver_stats,
    stats_path_for,
)
from .const import (
    AIRLINE_CODE_MAP,
    CONF_UAT_PATH,
    UAT_MAX_AGE,
    UAT_OFF,
    UAT_PATH_CANDIDATES,
    DOMAIN,
    ADSBFI_ATTRIBUTION,
    ADSBFI_GLOBE_URL,
    ADSBFI_HOME_URL,
    CONF_ADSB_HOST,
    CONF_ADSB_PORT,
    CONF_ADSB_PATH,
    CONF_DATA_SOURCE,
    CONF_DISTANCE_LIMIT,
    CONF_ONLINE_INTERVAL,
    CONF_ROUTE_API_CONTACT,
    DATA_SOURCES,
    DEFAULT_DATA_SOURCE,
    DEFAULT_ONLINE_INTERVAL,
    MAX_ONLINE_INTERVAL,
    MERGED_MAX_POSITION_AGE,
    FALLBACK_AFTER_FAILURES,
    INTEGRATION_VERSION,
    LOCAL_RETRY_INTERVAL,
    ONLINE_DEFAULT_RADIUS_NM,
    ONLINE_MAX_RADIUS_NM,
    ONLINE_MIN_INTERVAL,
    SOURCE_ADSBFI,
    SOURCE_LOCAL,
    SOURCE_LOCAL_FALLBACK,
    SOURCE_MERGED,
    CONF_LOGBOOK_ENABLED,
    CONF_LOGBOOK_RETENTION_DAYS,
    CONF_NOTABLE_ENABLED,
    CONF_UNITS,
    DEFAULT_ADSB_PORT,
    DEFAULT_ADSB_PATH,
    DEFAULT_DISTANCE_LIMIT,
    DEFAULT_LOGBOOK_ENABLED,
    DEFAULT_LOGBOOK_RETENTION_DAYS,
    DEFAULT_NOTABLE_ENABLED,
    EVENT_NEW_TYPE,
    LOGBOOK_BASELINE_DAYS,
    DEFAULT_UNITS,
    AIRCRAFT_DB_URL,
    PLANE_ALERT_DB_URL,
)

_LOGGER = logging.getLogger(__name__)

# hass.data key: entry id -> local failures in a row. Kept outside the
# coordinator because a failed first poll makes Home Assistant retry the
# setup with a new coordinator, which would otherwise start counting again
# and never reach the fallback while the feeder is down at startup.
_LOCAL_FAILURES = f"{DOMAIN}_local_failures"


def online_radius_nm(distance_limit_mi: float | None) -> int:
    """Search radius to ask adsb.fi for, in whole nautical miles.

    The distance limit (statute miles) rounded up, so nothing inside the
    limit is missed; the default when there is no limit; never more than
    adsb.fi serves.
    """
    if not distance_limit_mi or distance_limit_mi <= 0:
        return ONLINE_DEFAULT_RADIUS_NM
    return max(1, min(math.ceil(distance_limit_mi / NM_TO_MI), ONLINE_MAX_RADIUS_NM))


def effective_update_interval(data_source: str, update_interval: timedelta) -> timedelta:
    """The poll interval in use: never under ONLINE_MIN_INTERVAL in the modes
    where every poll can be a request to adsb.fi.

    Merged mode is not one of them: its polls go to the local feeder, and
    adsb.fi is asked on a clock of its own (CONF_ONLINE_INTERVAL).
    """
    if data_source in (SOURCE_ADSBFI, SOURCE_LOCAL_FALLBACK):
        return max(update_interval, timedelta(seconds=ONLINE_MIN_INTERVAL))
    return update_interval


def clear_local_failures(hass: HomeAssistant, entry_id: str) -> None:
    """Forget an entry's count of local failures in a row."""
    hass.data.get(_LOCAL_FAILURES, {}).pop(entry_id, None)


# The modes that fall back to adsb.fi while the feeder is down
_FALLBACK_SOURCES = (SOURCE_LOCAL_FALLBACK, SOURCE_MERGED)

# `active_source` of a merged-mode poll in which adsb.fi data is in the list
# (a merged-mode poll without any is SOURCE_LOCAL)
ACTIVE_MERGED = "merged"
# Per-aircraft "source": SOURCE_LOCAL, SOURCE_ADSBFI, or a record from the
# local feeder completed with adsb.fi's data
AIRCRAFT_SOURCE_BOTH = f"{SOURCE_LOCAL}+{SOURCE_ADSBFI}"

# Where a raw aircraft and its position came from, set by merge_aircraft()
_RAW_SOURCE = "_source"
_RAW_POSITION_SOURCE = "_position_source"
_RAW_UAT = "_uat"
# An airline callsign: the ICAO airline code, then the flight number
_AIRLINE_CALLSIGN = re.compile(r"^([A-Z]{3})\d")


def airline_from_callsign(callsign: str | None) -> str | None:
    """Name of the airline flying under this callsign, when it is a known one.

    Airliners are usually registered to a bank or a leasing trust, so the
    callsign says who operates the flight better than the registry does.
    """
    match = _AIRLINE_CALLSIGN.match((callsign or "").strip().upper())
    return AIRLINE_CODE_MAP.get(match.group(1)) if match else None


def add_uat_aircraft(
    data: dict[str, Any], uat: dict[str, Any]
) -> list[dict[str, Any]]:
    """The feeder's aircraft plus the ones only its 978 MHz receiver hears.

    `uat` is a 978.json as tar1090 keeps it: dump978's aircraft.json with a
    "uat_978" key added. An aircraft in both lists keeps its 1090 MHz record.
    A 978 list whose clock is far from the feeder's has stopped updating and
    adds nothing.
    """
    aircraft = data["aircraft"]
    extra = uat.get("aircraft")
    if not isinstance(extra, list):
        return aircraft
    now, uat_now = data.get("now"), uat.get("now")
    if (
        isinstance(now, (int, float)) and isinstance(uat_now, (int, float))
        and abs(now - uat_now) > UAT_MAX_AGE
    ):
        return aircraft
    seen = {
        str(plane.get("hex", "")).lower()
        for plane in aircraft if isinstance(plane, dict)
    }
    merged = list(aircraft)
    for plane in extra:
        if not isinstance(plane, dict) or not plane.get("hex"):
            continue
        key = str(plane["hex"]).lower()
        if key in seen:
            continue
        seen.add(key)
        merged.append({**plane, _RAW_UAT: True})
    return merged
# With a position taken from adsb.fi come the fields that describe it
_POSITION_FIELDS = ("lat", "lon", "seen_pos", "type", "mlat", "tisb", "nic", "rc")
# Never copied into a local record: they describe one receiver's reception,
# or the position (handled apart)
_NOT_FILLED = frozenset(
    {*_POSITION_FIELDS, "hex", "seen", "rssi", "messages", "dst", "dir",
     "r_dst", "r_dir", "lastPosition", "nac_p", "nac_v", "sil", "sil_type",
     "gva", "sda", "version"}
)


def _has_position(plane: dict[str, Any]) -> bool:
    return all(
        isinstance(plane.get(key), (int, float)) and not isinstance(plane.get(key), bool)
        for key in ("lat", "lon")
    )


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _position_is_fresh(plane: dict[str, Any]) -> bool:
    """True when an adsb.fi position was recent enough when we fetched it.

    The age of our copy is deliberately not added: an aircraft would drop
    out of the list late in every refresh interval and come back with the
    next fetch, alerting each time. The copy as a whole has its own limit
    (see _merge_online).
    """
    seen_pos = plane.get("seen_pos")
    if not isinstance(seen_pos, (int, float)) or isinstance(seen_pos, bool):
        seen_pos = 0
    return seen_pos <= MERGED_MAX_POSITION_AGE


def merge_aircraft(
    local: list[dict[str, Any]], online: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], bool]:
    """Merge adsb.fi's aircraft into the local feeder's, by ICAO hex.

    The user's own receiver wins: nothing the local record has is replaced.
    - Local record with a position: kept; fields it lacks (callsign,
      registration, type, ...) are filled from adsb.fi.
    - Local record without a position: the same, and it gets adsb.fi's
      position if that is fresh.
    - Aircraft only adsb.fi has: added when it has a fresh position.
    "Fresh" is a position no older than MERGED_MAX_POSITION_AGE when
    adsb.fi answered.

    Returns new dicts (the inputs are not changed), each tagged with where
    it and its position came from, and whether adsb.fi contributed anything.
    """
    by_hex: dict[str, dict[str, Any]] = {}
    for plane in online:
        key = str(plane.get("hex") or "").strip().lower()
        if key:
            by_hex.setdefault(key, plane)

    merged: list[dict[str, Any]] = []
    contributed = False
    seen: set[str] = set()
    for plane in local:
        key = str(plane.get("hex") or "").strip().lower()
        seen.add(key)
        record = dict(plane)
        other = by_hex.get(key) if key else None
        source = SOURCE_LOCAL
        position_source = SOURCE_LOCAL if _has_position(plane) else None
        if other is not None:
            if (
                position_source is None
                and _has_position(other)
                and _position_is_fresh(other)
            ):
                for field in _POSITION_FIELDS:
                    record.pop(field, None)
                    if field in other:
                        record[field] = other[field]
                position_source = SOURCE_ADSBFI
                source = AIRCRAFT_SOURCE_BOTH
            for field, value in other.items():
                if (
                    field not in _NOT_FILLED
                    and _is_missing(record.get(field))
                    and not _is_missing(value)
                ):
                    record[field] = value
                    source = AIRCRAFT_SOURCE_BOTH
        if source != SOURCE_LOCAL:
            contributed = True
        record[_RAW_SOURCE] = source
        record[_RAW_POSITION_SOURCE] = position_source
        merged.append(record)

    for key, plane in by_hex.items():
        if key in seen:
            continue
        if not _has_position(plane) or not _position_is_fresh(plane):
            continue
        merged.append(
            {**plane, _RAW_SOURCE: SOURCE_ADSBFI, _RAW_POSITION_SOURCE: SOURCE_ADSBFI}
        )
        contributed = True
    return merged, contributed


class RegistryEntry(NamedTuple):
    """What the aircraft database knows about one hex code."""

    registration: str | None = None
    type_code: str | None = None
    year: str | None = None
    operator: str | None = None
    description: str | None = None


_NO_ENTRY = RegistryEntry()

# Registry placeholders in the owner column that name nobody
_NOT_AN_OWNER = frozenset({"CANCELLED/NOT ASSIGNED", "REGISTRATION PENDING"})


class AircraftRegistry:
    """Compact ICAO hex -> registration, type, year, owner, type name lookup.

    Fills in what the feeder doesn't send: tail/type on dump1090-fa (PiAware)
    and most bridges, owner/year/type name on everything that isn't readsb
    or tar1090 with the extended database. tar1090-db has ~650k aircraft; a
    plain dict of them costs well over 100 MB, so they're packed into int
    arrays plus one byte blob (~30 MB) and found by binary search. The type
    names repeat heavily (13k distinct), so each is stored once.
    """

    def __init__(self, rows: Iterable[tuple[int, str, str, str, str, str]]) -> None:
        """Build from (key, registration, type code, year, owner, type name)."""
        keys = array("I")
        offsets = array("I", [0])
        desc_ids = array("I")
        blob = bytearray()
        descriptions: dict[str, int] = {"": 0}
        in_order = True
        for key, reg, type_code, year, operator, desc in rows:
            if keys and key <= keys[-1]:
                in_order = False
            keys.append(key)
            blob += f"{reg}\t{type_code}\t{year}\t{operator}".encode()
            offsets.append(len(blob))
            desc_ids.append(descriptions.setdefault(desc, len(descriptions)))
        if not in_order:  # the published file is sorted; don't depend on it
            order = sorted(range(len(keys)), key=keys.__getitem__)
            sorted_blob = bytearray()
            sorted_offsets = array("I", [0])
            for i in order:
                sorted_blob += blob[offsets[i]:offsets[i + 1]]
                sorted_offsets.append(len(sorted_blob))
            keys = array("I", (keys[i] for i in order))
            desc_ids = array("I", (desc_ids[i] for i in order))
            blob, offsets = sorted_blob, sorted_offsets
        self._keys = keys
        self._offsets = offsets
        self._desc_ids = desc_ids
        self._blob = bytes(blob)
        self._descriptions = list(descriptions)

    def __len__(self) -> int:
        return len(self._keys)

    def lookup(self, icao_hex: str | None) -> RegistryEntry:
        """Return what is known about a hex code (every field None if nothing)."""
        try:
            key = int(icao_hex or "", 16)
        except ValueError:  # "~"-prefixed non-ICAO addresses, blanks
            return _NO_ENTRY
        i = bisect.bisect_left(self._keys, key)
        if i == len(self._keys) or self._keys[i] != key:
            return _NO_ENTRY
        reg, type_code, year, operator = (
            self._blob[self._offsets[i]:self._offsets[i + 1]].decode().split("\t")
        )
        return RegistryEntry(
            reg or None,
            type_code or None,
            year or None,
            operator or None,
            self._descriptions[self._desc_ids[i]] or None,
        )


def _read_json_file(path: str) -> dict[str, Any] | None:
    """Read and parse a JSON file; None if it does not exist. Runs in the executor."""
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


class ADSBDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching ADSB aircraft data."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        update_interval: timedelta,
    ) -> None:
        """Initialize coordinator."""
        self.config_entry = config_entry
        # Options (UI-editable) override the original setup data
        config = {**config_entry.data, **config_entry.options}
        # Where the aircraft list comes from (see const.py). Entries from
        # before the option existed, and unknown values, are local-only.
        data_source = config.get(CONF_DATA_SOURCE, DEFAULT_DATA_SOURCE)
        if data_source not in DATA_SOURCES:
            data_source = DEFAULT_DATA_SOURCE
        self.data_source: str = data_source
        # None for an adsb.fi-only entry: there is no feeder
        self.adsb_host: str | None = (
            None if data_source == SOURCE_ADSBFI
            else (config.get(CONF_ADSB_HOST) or None)
        )
        self.adsb_port = config.get(CONF_ADSB_PORT, DEFAULT_ADSB_PORT)
        self.distance_limit = config.get(CONF_DISTANCE_LIMIT, DEFAULT_DISTANCE_LIMIT)

        # Build ADSB URL (path is discovered by the config flow; entries
        # created before path discovery existed use the tar1090 default)
        adsb_path = config.get(CONF_ADSB_PATH) or DEFAULT_ADSB_PATH
        self.adsb_url: str | None = (
            f"http://{self.adsb_host}:{self.adsb_port}{adsb_path}"
            if self.adsb_host else None
        )

        # tar1090's 978 MHz (UAT) list on the same feeder, when one is set
        # (blank = look for it once, "off" = never)
        uat_path = (config.get(CONF_UAT_PATH) or "").strip()
        uat_off = uat_path.strip("/").lower() == UAT_OFF
        self.uat_url: str | None = (
            self._feeder_url(uat_path) if uat_path and not uat_off else None
        )
        self._uat_discovery_pending = bool(
            self.adsb_host and not uat_path and UAT_PATH_CANDIDATES
        )
        self._uat_failed = False

        # The feeder's stats.json, beside its aircraft.json: receiver health,
        # read once a minute. Dropped for good if the feeder has no such file.
        stats_path = stats_path_for(adsb_path)
        self.stats_url: str | None = (
            self._feeder_url(stats_path) if stats_path else None
        )
        self._stats_next = 0.0
        self._stats_seen = False
        self.receiver_stats: dict[str, float] = {}

        # What the last successful poll used: SOURCE_LOCAL, SOURCE_ADSBFI, or
        # ACTIVE_MERGED (merged mode, with adsb.fi data in the list)
        self.active_source: str = (
            SOURCE_ADSBFI if data_source == SOURCE_ADSBFI else SOURCE_LOCAL
        )
        # adsb.fi client: only exists when adsb.fi can be asked at all
        self.online_client = None
        if data_source != SOURCE_LOCAL:
            self.online_client = OnlineClient(
                hass,
                version=INTEGRATION_VERSION,
                contact=config_entry.options.get(CONF_ROUTE_API_CONTACT, ""),
            )
        # Fallback (and merged) mode: True while adsb.fi stands in for the
        # local feeder
        self._on_fallback = False
        self._last_local_attempt: float | None = None
        if data_source not in _FALLBACK_SOURCES:
            # A count left by an earlier mode of this entry means nothing now
            clear_local_failures(hass, config_entry.entry_id)
        # Merged mode: adsb.fi is asked on its own clock, in the background,
        # so a slow answer never holds up the local feeder's poll
        try:
            online_interval = float(
                config.get(CONF_ONLINE_INTERVAL, DEFAULT_ONLINE_INTERVAL)
            )
        except (TypeError, ValueError):
            online_interval = DEFAULT_ONLINE_INTERVAL
        self.online_interval: float = min(
            max(online_interval, ONLINE_MIN_INTERVAL), MAX_ONLINE_INTERVAL
        )
        self._online_copy: dict[str, Any] | None = None
        self._online_copy_at: float = 0.0
        # When (monotonic) adsb.fi is to be asked next: a refresh interval
        # after a request, ONLINE_MIN_INTERVAL after a failed one
        self._online_due: float | None = None
        self._online_task: asyncio.Task | None = None
        update_interval = effective_update_interval(data_source, update_interval)

        # Load aircraft types database (will be loaded async after init)
        self.aircraft_types_db = {}

        # Military aircraft database (the military-flagged part of tar1090-db),
        # owned by the coordinator — all consumers (sensors, notify, intents) share it.
        self._military_database: dict[str, dict[str, str]] | None = None
        self._db_last_updated: datetime | None = None
        self._db_loading = False
        # Registration, type, year and owner of every aircraft in the same download
        self._registry: AircraftRegistry | None = None

        # Notable aircraft groups (plane-alert-db): hex -> group, operator,
        # type. Only downloaded when the option is on.
        self.notable_enabled = bool(
            config.get(CONF_NOTABLE_ENABLED, DEFAULT_NOTABLE_ENABLED)
        )
        self._notable_database: dict[str, dict[str, str]] | None = None
        self._notable_counts: dict[str, int] = {}
        self._notable_last_updated: datetime | None = None
        self._notable_loading = False

        # Logbook (opt-in): opened by async_setup_logbook(), None while off
        self.logbook_enabled = bool(
            config.get(CONF_LOGBOOK_ENABLED, DEFAULT_LOGBOOK_ENABLED)
        )
        self._logbook_retention_days = int(
            config.get(CONF_LOGBOOK_RETENTION_DAYS, DEFAULT_LOGBOOK_RETENTION_DAYS)
        )
        self.logbook: Logbook | None = None
        self._logbook_lock = asyncio.Lock()
        # Types first seen in this poll, for the notification manager's
        # new-type alert (it runs later in the same poll)
        self.new_types: list[NewType] = []

        # Set by __init__ after setup; routes fill the route_* attributes
        self.route_client = None
        # Set by __init__ after setup (None = photos disabled); fills photo_*
        self.photo_client = None
        self._photo_lookup_running = False
        self._route_lookup_running = False
        # When the current collection window ends (None = no callsigns waiting)
        self._route_batch_due: datetime | None = None

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=update_interval,
        )
        
        # Schedule async loading of aircraft types database
        self.hass.async_create_task(self._async_load_aircraft_types_db())

        # Initial military database load (refreshed daily by a timer in __init__)
        self.hass.async_create_task(self._async_load_military_database())
        if self.notable_enabled:
            self.hass.async_create_task(self._async_load_notable_database())

    async def _async_load_aircraft_types_db(self) -> None:
        """Load the bundled tar1090-db aircraft types without blocking the event loop."""
        db_path = os.path.join(os.path.dirname(__file__), "icao_aircraft_types.json")
        try:
            db = await self.hass.async_add_executor_job(_read_json_file, db_path)
        except Exception as err:
            _LOGGER.error("Failed to load aircraft types database: %s", err)
            self.aircraft_types_db = {}
            return
        if db is None:
            _LOGGER.warning("Aircraft types database not found at %s", db_path)
            self.aircraft_types_db = {}
            return
        self.aircraft_types_db = db
        _LOGGER.info("Loaded %d aircraft types from tar1090-db", len(self.aircraft_types_db))

    def get_aircraft_type_info(self, aircraft_type: str | None) -> dict[str, Any]:
        """Get detailed aircraft type information from tar1090-db."""
        if not aircraft_type or not self.aircraft_types_db:
            return {"description": "Unknown aircraft", "category": "Unknown", "weight_class": "Unknown"}
        
        # Look up in aircraft types database
        type_info = self.aircraft_types_db.get(aircraft_type.upper(), {})
        
        # Parse description field (format: engine_count + engine_type + aircraft_category)
        desc = type_info.get("desc", "")
        wtc = type_info.get("wtc", "L")  # Weight category: L=Light, M=Medium, H=Heavy
        
        # Parse engine info from description
        engine_count = "Unknown"
        engine_type = "Unknown"
        category = "Unknown"
        
        if desc:
            # First character is usually engine count (1-8) or special codes
            if desc[0].isdigit():
                engine_count = desc[0]
            elif desc[0] in "ABCGHILRS":
                # Special engine configurations
                engine_count = {"A": "Amphibian", "B": "Balloon", "G": "Gyrocopter", 
                              "H": "Helicopter", "L": "Glider", "R": "Rotorcraft", 
                              "S": "Seaplane"}.get(desc[0], "Special")
            
            # Second character is engine type
            if len(desc) > 1:
                engine_type = {"P": "Piston", "T": "Turboprop", "J": "Jet", 
                             "E": "Electric", "R": "Rocket"}.get(desc[1], "Unknown")
            
            # Third character is aircraft category
            if len(desc) > 2:
                category = {"P": "Landplane", "S": "Seaplane", "A": "Amphibian",
                          "H": "Helicopter", "G": "Gyrocopter", "T": "Tiltrotor"}.get(desc[2], "Aircraft")
        
        # Create friendly description
        if aircraft_type.upper() in self.aircraft_types_db:
            friendly_desc = self._create_friendly_description(aircraft_type.upper(), engine_count, engine_type, category)
        else:
            friendly_desc = f"{aircraft_type} ({category})" if category != "Unknown" else aircraft_type
        
        return {
            "description": friendly_desc,
            "category": category,
            "weight_class": {"L": "Light", "M": "Medium", "H": "Heavy"}.get(wtc, "Unknown"),
            "engine_count": engine_count,
            "engine_type": engine_type,
            "raw_desc": desc,
            "raw_wtc": wtc
        }

    def _create_friendly_description(self, aircraft_type: str, engine_count: str, engine_type: str, category: str) -> str:
        """Create a friendly description for known aircraft types."""
        # Known aircraft mappings for better descriptions
        aircraft_names = {
            "A320": "Airbus A320",
            "A321": "Airbus A321",
            "A330": "Airbus A330",
            "A340": "Airbus A340",
            "A350": "Airbus A350",
            "A380": "Airbus A380",
            "B737": "Boeing 737",
            "B738": "Boeing 737-800",
            "B739": "Boeing 737-900",
            "B744": "Boeing 747-400",
            "B748": "Boeing 747-8",
            "B752": "Boeing 757-200",
            "B763": "Boeing 767-300",
            "B772": "Boeing 777-200",
            "B773": "Boeing 777-300",
            "B77W": "Boeing 777-300ER",
            "B788": "Boeing 787-8",
            "B789": "Boeing 787-9",
            "C130": "Lockheed C-130 Hercules",
            "C135": "Boeing C-135",
            "C17": "Boeing C-17 Globemaster III",
            "KC135": "Boeing KC-135 Stratotanker",
            "KC10": "McDonnell Douglas KC-10 Extender",
            "KC46": "Boeing KC-46 Pegasus",
            "F16": "General Dynamics F-16 Fighting Falcon",
            "F15": "McDonnell Douglas F-15 Eagle",
            "F18": "McDonnell Douglas F/A-18 Hornet",
            "F22": "Lockheed Martin F-22 Raptor",
            "F35": "Lockheed Martin F-35 Lightning II",
            "C172": "Cessna 172 Skyhawk",
            "C182": "Cessna 182 Skylane",
            "C206": "Cessna 206 Stationair",
            "PA28": "Piper PA-28 Cherokee",
            "P28A": "Piper PA-28 Cherokee",
            "BE20": "Beechcraft King Air",
            "BE35": "Beechcraft Bonanza",
            "UH60": "Sikorsky UH-60 Black Hawk",
            "CH47": "Boeing CH-47 Chinook",
            "AH64": "Boeing AH-64 Apache"
        }
        
        friendly_name = aircraft_names.get(aircraft_type, aircraft_type)
        
        # Add engine information if available and not helicopter
        if category != "Helicopter" and engine_count.isdigit() and engine_type != "Unknown":
            if int(engine_count) > 1:
                engine_desc = f"{engine_count}-engine {engine_type.lower()}"
            else:
                engine_desc = f"Single-engine {engine_type.lower()}"
            return f"{friendly_name} ({engine_desc})"
        
        return friendly_name

    @property
    def units(self) -> UnitSystem:
        """Units for everything shown or spoken (the Units option)."""
        return resolve_units(
            self.config_entry.options.get(CONF_UNITS, DEFAULT_UNITS),
            self.hass.config.units.length_unit == UnitOfLength.KILOMETERS,
        )

    def get_distance_unit(self) -> str:
        """Label of the distance unit in use: mi, km or nm."""
        return self.units.distance_label

    def convert_distance(self, miles: float) -> float:
        """Convert miles to the distance unit in use."""
        return miles * self.units.distance_factor

    def format_distance(self, miles: float | None) -> str:
        """Format a distance (stored in miles) with its unit."""
        return self.units.format_distance(miles)

    def format_altitude(self, feet: float | None) -> str:
        """Format an altitude (stored in feet) with its unit."""
        return self.units.format_altitude(feet)

    def format_speed(self, knots: float | None) -> str:
        """Format a ground speed (stored in knots) with its unit."""
        return self.units.format_speed(knots)

    @property
    def source_label(self) -> str:
        """Short name of the configured source, for the device name."""
        return self.adsb_host or "adsb.fi"

    @property
    def configuration_url(self) -> str:
        """Where the data comes from: the feeder's JSON, or adsb.fi."""
        return self.adsb_url or ADSBFI_HOME_URL

    @property
    def attribution(self) -> str | None:
        """Credit line adsb.fi asks for; None while the data is the feeder's."""
        return ADSBFI_ATTRIBUTION if self.active_source != SOURCE_LOCAL else None

    def aircraft_link(self, icao_hex: str | None = None) -> str:
        """Default link for an aircraft: the feeder's map, or adsb.fi's globe
        when there is no feeder. Without a hex the adsb.fi link keeps its
        {hex} placeholder for the caller to fill."""
        if self.adsb_host:
            return f"http://{self.adsb_host}:{self.adsb_port}"
        if icao_hex is None:
            return ADSBFI_GLOBE_URL
        return ADSBFI_GLOBE_URL.format(hex=icao_hex)

    @property
    def online_radius_nm(self) -> int:
        """Radius asked of adsb.fi, from the distance limit."""
        return online_radius_nm(self.distance_limit)

    @staticmethod
    def _monotonic() -> float:
        # The adsb.fi limiter's clock, so the two always agree
        return online_module._monotonic()

    @property
    def _local_failures(self) -> int:
        return self.hass.data.get(_LOCAL_FAILURES, {}).get(
            self.config_entry.entry_id, 0
        )

    @_local_failures.setter
    def _local_failures(self, value: int) -> None:
        counts = self.hass.data.setdefault(_LOCAL_FAILURES, {})
        if value:
            counts[self.config_entry.entry_id] = value
        else:
            counts.pop(self.config_entry.entry_id, None)

    async def _async_fetch_local(self) -> dict[str, Any]:
        """Fetch aircraft.json from the local feeder."""
        if not self.adsb_url:
            raise UpdateFailed("No local ADSB feeder is configured")
        try:
            session = async_get_clientsession(self.hass)

            async with asyncio.timeout(10):
                async with session.get(self.adsb_url) as response:
                    if response.status != 200:
                        raise UpdateFailed(
                            f"Error fetching ADSB data: HTTP {response.status}"
                        )
                    # content_type=None: adapters often serve JSON as text/plain
                    data = await response.json(content_type=None)

        except UpdateFailed:
            raise
        except asyncio.TimeoutError as err:
            raise UpdateFailed(f"Timeout fetching ADSB data from {self.adsb_url}") from err
        except aiohttp.ClientError as err:
            raise UpdateFailed(f"Error fetching ADSB data: {err}") from err
        except (json.JSONDecodeError, ValueError) as err:
            raise UpdateFailed(f"Invalid JSON from ADSB source: {err}") from err

        # Validate data structure
        if not isinstance(data, dict) or "aircraft" not in data:
            raise UpdateFailed("Invalid ADSB data: missing aircraft array")
        return data

    async def _async_fetch_online(self) -> dict[str, Any]:
        """Fetch the aircraft around home from adsb.fi.

        One call to the client, no retry. The client's shared limiter keeps
        requests ONLINE_MIN_INTERVAL apart and refuses while backing off.
        """
        if self.online_client is None:
            raise UpdateFailed("adsb.fi is not enabled for this entry")
        try:
            data = await self.online_client.async_fetch(
                self.hass.config.latitude,
                self.hass.config.longitude,
                self.online_radius_nm,
            )
        except OnlineSourceError as err:
            raise UpdateFailed(f"Error fetching aircraft from adsb.fi: {err}") from err
        if not isinstance(data, dict) or "aircraft" not in data:
            raise UpdateFailed("Invalid adsb.fi data: missing aircraft array")
        self._keep_online_copy(data)
        return data

    def _keep_online_copy(self, data: dict[str, Any]) -> None:
        self._online_copy = data
        fetched = data.get(FETCHED_AT)
        self._online_copy_at = (
            fetched if isinstance(fetched, (int, float)) else self._monotonic()
        )

    def _feeder_url(self, path: str) -> str | None:
        """URL of another file on the feeder's host and port."""
        if not self.adsb_host:
            return None
        return f"http://{self.adsb_host}:{self.adsb_port}/{path.strip().lstrip('/')}"

    @property
    def uat_path(self) -> str | None:
        """Path of the UAT list in use (set or discovered), if any."""
        if not self.uat_url:
            return None
        return "/" + self.uat_url.split("/", 3)[3]

    async def _async_discover_uat(self) -> None:
        """Look once for a 978 MHz list next to the feeder's own.

        Runs after the feeder has answered, so these are quick requests to a
        host that is up; a feeder without UAT answers each with a 404.
        """
        self._uat_discovery_pending = False
        session = async_get_clientsession(self.hass)
        for path in UAT_PATH_CANDIDATES:
            url = self._feeder_url(path)
            if url == self.adsb_url:
                continue
            try:
                async with asyncio.timeout(3):
                    async with session.get(url) as response:
                        if response.status != 200:
                            continue
                        found = await response.json(content_type=None)
            except (asyncio.TimeoutError, aiohttp.ClientError, ValueError):
                continue
            if isinstance(found, dict) and isinstance(found.get("aircraft"), list):
                self.uat_url = url
                _LOGGER.info(
                    "Found a UAT (978 MHz) aircraft list at %s; adding it to "
                    "the feeder's", url,
                )
                return

    async def _async_add_uat(self, data: dict[str, Any]) -> dict[str, Any]:
        """Add the 978 MHz list to a local poll. A failure only costs UAT."""
        try:
            session = async_get_clientsession(self.hass)
            async with asyncio.timeout(5):
                async with session.get(self.uat_url) as response:
                    if response.status != 200:
                        raise ValueError(f"HTTP {response.status}")
                    uat = await response.json(content_type=None)
            if not isinstance(uat, dict):
                raise ValueError("not a JSON object")
        except (asyncio.TimeoutError, aiohttp.ClientError, ValueError) as err:
            if not self._uat_failed:
                self._uat_failed = True
                _LOGGER.warning(
                    "Could not read the UAT (978 MHz) list at %s: %s. "
                    "Carrying on without it", self.uat_url, err or type(err).__name__,
                )
            return data
        if self._uat_failed:
            self._uat_failed = False
            _LOGGER.info("The UAT (978 MHz) list at %s is back", self.uat_url)
        return {**data, "aircraft": add_uat_aircraft(data, uat)}

    async def _async_read_receiver_stats(self, data: dict[str, Any]) -> None:
        """Refresh the receiver figures when a minute has passed.

        Never fails a poll: a feeder without the file is asked once, and one
        that stops answering only loses these figures until it answers again.
        """
        now = self._monotonic()
        if not self.stats_url or now < self._stats_next:
            return
        self._stats_next = now + RECEIVER_STATS_INTERVAL
        try:
            session = async_get_clientsession(self.hass)
            async with asyncio.timeout(5):
                async with session.get(self.stats_url) as response:
                    if response.status != 200:
                        raise ValueError(f"HTTP {response.status}")
                    stats = await response.json(content_type=None)
        except (asyncio.TimeoutError, aiohttp.ClientError, ValueError) as err:
            self.receiver_stats = {}
            if not self._stats_seen:
                _LOGGER.debug(
                    "No receiver stats at %s (%s); not asking again",
                    self.stats_url, err or type(err).__name__,
                )
                self.stats_url = None
            return
        self.receiver_stats = parse_receiver_stats(stats, data.get("now"))
        if self.receiver_stats and not self._stats_seen:
            self._stats_seen = True
            _LOGGER.info(
                "Reading receiver stats from %s: %s",
                self.stats_url, ", ".join(sorted(self.receiver_stats)),
            )

    async def _async_fetch(self) -> tuple[dict[str, Any], str]:
        """Fetch from the source in use. Returns (raw data, source used)."""
        if self.data_source == SOURCE_ADSBFI:
            return await self._async_fetch_online(), SOURCE_ADSBFI
        if self.data_source not in _FALLBACK_SOURCES:
            return await self._async_fetch_local(), SOURCE_LOCAL

        # Local first, adsb.fi only while the feeder is down
        now = self._monotonic()
        if self._on_fallback:
            if (
                self._last_local_attempt is None
                or now - self._last_local_attempt
                >= LOCAL_RETRY_INTERVAL.total_seconds()
            ):
                self._last_local_attempt = now
                try:
                    data = await self._async_fetch_local()
                except UpdateFailed as err:
                    _LOGGER.debug("Local feeder still down: %s", err)
                else:
                    self._on_fallback = False
                    self._local_failures = 0
                    _LOGGER.info(
                        "Local feeder %s is back; no longer using adsb.fi alone",
                        self.adsb_host,
                    )
                    return data, SOURCE_LOCAL
            return await self._async_fetch_online_on_fallback(), SOURCE_ADSBFI

        try:
            data = await self._async_fetch_local()
        except UpdateFailed as err:
            self._local_failures += 1
            if self._local_failures < FALLBACK_AFTER_FAILURES:
                raise
            self._on_fallback = True
            self._last_local_attempt = now
            _LOGGER.info(
                "Local feeder %s failed %d times in a row (%s); using adsb.fi "
                "until it answers again",
                self.adsb_host, self._local_failures, err,
            )
            return await self._async_fetch_online_on_fallback(), SOURCE_ADSBFI
        self._local_failures = 0
        return data, SOURCE_LOCAL

    def _online_is_due(self, now: float) -> bool:
        # Half a second of slack: a poll that fires a moment early still counts
        return self._online_due is None or now >= self._online_due - 0.5

    def _usable_online_copy(self, now: float) -> dict[str, Any] | None:
        """Our copy of adsb.fi's list, while it may still be shown.

        Kept for two refresh intervals, so one failed fetch does not empty
        the list (and bring every aircraft back, re-alerting, with the next
        good one); after that it is dropped whole.
        """
        if self._online_copy is None:
            return None
        if now - self._online_copy_at > 2 * self.online_interval:
            self._online_copy = None
        return self._online_copy

    def _start_online_refresh(self) -> None:
        """Merged mode: ask adsb.fi again when our copy is due, in the background."""
        if self._online_task is not None and not self._online_task.done():
            return
        now = self._monotonic()
        if not self._online_is_due(now):
            return
        if self.online_client is None or self.online_client.backing_off:
            return
        self._online_due = now + self.online_interval
        self._online_task = self.config_entry.async_create_background_task(
            self.hass,
            self._async_refresh_online_copy(now),
            f"{DOMAIN} adsb.fi refresh",
        )

    async def _async_refresh_online_copy(self, started: float) -> None:
        try:
            await self._async_fetch_online()
        except UpdateFailed as err:
            # The local feeder's list carries on without it. Asked again
            # soon rather than a whole interval later (the limiter still
            # spaces the requests and refuses during a pause)
            self._online_due = started + ONLINE_MIN_INTERVAL
            _LOGGER.debug("adsb.fi not merged in: %s", err)

    async def _async_fetch_online_on_fallback(self) -> dict[str, Any]:
        """adsb.fi alone, while the feeder is down.

        Fallback mode asks on every poll (its polls are at least
        ONLINE_MIN_INTERVAL apart). Merged mode polls faster than that and
        has a refresh interval of its own for adsb.fi, which holds here
        too: between refreshes the polls get our copy.
        """
        if self.data_source != SOURCE_MERGED:
            return await self._async_fetch_online()
        now = self._monotonic()
        copy = self._usable_online_copy(now)
        if not self._online_is_due(now):
            if copy is not None:
                return copy
            raise UpdateFailed("adsb.fi did not answer; it is asked again shortly")
        self._online_due = now + self.online_interval
        try:
            return await self._async_fetch_online()
        except UpdateFailed:
            self._online_due = now + ONLINE_MIN_INTERVAL
            if copy is not None:
                return copy
            raise

    def _merge_online(self, data: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """Merged mode: the local poll plus our copy of adsb.fi's list."""
        self._start_online_refresh()
        copy = self._usable_online_copy(self._monotonic())
        if copy is None:
            return data, SOURCE_LOCAL
        aircraft, contributed = merge_aircraft(data["aircraft"], copy["aircraft"])
        if not contributed:
            return data, SOURCE_LOCAL
        return {**data, "aircraft": aircraft}, ACTIVE_MERGED

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch aircraft data from the ADSB source and process it."""
        data, source = await self._async_fetch()
        if source == SOURCE_LOCAL:
            if self._uat_discovery_pending:
                await self._async_discover_uat()
            if self.uat_url:
                data = await self._async_add_uat(data)
            await self._async_read_receiver_stats(data)
        else:
            # The feeder is not what answered, so its figures are not current
            self.receiver_stats = {}
        if self.data_source == SOURCE_MERGED and source == SOURCE_LOCAL:
            data, source = self._merge_online(data)
        self.active_source = source

        # Process and enrich aircraft data. Include all aircraft, even without
        # position data (important for military detection).
        # Each is tagged with where it came from; only a merged poll mixes them.
        default = SOURCE_ADSBFI if source == SOURCE_ADSBFI else SOURCE_LOCAL
        processed_aircraft = []
        for plane in data["aircraft"]:
            processed = self._process_aircraft(plane)
            processed["source"] = plane.get(_RAW_SOURCE, default)
            processed["uat"] = bool(plane.get(_RAW_UAT))
            processed["position_source"] = (
                plane.get(_RAW_POSITION_SOURCE, default)
                if processed["latitude"] is not None else None
            )
            processed_aircraft.append(processed)

        # Filter by distance if a limit is set (limit and distance_mi are
        # both statute miles; aircraft with no known distance are dropped)
        if self.distance_limit > 0:
            processed_aircraft = [
                plane for plane in processed_aircraft
                if plane["distance_mi"] is not None and plane["distance_mi"] <= self.distance_limit
            ]

        # Sort by distance (closest first), putting aircraft without distance at end
        processed_aircraft.sort(key=lambda x: x.get("distance_mi") if x.get("distance_mi") is not None else 999)

        self._tag_categories(processed_aircraft)
        self._log(processed_aircraft)
        self._attach_routes(processed_aircraft)
        self._attach_photos(processed_aircraft)

        result = {
            "aircraft": processed_aircraft,
            "aircraft_count": len(processed_aircraft),
            "last_update": data.get("now"),
            "total_messages": data.get("messages", 0),
            "source": source,
            # Aircraft heard on 978 MHz only; None when no UAT list is read
            "uat_count": (
                sum(1 for plane in processed_aircraft if plane["uat"])
                if self.uat_url else None
            ),
            # The feeder's own health figures; empty when it reports none
            "receiver": dict(self.receiver_stats),
        }

        # Check for notifications against the fresh data
        if getattr(self, "notification_manager", None):
            try:
                await self.notification_manager.check_and_notify(processed_aircraft)
            except Exception as err:
                _LOGGER.error("Error checking notifications: %s", err)

        return result

    async def async_setup_logbook(self) -> None:
        """Open the logbook database when the option is on."""
        if not self.logbook_enabled:
            return
        logbook = Logbook(
            self.hass.config.path(
                DOMAIN, f"logbook_{self.config_entry.entry_id}.db"
            ),
            retention_days=self._logbook_retention_days,
            baseline_days=LOGBOOK_BASELINE_DAYS,
        )
        try:
            await self.hass.async_add_executor_job(logbook.load, dt_util.now())
        except Exception:  # a broken file must not stop the integration
            _LOGGER.exception("Could not open the logbook at %s", logbook.path)
            return
        self.logbook = logbook

    async def async_flush_logbook(self, *_: Any) -> None:
        """Write what the logbook collected since the last flush."""
        if self.logbook is None:
            return
        # One file operation at a time: a flush that started before a clear
        # must not write its rows after it
        async with self._logbook_lock:
            await self._async_write_logbook()

    async def _async_write_logbook(self) -> None:
        logbook = self.logbook
        snap = logbook.snapshot()
        try:
            await self.hass.async_add_executor_job(logbook.write, snap)
            if snap["closed"]:
                # A new day started: prune and recount the earlier days
                await self.hass.async_add_executor_job(
                    logbook.reload_history, logbook.day
                )
        except Exception:
            _LOGGER.exception("Could not write the logbook at %s", logbook.path)
            # Keep the changes for the next flush
            logbook.requeue(snap)

    async def async_search_logbook(self, **criteria: Any) -> dict[str, Any]:
        """Search the logbook file; see Logbook.search for the criteria.

        Distances and altitudes also come formatted in the units in use.
        """
        logbook = self.logbook
        async with self._logbook_lock:
            # The file is a minute behind memory
            await self._async_write_logbook()
            found = await self.hass.async_add_executor_job(
                partial(logbook.search, **criteria)
            )
        for row in found["rows"]:
            distance, altitude = row["min_distance_mi"], row["min_altitude_ft"]
            row["distance_display"] = (
                self.format_distance(distance) if distance is not None else None
            )
            row["altitude_display"] = (
                self.format_altitude(altitude) if altitude is not None else None
            )
            row["type_description"] = (
                self.get_aircraft_type_info(row["aircraft_type"]).get("description")
                if (row["aircraft_type"] or "").upper() in self.aircraft_types_db else None
            )
        found["logging_since"] = (
            logbook.start_day.isoformat() if logbook.start_day else None
        )
        return found

    # What a card needs to show one aircraft, in the shape the sensors use
    _DETAIL_FIELDS = (
        "hex", "source", "uat", "tail", "flight", "aircraft_type", "description",
        "operator", "owner", "year", "distance_mi", "direction", "altitude_ft",
        "on_ground", "speed_kts", "heading", "vertical_rate_fpm", "squawk",
        "emergency", "position_derived", "position_source", "route_origin",
        "route_origin_name", "route_destination", "route_destination_name",
        "alert_category", "alert_icon", "photo_thumbnail", "photo_large",
        "photo_link", "photo_photographer",
    )

    async def async_aircraft_details(self, hex_code: str) -> dict[str, Any]:
        """One aircraft, tracked now or only remembered, for the details dialog.

        A tracked aircraft comes as the sensors show it. One that is not in
        range is put together from the aircraft database and the logbook.
        Either way the logbook's history of it is added, and a photo is
        looked up if none is cached (one request, kept for a day).
        """
        key = (hex_code or "").strip().lower()
        live = next(
            (
                plane for plane in (self.data or {}).get("aircraft", [])
                if (plane.get("hex") or "").lower() == key
            ),
            None,
        )
        history = None
        if self.logbook is not None:
            async with self._logbook_lock:
                await self._async_write_logbook()
                history = await self.hass.async_add_executor_job(
                    self.logbook.history, key
                )
        if live is not None:
            aircraft = {name: live.get(name) for name in self._DETAIL_FIELDS}
        else:
            known = self._registry.lookup(key) if self._registry is not None else _NO_ENTRY
            last = history["days"][0] if history else {}
            type_code = known.type_code or last.get("aircraft_type")
            type_info = self.get_aircraft_type_info(type_code) if type_code else {}
            owner = known.operator
            military = self.is_military(key)
            aircraft = {
                "hex": key,
                "tail": known.registration or last.get("registration") or "Unknown",
                "flight": last.get("callsign"),
                "aircraft_type": type_code,
                "description": known.description or type_info.get("description"),
                "operator": airline_from_callsign(last.get("callsign")) or owner,
                "owner": owner,
                "year": known.year,
                "alert_category": "military" if military else last.get("category"),
            }
        if aircraft.get("photo_large") is None and self.photo_client is not None:
            photo = self.photo_client.get_cached(key)
            if photo is None and not self.photo_client.is_backing_off():
                photo = (await self.photo_client.async_get_photos([key])).get(key)
            if photo is not None and photo.valid:
                aircraft.update(
                    photo_thumbnail=photo.thumbnail, photo_large=photo.large,
                    photo_link=photo.link, photo_photographer=photo.photographer,
                )
        aircraft["distance_display"] = self.format_distance(aircraft.get("distance_mi"))
        aircraft["altitude_display"] = self.format_altitude(aircraft.get("altitude_ft"))
        aircraft["speed_display"] = self.format_speed(aircraft.get("speed_kts"))
        if history:
            for row in (history, *history["days"]):
                distance, altitude = row["min_distance_mi"], row["min_altitude_ft"]
                row["distance_display"] = (
                    self.format_distance(distance) if distance is not None else None
                )
                row["altitude_display"] = (
                    self.format_altitude(altitude) if altitude is not None else None
                )
        manager = getattr(self, "notification_manager", None)
        return {
            "hex": key,
            "tracked": live is not None,
            "aircraft": aircraft,
            "logbook": self.logbook is not None,
            "history": history,
            "link": (
                manager.aircraft_url(aircraft) if manager is not None
                else self.aircraft_link(key)
            ),
        }

    async def async_export_logbook(
        self, fmt: str, days: int | None
    ) -> dict[str, Any]:
        """Write the logbook to CSV or JSON files in the config directory."""
        logbook = self.logbook
        now = dt_util.now()
        since = now.date() - timedelta(days=days - 1) if days else None
        name = "logbook_{}_{}".format(
            slugify(self.config_entry.title) or self.config_entry.entry_id,
            now.strftime("%Y%m%d_%H%M%S"),
        )
        async with self._logbook_lock:
            # The file is a minute behind memory
            await self._async_write_logbook()
            return await self.hass.async_add_executor_job(
                logbook.export,
                self.hass.config.path(DOMAIN, "exports"),
                name,
                fmt,
                since,
                now.tzinfo,
            )

    async def async_clear_logbook(self, everything: bool) -> dict[str, int]:
        """Empty the per-day history, or the whole logbook."""
        logbook = self.logbook
        today = dt_util.now().date()
        async with self._logbook_lock:
            # What has not been written yet counts as removed too
            await self._async_write_logbook()
            removed = await self.hass.async_add_executor_job(
                logbook.clear_file, everything, today
            )
            logbook.clear_memory(everything, today)
        self.async_update_listeners()
        return removed

    def _log(self, aircraft_list: list[dict[str, Any]]) -> None:
        """Add this poll to the logbook and announce new types."""
        self.new_types = []
        if self.logbook is None:
            return
        try:
            # Each aircraft says where its position came from
            # ("position_source"); the logbook keeps adsb.fi's positions out
            # of the furthest record
            new_types = self.logbook.observe(aircraft_list, dt_util.now())
        except Exception:
            _LOGGER.exception("Logbook update failed")
            return
        self.new_types = new_types
        for new_type in new_types:
            self._fire_new_type(new_type)

    def _fire_new_type(self, new_type: NewType) -> None:
        """Event for a type this receiver has never seen before."""
        info = self.get_aircraft_type_info(new_type.type_code)
        self.hass.bus.async_fire(
            EVENT_NEW_TYPE,
            {
                "entry_id": self.config_entry.entry_id,
                "aircraft_type": new_type.type_code,
                "description": info.get("description"),
                "hex": new_type.hex,
                "registration": new_type.registration,
                "callsign": new_type.callsign,
            },
        )

    def nearest_aircraft(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Aircraft with a known distance, closest first.

        Mode-S contacts without a position stay in the full list (counts,
        military detection) but can't be ranked by distance, so "closest"
        and "nearest N" only ever consider aircraft that have one.
        """
        if not self.data:
            return []
        ranked = [a for a in self.data["aircraft"] if a.get("distance_mi") is not None]
        return ranked[:limit] if limit is not None else ranked

    def _attach_routes(
        self, aircraft_list: list[dict[str, Any]], lookup: bool = True
    ) -> None:
        """Add cached routes to aircraft, and look up any new callsigns.

        Every aircraft with a callsign gets a route lookup the first time it's
        seen. New callsigns go out together in one background batch request
        (one batch at a time), and results, including "no route known", are
        cached for 4 hours. The first unknown callsign opens a collection
        window of ROUTE_LOOKUP_BATCH_WINDOW; when it closes, everything still
        unknown goes to adsb.im in one request. New callsigns simply wait
        (uncached) for the window to close, or for the next one.
        """
        if self.route_client is None:
            return
        uncached = []
        for aircraft in aircraft_list:
            callsign = aircraft.get("flight")
            if not callsign:
                continue
            route = self.route_client.get_cached_route(callsign)
            if route is None:
                uncached.append(
                    (callsign, aircraft.get("latitude"), aircraft.get("longitude"))
                )
            elif route.valid:
                route = route.for_position(
                    aircraft.get("latitude"), aircraft.get("longitude"), aircraft.get("heading")
                )
                aircraft["route_origin"] = route.origin_iata
                aircraft["route_origin_name"] = route.origin_name
                aircraft["route_destination"] = route.destination_iata
                aircraft["route_destination_name"] = route.destination_name

        if not lookup or self._route_lookup_running:
            return
        if not uncached:
            self._route_batch_due = None
            return
        if self.route_client.is_backing_off():
            return
        now = datetime.now()
        if self._route_batch_due is None:
            self._route_batch_due = now + ROUTE_LOOKUP_BATCH_WINDOW
            return
        if now < self._route_batch_due:
            return
        self._route_batch_due = None
        self._route_lookup_running = True
        self.hass.async_create_background_task(
            self._async_lookup_routes(uncached), f"{DOMAIN} route lookup"
        )

    async def _async_lookup_routes(
        self, planes: list[tuple[str, float | None, float | None]]
    ) -> None:
        """Fetch routes in the background, then refresh entities with them."""
        try:
            routes = await self.route_client.async_get_routes(planes)
        finally:
            self._route_lookup_running = False
        if any(route.valid for route in routes.values()) and self.data:
            # Apply to the current data right away instead of waiting for
            # the next poll (failed callsigns wait for that poll to retry)
            self._attach_routes(self.data["aircraft"], lookup=False)
            self.async_update_listeners()

    # Photos are looked up only for aircraft the cards and notifications
    # can show: the nearest few plus anything military or notable.
    PHOTO_LOOKUP_NEAREST = 5

    def _attach_photos(
        self, aircraft_list: list[dict[str, Any]], lookup: bool = True
    ) -> None:
        """Add cached planespotters.net photos; look up new ones in the background.

        Every aircraft gets whatever is cached (valid or "no photo"). Lookups
        are limited to the nearest PHOTO_LOOKUP_NEAREST and any military or
        notable aircraft, one background batch at a time, cached 24 hours
        either way.
        """
        if self.photo_client is None:
            return
        for aircraft in aircraft_list:
            photo = self.photo_client.get_cached(aircraft.get("hex"))
            if photo is not None and photo.valid:
                aircraft["photo_thumbnail"] = photo.thumbnail
                aircraft["photo_large"] = photo.large
                aircraft["photo_link"] = photo.link
                aircraft["photo_photographer"] = photo.photographer

        if not lookup or self._photo_lookup_running or self.photo_client.is_backing_off():
            return
        ranked = [a for a in aircraft_list if a.get("distance_mi") is not None]
        candidates = (
            ranked[: self.PHOTO_LOOKUP_NEAREST]
            + self.detect_military_aircraft(aircraft_list)
            + self.notable_aircraft(aircraft_list)
        )
        uncached = []
        for aircraft in candidates:
            hex_code = aircraft.get("hex")
            if hex_code and hex_code not in uncached and self.photo_client.get_cached(hex_code) is None:
                uncached.append(hex_code)
        if not uncached:
            return
        self._photo_lookup_running = True
        self.hass.async_create_background_task(
            self._async_lookup_photos(uncached), f"{DOMAIN} photo lookup"
        )

    async def _async_lookup_photos(self, hexes: list[str]) -> None:
        """Fetch photos in the background, then refresh entities with them."""
        try:
            photos = await self.photo_client.async_get_photos(hexes)
        finally:
            self._photo_lookup_running = False
        if any(photo.valid for photo in photos.values()) and self.data:
            self._attach_photos(self.data["aircraft"], lookup=False)
            self.async_update_listeners()

    def _process_aircraft(self, plane: dict[str, Any]) -> dict[str, Any]:
        """Process and enrich individual aircraft data."""
        # readsb/tar1090 send registration ("r") and type ("t"); other
        # feeders don't, so fill them from the downloaded aircraft DB
        # (so are owner "ownOp", "year" and type name "desc", which only
        # readsb/tar1090 with the extended database send)
        known = (
            self._registry.lookup(plane.get("hex"))
            if self._registry is not None else _NO_ENTRY
        )
        tail = plane.get("r") or known.registration
        aircraft_type = plane.get("t") or known.type_code

        # Get enhanced aircraft type information
        type_info = self.get_aircraft_type_info(aircraft_type)

        # readsb reports alt_baro as the string "ground" for taxiing aircraft —
        # normalize so every consumer can rely on altitude_ft being numeric
        # (0 = on ground or unknown; the on_ground flag disambiguates).
        # Older dump1090 builds (MalcolmRobb/mutability, the one bundled in the
        # FR24 image) use the legacy names altitude/speed/vert_rate — same
        # units, so they're read as fallbacks.
        alt_baro = plane.get("alt_baro", plane.get("altitude"))
        on_ground = alt_baro == "ground"
        altitude_ft = alt_baro if isinstance(alt_baro, (int, float)) else 0
        gs = plane.get("gs", plane.get("speed"))
        speed_kts = round(gs, 0) if isinstance(gs, (int, float)) else 0
        # Distance/bearing from HA's home location. Computed here rather than
        # taken from readsb's r_dst/r_dir: those are nautical miles, relative
        # to the receiver, and absent entirely on dump1090-fa (PiAware) and
        # most bridges. r_dst is only a fallback when there's no position.
        lat, lon = plane.get("lat"), plane.get("lon")
        distance_mi = None
        direction = None
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
            distance_mi, direction = distance_and_bearing(
                self.hass.config.latitude, self.hass.config.longitude, lat, lon
            )
            distance_mi = round(distance_mi, 1)
            direction = round(direction, 1)
        elif isinstance(plane.get("r_dst"), (int, float)):
            distance_mi = round(plane["r_dst"] * NM_TO_MI, 1)
            direction = plane.get("r_dir")

        baro_rate = plane.get("baro_rate", plane.get("vert_rate"))
        vertical_rate_fpm = baro_rate if isinstance(baro_rate, (int, float)) else 0
        
        # Use enhanced description if available, fallback to original
        enhanced_description = type_info.get("description", "Unknown aircraft")
        if enhanced_description == "Unknown aircraft" or enhanced_description == aircraft_type:
            # Fallback to original description if no enhancement
            enhanced_description = (
                plane.get("desc") or known.description or "Unknown aircraft"
            )
        
        owner = plane.get("ownOp") or known.operator

        return {
            # Basic identifiers
            "hex": plane.get("hex"),
            "tail": tail or "Unknown",
            "flight": (plane.get("flight") or "").strip() or None,
            
            # Aircraft details (enhanced with tar1090-db)
            "aircraft_type": aircraft_type,
            "description": enhanced_description,
            "category": type_info.get("category", "Unknown"),
            "weight_class": type_info.get("weight_class", "Unknown"),
            "engine_count": type_info.get("engine_count", "Unknown"),
            "engine_type": type_info.get("engine_type", "Unknown"),
            # The airline when the callsign names one, else the registered owner
            "operator": airline_from_callsign(plane.get("flight")) or owner,
            "owner": owner,
            "year": plane.get("year") or known.year,
            
            # Position and movement
            "latitude": plane.get("lat"),
            "longitude": plane.get("lon"),
            "distance_mi": distance_mi,
            "direction": direction,
            
            # Flight data
            "altitude_ft": altitude_ft,
            "on_ground": on_ground,
            "altitude_geom": plane.get("alt_geom"),
            "speed_kts": speed_kts,
            "heading": plane.get("track"),
            "vertical_rate_fpm": vertical_rate_fpm,
            
            # Navigation
            "squawk": plane.get("squawk"),
            "emergency": plane.get("emergency", "none"),
            "nav_altitude": plane.get("nav_altitude_mcp"),
            "nav_heading": plane.get("nav_heading"),
            "nav_qnh": plane.get("nav_qnh"),
            "nac_p": plane.get("nac_p"),
            "adsb_version": plane.get("version"),
            # Position from MLAT/TIS-B rather than the aircraft's own ADS-B
            "position_derived": position_is_derived(plane),

            # Technical
            "icao_category": plane.get("category"),  # Original ICAO category
            "messages": plane.get("messages", 0),
            "seen": plane.get("seen", 0),
            "rssi": plane.get("rssi"),
            
            # Raw tar1090-db info for debugging
            "raw_type_desc": type_info.get("raw_desc", ""),
            "raw_weight_class": type_info.get("raw_wtc", "L"),
        }
    
    async def _async_load_military_database(self) -> None:
        """Download and parse the military aircraft database.

        Safe to call repeatedly (concurrent calls are dropped). Called at
        startup, by the daily refresh timer, and by the manual reload service.
        """
        if self._db_loading:
            _LOGGER.debug("Military database load already in progress, skipping")
            return
        self._db_loading = True
        try:
            session = async_get_clientsession(self.hass)
            async with asyncio.timeout(60):
                async with session.get(AIRCRAFT_DB_URL) as response:
                    if response.status != 200:
                        _LOGGER.warning(
                            "Failed to load military database: HTTP %d", response.status
                        )
                        return
                    content = await response.read()

            # ~650k rows, gzipped: unpack and parse off the event loop
            military_db, registry = await self.hass.async_add_executor_job(
                _parse_aircraft_db, content
            )
            self._military_database = military_db
            self._registry = registry
            self._db_last_updated = datetime.now()
            _LOGGER.info(
                "Loaded %d military aircraft and %d aircraft in all from tar1090-db",
                len(military_db), len(registry),
            )
        except Exception as err:
            _LOGGER.error("Error loading military database: %s", err)
        finally:
            self._db_loading = False

    def detect_military_aircraft(
        self, aircraft_list: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Return the subset of aircraft found in the military database.

        Database-only detection — no pattern-matching fallback. Returns an
        empty list until the database has loaded.
        """
        if not self._military_database:
            return []
        military = []
        for aircraft in aircraft_list:
            hex_code = (aircraft.get("hex") or "").upper()
            db_info = self._military_database.get(hex_code)
            if db_info:
                aircraft["_db_info"] = db_info
                aircraft["_detection_reasons"] = ["DATABASE_MATCH"]
                military.append(aircraft)
        return military

    def is_military(self, hex_code: str | None) -> bool:
        """True when the hex code is in the military database."""
        return bool(
            self._military_database
            and (hex_code or "").upper() in self._military_database
        )

    async def _async_load_notable_database(self) -> None:
        """Download and parse plane-alert-db (the notable aircraft groups).

        Same contract as the military database: safe to call repeatedly,
        and a failed download or an unreadable file keeps the previous copy.
        """
        if self._notable_loading:
            return
        self._notable_loading = True
        try:
            session = async_get_clientsession(self.hass)
            async with asyncio.timeout(60):
                async with session.get(PLANE_ALERT_DB_URL) as response:
                    if response.status != 200:
                        _LOGGER.warning(
                            "Failed to load plane-alert-db: HTTP %d", response.status
                        )
                        return
                    content = await response.text(encoding="utf-8")

            # ~17,000 rows: parse off the event loop
            database = await self.hass.async_add_executor_job(notable.parse, content)
            self._notable_database = database
            self._notable_counts = notable.counts(database)
            self._notable_last_updated = datetime.now()
            _LOGGER.info(
                "Loaded %d notable aircraft from plane-alert-db", len(database)
            )
        except Exception as err:  # noqa: BLE001 - keep the previous copy
            _LOGGER.error("Error loading plane-alert-db: %s", err)
        finally:
            self._notable_loading = False

    def _tag_categories(self, aircraft_list: list[dict[str, Any]]) -> None:
        """Set alert_category / alert_icon on every aircraft.

        A notable group when the hex code is in plane-alert-db (option on),
        otherwise "military" for the military database, otherwise None. An
        aircraft in both keeps the more specific group here; military
        detection itself is not affected. plane-alert-db also fills in an
        operator or type the feeder did not send.
        """
        for aircraft in aircraft_list:
            hex_code = (aircraft.get("hex") or "").upper()
            info = self._notable_database.get(hex_code) if self._notable_database else None
            if info:
                category = info["group"]
                if info["operator"] and aircraft.get("operator") in (None, "", "Unknown"):
                    aircraft["operator"] = info["operator"]
                if info["type"] and aircraft.get("description") in (None, "", "Unknown aircraft"):
                    aircraft["description"] = info["type"]
            elif self.is_military(hex_code):
                category = "military"
            else:
                category = None
            aircraft["alert_category"] = category
            aircraft["alert_icon"] = notable.GROUP_ICONS.get(category)

    def notable_aircraft(
        self, aircraft_list: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """The aircraft tagged with one of the notable groups."""
        return [
            aircraft for aircraft in aircraft_list or []
            if aircraft.get("alert_category") in notable.GROUPS
        ]

    def get_notable_database_status(self) -> dict[str, Any]:
        """plane-alert-db status for monitoring."""
        database = self._notable_database
        updated = self._notable_last_updated
        return {
            "enabled": self.notable_enabled,
            "database_loaded": database is not None,
            "database_size": len(database) if database else 0,
            "groups": dict(self._notable_counts),
            "last_updated": updated.isoformat() if updated else None,
        }

    def get_military_database_status(self) -> dict[str, Any]:
        """Get military database status for monitoring."""
        return {
            "database_loaded": self._military_database is not None,
            "database_size": len(self._military_database) if self._military_database else 0,
            "aircraft_database_size": len(self._registry) if self._registry else 0,
            "last_updated": self._db_last_updated.isoformat() if self._db_last_updated else None,
            "last_updated_friendly": self._db_last_updated.strftime("%Y-%m-%d %H:%M:%S") if self._db_last_updated else "Never",
        }


def _parse_aircraft_db(
    content: bytes,
) -> tuple[dict[str, dict[str, str]], AircraftRegistry]:
    """Parse tar1090-db's aircraft.csv.gz into the military subset and a
    compact registry of every aircraft.

    One aircraft per line, no header:
    hex;registration;type code;flags;type name;year;owner;
    The first flag character is "1" for military (then interesting, PIA,
    LADD). Read as a stream: the file is ~40 MB unpacked.
    """
    military_db: dict[str, dict[str, str]] = {}

    def rows():
        with gzip.open(
            io.BytesIO(content), "rt", encoding="utf-8", errors="replace"
        ) as lines:
            for line in lines:
                parts = line.rstrip("\r\n").split(";")
                if len(parts) < 7:
                    continue
                icao_hex, reg, type_code, flags, desc, year, operator = parts[:7]
                if flags[:1] == "1":
                    military_db[icao_hex.upper()] = {
                        "tail": reg,
                        "type": type_code,
                        "flag": flags,
                        "description": desc,
                    }
                if operator in _NOT_AN_OWNER:
                    operator = ""
                if not (reg or type_code or operator or desc):
                    continue
                try:
                    key = int(icao_hex, 16)
                except ValueError:
                    continue
                if key > 0xFFFFFF:
                    continue
                yield key, reg, type_code, year, operator, desc

    registry = AircraftRegistry(rows())
    return military_db, registry
