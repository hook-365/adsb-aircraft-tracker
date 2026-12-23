"""The logbook over the websocket API: what the Logbook Browser card asks.

Read-only. A query flushes the logbook first, so today's aircraft are in the
answer, then reads the file; nothing is kept in a sensor.
"""
from __future__ import annotations

from datetime import date
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from .aircraft_logbook import SEARCH_FLAGGED, SEARCH_MAX_ROWS, SEARCH_UAT
from .const import DOMAIN

SEARCH_COMMAND = f"{DOMAIN}/logbook/search"
DETAILS_COMMAND = f"{DOMAIN}/aircraft/details"
# An ICAO address, or a non-ICAO one (TIS-B, anonymous) with its "~"
_HEX = vol.All(str, vol.Match(r"^~?[0-9a-fA-F]{6}$"))
_REGISTERED = f"{DOMAIN}_logbook_api"


def _iso_day(value: Any) -> str:
    """An ISO date, given back as text."""
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as err:
        raise vol.Invalid("not a date (YYYY-MM-DD)") from err


@callback
def async_setup_logbook_api(hass: HomeAssistant) -> None:
    """Register the commands, once."""
    if hass.data.get(_REGISTERED):
        return
    hass.data[_REGISTERED] = True
    websocket_api.async_register_command(hass, ws_logbook_search)
    websocket_api.async_register_command(hass, ws_aircraft_details)


def _coordinator(hass: HomeAssistant, device_id: str | None):
    """The tracker a card points at, or the first one with a logbook."""
    entries = hass.data.get(DOMAIN, {})
    if device_id:
        device = dr.async_get(hass).async_get(device_id)
        wanted = device.config_entries if device else set()
    else:
        wanted = set(entries)
    found = [
        entries[entry_id]["coordinator"]
        for entry_id in entries
        if entry_id in wanted and isinstance(entries[entry_id], dict)
        and "coordinator" in entries[entry_id]
    ]
    with_logbook = [c for c in found if getattr(c, "logbook", None) is not None]
    return (with_logbook or found or [None])[0]


@websocket_api.websocket_command(
    {
        vol.Required("type"): SEARCH_COMMAND,
        vol.Optional("device_id"): str,
        vol.Optional("query", default=""): vol.All(str, vol.Length(max=40)),
        vol.Optional("day_from"): _iso_day,
        vol.Optional("day_to"): _iso_day,
        vol.Optional("only"): vol.In([SEARCH_FLAGGED, SEARCH_UAT]),
        vol.Optional("limit", default=25): vol.All(int, vol.Range(min=1, max=SEARCH_MAX_ROWS)),
        vol.Optional("offset", default=0): vol.All(int, vol.Range(min=0)),
    }
)
@websocket_api.async_response
async def ws_logbook_search(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Search the per-day sightings of one tracker's logbook."""
    coordinator = _coordinator(hass, msg.get("device_id"))
    if coordinator is None:
        connection.send_error(msg["id"], "not_found", "No ADSB tracker found")
        return
    if coordinator.logbook is None:
        connection.send_error(
            msg["id"], "logbook_off", "The logbook is not turned on for this tracker"
        )
        return
    criteria = {
        key: msg[key]
        for key in ("query", "day_from", "day_to", "only", "limit", "offset")
        if key in msg
    }
    try:
        found = await coordinator.async_search_logbook(**criteria)
    except Exception as err:  # noqa: BLE001 - a broken file is an answer, not a crash
        connection.send_error(msg["id"], "search_failed", str(err) or type(err).__name__)
        return
    connection.send_result(msg["id"], found)


@websocket_api.websocket_command(
    {
        vol.Required("type"): DETAILS_COMMAND,
        vol.Required("hex"): _HEX,
        vol.Optional("device_id"): str,
    }
)
@websocket_api.async_response
async def ws_aircraft_details(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """One aircraft for the details dialog: as tracked now, plus its history."""
    coordinator = _coordinator(hass, msg.get("device_id"))
    if coordinator is None:
        connection.send_error(msg["id"], "not_found", "No ADSB tracker found")
        return
    try:
        found = await coordinator.async_aircraft_details(msg["hex"])
    except Exception as err:  # noqa: BLE001 - an answer, not a crash
        connection.send_error(msg["id"], "details_failed", str(err) or type(err).__name__)
        return
    connection.send_result(msg["id"], found)
