"""Data update coordinator for ADSB Aircraft Tracker."""
from __future__ import annotations

import asyncio
import bisect
import gzip
import io
import json
import logging
import os
from array import array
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
from .units import NM_TO_MI, UnitSystem, resolve as resolve_units

# Route lookups are batched: the first unknown callsign starts a timer, and
# every callsign that turns up until it expires goes out in one routeset
# request. adsb.im (a one-person hobby service) asked for "a minute or
# three" of collection per request (hook-365/adsb-aircraft-tracker#7).
ROUTE_LOOKUP_BATCH_WINDOW = timedelta(minutes=2)
from .const import (
    DOMAIN,
    CONF_ADSB_HOST,
    CONF_ADSB_PORT,
    CONF_ADSB_PATH,
    CONF_DISTANCE_LIMIT,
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
        self.adsb_host = config[CONF_ADSB_HOST]
        self.adsb_port = config.get(CONF_ADSB_PORT, DEFAULT_ADSB_PORT)
        self.distance_limit = config.get(CONF_DISTANCE_LIMIT, DEFAULT_DISTANCE_LIMIT)

        # Build ADSB URL (path is discovered by the config flow; entries
        # created before path discovery existed use the tar1090 default)
        adsb_path = config.get(CONF_ADSB_PATH) or DEFAULT_ADSB_PATH
        self.adsb_url = f"http://{self.adsb_host}:{self.adsb_port}{adsb_path}"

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

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch aircraft data from ADSB source."""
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
        if "aircraft" not in data:
            raise UpdateFailed("Invalid ADSB data: missing aircraft array")

        # Process and enrich aircraft data. Include all aircraft, even without
        # position data (important for military detection).
        processed_aircraft = [self._process_aircraft(plane) for plane in data["aircraft"]]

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
            "operator": plane.get("ownOp") or known.operator,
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
