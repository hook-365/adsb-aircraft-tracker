"""The feeder's stats.json: parsing, polling, sensors and the settings check."""
from unittest.mock import patch

import pytest

from custom_components.adsb_aircraft_tracker.receiver_stats import (
    parse_receiver_stats,
    stats_path_for,
)

# readsb with a radio: gain at the top, max_distance in metres
READSB = {
    "now": 1000.0,
    "gain_db": 49.6,
    "last1min": {
        "start": 940.0, "end": 1000.0,
        "local": {
            "samples_processed": 144000000, "samples_dropped": 0, "samples_lost": 0,
            "accepted": [5400, 600], "signal": -8.1, "noise": -32.4,
            "peak_signal": -1.2, "strong_signals": 120,
        },
        "remote": {"accepted": [1200, 0]},
        "messages": 7200,
        "max_distance": 163341,
    },
}
# dump1090-fa: gain inside the block, no max_distance
DUMP1090_FA = {
    "last1min": {
        "start": 0.0, "end": 60.0,
        "local": {
            "samples_dropped": 2400, "accepted": [3000],
            "signal": -6.0, "noise": -30.0, "peak_signal": -0.9,
            "strong_signals": 300, "gain_db": 43.9,
        },
        "remote": {"accepted": [0]},
        "messages": 3000,
    },
}
# A feeder fed over the network: no radio, so no `local` block and no gain
NET_ONLY = {
    "last1min": {
        "start": 0.0, "end": 60.0,
        "remote": {"accepted": [3000, 215]},
        "messages": 3215, "max_distance": 150000,
    },
}


def test_stats_path_sits_beside_the_aircraft_list():
    assert stats_path_for("/tar1090/data/aircraft.json") == "/tar1090/data/stats.json"
    assert stats_path_for("/data/aircraft.json") == "/data/stats.json"
    assert stats_path_for("/api/planes") is None
    assert stats_path_for("") is None
    assert stats_path_for(None) is None


def test_readsb_figures():
    assert parse_receiver_stats(READSB) == {
        "message_rate": 120.0,
        "local_message_rate": 100.0,
        "remote_message_rate": 20.0,
        "signal": -8.1,
        "peak_signal": -1.2,
        "noise": -32.4,
        "strong_signals": 2.0,
        "gain": 49.6,
        "samples_dropped": 0.0,
        "max_range": 163.3,
    }


def test_dump1090_fa_gain_and_drops():
    found = parse_receiver_stats(DUMP1090_FA)
    assert found["gain"] == 43.9
    assert found["samples_dropped"] == 2400
    assert found["strong_signals"] == 10.0
    assert "max_range" not in found


def test_network_only_feeder_has_no_radio_figures():
    assert parse_receiver_stats(NET_ONLY) == {
        "message_rate": 53.6,
        "remote_message_rate": 53.6,
        "max_range": 150.0,
    }


@pytest.mark.parametrize("bad", [None, [], "x", {}, {"last1min": 5}, {"last1min": {}}])
def test_anything_else_gives_nothing(bad):
    assert parse_receiver_stats(bad) == {}


def test_odd_values_are_left_out():
    stats = {"gain_db": "auto", "last1min": {"local": {
        "accepted": ["x"], "signal": None, "noise": True, "strong_signals": 4,
    }}}
    assert parse_receiver_stats(stats) == {}


def test_a_stale_block_is_dropped():
    assert parse_receiver_stats(READSB, now=1030.0)
    assert parse_receiver_stats(READSB, now=5000.0) == {}


# -- polled by the coordinator -----------------------------------------------
import copy  # noqa: E402
import json  # noqa: E402

from homeassistant.helpers import entity_registry as er  # noqa: E402

from custom_components.adsb_aircraft_tracker import coordinator as coordinator_module  # noqa: E402
from custom_components.adsb_aircraft_tracker.const import AIRCRAFT_DB_URL, DOMAIN  # noqa: E402

from .conftest import (  # noqa: E402
    AIRCRAFT_DB,
    FEEDER_URL,
    coordinator_of,
    feeder_json,
    make_entry,
    setup_entry,
)

STATS_URL = "http://feeder.test:8080/data/stats.json"
NOW = 1_800_000_000


def current(stats: dict) -> str:
    """The sample with its last minute ending at the feeder's `now`."""
    stats = copy.deepcopy(stats)
    stats["last1min"].update(start=NOW - 60.0, end=float(NOW))
    return json.dumps(stats)


def serve(aioclient_mock, **stats) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    aioclient_mock.get(FEEDER_URL, text=feeder_json())
    aioclient_mock.get(STATS_URL, **(stats or {"text": current(READSB)}))


def stats_requests(aioclient_mock) -> int:
    return sum(1 for call in aioclient_mock.mock_calls if str(call[1]) == STATS_URL)


def state_of(hass, entry, key):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{key}"
    )
    return hass.states.get(entity_id) if entity_id else None


@pytest.mark.receiver_stats
async def test_sensors_for_what_the_feeder_reports(hass, feeder, aioclient_mock):
    serve(aioclient_mock)
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)

    assert coordinator.data["receiver"]["gain"] == 49.6
    assert state_of(hass, entry, "receiver_message_rate").state == "120.0"
    assert state_of(hass, entry, "receiver_signal").state == "-8.1"
    assert state_of(hass, entry, "receiver_signal").attributes["unit_of_measurement"] == "dBFS"
    assert state_of(hass, entry, "receiver_strong_signals").state == "2.0"
    assert state_of(hass, entry, "receiver_gain").state == "49.6"
    assert state_of(hass, entry, "all_aircraft").attributes["receiver"]["noise"] == -32.4


@pytest.mark.receiver_stats
async def test_network_only_feeder_gets_no_radio_sensors(hass, feeder, aioclient_mock):
    serve(aioclient_mock, text=current(NET_ONLY))
    entry = await setup_entry(hass)

    assert state_of(hass, entry, "receiver_message_rate").state == "53.6"
    assert state_of(hass, entry, "receiver_signal") is None
    assert state_of(hass, entry, "receiver_gain") is None


@pytest.mark.receiver_stats
async def test_read_once_a_minute(hass, feeder, aioclient_mock):
    serve(aioclient_mock)
    clock = [1000.0]
    with patch.object(coordinator_module.online_module, "_monotonic", lambda: clock[0]):
        entry = await setup_entry(hass)
        coordinator = coordinator_of(hass, entry)
        seen = stats_requests(aioclient_mock)
        assert seen >= 1
        clock[0] += 30
        await coordinator.async_refresh()
        assert stats_requests(aioclient_mock) == seen
        clock[0] += 31
        await coordinator.async_refresh()
        assert stats_requests(aioclient_mock) == seen + 1


@pytest.mark.receiver_stats
async def test_feeder_without_the_file_is_asked_once(hass, feeder, aioclient_mock):
    serve(aioclient_mock, status=404)
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)

    assert coordinator.last_update_success
    assert coordinator.stats_url is None
    assert coordinator.data["receiver"] == {}
    assert state_of(hass, entry, "receiver_message_rate") is None
    asked = stats_requests(aioclient_mock)
    await coordinator.async_refresh()
    assert stats_requests(aioclient_mock) == asked


@pytest.mark.receiver_stats
async def test_a_lost_file_makes_the_sensors_unavailable(hass, feeder, aioclient_mock):
    serve(aioclient_mock)
    clock = [1000.0]
    with patch.object(coordinator_module.online_module, "_monotonic", lambda: clock[0]):
        entry = await setup_entry(hass)
        coordinator = coordinator_of(hass, entry)
        serve(aioclient_mock, text="not json")
        clock[0] += 61
        await coordinator.async_refresh()
        await hass.async_block_till_done()

        assert coordinator.last_update_success
        assert coordinator.stats_url == STATS_URL
        assert state_of(hass, entry, "receiver_signal").state == "unavailable"

        serve(aioclient_mock)
        clock[0] += 61
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert state_of(hass, entry, "receiver_signal").state == "-8.1"


# -- the settings form -------------------------------------------------------
async def _path_report(hass, entry) -> str:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"config_area": "basic"}
    )
    return result["description_placeholders"]["path_report"]


@pytest.mark.receiver_stats
async def test_form_says_what_the_stats_file_reports(hass, aioclient_mock):
    serve(aioclient_mock)
    report = await _path_report(hass, make_entry(hass))
    assert (
        "✅ Receiver stats: `/data/stats.json` (message rate, signal, noise, gain)"
    ) in report

    serve(aioclient_mock, text=current(NET_ONLY))
    report = await _path_report(hass, make_entry(hass))
    assert "✅ Receiver stats: `/data/stats.json` (message rate, no radio figures)" in report

    serve(aioclient_mock, status=404)
    report = await _path_report(hass, make_entry(hass))
    assert "❌ Receiver stats: `/data/stats.json` (not found (HTTP 404))" in report
