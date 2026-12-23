"""ADSB Aircraft Tracker sensors."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL, EntityCategory, UnitOfLength
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import notable
from .const import (
    ADSBFI_HOME_URL,
    DOMAIN,
    INTEGRATION_VERSION,
    SOURCE_ADSBFI,
    SUGGESTED_OBJECT_IDS,
)
from .coordinator import ADSBDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up ADSB sensors from config entry."""
    coordinator: ADSBDataUpdateCoordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    
    entities = [
        ADSBClosestAircraftSensor(coordinator, config_entry),
        ADSBTopAircraftSensor(coordinator, config_entry),
        ADSBAllAircraftSensor(coordinator, config_entry),
        ADSBMilitaryDetailsSensor(coordinator, config_entry),  # Always enabled
        ADSBMilitaryDatabaseStatusSensor(coordinator, config_entry),  # Database monitoring
    ]

    # Notable aircraft (plane-alert-db) is opt-in: its sensor exists only
    # while the option is on, and is removed again when it is turned off
    if coordinator.notable_enabled:
        entities.append(ADSBNotableAircraftSensor(coordinator, config_entry))
    else:
        registry = er.async_get(hass)
        stale = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{config_entry.entry_id}_notable_aircraft"
        )
        if stale:
            registry.async_remove(stale)

    # Logbook sensors (opt-in, like notable aircraft): only while the
    # logbook is on and its database opened
    if coordinator.logbook is not None:
        entities.extend(cls(coordinator, config_entry) for cls in LOGBOOK_SENSORS)
    elif not coordinator.logbook_enabled:
        # Only when the option is off: a database that failed to open must
        # not cost the user their entity names and areas
        registry = er.async_get(hass)
        for cls in LOGBOOK_SENSORS:
            stale = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{config_entry.entry_id}_{cls.SENSOR_TYPE}"
            )
            if stale:
                registry.async_remove(stale)

    async_add_entities(entities)

    # Receiver figures (stats.json): one sensor per figure the feeder
    # reports, added when it first shows up. A feeder with no radio of its
    # own never gets the signal, noise and gain sensors.
    added: set[str] = set()

    @callback
    def _add_receiver_sensors() -> None:
        figures = (coordinator.data or {}).get("receiver") or {}
        new = [spec for spec in RECEIVER_SENSORS if spec[0] in figures and spec[0] not in added]
        if new:
            added.update(spec[0] for spec in new)
            async_add_entities(
                ADSBReceiverSensor(coordinator, config_entry, *spec) for spec in new
            )

    _add_receiver_sensors()
    config_entry.async_on_unload(coordinator.async_add_listener(_add_receiver_sensors))


class ADSBSensorBase(CoordinatorEntity, SensorEntity):
    """Base class for ADSB sensors."""
    
    def __init__(
        self,
        coordinator: ADSBDataUpdateCoordinator,
        config_entry: ConfigEntry,
        sensor_type: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.config_entry = config_entry
        self.sensor_type = sensor_type
        
        # Entity attributes
        self._attr_unique_id = f"{config_entry.entry_id}_{sensor_type}"
        # Stable key the dashboard card uses to find this entity
        self._attr_translation_key = sensor_type
        # Only used when the entity is first registered (see const.py)
        self.entity_id = f"sensor.{SUGGESTED_OBJECT_IDS[sensor_type]}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, config_entry.entry_id)},
            name=f"ADSB Tracker ({coordinator.source_label})",
            manufacturer="ADSB Aircraft Tracker",
            model="Aircraft Tracker",
            sw_version=INTEGRATION_VERSION,
            configuration_url=coordinator.configuration_url,
        )

    # False on sensors whose state is not the live aircraft list (database
    # status, logbook): those never carry the adsb.fi credit
    _live_data = True

    @property
    def attribution(self) -> str | None:
        """"Data from adsb.fi" while the aircraft list is theirs, else nothing."""
        return self.coordinator.attribution if self._live_data else None



class ADSBClosestAircraftSensor(ADSBSensorBase):
    """Sensor for closest aircraft details."""
    
    def __init__(
        self,
        coordinator: ADSBDataUpdateCoordinator,
        config_entry: ConfigEntry
    ) -> None:
        """Initialize closest aircraft sensor."""
        super().__init__(coordinator, config_entry, "closest_aircraft")
        self._attr_name = "ADSB Closest Aircraft"
        self._attr_icon = "mdi:airplane-marker"
        
    @property
    def native_value(self) -> str | None:
        """Return the closest aircraft identifier."""
        aircraft = self._get_closest_aircraft()
        if not aircraft:
            return "No aircraft"
        
        # Return the best available identifier
        if aircraft.get("flight"):
            return aircraft["flight"]
        elif aircraft.get("tail") and aircraft["tail"] != "Unknown":
            return aircraft["tail"]
        else:
            return aircraft.get("hex", "Unknown")
    
    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return closest aircraft details as attributes."""
        aircraft = self._get_closest_aircraft()
        if not aircraft:
            return {"status": "No aircraft detected"}
        
        return {
            "hex": aircraft.get("hex"),
            "source": aircraft.get("source"),
            "uat": aircraft.get("uat", False),
            "tail": aircraft.get("tail"),
            "flight": aircraft.get("flight"),
            "distance_mi": aircraft.get("distance_mi"),
            "distance_display": self.coordinator.format_distance(aircraft.get("distance_mi")),
            "altitude_ft": aircraft.get("altitude_ft"),
            "speed_kts": aircraft.get("speed_kts"),
            "altitude_display": self.coordinator.format_altitude(aircraft.get("altitude_ft")),
            "speed_display": self.coordinator.format_speed(aircraft.get("speed_kts")),
            "heading": aircraft.get("heading"),
            "vertical_rate_fpm": aircraft.get("vertical_rate_fpm", 0),
            "on_ground": aircraft.get("on_ground", False),
            "aircraft_type": aircraft.get("aircraft_type"),
            "description": aircraft.get("description"),
            "operator": aircraft.get("operator"),
            "owner": aircraft.get("owner"),
            "year": aircraft.get("year"),
            "squawk": aircraft.get("squawk"),
            "emergency": aircraft.get("emergency"),
            "route_origin": aircraft.get("route_origin"),
            "route_origin_name": aircraft.get("route_origin_name"),
            "route_destination": aircraft.get("route_destination"),
            "route_destination_name": aircraft.get("route_destination_name"),
            "alert_category": aircraft.get("alert_category"),
            "alert_icon": aircraft.get("alert_icon"),
            "photo_thumbnail": aircraft.get("photo_thumbnail"),
            "photo_large": aircraft.get("photo_large"),
            "photo_link": aircraft.get("photo_link"),
            "photo_photographer": aircraft.get("photo_photographer"),
        }
    
    def _get_closest_aircraft(self) -> dict[str, Any] | None:
        """Get the closest aircraft from coordinator data."""
        if not self.coordinator.data or not self.coordinator.data.get("aircraft"):
            return None
        
        nearest = self.coordinator.nearest_aircraft(1)
        return nearest[0] if nearest else None


class ADSBTopAircraftSensor(ADSBSensorBase):
    """Sensor for top 5 closest aircraft."""

    def __init__(
        self,
        coordinator: ADSBDataUpdateCoordinator,
        config_entry: ConfigEntry
    ) -> None:
        """Initialize top aircraft sensor."""
        super().__init__(coordinator, config_entry, "top_aircraft")
        self._attr_name = "ADSB Nearest 5 Aircraft"
        self._attr_icon = "mdi:format-list-numbered"

    @property
    def native_value(self) -> str | None:
        """Return summary of top aircraft."""
        if not self.coordinator.data or not self.coordinator.data.get("aircraft"):
            return "No aircraft detected"

        aircraft_list = self.coordinator.nearest_aircraft(5)
        count = len(aircraft_list)

        if count == 0:
            return "No aircraft detected"
        elif count == 1:
            return "1 aircraft detected"
        else:
            return f"{count} aircraft detected"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return top 5 aircraft as attributes."""
        if not self.coordinator.data or not self.coordinator.data.get("aircraft"):
            return {"status": "No aircraft detected"}

        aircraft_list = self.coordinator.nearest_aircraft(5)
        attributes = {}

        for i, aircraft in enumerate(aircraft_list, 1):
            attributes[f"aircraft_{i}"] = {
                "hex": aircraft.get("hex"),
                "source": aircraft.get("source"),
                "uat": aircraft.get("uat", False),
                "tail": aircraft.get("tail"),
                "flight": aircraft.get("flight"),
                "distance_mi": aircraft.get("distance_mi"),
                "distance_display": self.coordinator.format_distance(aircraft.get("distance_mi")),
                "altitude_ft": aircraft.get("altitude_ft"),
                "speed_kts": aircraft.get("speed_kts"),
                "altitude_display": self.coordinator.format_altitude(aircraft.get("altitude_ft")),
                "speed_display": self.coordinator.format_speed(aircraft.get("speed_kts")),
                "heading": aircraft.get("heading"),
                "aircraft_type": aircraft.get("aircraft_type"),
                "description": aircraft.get("description"),
                "operator": aircraft.get("operator"),
                "owner": aircraft.get("owner"),
                "squawk": aircraft.get("squawk"),
                "emergency": aircraft.get("emergency"),
                "nav_altitude": aircraft.get("nav_altitude"),
                "nav_heading": aircraft.get("nav_heading"),
                "vertical_rate_fpm": aircraft.get("vertical_rate_fpm", 0),
                "latitude": aircraft.get("latitude"),
                "longitude": aircraft.get("longitude"),
                "route_origin": aircraft.get("route_origin"),
                "route_origin_name": aircraft.get("route_origin_name"),
                "route_destination": aircraft.get("route_destination"),
                "route_destination_name": aircraft.get("route_destination_name"),
                "alert_category": aircraft.get("alert_category"),
                "alert_icon": aircraft.get("alert_icon"),
                "photo_thumbnail": aircraft.get("photo_thumbnail"),
                "photo_large": aircraft.get("photo_large"),
                "photo_link": aircraft.get("photo_link"),
                "photo_photographer": aircraft.get("photo_photographer"),
            }

        return attributes


class ADSBMilitaryDetailsSensor(ADSBSensorBase):
    """Sensor for military aircraft details and detection reasons."""

    # Unbounded per-aircraft list: same recorder concern as the all-aircraft sensor
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(
        self,
        coordinator: ADSBDataUpdateCoordinator,
        config_entry: ConfigEntry
    ) -> None:
        """Initialize military details sensor."""
        super().__init__(coordinator, config_entry, "military_details")
        self._attr_name = "ADSB Military Aircraft Details"
        self._attr_icon = "mdi:information-outline"
        
    @property
    def native_value(self) -> str | None:
        """Return summary of military aircraft detection."""
        if not self.coordinator.data or not self.coordinator.data.get("aircraft"):
            return "No aircraft data available"

        aircraft_list = self.coordinator.data["aircraft"]
        military_aircraft = self.coordinator.detect_military_aircraft(aircraft_list)

        if not military_aircraft:
            return f"No military aircraft detected (scanned {len(aircraft_list)} aircraft)"

        return f"Military aircraft detected: {len(military_aircraft)} aircraft"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return military aircraft details as attributes."""
        if not self.coordinator.data or not self.coordinator.data.get("aircraft"):
            return {"status": "No aircraft data"}

        aircraft_list = self.coordinator.data["aircraft"]
        military_aircraft = self.coordinator.detect_military_aircraft(aircraft_list)
        
        attributes = {
            "total_aircraft": len(aircraft_list),
            "military_count": len(military_aircraft),
            "detection_method": "database_only",
            "scan_time": self.coordinator.data.get("last_update"),
        }
        
        if military_aircraft:
            attributes["summary"] = f"Detected {len(military_aircraft)} military aircraft:"
            
            for i, aircraft in enumerate(military_aircraft, 1):
                aircraft_info = {
                    "hex": aircraft.get("hex"),
                    "source": aircraft.get("source"),
                    "uat": aircraft.get("uat", False),
                    "tail": aircraft.get("tail", "Unknown"),
                    "flight": aircraft.get("flight") or "",
                    "distance_mi": aircraft.get("distance_mi", 0),
                    "distance_display": self.coordinator.format_distance(aircraft.get("distance_mi")),
                    "altitude_ft": aircraft.get("altitude_ft", 0),
                    "speed_kts": aircraft.get("speed_kts", 0),
                    "altitude_display": self.coordinator.format_altitude(aircraft.get("altitude_ft")),
                    "speed_display": self.coordinator.format_speed(aircraft.get("speed_kts")),
                    "aircraft_type": aircraft.get("aircraft_type", ""),
                    "description": aircraft.get("description", "Unknown aircraft"),
                    "operator": aircraft.get("operator", ""),
                    "squawk": aircraft.get("squawk", ""),
                    "detection_reasons": aircraft.get("_detection_reasons", []),
                    "alert_category": aircraft.get("alert_category"),
                    "alert_icon": aircraft.get("alert_icon"),
                    "photo_thumbnail": aircraft.get("photo_thumbnail"),
                    "photo_large": aircraft.get("photo_large"),
                    "photo_link": aircraft.get("photo_link"),
                    "photo_photographer": aircraft.get("photo_photographer"),
                }
                attributes[f"military_{i}"] = aircraft_info
        else:
            attributes["summary"] = f"No military aircraft detected out of {len(aircraft_list)} scanned"
            
        return attributes


class ADSBNotableAircraftSensor(ADSBSensorBase):
    """Police, air ambulance, government, firefighting and coast guard aircraft in range."""

    # Per-aircraft list: same recorder concern as the all-aircraft sensor
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(
        self,
        coordinator: ADSBDataUpdateCoordinator,
        config_entry: ConfigEntry
    ) -> None:
        """Initialize notable aircraft sensor."""
        super().__init__(coordinator, config_entry, "notable_aircraft")
        self._attr_name = "ADSB Notable Aircraft"
        self._attr_icon = "mdi:airplane-search"
        self._attr_native_unit_of_measurement = "aircraft"

    def _notable(self) -> list[dict[str, Any]]:
        if not self.coordinator.data:
            return []
        return self.coordinator.notable_aircraft(self.coordinator.data.get("aircraft"))

    @property
    def native_value(self) -> int:
        """Return how many notable aircraft are in range."""
        return len(self._notable())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the count per group, the aircraft, and the database status."""
        aircraft_list = self._notable()
        counts = dict.fromkeys(notable.GROUPS, 0)
        for aircraft in aircraft_list:
            counts[aircraft["alert_category"]] += 1
        status = self.coordinator.get_notable_database_status()
        return {
            **counts,
            "aircraft": [
                {
                    "hex": aircraft.get("hex"),
                    "source": aircraft.get("source"),
                    "uat": aircraft.get("uat", False),
                    "tail": aircraft.get("tail", "Unknown"),
                    "flight": aircraft.get("flight") or "",
                    "alert_category": aircraft.get("alert_category"),
                    "alert_icon": aircraft.get("alert_icon"),
                    "category_name": notable.GROUP_NAMES.get(aircraft.get("alert_category")),
                    "military": self.coordinator.is_military(aircraft.get("hex")),
                    "distance_mi": aircraft.get("distance_mi"),
                    "distance_display": self.coordinator.format_distance(aircraft.get("distance_mi")),
                    "altitude_ft": aircraft.get("altitude_ft"),
                    "speed_kts": aircraft.get("speed_kts"),
                    "altitude_display": self.coordinator.format_altitude(aircraft.get("altitude_ft")),
                    "speed_display": self.coordinator.format_speed(aircraft.get("speed_kts")),
                    "aircraft_type": aircraft.get("aircraft_type"),
                    "description": aircraft.get("description"),
                    "operator": aircraft.get("operator"),
                    "owner": aircraft.get("owner"),
                    "photo_thumbnail": aircraft.get("photo_thumbnail"),
                    "photo_large": aircraft.get("photo_large"),
                    "photo_link": aircraft.get("photo_link"),
                    "photo_photographer": aircraft.get("photo_photographer"),
                }
                for aircraft in aircraft_list
            ],
            "database_loaded": status["database_loaded"],
            "database_size": status["database_size"],
            "database_groups": status["groups"],
            "database_updated": status["last_updated"],
            "source": "plane-alert-db (sdr-enthusiasts)",
        }


class ADSBAllAircraftSensor(ADSBSensorBase):
    """Sensor for all tracked aircraft with complete details."""

    # One entry per aircraft (~500 bytes each) passes the recorder's 16 KB
    # attribute limit at ~30 aircraft, logging a warning every poll and
    # storing nothing (#6). The attributes stay available live (templates,
    # cards and the LLM tools read the state machine) but are not written
    # to history, where a per-poll snapshot of every aircraft has no use.
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, coordinator: ADSBDataUpdateCoordinator, config_entry: ConfigEntry) -> None:
        """Initialize all aircraft sensor."""
        super().__init__(coordinator, config_entry, "all_aircraft")
        self._attr_name = "ADSB All Aircraft"
        self._attr_icon = "mdi:airplane-outline"
        
    @property
    def native_value(self) -> str | None:
        """Return summary of all aircraft data."""
        if not self.coordinator.data:
            return "No data"
        
        aircraft_list = self.coordinator.data.get("aircraft", [])
        aircraft_count = len(aircraft_list)
        
        if aircraft_count == 0:
            return "No aircraft"
        
        # Find closest aircraft for summary
        closest_distance = min((a.get("distance_mi", 999) for a in aircraft_list if a.get("distance_mi")), default=999)
        if closest_distance < 999:
            closest_formatted = self.coordinator.format_distance(closest_distance)
            return f"{aircraft_count} aircraft (closest: {closest_formatted})"
        else:
            return f"{aircraft_count} aircraft"
        
    @property 
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return all aircraft details as attributes."""
        if not self.coordinator.data or not self.coordinator.data.get("aircraft"):
            return {
                "status": "No aircraft detected",
                "data_source": self.coordinator.active_source,
                "distance_unit": self.coordinator.get_distance_unit(),
                "distance_limit_mi": self.coordinator.distance_limit,
            }
        
        aircraft_list = self.coordinator.data["aircraft"]
        # Distance filter information
        distance_limit = self.coordinator.distance_limit
        if distance_limit > 0:
            distance_text = f"within {self.coordinator.format_distance(distance_limit)}"
        else:
            distance_text = "all ranges"

        attributes = {
            "total_aircraft": len(aircraft_list),
            "distance_filter": distance_text,
            # For the radar card: the label of the distance unit in use (mi,
            # km or nm) and the range limit in miles (0 = none)
            "distance_unit": self.coordinator.get_distance_unit(),
            "distance_limit_mi": distance_limit,
            # What the last poll used: "local" (the feeder), "adsbfi", or
            # "merged" (the feeder's list with adsb.fi's merged in)
            "data_source": self.coordinator.active_source,
            "last_update": self.coordinator.data.get("last_update"),
            # Aircraft heard only on 978 MHz (UAT); None when that list isn't read
            "uat_count": self.coordinator.data.get("uat_count"),
            # The feeder's own figures from stats.json (also sensors); {} if none
            "receiver": self.coordinator.data.get("receiver") or {},
            "total_messages": self.coordinator.data.get("total_messages"),
            "source_url": (
                # The feeder's, also for a merged list; adsb.fi when the
                # list is theirs alone
                (self.coordinator.adsb_url or ADSBFI_HOME_URL)
                if self.coordinator.active_source != SOURCE_ADSBFI
                else ADSBFI_HOME_URL
            ),
        }
        
        # Add each aircraft with full details
        for i, aircraft in enumerate(aircraft_list, 1):
            aircraft_info = {
                "hex": aircraft.get("hex"),
                "source": aircraft.get("source"),
                "uat": aircraft.get("uat", False),
                "tail": aircraft.get("tail"),
                "flight": aircraft.get("flight") or "",
                "distance_mi": aircraft.get("distance_mi"),
                "distance_display": self.coordinator.format_distance(aircraft.get("distance_mi")),
                "altitude_ft": aircraft.get("altitude_ft"),
                "speed_kts": aircraft.get("speed_kts"),
                "altitude_display": self.coordinator.format_altitude(aircraft.get("altitude_ft")),
                "speed_display": self.coordinator.format_speed(aircraft.get("speed_kts")),
                "heading": aircraft.get("heading"),
                "aircraft_type": aircraft.get("aircraft_type"),
                "description": aircraft.get("description", "Unknown aircraft"),
                "operator": aircraft.get("operator", ""),
                "squawk": aircraft.get("squawk", ""),
                "vertical_rate_fpm": aircraft.get("vertical_rate_fpm", 0),
                "latitude": aircraft.get("latitude"),
                "longitude": aircraft.get("longitude"),
                "route_origin": aircraft.get("route_origin"),
                "route_origin_name": aircraft.get("route_origin_name"),
                "route_destination": aircraft.get("route_destination"),
                "route_destination_name": aircraft.get("route_destination_name"),
                "alert_category": aircraft.get("alert_category"),
                "alert_icon": aircraft.get("alert_icon"),
                "photo_thumbnail": aircraft.get("photo_thumbnail"),
                "photo_large": aircraft.get("photo_large"),
                "photo_link": aircraft.get("photo_link"),
                "photo_photographer": aircraft.get("photo_photographer"),
            }
            attributes[f"aircraft_{i}"] = aircraft_info
            
        return attributes


class ADSBMilitaryDatabaseStatusSensor(ADSBSensorBase):
    """Sensor for military database status monitoring."""

    _live_data = False
    
    def __init__(
        self,
        coordinator: ADSBDataUpdateCoordinator,
        config_entry: ConfigEntry
    ) -> None:
        """Initialize database status sensor."""
        super().__init__(coordinator, config_entry, "military_database_status")
        self._attr_name = "ADSB Military Database Status"
        self._attr_icon = "mdi:database-check"
        self._attr_native_unit_of_measurement = "aircraft"
    
    @property
    def native_value(self) -> int | None:
        """Return the number of aircraft in the military database."""
        db_status = self.coordinator.get_military_database_status()
        return db_status.get("database_size", 0)
    
    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return database status attributes."""
        db_status = self.coordinator.get_military_database_status()
        
        return {
            "database_loaded": db_status.get("database_loaded", False),
            "database_size": db_status.get("database_size", 0),
            "last_updated": db_status.get("last_updated"),
            "last_updated_friendly": db_status.get("last_updated_friendly", "Never"),
            "aircraft_database_size": db_status.get("aircraft_database_size", 0),
            "source": "tar1090-db",
            "update_interval": "24 hours",
            "status": "OK" if db_status.get("database_loaded", False) else "Database not loaded",
        }


# figure (see receiver_stats.py), name, unit, icon, decimals
RECEIVER_SENSORS: tuple[tuple[str, str, str, str, int], ...] = (
    ("message_rate", "Message Rate", "msg/s", "mdi:pulse", 1),
    ("local_message_rate", "Local Message Rate", "msg/s", "mdi:antenna", 1),
    ("remote_message_rate", "Remote Message Rate", "msg/s", "mdi:lan", 1),
    ("signal", "Signal", "dBFS", "mdi:signal", 1),
    ("peak_signal", "Peak Signal", "dBFS", "mdi:signal-cellular-3", 1),
    ("noise", "Noise", "dBFS", "mdi:waveform", 1),
    ("strong_signals", "Strong Signals", "%", "mdi:signal-cellular-outline", 1),
    ("gain", "Gain", "dB", "mdi:tune-vertical", 1),
    ("samples_dropped", "Samples Dropped", "samples", "mdi:water-off", 0),
    ("max_range", "Max Range", UnitOfLength.KILOMETERS, "mdi:radar", 1),
)


class ADSBReceiverSensor(ADSBSensorBase):
    """One figure from the feeder's stats.json, over the last minute."""

    _live_data = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: ADSBDataUpdateCoordinator,
        config_entry: ConfigEntry,
        figure: str,
        name: str,
        unit: str,
        icon: str,
        decimals: int,
    ) -> None:
        super().__init__(coordinator, config_entry, f"receiver_{figure}")
        self._figure = figure
        self._attr_name = f"ADSB Receiver {name}"
        self._attr_icon = icon
        self._attr_native_unit_of_measurement = unit
        self._attr_suggested_display_precision = decimals
        if figure == "max_range":
            self._attr_device_class = SensorDeviceClass.DISTANCE

    @property
    def _figures(self) -> dict[str, float]:
        return (self.coordinator.data or {}).get("receiver") or {}

    @property
    def available(self) -> bool:
        return super().available and self._figure in self._figures

    @property
    def native_value(self) -> float | None:
        return self._figures.get(self._figure)


def _when(ts: int | None) -> str | None:
    """Unix time -> ISO timestamp in Home Assistant's time zone."""
    if ts is None:
        return None
    return dt_util.as_local(dt_util.utc_from_timestamp(ts)).isoformat()


class ADSBLogbookSensorBase(ADSBSensorBase):
    """A logbook summary; reads the coordinator's in-memory logbook."""

    SENSOR_TYPE = ""
    NAME = ""
    ICON = ""
    _live_data = False

    def __init__(
        self, coordinator: ADSBDataUpdateCoordinator, config_entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, config_entry, self.SENSOR_TYPE)
        self._attr_name = self.NAME
        self._attr_icon = self.ICON

    @property
    def logbook(self):
        return self.coordinator.logbook

    @property
    def available(self) -> bool:
        # Summaries come from memory, so they stay valid while the feeder
        # is briefly unreachable
        return self.logbook is not None and self.logbook.ready


class ADSBLogbookUniqueTodaySensor(ADSBLogbookSensorBase):
    """Different airframes seen today (local day)."""

    SENSOR_TYPE = "logbook_unique_today"
    NAME = "ADSB Unique Aircraft Today"
    ICON = "mdi:airplane-clock"
    _attr_native_unit_of_measurement = "aircraft"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"per_hour", "top_types"})

    @property
    def native_value(self) -> int:
        return self.logbook.unique_today

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        logbook = self.logbook
        yesterday = logbook.day - timedelta(days=1)
        busiest = logbook.busiest_day()
        return {
            "per_hour": logbook.unique_per_hour(),
            "yesterday": logbook.unique_on(yesterday),
            "last_7_days": logbook.unique_last_7_days(),
            "busiest_day": busiest[0] if busiest else None,
            "busiest_day_count": busiest[1] if busiest else None,
            "logging_since": logbook.start_day.isoformat(),
            # Of today's aircraft, those heard on 978 MHz (UAT) only
            "uat_today": logbook.uat_today,
            "top_types": [
                {
                    "aircraft_type": type_code,
                    "description": self.coordinator.get_aircraft_type_info(
                        type_code
                    ).get("description"),
                    "count": count,
                }
                for type_code, count in logbook.top_types()
            ],
        }


class ADSBLogbookTypesSeenSensor(ADSBLogbookSensorBase):
    """Distinct aircraft types this receiver has ever seen."""

    SENSOR_TYPE = "logbook_types_seen"
    NAME = "ADSB Types Seen"
    ICON = "mdi:airplane-search"
    _attr_native_unit_of_measurement = "types"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"latest"})

    @property
    def native_value(self) -> int:
        return len(self.logbook.types)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "latest": [
                {
                    "aircraft_type": t.type_code,
                    "description": self.coordinator.get_aircraft_type_info(
                        t.type_code
                    ).get("description"),
                    "first_seen": _when(t.first_seen),
                    "hex": t.hex,
                    "registration": t.registration,
                    "callsign": t.callsign,
                }
                for t in self.logbook.latest_types()
            ],
            "baseline_over": self.logbook.baseline_over,
        }


class ADSBLogbookNewTypesTodaySensor(ADSBLogbookSensorBase):
    """Types seen for the first time today (after the baseline days)."""

    SENSOR_TYPE = "logbook_new_types_today"
    NAME = "ADSB New Types Today"
    ICON = "mdi:new-box"
    _attr_native_unit_of_measurement = "types"
    _unrecorded_attributes = frozenset({"types"})

    @property
    def native_value(self) -> int:
        return len(self.logbook.new_types_today())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "types": [
                {
                    "aircraft_type": t.type_code,
                    "description": self.coordinator.get_aircraft_type_info(
                        t.type_code
                    ).get("description"),
                    "first_seen": _when(t.first_seen),
                    "hex": t.hex,
                    "registration": t.registration,
                    "callsign": t.callsign,
                }
                for t in self.logbook.new_types_today()
            ],
        }


class ADSBLogbookRecordSensorBase(ADSBLogbookSensorBase):
    """A personal record, with the aircraft that set it."""

    RECORD = ""

    @property
    def _record(self):
        return self.logbook.records.get(self.RECORD)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        record = self._record
        if record is None:
            return None
        return {**record.as_dict(), "when": _when(record.ts)}


class ADSBLogbookRecordFurthestSensor(ADSBLogbookRecordSensorBase):
    """Furthest aircraft position received (ADS-B positions only)."""

    SENSOR_TYPE = "logbook_record_furthest"
    NAME = "ADSB Record Furthest"
    ICON = "mdi:map-marker-distance"
    RECORD = "furthest"

    @property
    def native_unit_of_measurement(self) -> str:
        return self.coordinator.get_distance_unit()

    @property
    def native_value(self) -> float | None:
        record = self._record
        if record is None:
            return None
        return round(self.coordinator.convert_distance(record.value), 1)


class ADSBLogbookRecordLowestOverheadSensor(ADSBLogbookRecordSensorBase):
    """Lowest airborne aircraft within about 2 miles (3 km)."""

    SENSOR_TYPE = "logbook_record_lowest_overhead"
    NAME = "ADSB Record Lowest Overhead"
    ICON = "mdi:airplane-landing"
    RECORD = "lowest_overhead"

    @property
    def native_unit_of_measurement(self) -> str:
        return self.coordinator.units.altitude_label

    @property
    def native_value(self) -> int | None:
        record = self._record
        if record is None:
            return None
        return int(round(record.value * self.coordinator.units.altitude_factor))


LOGBOOK_SENSORS = (
    ADSBLogbookUniqueTodaySensor,
    ADSBLogbookTypesSeenSensor,
    ADSBLogbookNewTypesTodaySensor,
    ADSBLogbookRecordFurthestSensor,
    ADSBLogbookRecordLowestOverheadSensor,
)
