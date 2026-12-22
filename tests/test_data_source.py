"""Where the aircraft list comes from: the local feeder, adsb.fi, the
feeder with adsb.fi as a stand-in while it is down, or both merged.

adsb.fi is never contacted here. Most tests replace the client
(online_client.py, tested on its own) by a fake that records what it was
asked; the ones that count requests use the real client against Home
Assistant's test session.
"""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adsb_aircraft_tracker.const import (
    ADSBFI_ATTRIBUTION,
    ADSBFI_GLOBE_URL,
    ADSBFI_HOME_URL,
    AIRCRAFT_DB_URL,
    CONF_AIRCRAFT_PHOTOS,
    CONF_DATA_SOURCE,
    CONF_DISTANCE_LIMIT,
    CONF_LOGBOOK_ENABLED,
    CONF_ONLINE_INTERVAL,
    CONF_ROUTE_API_CONTACT,
    CONF_UPDATE_INTERVAL,
    DEFAULT_ONLINE_INTERVAL,
    DOMAIN,
    FALLBACK_AFTER_FAILURES,
    INTEGRATION_VERSION,
    LOCAL_RETRY_INTERVAL,
    MAX_ONLINE_INTERVAL,
    MERGED_MAX_POSITION_AGE,
    ONLINE_DEFAULT_RADIUS_NM,
    ONLINE_MAX_RADIUS_NM,
    ONLINE_MIN_INTERVAL,
    SOURCE_ADSBFI,
    SOURCE_LOCAL,
    SOURCE_LOCAL_FALLBACK,
    SOURCE_MERGED,
)
from custom_components.adsb_aircraft_tracker import online_client as online_module
from custom_components.adsb_aircraft_tracker.coordinator import (
    ACTIVE_MERGED,
    AIRCRAFT_SOURCE_BOTH,
    _LOCAL_FAILURES,
    effective_update_interval,
    merge_aircraft,
    online_radius_nm,
)
from custom_components.adsb_aircraft_tracker.online_client import (
    LIMITER_KEY,
    OnlineSourceError,
    get_limiter,
)

from .conftest import (
    AIRCRAFT,
    AIRCRAFT_DB,
    FEEDER_URL,
    coordinator_of,
    feeder_json,
    setup_entry,
)

CLIENT = "custom_components.adsb_aircraft_tracker.coordinator.OnlineClient"

# What adsb.fi answers, already in the local shape (the client's job): no
# r_dst, no message count. Made-up positions around the test home.
ONLINE_AIRCRAFT = [
    {"hex": "b00001", "flight": "SWA77   ", "r": "N700SW", "t": "B737",
     "lat": 32.88, "lon": -117.22743, "alt_baro": 4000, "gs": 210},
    {"hex": "b00002", "flight": "ASA12", "r": "N200AS", "t": "B739",
     "lat": 33.87336, "lon": -117.22743, "alt_baro": 30000, "gs": 440},
]


@pytest.fixture
def online():
    """Stand in for the adsb.fi client. Yields (class mock, instance)."""
    with patch(CLIENT) as cls:
        client = cls.return_value
        client.backing_off = False
        client.async_fetch = AsyncMock(
            return_value={
                "aircraft": ONLINE_AIRCRAFT,
                "now": 1_800_000_000,
                "messages": 0,
            }
        )
        yield cls, client


class FakeClock:
    """The clock of the coordinator and the adsb.fi limiter, moved by hand.
    A wait in the limiter moves it too, and is recorded."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def tick(self, seconds: float) -> None:
        self.now += seconds

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def clock():
    fake = FakeClock()
    with (
        patch.object(online_module, "_monotonic", lambda: fake.now),
        patch.object(online_module, "_sleep", fake.sleep),
    ):
        yield fake


# The request the real client makes for the test home and the default radius
ONLINE_URL = (
    "https://opendata.adsb.fi/api/v3/lat/32.873/lon/-117.227"
    f"/dist/{ONLINE_DEFAULT_RADIUS_NM}"
)


def online_http(aioclient_mock, **kwargs) -> None:
    """Have the test session answer as adsb.fi (for the real client)."""
    aioclient_mock.get(
        ONLINE_URL,
        **(kwargs or {"json": {"ac": ONLINE_AIRCRAFT, "now": 1_800_000_000_000}}),
    )


def online_requests(aioclient_mock) -> int:
    return sum(1 for call in aioclient_mock.mock_calls if str(call[1]) == ONLINE_URL)


def feeder_down(aioclient_mock, online: bool = False) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    aioclient_mock.get(FEEDER_URL, exc=aiohttp.ClientError("connection refused"))
    if online:
        online_http(aioclient_mock)


def feeder_up(aioclient_mock, aircraft: list[dict] | None = None) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    aioclient_mock.get(FEEDER_URL, text=feeder_json(aircraft))


def local_requests(aioclient_mock) -> int:
    return sum(1 for call in aioclient_mock.mock_calls if str(call[1]) == FEEDER_URL)


async def setup_online_only(hass, **options) -> MockConfigEntry:
    """An adsb.fi-only entry: no feeder host at all."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="adsb.fi",
        data={CONF_DATA_SOURCE: SOURCE_ADSBFI},
        options={CONF_AIRCRAFT_PHOTOS: False, **options},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def state_of(hass, entry, sensor_type: str, domain: str = "sensor"):
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, f"{entry.entry_id}_{sensor_type}"
    )
    return hass.states.get(entity_id)


async def poll(hass, coordinator) -> None:
    await coordinator.async_refresh()
    # Merged mode asks adsb.fi in a background task: let it finish
    await hass.async_block_till_done(wait_background_tasks=True)


# -- local only --------------------------------------------------------------
async def test_no_source_option_is_local_and_never_touches_adsbfi(hass, feeder, online):
    cls, client = online
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)
    await poll(hass, coordinator)

    assert coordinator.data_source == SOURCE_LOCAL
    assert coordinator.active_source == SOURCE_LOCAL
    assert coordinator.data["source"] == SOURCE_LOCAL
    assert coordinator.online_client is None
    cls.assert_not_called()
    client.async_fetch.assert_not_called()


async def test_local_only_failure_does_not_fall_back(hass, feeder, online, aioclient_mock):
    cls, client = online
    entry = await setup_entry(hass, **{CONF_DATA_SOURCE: SOURCE_LOCAL})
    coordinator = coordinator_of(hass, entry)

    feeder_down(aioclient_mock)
    for _ in range(FALLBACK_AFTER_FAILURES + 2):
        await poll(hass, coordinator)

    assert coordinator.last_update_success is False
    cls.assert_not_called()
    client.async_fetch.assert_not_called()


async def test_local_data_has_no_attribution(hass, feeder):
    entry = await setup_entry(hass)

    state = state_of(hass, entry, "all_aircraft")
    assert state.attributes["data_source"] == SOURCE_LOCAL
    assert state.attributes["source_url"] == FEEDER_URL
    assert "attribution" not in state.attributes
    assert "attribution" not in state_of(hass, entry, "closest_aircraft").attributes


# -- adsb.fi only ------------------------------------------------------------
async def test_adsbfi_entry_without_host(hass, feeder, online, aioclient_mock):
    cls, client = online
    entry = await setup_online_only(hass, **{CONF_ROUTE_API_CONTACT: "me@example.test"})

    assert entry.state is ConfigEntryState.LOADED
    cls.assert_called_once_with(
        hass, version=INTEGRATION_VERSION, contact="me@example.test"
    )
    coordinator = coordinator_of(hass, entry)
    assert coordinator.data_source == SOURCE_ADSBFI
    assert coordinator.active_source == SOURCE_ADSBFI
    assert coordinator.adsb_host is None
    assert coordinator.adsb_url is None
    assert coordinator.data["source"] == SOURCE_ADSBFI
    assert coordinator.data["aircraft_count"] == 2
    assert coordinator.data["total_messages"] == 0
    assert coordinator.data["last_update"] == 1_800_000_000

    aircraft = {a["hex"]: a for a in coordinator.data["aircraft"]}
    # Distances come from the positions, not from readsb's r_dst
    assert aircraft["b00001"]["distance_mi"] == pytest.approx(0.5, abs=0.1)
    assert aircraft["b00002"]["distance_mi"] == pytest.approx(69.1, abs=0.2)
    assert aircraft["b00001"]["flight"] == "SWA77"
    assert coordinator.data["aircraft"][0]["hex"] == "b00001"  # closest first

    # Asked once, around home, and the feeder not at all
    client.async_fetch.assert_awaited_once_with(
        hass.config.latitude, hass.config.longitude, ONLINE_DEFAULT_RADIUS_NM
    )
    assert local_requests(aioclient_mock) == 0

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_adsbfi_links_and_attribution(hass, feeder, online):
    entry = await setup_online_only(hass)
    coordinator = coordinator_of(hass, entry)

    for sensor_type in ("all_aircraft", "closest_aircraft", "top_aircraft"):
        state = state_of(hass, entry, sensor_type)
        assert state.attributes["attribution"] == ADSBFI_ATTRIBUTION, sensor_type
    state = state_of(hass, entry, "all_aircraft")
    assert state.attributes["data_source"] == SOURCE_ADSBFI
    assert state.attributes["source_url"] == ADSBFI_HOME_URL
    assert (
        state_of(hass, entry, "military_aircraft", "binary_sensor").attributes[
            "attribution"
        ]
        == ADSBFI_ATTRIBUTION
    )
    # The database status sensor is not adsb.fi data
    assert "attribution" not in state_of(
        hass, entry, "military_database_status"
    ).attributes

    # No feeder map to link to: notifications open adsb.fi's globe
    manager = hass.data[DOMAIN][entry.entry_id]["notification_manager"]
    assert manager.aircraft_url({"hex": "b00001"}) == ADSBFI_GLOBE_URL.format(
        hex="b00001"
    )
    assert coordinator.aircraft_link("b00002") == ADSBFI_GLOBE_URL.format(hex="b00002")
    assert coordinator.configuration_url == ADSBFI_HOME_URL


async def test_online_error_is_update_failed(hass, feeder, online, clock):
    cls, client = online
    entry = await setup_online_only(hass)
    coordinator = coordinator_of(hass, entry)

    client.async_fetch.side_effect = OnlineSourceError("HTTP 429")
    clock.tick(ONLINE_MIN_INTERVAL)
    await poll(hass, coordinator)

    assert coordinator.last_update_success is False
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert "429" in str(coordinator.last_exception)
    # One request for the failed poll, no retry
    assert client.async_fetch.await_count == 2


# -- politeness, with the real client ----------------------------------------
async def test_adsbfi_is_never_asked_twice_within_the_minimum_interval(
    hass, feeder, clock, aioclient_mock
):
    online_http(aioclient_mock)
    entry = await setup_online_only(hass)
    coordinator = coordinator_of(hass, entry)
    assert online_requests(aioclient_mock) == 1

    # Manual refreshes in quick succession reuse the last answer
    for _ in range(4):
        clock.tick(2)
        await poll(hass, coordinator)
        assert coordinator.last_update_success is True
    assert online_requests(aioclient_mock) == 1
    assert coordinator.data["aircraft_count"] == 2
    assert clock.slept == []

    clock.tick(2)
    await poll(hass, coordinator)
    assert online_requests(aioclient_mock) == 2


async def test_poll_tick_a_moment_early_makes_exactly_one_request(
    hass, feeder, clock, aioclient_mock
):
    """Poll timer and minimum interval are both 10 s; Home Assistant's timer
    can fire a little early. That poll waits the moment out and gets new data."""
    online_http(aioclient_mock)
    entry = await setup_online_only(hass)
    coordinator = coordinator_of(hass, entry)

    for n in range(2, 6):
        clock.tick(9.9)
        await poll(hass, coordinator)
        assert coordinator.last_update_success is True, coordinator.last_exception
        assert online_requests(aioclient_mock) == n
    # Each time: the missing 0.1 s waited, then asked
    assert clock.slept == [pytest.approx(0.1)] * 4


async def test_reload_keeps_the_spacing(hass, feeder, clock, aioclient_mock):
    """Saving the options reloads the entry: no extra request to adsb.fi."""
    online_http(aioclient_mock)
    entry = await setup_online_only(hass)
    limiter = hass.data[LIMITER_KEY]

    for _ in range(3):
        clock.tick(1)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
    assert online_requests(aioclient_mock) == 1
    assert coordinator_of(hass, entry).data["aircraft_count"] == 2
    # Unloading does not drop the limiter either
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.data[LIMITER_KEY] is limiter


async def test_reload_keeps_the_pause(hass, feeder, clock, aioclient_mock):
    online_http(aioclient_mock)
    entry = await setup_online_only(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    online_http(aioclient_mock, status=429, headers={"Retry-After": "600"})
    clock.tick(ONLINE_MIN_INTERVAL)
    await poll(hass, coordinator_of(hass, entry))
    assert online_requests(aioclient_mock) == 1
    assert get_limiter(hass).blocked

    # Reloads and the setup retries that follow: not one request
    for _ in range(3):
        clock.tick(ONLINE_MIN_INTERVAL)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY
    assert online_requests(aioclient_mock) == 1


async def test_two_entries_share_spacing_and_pause(hass, feeder, clock, aioclient_mock):
    online_http(aioclient_mock)
    first = coordinator_of(hass, await setup_online_only(hass))
    second = coordinator_of(hass, await setup_online_only(hass))
    assert online_requests(aioclient_mock) == 1  # the second got the first's answer

    for _ in range(3):
        clock.tick(ONLINE_MIN_INTERVAL)
        await poll(hass, first)
        await poll(hass, second)
    assert online_requests(aioclient_mock) == 4  # one per interval, not two
    assert second.data["aircraft_count"] == 2

    aioclient_mock.clear_requests()
    online_http(aioclient_mock, status=429)
    clock.tick(ONLINE_MIN_INTERVAL)
    await poll(hass, first)
    await poll(hass, second)
    assert online_requests(aioclient_mock) == 1  # refused once, both stop
    assert first.last_update_success is False
    assert second.last_update_success is False
    assert first.online_client.backing_off and second.online_client.backing_off


# -- radius and interval -----------------------------------------------------
def test_radius_conversion():
    assert online_radius_nm(0) == ONLINE_DEFAULT_RADIUS_NM
    assert online_radius_nm(None) == ONLINE_DEFAULT_RADIUS_NM
    # Statute miles to nautical miles, rounded up
    assert online_radius_nm(10) == 9  # 8.69 nm
    assert online_radius_nm(115) == 100  # 99.93 nm
    assert online_radius_nm(116) == 101
    assert online_radius_nm(0.2) == 1
    assert online_radius_nm(5000) == ONLINE_MAX_RADIUS_NM


async def test_radius_follows_the_distance_limit(hass, feeder, online):
    cls, client = online
    await setup_online_only(hass, **{CONF_DISTANCE_LIMIT: 10})
    assert client.async_fetch.await_args.args[2] == 9

    client.async_fetch.reset_mock()
    await setup_online_only(hass, **{CONF_DISTANCE_LIMIT: 5000})
    assert client.async_fetch.await_args.args[2] == ONLINE_MAX_RADIUS_NM


def test_interval_clamp_function():
    five = timedelta(seconds=5)
    assert effective_update_interval(SOURCE_LOCAL, five) == five
    for source in (SOURCE_ADSBFI, SOURCE_LOCAL_FALLBACK):
        assert effective_update_interval(source, five) == timedelta(
            seconds=ONLINE_MIN_INTERVAL
        )
        assert effective_update_interval(source, timedelta(seconds=30)) == timedelta(
            seconds=30
        )


async def test_interval_clamp(hass, feeder, online):
    local = await setup_entry(hass, **{CONF_UPDATE_INTERVAL: 5})
    assert coordinator_of(hass, local).update_interval == timedelta(seconds=5)

    online_only = await setup_online_only(hass, **{CONF_UPDATE_INTERVAL: 5})
    assert coordinator_of(hass, online_only).update_interval == timedelta(
        seconds=ONLINE_MIN_INTERVAL
    )


async def test_interval_clamp_in_fallback_mode(hass, feeder, online):
    entry = await setup_entry(
        hass, **{CONF_UPDATE_INTERVAL: 5, CONF_DATA_SOURCE: SOURCE_LOCAL_FALLBACK}
    )
    assert coordinator_of(hass, entry).update_interval == timedelta(
        seconds=ONLINE_MIN_INTERVAL
    )


# -- local with adsb.fi as fallback -----------------------------------------
async def setup_fallback(hass):
    entry = await setup_entry(hass, **{CONF_DATA_SOURCE: SOURCE_LOCAL_FALLBACK})
    return entry, coordinator_of(hass, entry)


async def test_fallback_mode_uses_local_while_it_works(hass, feeder, online):
    cls, client = online
    entry, coordinator = await setup_fallback(hass)
    await poll(hass, coordinator)

    assert coordinator.data_source == SOURCE_LOCAL_FALLBACK
    assert coordinator.active_source == SOURCE_LOCAL
    assert coordinator.data["aircraft_count"] == len(AIRCRAFT)
    cls.assert_called_once()  # the client exists, but is not asked
    client.async_fetch.assert_not_called()
    assert "attribution" not in state_of(hass, entry, "all_aircraft").attributes


async def test_fallback_after_exactly_n_failures(
    hass, feeder, online, clock, aioclient_mock, caplog
):
    cls, client = online
    entry, coordinator = await setup_fallback(hass)

    feeder_down(aioclient_mock)
    for _ in range(FALLBACK_AFTER_FAILURES - 1):
        clock.tick(ONLINE_MIN_INTERVAL)
        await poll(hass, coordinator)
        # Not yet: the poll fails as it always did
        assert coordinator.last_update_success is False
        assert isinstance(coordinator.last_exception, UpdateFailed)
        assert coordinator.active_source == SOURCE_LOCAL
    client.async_fetch.assert_not_called()

    clock.tick(ONLINE_MIN_INTERVAL)
    await poll(hass, coordinator)
    assert coordinator.last_update_success is True
    assert coordinator.active_source == SOURCE_ADSBFI
    assert coordinator.data["source"] == SOURCE_ADSBFI
    assert {a["hex"] for a in coordinator.data["aircraft"]} == {"b00001", "b00002"}
    assert client.async_fetch.await_count == 1
    assert local_requests(aioclient_mock) == FALLBACK_AFTER_FAILURES

    state = state_of(hass, entry, "all_aircraft")
    assert state.attributes["attribution"] == ADSBFI_ATTRIBUTION
    assert state.attributes["data_source"] == SOURCE_ADSBFI

    # One log line for the switch, none for the polls that follow
    for _ in range(3):
        clock.tick(ONLINE_MIN_INTERVAL)
        await poll(hass, coordinator)
    assert caplog.text.count("using adsb.fi") == 1


async def test_a_local_success_resets_the_failure_count(
    hass, feeder, online, clock, aioclient_mock
):
    cls, client = online
    entry, coordinator = await setup_fallback(hass)

    for _ in range(3):
        feeder_down(aioclient_mock)
        for _ in range(FALLBACK_AFTER_FAILURES - 1):
            await poll(hass, coordinator)
        feeder_up(aioclient_mock)
        await poll(hass, coordinator)
        assert coordinator.last_update_success is True

    assert coordinator.active_source == SOURCE_LOCAL
    client.async_fetch.assert_not_called()


async def test_local_is_retried_at_most_once_per_retry_interval(
    hass, feeder, online, clock, aioclient_mock
):
    cls, client = online
    entry, coordinator = await setup_fallback(hass)
    feeder_down(aioclient_mock)
    for _ in range(FALLBACK_AFTER_FAILURES):
        clock.tick(ONLINE_MIN_INTERVAL)
        await poll(hass, coordinator)
    assert coordinator.active_source == SOURCE_ADSBFI

    feeder_down(aioclient_mock)  # also clears the request log
    retry = LOCAL_RETRY_INTERVAL.total_seconds()
    polls = int(retry // ONLINE_MIN_INTERVAL)
    # Every poll short of the retry interval goes to adsb.fi only
    for _ in range(polls - 1):
        clock.tick(ONLINE_MIN_INTERVAL)
        await poll(hass, coordinator)
    assert local_requests(aioclient_mock) == 0
    assert coordinator.active_source == SOURCE_ADSBFI

    # Three retry intervals: three local attempts, whatever the poll count
    for _ in range(polls * 3):
        clock.tick(ONLINE_MIN_INTERVAL)
        await poll(hass, coordinator)
    assert local_requests(aioclient_mock) == 3
    assert coordinator.last_update_success is True
    assert coordinator.active_source == SOURCE_ADSBFI
    # adsb.fi: one request per poll, never more
    assert client.async_fetch.await_count == 1 + (polls - 1) + polls * 3


async def test_switch_back_on_local_success(
    hass, feeder, online, clock, aioclient_mock, caplog
):
    cls, client = online
    entry, coordinator = await setup_fallback(hass)
    feeder_down(aioclient_mock)
    for _ in range(FALLBACK_AFTER_FAILURES):
        clock.tick(ONLINE_MIN_INTERVAL)
        await poll(hass, coordinator)
    assert coordinator.active_source == SOURCE_ADSBFI

    feeder_up(aioclient_mock)
    clock.tick(LOCAL_RETRY_INTERVAL.total_seconds())
    asked = client.async_fetch.await_count
    await poll(hass, coordinator)

    assert coordinator.active_source == SOURCE_LOCAL
    assert coordinator.data["source"] == SOURCE_LOCAL
    assert coordinator.data["aircraft_count"] == len(AIRCRAFT)
    assert client.async_fetch.await_count == asked  # local answered: no request
    assert "attribution" not in state_of(hass, entry, "all_aircraft").attributes
    assert caplog.text.count("is back") == 1

    # The counter starts over: one failure is a failure again, not a switch
    feeder_down(aioclient_mock)
    await poll(hass, coordinator)
    assert coordinator.last_update_success is False
    assert client.async_fetch.await_count == asked


async def test_fallback_when_adsbfi_fails_too(
    hass, feeder, online, clock, aioclient_mock
):
    cls, client = online
    entry, coordinator = await setup_fallback(hass)
    feeder_down(aioclient_mock)
    client.async_fetch.side_effect = OnlineSourceError("down")
    for _ in range(FALLBACK_AFTER_FAILURES):
        clock.tick(ONLINE_MIN_INTERVAL)
        await poll(hass, coordinator)

    assert coordinator.last_update_success is False
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert client.async_fetch.await_count == 1


async def test_feeder_down_at_startup_still_reaches_the_fallback(
    hass, online, clock, aioclient_mock
):
    """A failed first poll makes Home Assistant retry the setup with a new
    coordinator; the failures are counted across those attempts."""
    cls, client = online
    feeder_down(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test feeder",
        data={"adsb_host": "feeder.test", "adsb_port": 8080,
              "adsb_path": "/data/aircraft.json"},
        options={CONF_AIRCRAFT_PHOTOS: False,
                 CONF_DATA_SOURCE: SOURCE_LOCAL_FALLBACK},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY

    for _ in range(FALLBACK_AFTER_FAILURES - 2):
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY
    client.async_fetch.assert_not_called()

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert coordinator_of(hass, entry).active_source == SOURCE_ADSBFI
    assert client.async_fetch.await_count == 1


# -- the stale failure count --------------------------------------------------
async def test_failure_count_is_dropped_when_the_mode_no_longer_uses_it(
    hass, feeder, online, aioclient_mock
):
    entry, coordinator = await setup_fallback(hass)
    feeder_down(aioclient_mock)
    await poll(hass, coordinator)
    assert hass.data[_LOCAL_FAILURES] == {entry.entry_id: 1}

    # Switched to local only (the options save reloads the entry)
    feeder_up(aioclient_mock)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_DATA_SOURCE: SOURCE_LOCAL}
    )
    await hass.async_block_till_done()
    assert coordinator_of(hass, entry).data_source == SOURCE_LOCAL
    assert hass.data[_LOCAL_FAILURES] == {}


async def test_failure_count_is_dropped_with_the_entry(
    hass, feeder, online, aioclient_mock
):
    entry, coordinator = await setup_fallback(hass)
    feeder_down(aioclient_mock)
    await poll(hass, coordinator)
    assert hass.data[_LOCAL_FAILURES] == {entry.entry_id: 1}

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.data[_LOCAL_FAILURES] == {}


# -- merged: the local feeder plus adsb.fi -----------------------------------
def test_merge_local_position_wins():
    local = [{"hex": "a00001", "flight": "UAL123", "lat": 1.0, "lon": 2.0, "alt_baro": 3000}]
    online = [{"hex": "A00001", "flight": "XXX999", "lat": 9.0, "lon": 9.0,
               "alt_baro": 9000, "seen_pos": 0.5}]

    merged, contributed = merge_aircraft(local, online)

    assert merged == [
        {**local[0], "_source": SOURCE_LOCAL, "_position_source": SOURCE_LOCAL}
    ]
    assert contributed is False
    assert "_source" not in local[0]  # inputs are left alone


def test_merge_fills_a_missing_position_from_adsbfi():
    local = [{"hex": "ae0004", "flight": "RCH801", "type": "mode_s", "alt_baro": 20000,
              "rssi": -20.1}]
    online = [{"hex": "ae0004", "lat": 33.0, "lon": -117.0, "seen_pos": 2.0,
               "type": "mlat", "mlat": ["lat", "lon"], "alt_baro": 21000, "rssi": -3.0}]

    (plane,), contributed = merge_aircraft(local, online)

    assert contributed is True
    assert (plane["lat"], plane["lon"], plane["seen_pos"]) == (33.0, -117.0, 2.0)
    # What describes the position comes with it
    assert plane["type"] == "mlat" and plane["mlat"] == ["lat", "lon"]
    # Nothing local is replaced, and reception figures are never copied
    assert plane["alt_baro"] == 20000
    assert plane["rssi"] == -20.1
    assert plane["_source"] == AIRCRAFT_SOURCE_BOTH
    assert plane["_position_source"] == SOURCE_ADSBFI


def test_merge_does_not_fill_a_stale_position():
    local = [{"hex": "ae0004", "flight": "RCH801", "r": "00-0001"}]
    online = [{"hex": "ae0004", "flight": "RCH801", "r": "00-0001",
               "lat": 33.0, "lon": -117.0, "seen_pos": MERGED_MAX_POSITION_AGE + 1}]

    (plane,), contributed = merge_aircraft(local, online)

    assert "lat" not in plane
    assert contributed is False
    assert plane["_source"] == SOURCE_LOCAL
    assert plane["_position_source"] is None


def test_merge_fills_missing_fields_without_overwriting():
    local = [{"hex": "a00003", "flight": "        ", "t": "C172", "lat": 1.0, "lon": 2.0,
              "squawk": "1200"}]
    online = [{"hex": "a00003", "flight": "N172SP  ", "r": "N172SP", "t": "C182",
               "squawk": "7000", "desc": "CESSNA 172", "lat": 5.0, "lon": 5.0,
               "dst": 12.3, "seen": 0.1, "messages": 999}]

    (plane,), contributed = merge_aircraft(local, online)

    assert contributed is True
    assert plane["flight"] == "N172SP  "  # blank locally
    assert plane["r"] == "N172SP" and plane["desc"] == "CESSNA 172"
    assert plane["t"] == "C172" and plane["squawk"] == "1200"  # kept
    assert (plane["lat"], plane["lon"]) == (1.0, 2.0)
    assert not {"dst", "seen", "messages"} & set(plane)
    assert plane["_source"] == AIRCRAFT_SOURCE_BOTH
    assert plane["_position_source"] == SOURCE_LOCAL


def test_merge_adds_adsbfi_only_aircraft_with_a_fresh_position():
    online = [
        {"hex": "c00001", "lat": 1.0, "lon": 2.0, "seen_pos": 1.0},
        {"hex": "c00002", "lat": 1.0, "lon": 2.0},  # no age given: fresh
        {"hex": "c00003", "lat": 1.0, "lon": 2.0, "seen_pos": MERGED_MAX_POSITION_AGE + 1},
        {"hex": "c00004", "flight": "NOPOS"},
        {"lat": 1.0, "lon": 2.0},  # no hex
    ]

    merged, contributed = merge_aircraft([], online)
    assert [p["hex"] for p in merged] == ["c00001", "c00002"]
    assert all(p["_source"] == p["_position_source"] == SOURCE_ADSBFI for p in merged)
    assert contributed is True

    merged, contributed = merge_aircraft([], online[2:])
    assert merged == [] and contributed is False


# What adsb.fi has next to the fake feeder's five (conftest.AIRCRAFT)
MERGE_ONLINE = [
    # Also heard locally with a position: local wins
    {"hex": "a00001", "flight": "XXX999", "r": "N12345", "t": "B738",
     "lat": 34.0, "lon": -117.22743, "alt_baro": 9000, "seen_pos": 0.2},
    # Local has no position for it: adsb.fi's is taken (hex in capitals)
    {"hex": "AE0004", "flight": "RCH801", "t": "C17", "r": "00-0001",
     "lat": 32.97336, "lon": -117.22743, "alt_baro": 20000, "seen_pos": 1.0},
    # Local has no callsign for it
    {"hex": "a00003", "flight": "N172SP  ", "r": "N172SP", "t": "C172",
     "lat": 35.0, "lon": -117.22743, "seen_pos": 0.5},
    # Only adsb.fi has these: fresh, stale, and without a position
    {"hex": "c00001", "flight": "ASA12", "r": "N200AS", "t": "B739",
     "lat": 34.5, "lon": -117.22743, "alt_baro": 30000, "gs": 440, "seen_pos": 0.3},
    {"hex": "c00002", "flight": "OLD1", "lat": 33.0, "lon": -117.22743,
     "seen_pos": MERGED_MAX_POSITION_AGE + 30},
    {"hex": "c00003", "flight": "NOPOS1"},
]


def online_reply(aircraft: list[dict]) -> dict:
    return {"aircraft": aircraft, "now": 1_800_000_000, "messages": 0}


async def setup_merged(hass, client, aircraft=None, **options):
    """Merged mode, set up and polled once more so adsb.fi's list (asked for
    in the background by the first poll) is in."""
    client.async_fetch.return_value = online_reply(
        MERGE_ONLINE if aircraft is None else aircraft
    )
    entry = await setup_entry(
        hass, **{CONF_DATA_SOURCE: SOURCE_MERGED, CONF_UPDATE_INTERVAL: 5, **options}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = coordinator_of(hass, entry)
    await poll(hass, coordinator)
    return entry, coordinator


async def test_merged_list(hass, feeder, online):
    cls, client = online
    entry, coordinator = await setup_merged(hass, client)

    assert coordinator.data_source == SOURCE_MERGED
    assert coordinator.active_source == ACTIVE_MERGED
    assert coordinator.data["source"] == ACTIVE_MERGED
    aircraft = {a["hex"]: a for a in coordinator.data["aircraft"]}
    assert set(aircraft) == {a["hex"] for a in AIRCRAFT} | {"c00001"}

    # Local position and callsign win
    assert aircraft["a00001"]["distance_mi"] == pytest.approx(0.5, abs=0.1)
    assert aircraft["a00001"]["flight"] == "UAL123"
    assert aircraft["a00001"]["altitude_ft"] == 3000
    # Position from adsb.fi where the receiver has none (0.1 degree: 6.9 mi)
    assert aircraft["ae0004"]["distance_mi"] == pytest.approx(6.9, abs=0.1)
    assert aircraft["ae0004"]["flight"] == "RCH801"
    # Callsign filled in, the local (MLAT) position kept
    assert aircraft["a00003"]["flight"] == "N172SP"
    assert aircraft["a00003"]["position_derived"] is True
    # Only adsb.fi has it
    assert aircraft["c00001"]["distance_mi"] == pytest.approx(112.4, abs=0.5)
    assert aircraft["c00001"]["flight"] == "ASA12"

    assert {h: a["source"] for h, a in aircraft.items()} == {
        "a00001": SOURCE_LOCAL,
        "a00002": SOURCE_LOCAL,
        "a00005": SOURCE_LOCAL,
        "a00003": AIRCRAFT_SOURCE_BOTH,
        "ae0004": AIRCRAFT_SOURCE_BOTH,
        "c00001": SOURCE_ADSBFI,
    }
    assert {h: a["position_source"] for h, a in aircraft.items()} == {
        "a00001": SOURCE_LOCAL,
        "a00002": SOURCE_LOCAL,
        "a00005": SOURCE_LOCAL,
        "a00003": SOURCE_LOCAL,
        "ae0004": SOURCE_ADSBFI,
        "c00001": SOURCE_ADSBFI,
    }
    # Feeder figures stay the feeder's
    assert coordinator.data["total_messages"] == 12345

    # The sensors credit adsb.fi and say where each aircraft came from
    state = state_of(hass, entry, "all_aircraft")
    assert state.attributes["attribution"] == ADSBFI_ATTRIBUTION
    assert state.attributes["data_source"] == ACTIVE_MERGED
    assert state.attributes["source_url"] == FEEDER_URL
    sources = {
        value["hex"]: value["source"]
        for key, value in state.attributes.items()
        if key.startswith("aircraft_")
    }
    assert sources["c00001"] == SOURCE_ADSBFI and sources["a00001"] == SOURCE_LOCAL
    assert (
        state_of(hass, entry, "closest_aircraft").attributes["attribution"]
        == ADSBFI_ATTRIBUTION
    )
    # The military aircraft is found in the merged list as in a local one
    military = state_of(hass, entry, "military_aircraft", "binary_sensor")
    assert military.state == "on"
    assert military.attributes["attribution"] == ADSBFI_ATTRIBUTION
    assert military.attributes["military_1"]["source"] == AIRCRAFT_SOURCE_BOTH


async def test_merged_distance_limit_applies_to_both(hass, feeder, online):
    cls, client = online
    entry, coordinator = await setup_merged(hass, client, **{CONF_DISTANCE_LIMIT: 100})

    hexes = {a["hex"] for a in coordinator.data["aircraft"]}
    assert "c00001" not in hexes  # 112 mi
    assert "ae0004" in hexes  # in range thanks to adsb.fi's position
    assert client.async_fetch.await_args.args[2] == 87  # 100 mi in nm, rounded up


async def test_tags_in_the_single_source_modes(hass, feeder, online):
    local = await setup_entry(hass)
    assert {a["source"] for a in coordinator_of(hass, local).data["aircraft"]} == {
        SOURCE_LOCAL
    }
    by_hex = {a["hex"]: a for a in coordinator_of(hass, local).data["aircraft"]}
    assert by_hex["a00001"]["position_source"] == SOURCE_LOCAL
    assert by_hex["ae0004"]["position_source"] is None

    online_only = await setup_online_only(hass)
    aircraft = coordinator_of(hass, online_only).data["aircraft"]
    assert {a["source"] for a in aircraft} == {SOURCE_ADSBFI}
    assert {a["position_source"] for a in aircraft} == {SOURCE_ADSBFI}


async def test_merged_update_interval_is_not_clamped(hass, feeder, online):
    cls, client = online
    entry, coordinator = await setup_merged(hass, client)
    assert coordinator.update_interval == timedelta(seconds=5)
    assert coordinator.online_interval == DEFAULT_ONLINE_INTERVAL
    assert effective_update_interval(SOURCE_MERGED, timedelta(seconds=5)) == timedelta(
        seconds=5
    )


@pytest.mark.parametrize(
    ("configured", "used"),
    [(3, ONLINE_MIN_INTERVAL), (45, 45), (99999, MAX_ONLINE_INTERVAL), ("x", DEFAULT_ONLINE_INTERVAL)],
)
async def test_online_interval_is_clamped(hass, feeder, online, configured, used):
    cls, client = online
    entry, coordinator = await setup_merged(
        hass, client, **{CONF_ONLINE_INTERVAL: configured}
    )
    assert coordinator.online_interval == used


async def test_merged_asks_adsbfi_on_its_own_clock(hass, feeder, online, clock, aioclient_mock):
    """The feeder is polled every 5 s; adsb.fi once per CONF_ONLINE_INTERVAL."""
    cls, client = online
    entry, coordinator = await setup_merged(hass, client)
    assert client.async_fetch.await_count == 1
    feeder_up(aioclient_mock)  # clears the request log

    for _ in range(24):  # two minutes of 5 s polls
        clock.tick(5)
        await poll(hass, coordinator)
        assert coordinator.active_source == ACTIVE_MERGED
    assert local_requests(aioclient_mock) == 24
    assert client.async_fetch.await_count == 1 + 120 // DEFAULT_ONLINE_INTERVAL


async def test_merged_respects_a_longer_online_interval(hass, feeder, online, clock):
    cls, client = online
    entry, coordinator = await setup_merged(hass, client, **{CONF_ONLINE_INTERVAL: 60})

    for _ in range(24):
        clock.tick(5)
        await poll(hass, coordinator)
    assert client.async_fetch.await_count == 3  # at 0, 60 and 120 s


async def test_merged_with_the_real_client_keeps_requests_apart(
    hass, feeder, clock, aioclient_mock
):
    online_http(aioclient_mock)
    entry = await setup_entry(
        hass,
        **{CONF_DATA_SOURCE: SOURCE_MERGED, CONF_UPDATE_INTERVAL: 5,
           CONF_ONLINE_INTERVAL: ONLINE_MIN_INTERVAL},
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = coordinator_of(hass, entry)

    for _ in range(12):  # one minute
        clock.tick(5)
        await poll(hass, coordinator)
    assert online_requests(aioclient_mock) == 7  # at 0, 10, ... 60 s
    assert clock.slept == []
    assert coordinator.active_source == ACTIVE_MERGED
    assert {a["hex"] for a in coordinator.data["aircraft"]} >= {"b00001", "a00001"}


async def test_merged_adsbfi_failure_leaves_the_local_list(hass, feeder, online, clock):
    cls, client = online
    client.async_fetch.side_effect = OnlineSourceError("HTTP 503")
    entry = await setup_entry(hass, **{CONF_DATA_SOURCE: SOURCE_MERGED})
    coordinator = coordinator_of(hass, entry)

    for _ in range(8):
        clock.tick(10)
        await poll(hass, coordinator)
        assert coordinator.last_update_success is True
        assert coordinator.active_source == SOURCE_LOCAL
    assert coordinator.data["aircraft_count"] == len(AIRCRAFT)
    assert {a["source"] for a in coordinator.data["aircraft"]} == {SOURCE_LOCAL}
    assert "attribution" not in state_of(hass, entry, "all_aircraft").attributes
    assert state_of(hass, entry, "all_aircraft").attributes["data_source"] == SOURCE_LOCAL
    # A failed fetch is tried again after the minimum interval, not a whole
    # refresh interval later: the first poll's, then one per 10 s poll
    assert client.async_fetch.await_count == 9

    # Once it answers, back to the refresh interval
    client.async_fetch.side_effect = None
    client.async_fetch.return_value = online_reply(MERGE_ONLINE)
    for _ in range(6):
        clock.tick(10)
        await poll(hass, coordinator)
    assert client.async_fetch.await_count == 9 + 2  # at once, and 30 s on
    assert coordinator.active_source == ACTIVE_MERGED


async def test_merged_does_not_ask_while_adsbfi_is_paused(hass, feeder, online, clock):
    cls, client = online
    client.backing_off = True
    entry = await setup_entry(hass, **{CONF_DATA_SOURCE: SOURCE_MERGED})
    coordinator = coordinator_of(hass, entry)
    for _ in range(4):
        clock.tick(30)
        await poll(hass, coordinator)
    assert coordinator.last_update_success is True
    client.async_fetch.assert_not_called()


async def test_merged_aircraft_do_not_come_and_go_between_fetches(
    hass, feeder, online, clock
):
    """An adsb.fi aircraft stays in the list from one fetch to the next,
    however old our copy gets in between, and through one failed fetch."""
    cls, client = online
    aircraft = [{**a, "seen_pos": 45} if a["hex"] == "c00001" else a for a in MERGE_ONLINE]
    entry, coordinator = await setup_merged(
        hass, client, aircraft=aircraft, **{CONF_ONLINE_INTERVAL: MAX_ONLINE_INTERVAL}
    )
    calls = {"n": client.async_fetch.await_count}

    async def fetch(*args):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OnlineSourceError("timeout")
        return online_reply(aircraft)

    client.async_fetch = fetch
    for _ in range(60):  # five minutes of 5 s polls
        clock.tick(5)
        await poll(hass, coordinator)
        assert "c00001" in {a["hex"] for a in coordinator.data["aircraft"]}
        assert coordinator.active_source == ACTIVE_MERGED


async def test_merged_copy_is_dropped_whole_when_adsbfi_stops_answering(
    hass, feeder, online, clock
):
    cls, client = online
    entry, coordinator = await setup_merged(hass, client)
    assert "c00001" in {a["hex"] for a in coordinator.data["aircraft"]}
    client.async_fetch.side_effect = OnlineSourceError("down")

    # Kept for two refresh intervals (2 x 30 s)...
    for _ in range(2 * DEFAULT_ONLINE_INTERVAL // 5):
        clock.tick(5)
        await poll(hass, coordinator)
        aircraft = {a["hex"]: a for a in coordinator.data["aircraft"]}
        assert "c00001" in aircraft
        assert aircraft["ae0004"]["position_source"] == SOURCE_ADSBFI
        assert coordinator.active_source == ACTIVE_MERGED

    # ...then all of it goes at once, and the credit with it
    clock.tick(5)
    await poll(hass, coordinator)
    aircraft = {a["hex"]: a for a in coordinator.data["aircraft"]}
    assert "c00001" not in aircraft
    assert aircraft["ae0004"]["distance_mi"] is None
    assert coordinator.active_source == SOURCE_LOCAL
    assert {a["source"] for a in aircraft.values()} == {SOURCE_LOCAL}
    assert "attribution" not in state_of(hass, entry, "all_aircraft").attributes


async def test_merged_falls_back_like_fallback_mode(
    hass, feeder, online, clock, aioclient_mock
):
    cls, client = online
    entry, coordinator = await setup_merged(hass, client, aircraft=ONLINE_AIRCRAFT)

    feeder_down(aioclient_mock)
    for _ in range(FALLBACK_AFTER_FAILURES - 1):
        clock.tick(5)
        await poll(hass, coordinator)
        assert coordinator.last_update_success is False
        assert isinstance(coordinator.last_exception, UpdateFailed)

    clock.tick(5)
    await poll(hass, coordinator)
    assert coordinator.last_update_success is True
    assert coordinator.active_source == SOURCE_ADSBFI
    assert {a["hex"] for a in coordinator.data["aircraft"]} == {"b00001", "b00002"}
    assert {a["source"] for a in coordinator.data["aircraft"]} == {SOURCE_ADSBFI}
    assert state_of(hass, entry, "all_aircraft").attributes["attribution"] == (
        ADSBFI_ATTRIBUTION
    )

    # The feeder is tried again once per retry interval only
    feeder_down(aioclient_mock)
    for _ in range(int(LOCAL_RETRY_INTERVAL.total_seconds() // 5) - 1):
        clock.tick(5)
        await poll(hass, coordinator)
    assert local_requests(aioclient_mock) == 0

    feeder_up(aioclient_mock)
    clock.tick(5)
    await poll(hass, coordinator)
    assert coordinator.active_source in (SOURCE_LOCAL, ACTIVE_MERGED)
    assert {a["hex"] for a in AIRCRAFT} <= {a["hex"] for a in coordinator.data["aircraft"]}


async def test_merged_fallback_keeps_to_the_online_interval(
    hass, feeder, clock, aioclient_mock
):
    """On fallback the 5 s polls continue, and adsb.fi is still asked on the
    merged mode's own refresh interval; the polls in between get our copy."""
    online_http(aioclient_mock)
    entry = await setup_entry(
        hass, **{CONF_DATA_SOURCE: SOURCE_MERGED, CONF_UPDATE_INTERVAL: 5}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = coordinator_of(hass, entry)
    assert online_requests(aioclient_mock) == 1  # at 0 s

    feeder_down(aioclient_mock, online=True)
    for _ in range(FALLBACK_AFTER_FAILURES):  # 5, 10, 15 s: switches at 15
        clock.tick(5)
        await poll(hass, coordinator)
    assert coordinator.active_source == SOURCE_ADSBFI
    assert {a["hex"] for a in coordinator.data["aircraft"]} == {"b00001", "b00002"}
    assert online_requests(aioclient_mock) == 0  # the copy from 0 s

    for _ in range(21):  # 20 ... 120 s
        clock.tick(5)
        await poll(hass, coordinator)
        assert coordinator.last_update_success is True
        assert coordinator.active_source == SOURCE_ADSBFI
    assert online_requests(aioclient_mock) == 120 // DEFAULT_ONLINE_INTERVAL
    assert clock.slept == []


async def test_merged_fallback_at_the_shortest_online_interval(
    hass, feeder, clock, aioclient_mock
):
    online_http(aioclient_mock)
    entry = await setup_entry(
        hass,
        **{CONF_DATA_SOURCE: SOURCE_MERGED, CONF_UPDATE_INTERVAL: 5,
           CONF_ONLINE_INTERVAL: ONLINE_MIN_INTERVAL},
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = coordinator_of(hass, entry)

    feeder_down(aioclient_mock, online=True)
    for _ in range(12):  # 5 ... 60 s; on fallback from 15 s
        clock.tick(5)
        await poll(hass, coordinator)
    # Background fetch at 10 s (the feeder had not failed three times yet),
    # then on fallback at 20, 30, 40, 50, 60 s: never under 10 s apart
    assert online_requests(aioclient_mock) <= 6
    assert clock.slept == []
    assert coordinator.active_source == SOURCE_ADSBFI


async def test_merged_fallback_survives_one_failed_fetch(
    hass, feeder, online, clock, aioclient_mock
):
    cls, client = online
    entry, coordinator = await setup_merged(hass, client, aircraft=ONLINE_AIRCRAFT)
    feeder_down(aioclient_mock)
    client.async_fetch.side_effect = OnlineSourceError("timeout")
    asked = client.async_fetch.await_count

    for _ in range(FALLBACK_AFTER_FAILURES + 4):  # to 35 s
        clock.tick(5)
        await poll(hass, coordinator)
    # Past the refresh interval, adsb.fi failing: the copy (under 60 s old)
    # still serves, and adsb.fi is asked again every 10 s, not every poll
    assert coordinator.last_update_success is True
    assert coordinator.active_source == SOURCE_ADSBFI
    assert client.async_fetch.await_count == asked + 1

    for _ in range(8):  # to 75 s: the copy is too old now
        clock.tick(5)
        await poll(hass, coordinator)
    assert coordinator.last_update_success is False
    assert client.async_fetch.await_count == asked + 5  # 30, 40, 50, 60, 70 s


async def test_merged_furthest_record_is_the_receivers_own(
    hass, feeder, online, clock, aioclient_mock
):
    """adsb.fi's aircraft are logged, but the furthest record is how far the
    user's receiver reaches."""
    cls, client = online
    entry, coordinator = await setup_merged(
        hass, client, **{CONF_LOGBOOK_ENABLED: True, CONF_ONLINE_INTERVAL: 10}
    )

    # Everything moves a little each poll, as a position needs a second,
    # different one to count
    for step in range(1, 5):
        shift = step * 0.001
        feeder_up(
            aioclient_mock,
            [{**a, "lon": a["lon"] + shift} if "lon" in a else a for a in AIRCRAFT],
        )
        client.async_fetch.return_value = online_reply(
            [{**a, "lon": a["lon"] + shift} if "lon" in a else a for a in MERGE_ONLINE]
        )
        clock.tick(10)
        await poll(hass, coordinator)
        await poll(hass, coordinator)

    logbook = coordinator.logbook
    assert {"c00001", "ae0004", "a00002"} <= set(logbook.today)
    record = logbook.records["furthest"]
    # c00001 (112 mi) is adsb.fi's alone; a00002 (69 mi) is the receiver's
    assert record.hex == "a00002"
    assert record.value == pytest.approx(69.1, abs=0.2)
