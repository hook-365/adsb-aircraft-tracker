"""ADSB Aircraft Tracker integration for Home Assistant."""
from __future__ import annotations

import hashlib
import logging
import os
from datetime import timedelta

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.service import (
    async_register_admin_service,
    async_set_service_schema,
)
import voluptuous as vol
import homeassistant.helpers.config_validation as cv

from .const import (
    DOMAIN,
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    CONF_ROUTE_API_CONTACT,
    CONF_AIRCRAFT_PHOTOS,
    DEFAULT_AIRCRAFT_PHOTOS,
    ALERT_KINDS,
    MAX_SNOOZE_MINUTES,
    INTEGRATION_VERSION,
    OVERHEAD_DIAGRAM_URL,
    MILITARY_DB_REFRESH_INTERVAL,
    LOGBOOK_FLUSH_INTERVAL,
)
from .coordinator import ADSBDataUpdateCoordinator, clear_local_failures
from .notify import ADSBNotificationManager
from .database_updater import async_setup_database_services

from .photo_client import PhotoClient
from .route_client import RouteClient
from .state_client import StateClient
from .logbook_api import async_setup_logbook_api
from .intent import async_remove_intents, async_setup_intents

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]

CARD_URL = f"/{DOMAIN}/adsb-aircraft-tracker-card.js"
# Airport and runway outlines for the radar card (OurAirports, public domain;
# rebuilt with scripts/update-airports.sh). The card fetches it once per page.
AIRPORTS_URL = f"/{DOMAIN}/airports.json"


def _file_digest(path: str) -> str:
    """Short content hash of a file (cache-buster)."""
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()[:8]


async def _async_register_card(hass: HomeAssistant) -> None:
    """Serve the dashboard card and load it on every frontend, once."""
    if hass.data.get(f"{DOMAIN}_card_registered"):
        return
    hass.data[f"{DOMAIN}_card_registered"] = True
    frontend_dir = os.path.join(os.path.dirname(__file__), "frontend")
    path = os.path.join(frontend_dir, "adsb-aircraft-tracker-card.js")
    # The overhead-cone diagram shown in the notification options dialog
    diagram = os.path.join(frontend_dir, "overhead-cone.svg")
    airports = os.path.join(frontend_dir, "airports.json")
    try:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths(
            [
                StaticPathConfig(CARD_URL, path, cache_headers=False),
                StaticPathConfig(OVERHEAD_DIAGRAM_URL, diagram, cache_headers=False),
                StaticPathConfig(AIRPORTS_URL, airports, cache_headers=False),
            ]
        )
    except ImportError:  # HA < 2024.7
        hass.http.register_static_path(CARD_URL, path, cache_headers=False)
        hass.http.register_static_path(OVERHEAD_DIAGRAM_URL, diagram, cache_headers=False)
        hass.http.register_static_path(AIRPORTS_URL, airports, cache_headers=False)
    # Version + content hash bust browser caches when the card changes,
    # including dev builds that don't bump the version
    digest = await hass.async_add_executor_job(_file_digest, path)
    add_extra_js_url(hass, f"{CARD_URL}?v={INTEGRATION_VERSION}-{digest}")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up ADSB Aircraft Tracker from a config entry."""
    await _async_register_card(hass)
    async_setup_logbook_api(hass)

    # Create data coordinator (options override the original setup data)
    update_interval = timedelta(
        seconds=entry.options.get(
            CONF_UPDATE_INTERVAL,
            entry.data.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL),
        )
    )
    
    coordinator = ADSBDataUpdateCoordinator(
        hass=hass,
        config_entry=entry,
        update_interval=update_interval,
    )
    
    # Open the logbook first, so the first poll is logged too
    await coordinator.async_setup_logbook()

    # Fetch initial data
    await coordinator.async_config_entry_first_refresh()
    
    # Create notification manager and route client
    notification_manager = ADSBNotificationManager(hass, coordinator, entry)
    route_client = RouteClient(
        hass,
        version=INTEGRATION_VERSION,
        contact=entry.options.get(CONF_ROUTE_API_CONTACT, ""),
    )
    _LOGGER.debug("Route lookups identify as %r", route_client.user_agent)
    coordinator.route_client = route_client
    if entry.options.get(CONF_AIRCRAFT_PHOTOS, DEFAULT_AIRCRAFT_PHOTOS):
        coordinator.photo_client = PhotoClient(
            hass,
            version=INTEGRATION_VERSION,
            contact=entry.options.get(CONF_ROUTE_API_CONTACT, ""),
        )
    state_client = StateClient(
        hass,
        version=INTEGRATION_VERSION,
        contact=entry.options.get(CONF_ROUTE_API_CONTACT, ""),
    )

    # Store coordinator, notification manager, route client, state client in hass data
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator": coordinator,
        "notification_manager": notification_manager,
        "route_client": route_client,
        "state_client": state_client,
    }
    
    # Setup platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    
    # Register services
    await _async_setup_services(hass, entry, coordinator)
    
    # Set up database update services
    await async_setup_database_services(hass)

    _async_setup_logbook_services(hass)

    # Set up voice/Assist intent handlers and services
    await async_setup_intents(hass)
    await _async_setup_voice_services(hass)

    # Set up notification monitoring
    coordinator.notification_manager = notification_manager
    # The Snooze button on a notification
    entry.async_on_unload(notification_manager.async_start())

    # Reload this entry when options change so new settings take effect
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    # Refresh the military database daily (it only loads once at startup
    # otherwise)
    async def _async_refresh_military_db(now) -> None:
        await coordinator._async_load_military_database()
        if coordinator.notable_enabled:
            await coordinator._async_load_notable_database()

    entry.async_on_unload(
        async_track_time_interval(
            hass, _async_refresh_military_db, MILITARY_DB_REFRESH_INTERVAL
        )
    )

    if coordinator.logbook is not None:
        entry.async_on_unload(
            async_track_time_interval(
                hass, coordinator.async_flush_logbook, LOGBOOK_FLUSH_INTERVAL
            )
        )
        # Home Assistant does not unload entries when it stops, so write the
        # last minute here. Not async_listen_once: that removes itself when
        # it fires, and the unsubscribe on a later unload would log an error
        entry.async_on_unload(
            hass.bus.async_listen(
                EVENT_HOMEASSISTANT_STOP, coordinator.async_flush_logbook
            )
        )

    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_setup_services(hass: HomeAssistant, entry: ConfigEntry, coordinator: ADSBDataUpdateCoordinator) -> None:
    """Set up integration services."""
    
    async def refresh_data_service(call: ServiceCall) -> None:
        """Handle refresh data service call."""
        _LOGGER.info("Manual refresh requested for ADSB data")
        await coordinator.async_request_refresh()
        
    async def test_military_detection_service(call: ServiceCall) -> dict:
        """Handle test military detection service call."""
        if not coordinator.data or not coordinator.data.get("aircraft"):
            return {"error": "No aircraft data available"}

        aircraft_list = coordinator.data["aircraft"]
        military_aircraft = coordinator.detect_military_aircraft(aircraft_list)
        
        result = {
            "total_aircraft": len(aircraft_list),
            "military_detected": len(military_aircraft),
            "detection_method": "database_only",
            "military_aircraft": []
        }
        
        for aircraft in military_aircraft:
            result["military_aircraft"].append({
                "tail": aircraft.get("tail", "Unknown"),
                "flight": aircraft.get("flight", ""),
                "distance_mi": aircraft.get("distance_mi", 0),
                "detection_reasons": aircraft.get("_detection_reasons", []),
                "description": aircraft.get("description", ""),
            })
        
        _LOGGER.info("Military detection test: %d/%d aircraft detected", len(military_aircraft), len(aircraft_list))
        return result
    
    async def get_aircraft_details_service(call: ServiceCall) -> dict:
        """Handle get aircraft details service call."""
        hex_code = call.data.get("hex_code", "").lower()
        
        if not coordinator.data or not coordinator.data.get("aircraft"):
            return {"error": "No aircraft data available"}
        
        # Find aircraft by hex code
        for aircraft in coordinator.data["aircraft"]:
            if aircraft.get("hex", "").lower() == hex_code:
                return {
                    "found": True,
                    "aircraft": {
                        "hex": aircraft.get("hex"),
                        "tail": aircraft.get("tail"),
                        "flight": aircraft.get("flight"),
                        "distance_mi": aircraft.get("distance_mi"),
                        "altitude_ft": aircraft.get("altitude_ft"),
                        "speed_kts": aircraft.get("speed_kts"),
                        "heading": aircraft.get("heading"),
                        "aircraft_type": aircraft.get("aircraft_type"),
                        "description": aircraft.get("description"),
                        "operator": aircraft.get("operator"),
                        "squawk": aircraft.get("squawk"),
                        "emergency": aircraft.get("emergency"),
                        "latitude": aircraft.get("latitude"),
                        "longitude": aircraft.get("longitude"),
                    }
                }
        
        return {"found": False, "error": f"Aircraft with hex code {hex_code} not found"}
    
    async def load_military_database_service(call: ServiceCall) -> dict:
        """Handle manual military database loading service call."""
        _LOGGER.info("Manual military database load requested")
        await coordinator._async_load_military_database()
        status = coordinator.get_military_database_status()
        success = status["database_loaded"] and status["database_size"] > 0
        result = {
            "success": success,
            "database_size": status["database_size"],
            "message": "Database loaded successfully" if success else "Database load failed",
        }
        if coordinator.notable_enabled:
            # plane-alert-db (notable aircraft) is refreshed along with it
            await coordinator._async_load_notable_database()
            result["plane_alert_db_size"] = coordinator.get_notable_database_status()["database_size"]
        return result
    
    # Register services with the integration domain
    hass.services.async_register(
        DOMAIN,
        "refresh_data",
        refresh_data_service,
    )
    
    hass.services.async_register(
        DOMAIN,
        "test_military_detection",
        test_military_detection_service,
        supports_response=True,
    )
    
    hass.services.async_register(
        DOMAIN,
        "get_aircraft_details",
        get_aircraft_details_service,
        schema=vol.Schema({
            vol.Required("hex_code"): str,
        }),
        supports_response=True,
    )
    
    hass.services.async_register(
        DOMAIN,
        "load_military_database",
        load_military_database_service,
        supports_response=True,
    )

    async def snooze_alerts_service(call: ServiceCall) -> dict:
        """Silence alert kinds for a while (0 minutes = back on), on every feeder."""
        snoozed: dict[str, str] = {}
        for entry_data in hass.data.get(DOMAIN, {}).values():
            running = await entry_data["notification_manager"].async_snooze(
                call.data.get("alerts"),
                call.data.get("duration"),
                confirm=call.data.get("confirm", False),
            )
            snoozed.update({kind: until.isoformat() for kind, until in running.items()})
        return {"snoozed_until": snoozed}

    # Shared by every entry, so registered once
    if not hass.services.has_service(DOMAIN, "snooze_alerts"):
        hass.services.async_register(
            DOMAIN,
            "snooze_alerts",
            snooze_alerts_service,
            schema=vol.Schema({
                vol.Optional("duration"): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=MAX_SNOOZE_MINUTES)
                ),
                vol.Optional("alerts"): vol.All(cv.ensure_list, [vol.In(ALERT_KINDS)]),
                vol.Optional("confirm", default=False): cv.boolean,
            }),
            supports_response=SupportsResponse.OPTIONAL,
        )


def _async_setup_logbook_services(hass: HomeAssistant) -> None:
    """Register logbook_export and logbook_clear, once for every entry."""

    def logbook_coordinators(call: ServiceCall) -> list[ADSBDataUpdateCoordinator]:
        """The feeders a call is about: the one named, or all with a logbook."""
        entries = hass.data.get(DOMAIN, {})
        wanted = call.data.get("feeder")
        if wanted is not None and wanted not in entries:
            raise ServiceValidationError(
                f"No ADSB Aircraft Tracker feeder with the id {wanted}"
            )
        found = [
            data["coordinator"]
            for entry_id, data in entries.items()
            if wanted in (None, entry_id)
            and data["coordinator"].logbook is not None
        ]
        if not found:
            raise ServiceValidationError(
                "The logbook is not turned on. Turn it on in the integration's"
                " CONFIGURE → Logbook"
            )
        return found

    async def logbook_export_service(call: ServiceCall) -> dict:
        """Write the logbook to CSV or JSON files in the config directory."""
        files: list[str] = []
        rows = {"sightings": 0, "types": 0, "records": 0}
        for coordinator in logbook_coordinators(call):
            result = await coordinator.async_export_logbook(
                call.data["format"], call.data.get("days")
            )
            files.extend(result["files"])
            for table, count in result["rows"].items():
                rows[table] += count
        _LOGGER.info("Logbook exported to %s", ", ".join(files))
        return {"files": files, "rows": rows}

    async def logbook_clear_service(call: ServiceCall) -> dict:
        """Empty the per-day history; with everything, types and records too."""
        if not call.data["confirm"]:
            raise ServiceValidationError(
                "Nothing was cleared: set confirm to true to clear the logbook"
            )
        everything = call.data["everything"]
        removed = {"sightings": 0, "types": 0, "records": 0}
        for coordinator in logbook_coordinators(call):
            result = await coordinator.async_clear_logbook(everything)
            for table, count in result.items():
                removed[table] += count
        _LOGGER.info(
            "Logbook cleared (%s): %s",
            "everything" if everything else "aircraft only",
            removed,
        )
        return {"removed": removed}

    # They write to and delete from the config directory, so admins only
    if not hass.services.has_service(DOMAIN, "logbook_export"):
        async_register_admin_service(
            hass,
            DOMAIN,
            "logbook_export",
            logbook_export_service,
            schema=vol.Schema({
                vol.Optional("format", default="csv"): vol.In(("csv", "json")),
                vol.Optional("days"): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional("feeder"): cv.string,
            }),
            supports_response=SupportsResponse.OPTIONAL,
        )
    if not hass.services.has_service(DOMAIN, "logbook_clear"):
        async_register_admin_service(
            hass,
            DOMAIN,
            "logbook_clear",
            logbook_clear_service,
            schema=vol.Schema({
                vol.Required("confirm"): cv.boolean,
                vol.Optional("everything", default=False): cv.boolean,
                vol.Optional("feeder"): cv.string,
            }),
            supports_response=SupportsResponse.OPTIONAL,
        )


_SENTENCES_YAML = """\
language: en
intents:
  ADSBWhatPlane:
    data:
      - sentences:
          - "what plane is that"
          - "what aircraft is that"
          - "what is that plane"
          - "what is that aircraft"
          - "what plane is overhead"
          - "what aircraft is overhead"
          - "what's flying overhead"
          - "what is flying overhead"
          - "what plane just flew over"
          - "identify that plane"
          - "identify that aircraft"
          - "what's that flying"
          - "what kind of plane is that"
          - "tell me about that plane"
          - "what's that plane"
          - "what's up there"
          - "what flew over"
          - "what just flew by"
  ADSBNearestAircraft:
    data:
      - sentences:
          - "what is the closest aircraft"
          - "what is the nearest plane"
          - "what plane is closest to me"
          - "tell me about the nearest aircraft"
          - "what aircraft are nearby"
          - "are there any planes nearby"
          - "what planes are in the area"
          - "what planes can you see"
          - "any planes around"
          - "any aircraft nearby"
          - "what's nearby"
          - "what planes are near me"
          - "what do you see flying"
  ADSBMilitaryStatus:
    data:
      - sentences:
          - "are there any military aircraft"
          - "any military planes nearby"
          - "are there military planes"
          - "any military aircraft around"
          - "is there anything military flying"
          - "do you see any military planes"
          - "military aircraft status"
          - "any military flights"
  ADSBAircraftCount:
    data:
      - sentences:
          - "how many planes are being tracked"
          - "how many aircraft are there"
          - "how many planes are you tracking"
          - "how many aircraft can you see"
          - "aircraft count"
          - "how many planes"
          - "how many aircraft"
          - "how many planes are out there"
  ADSBAircraftRoute:
    data:
      - sentences:
          - "where is that plane going"
          - "where is that plane headed"
          - "where is that aircraft going"
          - "what is the route"
          - "where is it flying to"
          - "where is it going"
          - "what's the flight route"
          - "where did that plane come from"
  ADSBAircraftByType:
    data:
      - sentences:
          - "are there any {type} aircraft nearby"
          - "are there any {type} planes nearby"
          - "any {type} aircraft overhead"
          - "any {type} planes overhead"
          - "do you see any {type} aircraft"
          - "do you see any {type} planes"
          - "are there {type} aircraft around"
          - "are there {type} planes around"
          - "any {type} aircraft flying"
          - "any {type} planes flying"
          - "can you see any {type} aircraft"
          - "can you see any {type} planes"
  ADSBAircraftSuperlative:
    data:
      - sentences:
          - "what is the {query} aircraft"
          - "what is the {query} plane"
          - "what's the {query} plane"
          - "what's the {query} aircraft"
          - "which plane is the {query}"
          - "which aircraft is the {query}"
          - "what plane is {query}"
          - "what aircraft is {query}"
          - "show me the {query} aircraft"
          - "find the {query} plane"
lists:
  type:
    wildcard: true
  query:
    wildcard: true
"""


async def _async_setup_voice_services(hass: HomeAssistant) -> None:
    """Register voice/Assist related services."""

    async def install_sentences_service(call: ServiceCall) -> dict:
        """Write custom sentences YAML to config/custom_sentences/en/."""
        sentences_dir = hass.config.path("custom_sentences", "en")
        sentences_path = os.path.join(sentences_dir, "adsb_aircraft_tracker.yaml")

        def _write_file():
            os.makedirs(sentences_dir, exist_ok=True)
            existed = os.path.exists(sentences_path)
            with open(sentences_path, "w", encoding="utf-8") as f:
                f.write(_SENTENCES_YAML)
            return existed

        existed = await hass.async_add_executor_job(_write_file)
        action = "updated" if existed else "created"
        _LOGGER.info("ADSB voice sentences %s at %s", action, sentences_path)

        return {
            "path": sentences_path,
            "action": action,
        }

    # Writes into the config directory, so admins only
    if not hass.services.has_service(DOMAIN, "install_sentences"):
        async_register_admin_service(
            hass,
            DOMAIN,
            "install_sentences",
            install_sentences_service,
            supports_response=SupportsResponse.OPTIONAL,
        )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        entry_data = hass.data[DOMAIN].pop(entry.entry_id)
        # Write what the logbook collected since the last flush
        await entry_data["coordinator"].async_flush_logbook()
        # Intents are shared by every entry; drop them with the last one so a
        # later setup registers cleanly instead of "overwriting" (#6)
        if not hass.data[DOMAIN]:
            await async_remove_intents(hass)

    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete this feeder's logbook file when the integration entry is removed."""
    clear_local_failures(hass, entry.entry_id)
    path = hass.config.path(DOMAIN, f"logbook_{entry.entry_id}.db")

    def _remove() -> None:
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(path + suffix)
            except FileNotFoundError:
                pass

    await hass.async_add_executor_job(_remove)
