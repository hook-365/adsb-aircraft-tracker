"""The optional 978 MHz (UAT) list: tar1090's 978.json on the same feeder,
merged into the local poll. The sample is in the shape dump978-fa's
skyaware978 writes and tar1090 copies, with made-up aircraft.
"""
from __future__ import annotations

import json

import aiohttp
import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.adsb_aircraft_tracker.const import (
    AIRCRAFT_DB_URL,
    CONF_DATA_SOURCE,
    CONF_UAT_PATH,
    DOMAIN,
    SOURCE_LOCAL,
    UAT_MAX_AGE,
)
from custom_components.adsb_aircraft_tracker.coordinator import add_uat_aircraft

from .conftest import (
    AIRCRAFT,
    AIRCRAFT_DB,
    FEEDER_URL,
    coordinator_of,
    feeder_json,
    make_entry,
    setup_entry,
)

UAT_PATH = "/tar1090/chunks/978.json"
UAT_URL = "http://feeder.test:8080/tar1090/chunks/978.json"
NOW = 1_800_000_000

UAT_AIRCRAFT = [
    # Heard on 978 only: a bare ICAO address with a position
    {"hex": "a0f001", "type": "adsb_icao", "lat": 32.9, "lon": -117.2,
     "seen_pos": 0.4, "alt_baro": 2500, "gs": 98, "track": 270,
     "category": "A1", "uat_version": 2, "messages": 40, "seen": 0.2, "rssi": -18.1},
    # TIS-B target with a non-ICAO address
    {"hex": "~2c0ffe", "type": "tisb_trackfile", "tisb": ["lat", "lon"],
     "lat": 32.95, "lon": -117.3, "seen_pos": 1.0, "alt_baro": 4000,
     "messages": 9, "seen": 1.0, "rssi": -22.0},
    # Also in the 1090 list (dual equipage): the 1090 record is kept
    {"hex": "A00001", "type": "adsb_icao", "flight": "FROM978 ",
     "messages": 5, "seen": 3.0, "rssi": -25.0},
]


def uat_json(aircraft=None, now=NOW) -> str:
    return json.dumps({
        "uat_978": "true", "now": now, "messages": 777,
        "aircraft": UAT_AIRCRAFT if aircraft is None else aircraft,
    })


def serve(aioclient_mock, **uat) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    aioclient_mock.get(FEEDER_URL, text=feeder_json())
    aioclient_mock.get(UAT_URL, **(uat or {"text": uat_json()}))


def uat_requests(aioclient_mock) -> int:
    return sum(1 for call in aioclient_mock.mock_calls if str(call[1]) == UAT_URL)


def all_aircraft_state(hass, entry):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_all_aircraft"
    )
    return hass.states.get(entity_id)


# -- the merge itself --------------------------------------------------------
def test_merge_adds_only_what_1090_did_not_hear():
    data = json.loads(feeder_json())
    merged = add_uat_aircraft(data, json.loads(uat_json()))

    assert len(merged) == len(AIRCRAFT) + 2
    added = [plane for plane in merged if plane.get("_uat")]
    assert [plane["hex"] for plane in added] == ["a0f001", "~2c0ffe"]
    # The aircraft in both keeps its 1090 record, untouched
    kept = next(plane for plane in merged if plane["hex"] == "a00001")
    assert kept["flight"] == "UAL123  " and "_uat" not in kept
    # The feeder's own list is not modified
    assert len(data["aircraft"]) == len(AIRCRAFT)


def test_stale_or_malformed_978_adds_nothing():
    data = json.loads(feeder_json())
    stale = json.loads(uat_json(now=NOW - UAT_MAX_AGE - 1))
    assert add_uat_aircraft(data, stale) == data["aircraft"]
    assert add_uat_aircraft(data, {"now": NOW}) == data["aircraft"]
    assert add_uat_aircraft(data, {"now": NOW, "aircraft": "nope"}) == data["aircraft"]
    junk = {"now": NOW, "aircraft": [None, {}, {"hex": ""}, {"hex": "c0ffee"}]}
    assert [p["hex"] for p in add_uat_aircraft(data, junk)][-1] == "c0ffee"
    assert len(add_uat_aircraft(data, junk)) == len(AIRCRAFT) + 1


# -- in the integration ------------------------------------------------------
async def test_without_the_option_978_is_never_requested(hass, feeder, aioclient_mock):
    serve(aioclient_mock)
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)
    await coordinator.async_refresh()

    assert coordinator.uat_url is None
    assert uat_requests(aioclient_mock) == 0
    assert coordinator.data["uat_count"] is None
    assert all(plane["uat"] is False for plane in coordinator.data["aircraft"])
    assert all_aircraft_state(hass, entry).attributes["uat_count"] is None


async def test_uat_aircraft_join_the_list(hass, feeder, aioclient_mock):
    serve(aioclient_mock)
    entry = await setup_entry(hass, **{CONF_UAT_PATH: UAT_PATH})
    coordinator = coordinator_of(hass, entry)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.uat_url == UAT_URL
    by_hex = {plane["hex"]: plane for plane in coordinator.data["aircraft"]}
    assert by_hex["a0f001"]["uat"] is True
    assert by_hex["a0f001"]["altitude_ft"] == 2500
    assert by_hex["a0f001"]["distance_mi"] is not None
    # Its position is the receiver's own, so it is a local one
    assert by_hex["a0f001"]["source"] == SOURCE_LOCAL
    assert by_hex["a0f001"]["position_source"] == SOURCE_LOCAL
    assert by_hex["~2c0ffe"]["uat"] is True
    assert by_hex["~2c0ffe"]["position_derived"] is True
    assert by_hex["a00001"]["uat"] is False
    assert by_hex["a00001"]["flight"] == "UAL123"
    assert coordinator.data["uat_count"] == 2
    assert coordinator.data["aircraft_count"] == len(AIRCRAFT) + 2

    attrs = all_aircraft_state(hass, entry).attributes
    assert attrs["uat_count"] == 2
    assert attrs["total_aircraft"] == len(AIRCRAFT) + 2


async def test_path_without_a_leading_slash(hass, feeder, aioclient_mock):
    serve(aioclient_mock)
    entry = await setup_entry(hass, **{CONF_UAT_PATH: " tar1090/chunks/978.json "})
    assert coordinator_of(hass, entry).uat_url == UAT_URL


async def test_978_failure_only_costs_uat(hass, feeder, aioclient_mock, caplog):
    serve(aioclient_mock)
    entry = await setup_entry(hass, **{CONF_UAT_PATH: UAT_PATH})
    coordinator = coordinator_of(hass, entry)

    for broken in (
        {"exc": aiohttp.ClientError("refused")},
        {"status": 404},
        {"text": "not json"},
        {"text": "[1, 2]"},
    ):
        serve(aioclient_mock, **broken)
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert coordinator.data["aircraft_count"] == len(AIRCRAFT)
        assert coordinator.data["uat_count"] == 0

    # Said once, not on every poll
    assert caplog.text.count("Could not read the UAT") == 1

    serve(aioclient_mock)
    await coordinator.async_refresh()
    assert coordinator.data["uat_count"] == 2
    assert "is back" in caplog.text


async def test_feeder_down_does_not_ask_for_978(hass, feeder, aioclient_mock):
    serve(aioclient_mock)
    entry = await setup_entry(hass, **{CONF_UAT_PATH: UAT_PATH})
    coordinator = coordinator_of(hass, entry)

    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    aioclient_mock.get(FEEDER_URL, exc=aiohttp.ClientError("refused"))
    aioclient_mock.get(UAT_URL, text=uat_json())
    await coordinator.async_refresh()

    assert not coordinator.last_update_success
    assert uat_requests(aioclient_mock) == 0


# -- the option --------------------------------------------------------------
async def _basic_settings(hass, entry):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"config_area": "basic"}
    )


async def test_option_sets_and_clears_the_path(hass, aioclient_mock):
    serve(aioclient_mock)
    entry = make_entry(hass)
    result = await _basic_settings(hass, entry)
    assert result["step_id"] == "basic_settings"
    assert CONF_UAT_PATH in {str(key) for key in result["data_schema"].schema}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_DATA_SOURCE: SOURCE_LOCAL, CONF_UAT_PATH: "tar1090/chunks/978.json"},
    )
    assert result["data"][CONF_UAT_PATH] == UAT_PATH

    # A cleared field is not sent at all: that must turn it off
    hass.config_entries.async_update_entry(entry, options=result["data"])
    result = await _basic_settings(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DATA_SOURCE: SOURCE_LOCAL}
    )
    assert result["data"][CONF_UAT_PATH] == ""


async def test_form_reports_which_paths_answer(hass, aioclient_mock):
    serve(aioclient_mock)
    aioclient_mock.get("http://feeder.test:8080/chunks/978.json", status=404)
    aioclient_mock.get(
        "http://feeder.test:8080/skyaware978/data/aircraft.json", text="<html>"
    )
    entry = make_entry(hass)
    result = await _basic_settings(hass, entry)
    report = result["description_placeholders"]["path_report"]

    assert "Paths on feeder.test:8080" in report
    assert f"✅ Aircraft list: `/data/aircraft.json` ({len(AIRCRAFT)} aircraft)" in report
    assert "✅ UAT (978 MHz): `/tar1090/chunks/978.json` (3 aircraft)" in report
    assert "❌ UAT (978 MHz): `/chunks/978.json` (not found (HTTP 404))" in report
    assert (
        "❌ UAT (978 MHz): `/skyaware978/data/aircraft.json` "
        "(answers, but not with an aircraft list)"
    ) in report


async def test_form_report_with_a_dead_feeder_and_uat_off(hass, aioclient_mock):
    aioclient_mock.get(FEEDER_URL, exc=aiohttp.ClientError("refused"))
    entry = make_entry(hass, **{CONF_UAT_PATH: "/off"})
    result = await _basic_settings(hass, entry)
    report = result["description_placeholders"]["path_report"]

    assert "❌ Aircraft list: `/data/aircraft.json` (no answer)" in report
    assert "UAT (978 MHz): off, not looked for" in report
    assert "978.json" not in report


async def test_typed_path_that_does_not_answer_is_refused(hass, aioclient_mock):
    serve(aioclient_mock)
    aioclient_mock.get("http://feeder.test:8080/wrong/978.json", status=404)
    aioclient_mock.get("http://feeder.test:8080/chunks/978.json", status=404)
    aioclient_mock.get(
        "http://feeder.test:8080/skyaware978/data/aircraft.json", status=404
    )
    entry = make_entry(hass)
    result = await _basic_settings(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_DATA_SOURCE: SOURCE_LOCAL, CONF_UAT_PATH: "/wrong/978.json"},
    )
    assert result["type"] == "form"
    assert result["errors"] == {CONF_UAT_PATH: "uat_not_found"}
    # The form comes back with the typed path, and the report tries it
    report = result["description_placeholders"]["path_report"]
    assert "❌ UAT (978 MHz): `/wrong/978.json` (not found (HTTP 404))" in report

    # "off" is not a path and is stored as typed
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DATA_SOURCE: SOURCE_LOCAL, CONF_UAT_PATH: "off"},
    )
    assert result["data"][CONF_UAT_PATH] == "/off"


async def test_adsbfi_only_entry_has_no_path_report(hass):
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.adsb_aircraft_tracker.const import SOURCE_ADSBFI

    entry = MockConfigEntry(domain=DOMAIN, data={CONF_DATA_SOURCE: SOURCE_ADSBFI})
    entry.add_to_hass(hass)
    result = await _basic_settings(hass, entry)
    assert result["description_placeholders"]["path_report"] == ""
    assert CONF_UAT_PATH not in {str(key) for key in result["data_schema"].schema}


# -- auto-discovery ----------------------------------------------------------
ROOT_UAT_URL = "http://feeder.test:8080/chunks/978.json"
SKYAWARE_UAT_URL = "http://feeder.test:8080/skyaware978/data/aircraft.json"


def serve_candidates(aioclient_mock, found: str | None) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    aioclient_mock.get(FEEDER_URL, text=feeder_json())
    for url in (UAT_URL, ROOT_UAT_URL, SKYAWARE_UAT_URL):
        if url == found:
            aioclient_mock.get(url, text=uat_json())
        else:
            aioclient_mock.get(url, status=404)


def requests_to(aioclient_mock, url: str) -> int:
    return sum(1 for call in aioclient_mock.mock_calls if str(call[1]) == url)


@pytest.mark.uat_discovery
@pytest.mark.parametrize("found", [UAT_URL, ROOT_UAT_URL, SKYAWARE_UAT_URL])
async def test_blank_path_finds_the_978_list(hass, feeder, aioclient_mock, found):
    serve_candidates(aioclient_mock, found)
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)
    await coordinator.async_refresh()

    assert coordinator.uat_url == found
    assert coordinator.uat_path == found.removeprefix("http://feeder.test:8080")
    assert coordinator.data["uat_count"] == 2


@pytest.mark.uat_discovery
async def test_nothing_found_is_looked_for_once(hass, feeder, aioclient_mock):
    serve_candidates(aioclient_mock, None)
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)
    for _ in range(3):
        await coordinator.async_refresh()

    assert coordinator.uat_url is None and coordinator.uat_path is None
    assert coordinator.data["uat_count"] is None
    for url in (UAT_URL, ROOT_UAT_URL, SKYAWARE_UAT_URL):
        assert requests_to(aioclient_mock, url) == 1


@pytest.mark.uat_discovery
async def test_a_200_that_is_not_an_aircraft_list_is_not_taken(hass, feeder, aioclient_mock):
    serve_candidates(aioclient_mock, None)
    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    aioclient_mock.get(FEEDER_URL, text=feeder_json())
    aioclient_mock.get(UAT_URL, text="<html>tar1090</html>")
    aioclient_mock.get(ROOT_UAT_URL, text='{"hello": 1}')
    aioclient_mock.get(SKYAWARE_UAT_URL, exc=aiohttp.ClientError("refused"))
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)
    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert coordinator.uat_url is None


@pytest.mark.uat_discovery
async def test_off_never_looks(hass, feeder, aioclient_mock):
    serve_candidates(aioclient_mock, UAT_URL)
    entry = await setup_entry(hass, **{CONF_UAT_PATH: "/off"})
    coordinator = coordinator_of(hass, entry)
    await coordinator.async_refresh()

    assert coordinator.uat_url is None
    for url in (UAT_URL, ROOT_UAT_URL, SKYAWARE_UAT_URL):
        assert requests_to(aioclient_mock, url) == 0


@pytest.mark.uat_discovery
async def test_set_path_is_used_without_looking(hass, feeder, aioclient_mock):
    serve_candidates(aioclient_mock, SKYAWARE_UAT_URL)
    entry = await setup_entry(
        hass, **{CONF_UAT_PATH: "/skyaware978/data/aircraft.json"}
    )
    coordinator = coordinator_of(hass, entry)
    await coordinator.async_refresh()

    assert coordinator.uat_url == SKYAWARE_UAT_URL
    assert requests_to(aioclient_mock, UAT_URL) == 0
    assert requests_to(aioclient_mock, ROOT_UAT_URL) == 0


@pytest.mark.uat_discovery
async def test_adsbfi_only_entry_never_looks(hass, aioclient_mock):
    from custom_components.adsb_aircraft_tracker.const import SOURCE_ADSBFI
    from custom_components.adsb_aircraft_tracker.coordinator import (
        ADSBDataUpdateCoordinator,
    )
    from datetime import timedelta
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, data={CONF_DATA_SOURCE: SOURCE_ADSBFI})
    coordinator = ADSBDataUpdateCoordinator(hass, entry, timedelta(seconds=10))
    assert coordinator._uat_discovery_pending is False
    assert coordinator.uat_url is None
