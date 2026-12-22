"""The integration end to end, inside a test Home Assistant.

A fake feeder (see conftest.py) serves five made-up aircraft; the tests set
the integration up the way a user would and look at what comes out.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import timedelta
from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Context
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.adsb_aircraft_tracker import alert_text
from custom_components.adsb_aircraft_tracker import sensor as sensor_module

from custom_components.adsb_aircraft_tracker.coordinator import (
    AircraftRegistry,
    RegistryEntry,
)
from custom_components.adsb_aircraft_tracker.const import (
    CONF_CLOSE_AIRCRAFT_ENABLED,
    CONF_EMERGENCY_NOTIFICATIONS,
    CONF_MILITARY_NOTIFICATIONS,
    CONF_NEW_TYPE_NOTIFICATIONS,
    CONF_NOTIFICATION_DEVICE,
    CONF_QUIET_ENABLED,
    CONF_QUIET_END,
    CONF_QUIET_START,
    EVENT_ALERT,
    CONF_DISTANCE_LIMIT,
    CONF_LOGBOOK_ENABLED,
    CONF_LOGBOOK_RETENTION_DAYS,
    CONF_UNITS,
    DOMAIN,
    EVENT_NEW_TYPE,
)
from custom_components.adsb_aircraft_tracker.aircraft_logbook import Logbook
from custom_components.adsb_aircraft_tracker.sensor import LOGBOOK_SENSORS

from .conftest import AIRCRAFT, FEEDER_URL, coordinator_of, make_entry, setup_entry


def entity_id(hass, entry, sensor_type: str) -> str | None:
    """Entity id of one of the integration's sensors, if it is registered."""
    return er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{sensor_type}"
    )


async def setup_logbook(hass, feeder, **options):
    """Set up with the logbook on, then poll once more with every aircraft
    moved a little: the furthest record needs a second position to confirm
    the first."""
    entry = await setup_entry(hass, **{CONF_LOGBOOK_ENABLED: True, **options})
    feeder([{**a, "lon": a["lon"] + 0.001} if "lon" in a else a for a in AIRCRAFT])
    await coordinator_of(hass, entry).async_refresh()
    await hass.async_block_till_done()
    return entry


def logbook_path(hass, entry) -> str:
    return hass.config.path(DOMAIN, f"logbook_{entry.entry_id}.db")


def count(path: str, table: str) -> int:
    db = sqlite3.connect(path)
    try:
        return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        db.close()


# -- setup and the aircraft list --------------------------------------------
async def test_setup_and_unload(hass, feeder):
    entry = await setup_entry(hass)

    assert entry.state is ConfigEntryState.LOADED
    coordinator = coordinator_of(hass, entry)
    assert coordinator.data["aircraft_count"] == len(AIRCRAFT)
    for sensor_type in ("closest_aircraft", "top_aircraft", "all_aircraft"):
        assert entity_id(hass, entry, sensor_type), sensor_type

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_aircraft_are_processed(hass, feeder):
    entry = await setup_entry(hass)
    aircraft = {a["hex"]: a for a in coordinator_of(hass, entry).data["aircraft"]}

    near = aircraft["a00001"]
    assert near["flight"] == "UAL123"  # padding stripped
    assert near["tail"] == "N12345"
    assert near["aircraft_type"] == "B738"
    assert near["altitude_ft"] == 3000
    assert near["speed_kts"] == 250
    assert near["distance_mi"] == pytest.approx(0.5, abs=0.1)
    assert near["position_derived"] is False

    # One degree of latitude is about 69 miles
    assert aircraft["a00002"]["distance_mi"] == pytest.approx(69.1, abs=0.2)
    assert aircraft["a00003"]["position_derived"] is True
    # No position: kept in the list, but without a distance
    assert aircraft["ae0004"]["distance_mi"] is None
    # readsb sends the string "ground" for taxiing aircraft
    assert aircraft["a00005"]["on_ground"] is True
    assert aircraft["a00005"]["altitude_ft"] == 0


async def test_closest_first(hass, feeder):
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)

    nearest = [a["hex"] for a in coordinator.nearest_aircraft()]
    assert nearest == ["a00005", "a00001", "a00002", "a00003"]
    # Aircraft without a position come last in the full list
    assert coordinator.data["aircraft"][-1]["hex"] == "ae0004"


async def test_distance_limit(hass, feeder):
    entry = await setup_entry(hass, **{CONF_DISTANCE_LIMIT: 100})
    hexes = {a["hex"] for a in coordinator_of(hass, entry).data["aircraft"]}

    # 147 miles away and "no position" are both outside a 100 mile limit
    assert hexes == {"a00001", "a00002", "a00005"}


async def test_military_detection(hass, feeder):
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)
    # The database downloads in the background; poll again once it is there
    await coordinator.async_refresh()
    aircraft = coordinator.data["aircraft"]

    military = coordinator.detect_military_aircraft(aircraft)
    assert [a["hex"] for a in military] == ["ae0004"]
    by_hex = {a["hex"]: a for a in aircraft}
    assert by_hex["ae0004"]["alert_category"] == "military"
    assert by_hex["a00001"]["alert_category"] is None


async def test_aircraft_database_fills_what_the_feeder_leaves_out(hass, feeder):
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)
    feeder([
        # Tail and type from the feeder, owner and year from the database
        {"hex": "a00001", "r": "N12345", "t": "B738"},
        # Nothing but the hex code, as dump1090-fa sends it
        {"hex": "a00009"},
        # What the feeder does send wins over the database
        {"hex": "ae0004", "ownOp": "Air Mobility Command", "year": "2001"},
        # A type code with no name of its own, and a registry placeholder
        # where the owner would be
        {"hex": "a0000a"},
        # Not in the database at all
        {"hex": "a0ffff"},
    ])
    await coordinator.async_refresh()
    aircraft = {a["hex"]: a for a in coordinator.data["aircraft"]}

    assert aircraft["a00001"]["operator"] == "UNITED AIRLINES INC"
    assert aircraft["a00001"]["year"] == "2015"
    assert aircraft["a00009"]["tail"] == "N9PA"
    assert aircraft["a00009"]["aircraft_type"] == "PA24"
    assert aircraft["a00009"]["operator"] == "BRAKE IT LLC"
    assert aircraft["a00009"]["year"] == "1959"
    assert aircraft["ae0004"]["operator"] == "Air Mobility Command"
    assert aircraft["ae0004"]["year"] == "2001"
    assert aircraft["a0000a"]["description"] == "CX4"
    assert aircraft["a0000a"]["operator"] is None
    assert aircraft["a0ffff"]["tail"] == "Unknown"
    assert aircraft["a0ffff"]["operator"] is None

    status = coordinator.get_military_database_status()
    assert status["database_size"] == 1
    assert status["aircraft_database_size"] == 4


def test_aircraft_registry_sorts_an_unsorted_file():
    registry = AircraftRegistry([
        (0xA00002, "N2", "C172", "1980", "Second Owner", "CESSNA 172"),
        (0xA00001, "N1", "", "", "", ""),
        (0xA00003, "", "B738", "", "", "CESSNA 172"),
    ])
    assert len(registry) == 3
    assert registry.lookup("a00001") == RegistryEntry("N1", None, None, None, None)
    assert registry.lookup("A00002") == RegistryEntry(
        "N2", "C172", "1980", "Second Owner", "CESSNA 172"
    )
    assert registry.lookup("a00003").description == "CESSNA 172"
    assert registry.lookup("a00004") == RegistryEntry()
    assert registry.lookup("~a00001") == RegistryEntry()
    assert registry.lookup(None) == RegistryEntry()


async def test_feeder_down_at_startup_is_retried(hass, aioclient_mock):
    aioclient_mock.get(FEEDER_URL, status=500)
    entry = make_entry(hass)

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY


# -- units ------------------------------------------------------------------
@pytest.mark.parametrize(
    ("unit_system", "options", "expected"),
    [
        (METRIC_SYSTEM, {}, "km"),
        (US_CUSTOMARY_SYSTEM, {}, "mi"),
        (METRIC_SYSTEM, {CONF_UNITS: "imperial"}, "mi"),
        (US_CUSTOMARY_SYSTEM, {CONF_UNITS: "metric"}, "km"),
        (METRIC_SYSTEM, {CONF_UNITS: "aeronautical"}, "nm"),
    ],
)
async def test_distance_unit(hass, feeder, unit_system, options, expected):
    """Automatic follows Home Assistant; a chosen preset wins."""
    hass.config.units = unit_system
    entry = await setup_entry(hass, **options)

    assert coordinator_of(hass, entry).get_distance_unit() == expected


# -- logbook ----------------------------------------------------------------
async def test_logbook_is_off_by_default(hass, feeder):
    entry = await setup_entry(hass)

    assert coordinator_of(hass, entry).logbook is None
    assert not os.path.exists(logbook_path(hass, entry))
    for cls in LOGBOOK_SENSORS:
        assert entity_id(hass, entry, cls.SENSOR_TYPE) is None


async def test_logbook_sensors(hass, feeder):
    hass.config.units = US_CUSTOMARY_SYSTEM
    entry = await setup_logbook(hass, feeder)

    unique = hass.states.get(entity_id(hass, entry, "logbook_unique_today"))
    assert unique.state == str(len(AIRCRAFT))
    assert sum(unique.attributes["per_hour"]) == len(AIRCRAFT)
    assert unique.attributes["yesterday"] is None

    types = hass.states.get(entity_id(hass, entry, "logbook_types_seen"))
    assert types.state == "4"  # B738 (twice), A320, C172, C17
    assert types.attributes["baseline_over"] is False

    assert hass.states.get(entity_id(hass, entry, "logbook_new_types_today")).state == "0"

    # The MLAT position 147 miles out does not count; the ADS-B one does
    furthest = hass.states.get(entity_id(hass, entry, "logbook_record_furthest"))
    assert float(furthest.state) == pytest.approx(69.1, abs=0.2)
    assert furthest.attributes["unit_of_measurement"] == "mi"
    assert furthest.attributes["hex"] == "a00002"
    assert furthest.attributes["registration"] == "N67890"

    # The taxiing aircraft is nearer, but not airborne
    lowest = hass.states.get(entity_id(hass, entry, "logbook_record_lowest_overhead"))
    assert lowest.state == "3000"
    assert lowest.attributes["unit_of_measurement"] == "ft"
    assert lowest.attributes["hex"] == "a00001"


async def test_logbook_records_in_metric(hass, feeder):
    entry = await setup_logbook(hass, feeder, **{CONF_UNITS: "metric"})

    furthest = hass.states.get(entity_id(hass, entry, "logbook_record_furthest"))
    assert float(furthest.state) == pytest.approx(111.2, abs=0.3)
    assert furthest.attributes["unit_of_measurement"] == "km"
    lowest = hass.states.get(entity_id(hass, entry, "logbook_record_lowest_overhead"))
    assert lowest.state == "914"
    assert lowest.attributes["unit_of_measurement"] == "m"


async def test_logbook_is_written_once_a_minute(hass, feeder):
    entry = await setup_logbook(hass, feeder)
    path = logbook_path(hass, entry)
    # The poll itself only updates memory
    assert count(path, "sightings") == 0

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=1, seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert count(path, "sightings") == len(AIRCRAFT)
    assert count(path, "types") == 4
    assert count(path, "records") == 2


async def test_logbook_is_written_on_unload(hass, feeder):
    entry = await setup_entry(hass, **{CONF_LOGBOOK_ENABLED: True})

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert count(logbook_path(hass, entry), "sightings") == len(AIRCRAFT)


async def test_logbook_is_written_when_home_assistant_stops(hass, feeder, caplog):
    """Home Assistant does not unload entries when it stops."""
    entry = await setup_entry(hass, **{CONF_LOGBOOK_ENABLED: True})

    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert count(logbook_path(hass, entry), "sightings") == len(AIRCRAFT)

    # Unloading after the stop event used to log this error
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert "Unable to remove unknown job listener" not in caplog.text


async def test_failed_logbook_write_is_retried(hass, feeder, caplog):
    entry = await setup_logbook(hass, feeder)
    coordinator = coordinator_of(hass, entry)
    path = logbook_path(hass, entry)

    with patch.object(
        Logbook, "write", side_effect=sqlite3.OperationalError("database is locked")
    ):
        await coordinator.async_flush_logbook()
    assert "Could not write the logbook" in caplog.text
    assert count(path, "sightings") == 0

    await coordinator.async_flush_logbook()
    assert count(path, "sightings") == len(AIRCRAFT)
    assert count(path, "types") == 4
    assert count(path, "records") == 2


async def test_logbook_survives_a_restart(hass, feeder):
    entry = await setup_logbook(hass, feeder)
    feeder([])  # nothing in the air after the restart

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    unique = hass.states.get(entity_id(hass, entry, "logbook_unique_today"))
    assert unique.state == str(len(AIRCRAFT))
    furthest = hass.states.get(entity_id(hass, entry, "logbook_record_furthest"))
    assert furthest.attributes["hex"] == "a00002"


async def test_new_type_event_after_the_baseline(hass, feeder, freezer):
    freezer.move_to("2026-06-01 12:00:00+00:00")
    entry = await setup_entry(hass, **{CONF_LOGBOOK_ENABLED: True})
    coordinator = coordinator_of(hass, entry)
    events = async_capture_events(hass, EVENT_NEW_TYPE)

    # Day 2: still in the baseline, a new type stays quiet
    freezer.move_to("2026-06-02 12:00:00+00:00")
    feeder([{"hex": "a00010", "t": "B77W", "lat": 33.0, "lon": -117.2, "alt_baro": 9000}])
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert events == []

    # Day 5: the baseline (3 days) is over
    freezer.move_to("2026-06-05 12:00:00+00:00")
    feeder(
        [
            {"hex": "a00010", "t": "B77W", "lat": 33.0, "lon": -117.2, "alt_baro": 9000},
            {"hex": "a00011", "flight": "NASA1", "r": "N801NA", "t": "GLF3",
             "lat": 33.0, "lon": -117.2, "alt_baro": 41000},
        ]
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data == {
        "entry_id": entry.entry_id,
        "aircraft_type": "GLF3",
        "description": events[0].data["description"],
        "hex": "a00011",
        "registration": "N801NA",
        "callsign": "NASA1",
    }
    new_today = hass.states.get(entity_id(hass, entry, "logbook_new_types_today"))
    assert new_today.state == "1"
    assert new_today.attributes["types"][0]["aircraft_type"] == "GLF3"

    # Seen again on the next poll: no second event
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 1


async def test_turning_the_logbook_off_removes_sensors_and_keeps_the_file(hass, feeder):
    entry = await setup_entry(hass, **{CONF_LOGBOOK_ENABLED: True})
    path = logbook_path(hass, entry)
    assert entity_id(hass, entry, "logbook_unique_today")

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_LOGBOOK_ENABLED: False}
    )
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    for cls in LOGBOOK_SENSORS:
        assert entity_id(hass, entry, cls.SENSOR_TYPE) is None
    assert count(path, "sightings") == len(AIRCRAFT)


async def test_broken_logbook_file_keeps_the_integration_and_the_sensors(
    hass, feeder, caplog
):
    """A database that will not open must not cost the user their entities."""
    entry = await setup_entry(hass, **{CONF_LOGBOOK_ENABLED: True})
    registered = entity_id(hass, entry, "logbook_unique_today")

    with patch.object(Logbook, "load", side_effect=sqlite3.DatabaseError("malformed")):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert "Could not open the logbook" in caplog.text
    assert coordinator_of(hass, entry).logbook is None
    assert entity_id(hass, entry, "logbook_unique_today") == registered


async def test_removing_the_integration_deletes_the_logbook(hass, feeder):
    entry = await setup_entry(hass, **{CONF_LOGBOOK_ENABLED: True})
    path = logbook_path(hass, entry)
    assert os.path.exists(path)

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert not os.path.exists(path)


# -- options ----------------------------------------------------------------
async def test_options_logbook_step(hass, feeder):
    entry = await setup_entry(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"config_area": "logbook"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "logbook"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_LOGBOOK_ENABLED: True, CONF_LOGBOOK_RETENTION_DAYS: 30},
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_LOGBOOK_ENABLED] is True
    assert entry.options[CONF_LOGBOOK_RETENTION_DAYS] == 30
    # Saving reloads the entry with the logbook on
    assert coordinator_of(hass, entry).logbook is not None
    assert entity_id(hass, entry, "logbook_unique_today")


async def test_options_units_step(hass, feeder):
    hass.config.units = METRIC_SYSTEM
    entry = await setup_entry(hass)
    assert coordinator_of(hass, entry).get_distance_unit() == "km"

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"config_area": "units"}
    )
    assert result["step_id"] == "units"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_UNITS: "aeronautical"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert coordinator_of(hass, entry).get_distance_unit() == "nm"


# -- new-type alert ---------------------------------------------------------
NEW_TYPE_PLANE = {
    "hex": "a00011", "flight": "NASA1", "r": "N801NA", "t": "GLF3",
    "lat": 33.0, "lon": -117.2, "alt_baro": 41000, "gs": 430,
}


async def _new_type_setup(hass, feeder, freezer, **options):
    """Logbook on since 1 June, now 5 June (baseline over), phone registered."""
    freezer.move_to("2026-06-01 12:00:00+00:00")
    calls = async_mock_service(hass, "notify", "mobile_app_test")
    entry = await setup_entry(
        hass,
        **{
            CONF_LOGBOOK_ENABLED: True,
            CONF_NOTIFICATION_DEVICE: ["mobile_app_test"],
            # Keep the other alerts out of the way
            CONF_MILITARY_NOTIFICATIONS: False,
            CONF_CLOSE_AIRCRAFT_ENABLED: False,
            CONF_EMERGENCY_NOTIFICATIONS: False,
            **options,
        },
    )
    freezer.move_to("2026-06-05 18:00:00+00:00")
    return entry, calls


async def _poll(hass, entry, feeder, aircraft):
    feeder(aircraft)
    await coordinator_of(hass, entry).async_refresh()
    await hass.async_block_till_done()


async def test_new_type_alert(hass, feeder, freezer):
    hass.config.units = US_CUSTOMARY_SYSTEM
    entry, calls = await _new_type_setup(
        hass, feeder, freezer, **{CONF_NEW_TYPE_NOTIFICATIONS: True}
    )
    alerts = async_capture_events(hass, EVENT_ALERT)

    await _poll(hass, entry, feeder, [NEW_TYPE_PLANE])

    assert len(calls) == 1
    assert calls[0].data["title"] == "🆕 NEW AIRCRAFT TYPE"
    message = calls[0].data["message"]
    assert "your receiver has seen" in message
    assert "NASA1 at 41,000ft" in message
    assert "Tail: N801NA" in message
    assert "Type number 5 in your logbook" in message
    assert len(alerts) == 1
    assert alerts[0].data["kind"] == "new_type"
    assert alerts[0].data["aircraft_type"] == "GLF3"
    assert alerts[0].data["types_seen"] == 5
    assert alerts[0].data["notified"] is True

    # Still there on the next poll: no second alert
    await _poll(hass, entry, feeder, [NEW_TYPE_PLANE])
    assert len(calls) == 1


async def test_new_type_alert_is_off_by_default(hass, feeder, freezer):
    entry, calls = await _new_type_setup(hass, feeder, freezer)
    events = async_capture_events(hass, EVENT_NEW_TYPE)

    await _poll(hass, entry, feeder, [NEW_TYPE_PLANE])

    assert calls == []
    assert len(events) == 1  # the plain event still fires


async def test_new_type_alert_waits_for_the_baseline(hass, feeder, freezer):
    entry, calls = await _new_type_setup(
        hass, feeder, freezer, **{CONF_NEW_TYPE_NOTIFICATIONS: True}
    )
    freezer.move_to("2026-06-02 18:00:00+00:00")

    await _poll(hass, entry, feeder, [NEW_TYPE_PLANE])

    assert calls == []


async def test_new_type_alert_custom_wording(hass, feeder, freezer):
    entry, calls = await _new_type_setup(
        hass, feeder, freezer,
        **{
            CONF_NEW_TYPE_NOTIFICATIONS: True,
            "new_type_title": "New: {type_code}",
            "new_type_message": "{name} is type #{types_seen}",
        },
    )

    await _poll(hass, entry, feeder, [NEW_TYPE_PLANE])

    assert calls[0].data["title"] == "New: GLF3"
    assert calls[0].data["message"] == "NASA1 is type #5"


async def test_new_type_alert_stays_quiet_in_quiet_hours(hass, feeder, freezer):
    entry, calls = await _new_type_setup(
        hass, feeder, freezer,
        **{
            CONF_NEW_TYPE_NOTIFICATIONS: True,
            CONF_QUIET_ENABLED: True,
            CONF_QUIET_START: "00:00:00",
            CONF_QUIET_END: "23:59:00",
        },
    )
    alerts = async_capture_events(hass, EVENT_ALERT)

    await _poll(hass, entry, feeder, [NEW_TYPE_PLANE])

    assert calls == []
    assert alerts[0].data["notified"] is False
    assert alerts[0].data["muted_by"] == "quiet_hours"


async def test_new_type_alert_can_be_snoozed(hass, feeder, freezer):
    entry, calls = await _new_type_setup(
        hass, feeder, freezer, **{CONF_NEW_TYPE_NOTIFICATIONS: True}
    )
    manager = hass.data[DOMAIN][entry.entry_id]["notification_manager"]
    await manager.async_snooze(["new_type"], 30)

    await _poll(hass, entry, feeder, [NEW_TYPE_PLANE])

    # Only the "alerts snoozed" notice went out
    assert [call.data["title"] for call in calls] == ["🔕 Alerts snoozed"]


async def test_options_logbook_step_new_type_alert(hass, feeder):
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"config_area": "logbook"}
    )
    default_title, default_message = alert_text.DEFAULTS["new_type"]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_LOGBOOK_ENABLED: True,
            CONF_LOGBOOK_RETENTION_DAYS: 90,
            CONF_NEW_TYPE_NOTIFICATIONS: True,
            "new_type_title": "My title",
            "new_type_message": default_message,
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_NEW_TYPE_NOTIFICATIONS] is True
    assert entry.options["new_type_title"] == "My title"
    # Left as pre-filled: stored as "built-in"
    assert entry.options["new_type_message"] == ""


# -- logbook services -------------------------------------------------------
async def test_logbook_top_types_attribute(hass, feeder):
    entry = await setup_logbook(hass, feeder)

    unique = hass.states.get(entity_id(hass, entry, "logbook_unique_today"))
    top = unique.attributes["top_types"]
    assert (top[0]["aircraft_type"], top[0]["count"]) == ("B738", 2)
    assert {t["aircraft_type"] for t in top[1:]} == {"A320", "C17", "C172"}
    assert all("description" in t for t in top)


async def test_logbook_export_service(hass, feeder, config_dir):
    await setup_logbook(hass, feeder)

    # Not flushed yet: the export writes what is in memory first
    result = await hass.services.async_call(
        DOMAIN, "logbook_export", {"format": "json"},
        blocking=True, return_response=True,
    )

    assert result["rows"] == {"sightings": len(AIRCRAFT), "types": 4, "records": 2}
    (exported,) = result["files"]
    assert os.path.dirname(exported) == str(config_dir / DOMAIN / "exports")
    assert os.path.basename(exported).startswith("logbook_test_feeder_")
    with open(exported, encoding="utf-8") as out:
        assert len(json.load(out)["sightings"]) == len(AIRCRAFT)

    result = await hass.services.async_call(
        DOMAIN, "logbook_export", {"days": 1},
        blocking=True, return_response=True,
    )
    assert len(result["files"]) == 3  # CSV by default, a file per table


async def test_logbook_clear_service(hass, feeder):
    entry = await setup_logbook(hass, feeder)
    path = logbook_path(hass, entry)

    result = await hass.services.async_call(
        DOMAIN, "logbook_clear", {"confirm": True},
        blocking=True, return_response=True,
    )
    await hass.async_block_till_done()

    # The aircraft go; the types and the records stay
    assert result["removed"] == {"sightings": len(AIRCRAFT), "types": 0, "records": 0}
    assert count(path, "sightings") == 0
    assert count(path, "types") == 4
    assert count(path, "records") == 2
    assert hass.states.get(entity_id(hass, entry, "logbook_unique_today")).state == "0"
    assert hass.states.get(entity_id(hass, entry, "logbook_types_seen")).state == "4"
    assert (
        hass.states.get(entity_id(hass, entry, "logbook_record_lowest_overhead")).state
        == "3000"
    )


async def test_logbook_clear_service_everything(hass, feeder):
    entry = await setup_logbook(hass, feeder)
    path = logbook_path(hass, entry)

    result = await hass.services.async_call(
        DOMAIN, "logbook_clear", {"confirm": True, "everything": True},
        blocking=True, return_response=True,
    )
    await hass.async_block_till_done()

    assert result["removed"] == {"sightings": len(AIRCRAFT), "types": 4, "records": 2}
    for table in ("sightings", "types", "records"):
        assert count(path, table) == 0
    assert hass.states.get(entity_id(hass, entry, "logbook_types_seen")).state == "0"
    assert (
        hass.states.get(entity_id(hass, entry, "logbook_record_furthest")).state
        == "unknown"
    )


async def test_logbook_clear_needs_confirm(hass, feeder):
    entry = await setup_logbook(hass, feeder)
    await coordinator_of(hass, entry).async_flush_logbook()

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "logbook_clear", {"confirm": False}, blocking=True
        )
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "logbook_clear", {}, blocking=True)

    assert count(logbook_path(hass, entry), "sightings") == len(AIRCRAFT)


async def test_logbook_services_need_the_logbook(hass, feeder):
    await setup_entry(hass)

    with pytest.raises(ServiceValidationError, match="not turned on"):
        await hass.services.async_call(
            DOMAIN, "logbook_export", {}, blocking=True, return_response=True
        )
    with pytest.raises(ServiceValidationError, match="not turned on"):
        await hass.services.async_call(
            DOMAIN, "logbook_clear", {"confirm": True}, blocking=True
        )


async def test_logbook_services_only_the_named_feeder(hass, feeder):
    entry = await setup_logbook(hass, feeder)

    with pytest.raises(ServiceValidationError, match="No ADSB Aircraft Tracker feeder"):
        await hass.services.async_call(
            DOMAIN, "logbook_clear", {"confirm": True, "feeder": "nope"}, blocking=True
        )
    result = await hass.services.async_call(
        DOMAIN, "logbook_clear", {"confirm": True, "feeder": entry.entry_id},
        blocking=True, return_response=True,
    )
    assert result["removed"]["sightings"] == len(AIRCRAFT)


async def test_logbook_services_are_for_admins(hass, feeder, hass_read_only_user):
    await setup_logbook(hass, feeder)

    for service, data in (
        ("logbook_export", {}),
        ("logbook_clear", {"confirm": True}),
    ):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN, service, data, blocking=True,
                context=Context(user_id=hass_read_only_user.id),
            )


async def test_llm_tools_are_prefixed_and_tagged(hass, feeder, caplog):
    """Home Assistant 2027.3 refuses LLM tools without the integration's
    prefix, 2027.10 those without an integration (#17)."""
    from homeassistant.components import llm as llm_component
    from homeassistant.helpers import llm as llm_helper
    from homeassistant.setup import async_setup_component

    from custom_components.adsb_aircraft_tracker.llm import TOOL_DESCRIPTIONS

    assert await async_setup_component(hass, "llm", {})
    await setup_entry(hass)
    context = llm_helper.LLMContext(
        platform="test",
        context=None,
        language="en",
        assistant="conversation",
        device_id=None,
    )
    result = await llm_component.async_get_tools(
        hass, context, llm_helper.LLM_API_ASSIST
    )

    ours = [t for t in result.tools if "ADSB" in t.name]
    assert sorted(t.name for t in ours) == sorted(
        f"{DOMAIN}__{intent_type}" for intent_type in TOOL_DESCRIPTIONS
    )
    assert all(t.integration == DOMAIN for t in ours)
    # The tool still runs the intent under its own, unprefixed name
    assert {t.intent_type for t in ours} == set(TOOL_DESCRIPTIONS)
    assert f"{DOMAIN}__ADSBWhatPlane" in result.prompt
    assert "without an integration" not in caplog.text
    assert "not prefixed" not in caplog.text


def test_no_module_named_after_a_home_assistant_platform():
    """Home Assistant's Logbook loads `logbook.py` from every integration and
    expects async_describe_events() in it (an error at every start, 1.13.0)."""
    component = os.path.dirname(sensor_module.__file__)
    assert not os.path.exists(os.path.join(component, "logbook.py"))
