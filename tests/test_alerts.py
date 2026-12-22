"""Military, emergency-squawk and low-aircraft alerts: once per visit.

An aircraft that drops out of the list for a moment and comes back must not
alert again, whether it flickers at the edge of the receiver's reach or
arrives through adsb.fi in the merged mode. The notifications themselves
are replaced by counters; nothing is sent.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.adsb_aircraft_tracker import notify as notify_module
from custom_components.adsb_aircraft_tracker import online_client as online_module
from custom_components.adsb_aircraft_tracker.const import (
    CONF_DATA_SOURCE,
    CONF_ONLINE_INTERVAL,
    CONF_OVERHEAD_ENABLED,
    CONF_ROUTE_API_CONTACT,
    CONF_UPDATE_INTERVAL,
    DEFAULT_ONLINE_INTERVAL,
    DOMAIN,
    INTEGRATION_VERSION,
    MAX_ONLINE_INTERVAL,
    SOURCE_ADSBFI,
    SOURCE_MERGED,
)
from custom_components.adsb_aircraft_tracker.http_agent import build_user_agent
from custom_components.adsb_aircraft_tracker.notify import (
    ADSBNotificationManager,
    OVERHEAD_RENOTIFY_SECONDS,
    RENOTIFY_SECONDS,
)
from custom_components.adsb_aircraft_tracker.online_client import (
    FETCHED_AT,
    OnlineSourceError,
)

from .conftest import AIRCRAFT, coordinator_of, setup_entry

CLIENT = "custom_components.adsb_aircraft_tracker.coordinator.OnlineClient"

# Two ordinary aircraft, far away and high: they never alert
QUIET = [a for a in AIRCRAFT if a["hex"] in ("a00002", "a00003")]
# Military (see conftest.AIRCRAFT_DB), no position
MILITARY = {"hex": "ae0004", "flight": "RCH801", "t": "C17", "alt_baro": 20000}
# About 0.5 mi from the test home, and low
LOW_A = {"hex": "a00001", "flight": "UAL123", "t": "B738",
         "lat": 32.88, "lon": -117.22743, "alt_baro": 1500, "gs": 200}
# About 0.2 mi away, and low
LOW_B = {"hex": "a00009", "flight": "N9PA", "t": "PA24",
         "lat": 32.876, "lon": -117.22743, "alt_baro": 1200, "gs": 90}


class Clock:
    """One clock for the alerts, the coordinator and the adsb.fi limiter."""

    def __init__(self) -> None:
        self.now = 1000.0

    def tick(self, seconds: float) -> None:
        self.now += seconds

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def clock():
    fake = Clock()
    with (
        patch.object(notify_module, "time", SimpleNamespace(monotonic=lambda: fake.now)),
        patch.object(online_module, "_monotonic", lambda: fake.now),
        patch.object(online_module, "_sleep", fake.sleep),
    ):
        yield fake


@pytest.fixture
def sent():
    """Counters in place of the three notifications."""
    manager = ADSBNotificationManager
    with (
        patch.object(manager, "_send_military_notification", AsyncMock()) as military,
        patch.object(manager, "_send_emergency_notification", AsyncMock()) as emergency,
        patch.object(manager, "_send_close_aircraft_notification", AsyncMock()) as close,
    ):
        yield SimpleNamespace(military=military, emergency=emergency, close=close)


def counts(sent) -> tuple[int, int, int]:
    return (
        sent.military.await_count,
        sent.emergency.await_count,
        sent.close.await_count,
    )


async def poll(hass, coordinator) -> None:
    await coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def show(hass, feeder, coordinator, clock, aircraft, seconds: float = 10) -> None:
    """The feeder's next list, one poll later."""
    feeder(aircraft)
    clock.tick(seconds)
    await poll(hass, coordinator)


def test_window_is_the_overhead_alerts_own():
    assert RENOTIFY_SECONDS == OVERHEAD_RENOTIFY_SECONDS == 300


# -- local feeder ------------------------------------------------------------
async def test_military_alerts_once_per_visit(hass, feeder, sent, clock):
    feeder(QUIET)
    coordinator = coordinator_of(hass, await setup_entry(hass))
    assert counts(sent) == (0, 0, 0)

    await show(hass, feeder, coordinator, clock, [*QUIET, MILITARY])
    assert sent.military.await_count == 1
    assert sent.military.await_args.args[0]["hex"] == "ae0004"

    # Still there, then flickering in and out at the edge of reception
    for aircraft in ([*QUIET, MILITARY], QUIET, [*QUIET, MILITARY], QUIET, [*QUIET, MILITARY]):
        await show(hass, feeder, coordinator, clock, aircraft)
    assert sent.military.await_count == 1

    # Gone for just under the window, back: the same visit
    await show(hass, feeder, coordinator, clock, QUIET)
    await show(hass, feeder, coordinator, clock, [*QUIET, MILITARY], RENOTIFY_SECONDS - 20)
    assert sent.military.await_count == 1

    # Gone for longer than the window: a new visit
    await show(hass, feeder, coordinator, clock, QUIET)
    await show(hass, feeder, coordinator, clock, QUIET, RENOTIFY_SECONDS + 1)
    await show(hass, feeder, coordinator, clock, [*QUIET, MILITARY])
    assert sent.military.await_count == 2
    assert counts(sent) == (2, 0, 0)


async def test_emergency_alerts_once_per_aircraft_and_code(hass, feeder, sent, clock):
    plane = {**QUIET[0], "squawk": "1200"}
    feeder([plane])
    coordinator = coordinator_of(hass, await setup_entry(hass))
    assert sent.emergency.await_count == 0

    # An aircraft already in the list starts squawking 7700: at once
    await show(hass, feeder, coordinator, clock, [{**plane, "squawk": "7700"}])
    assert sent.emergency.await_count == 1
    await show(hass, feeder, coordinator, clock, [{**plane, "squawk": "7700"}])
    assert sent.emergency.await_count == 1

    # A different emergency code from the same aircraft: at once
    await show(hass, feeder, coordinator, clock, [{**plane, "squawk": "7600"}])
    assert sent.emergency.await_count == 2

    # Out of the list and back, the code cleared and set again: the same event
    await show(hass, feeder, coordinator, clock, [])
    await show(hass, feeder, coordinator, clock, [{**plane, "squawk": "7600"}])
    await show(hass, feeder, coordinator, clock, [{**plane, "squawk": "1200"}])
    await show(hass, feeder, coordinator, clock, [{**plane, "squawk": "7600"}])
    assert sent.emergency.await_count == 2

    # Another aircraft with the same code is another emergency
    other = {**QUIET[1], "squawk": "7600"}
    await show(hass, feeder, coordinator, clock, [{**plane, "squawk": "7600"}, other])
    assert sent.emergency.await_count == 3

    # After the window the same code alerts again
    await show(hass, feeder, coordinator, clock, [plane])
    await show(hass, feeder, coordinator, clock, [plane], RENOTIFY_SECONDS + 1)
    await show(hass, feeder, coordinator, clock, [{**plane, "squawk": "7600"}])
    assert sent.emergency.await_count == 4
    assert counts(sent) == (0, 4, 0)


async def test_low_aircraft_alerts_once_per_visit(hass, feeder, sent, clock):
    feeder(QUIET)
    coordinator = coordinator_of(hass, await setup_entry(hass))

    await show(hass, feeder, coordinator, clock, [*QUIET, LOW_A])
    assert sent.close.await_count == 1
    assert sent.close.await_args.args[0]["hex"] == "a00001"
    await show(hass, feeder, coordinator, clock, [*QUIET, LOW_A])
    assert sent.close.await_count == 1

    # Another one comes closer: announced; the first is not announced again
    # when it is the closest once more
    await show(hass, feeder, coordinator, clock, [*QUIET, LOW_A, LOW_B])
    assert sent.close.await_count == 2
    assert sent.close.await_args.args[0]["hex"] == "a00009"
    await show(hass, feeder, coordinator, clock, [*QUIET, LOW_A])
    await show(hass, feeder, coordinator, clock, [*QUIET, LOW_A, LOW_B])
    assert sent.close.await_count == 2

    # Dropping out of the list for a poll or two is not a new visit
    for aircraft in (QUIET, [*QUIET, LOW_A], QUIET, [*QUIET, LOW_A]):
        await show(hass, feeder, coordinator, clock, aircraft)
    assert sent.close.await_count == 2

    # Away for longer than the window, back: a new visit
    await show(hass, feeder, coordinator, clock, QUIET)
    await show(hass, feeder, coordinator, clock, QUIET, RENOTIFY_SECONDS + 1)
    await show(hass, feeder, coordinator, clock, [*QUIET, LOW_A])
    assert sent.close.await_count == 3
    assert counts(sent) == (0, 0, 3)


# -- merged mode: an aircraft only adsb.fi has -------------------------------
# Military, squawking 7700, low and close: one of each alert, once
ONLINE_ONLY = {"hex": "ae0004", "flight": "RCH801", "t": "C17", "squawk": "7700",
               "lat": 32.88, "lon": -117.22743, "alt_baro": 1500, "gs": 200}


async def run_merged(hass, feeder, clock, seen_pos=5, fail_at=(), **options):
    """Ten minutes of 5 s polls in the merged mode. Returns (adsb.fi
    requests, polls with the aircraft in the list)."""
    feeder(QUIET)
    calls = {"n": 0}

    async def fetch(*args):
        calls["n"] += 1
        if calls["n"] in fail_at:
            raise OnlineSourceError("timeout")
        return {
            "aircraft": [{**ONLINE_ONLY, "seen_pos": seen_pos}],
            "now": 1_800_000_000,
            "messages": 0,
            FETCHED_AT: clock.now,
        }

    with patch(CLIENT) as cls:
        cls.return_value.backing_off = False
        cls.return_value.async_fetch = fetch
        entry = await setup_entry(
            hass,
            **{CONF_DATA_SOURCE: SOURCE_MERGED, CONF_UPDATE_INTERVAL: 5, **options},
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        coordinator = coordinator_of(hass, entry)
        present = 0
        for _ in range(120):
            clock.tick(5)
            await poll(hass, coordinator)
            present += any(a["hex"] == "ae0004" for a in coordinator.data["aircraft"])
    return calls["n"], present


async def test_merged_longest_interval_alerts_once(hass, feeder, sent, clock):
    requests, present = await run_merged(
        hass, feeder, clock, **{CONF_ONLINE_INTERVAL: MAX_ONLINE_INTERVAL}
    )
    assert counts(sent) == (1, 1, 1)
    assert present == 120  # never out of the list
    assert requests == 1 + 600 // MAX_ONLINE_INTERVAL


async def test_merged_interval_over_the_maximum_is_clamped(hass, feeder, sent, clock):
    """120 s was the reviewer's case: six of each alert in ten minutes."""
    requests, present = await run_merged(
        hass, feeder, clock, **{CONF_ONLINE_INTERVAL: 120}
    )
    assert counts(sent) == (1, 1, 1)
    assert present == 120
    assert requests == 1 + 600 // MAX_ONLINE_INTERVAL


async def test_merged_default_interval_alerts_once(hass, feeder, sent, clock):
    requests, present = await run_merged(hass, feeder, clock)
    assert counts(sent) == (1, 1, 1)
    assert present == 120
    assert requests == 1 + 600 // DEFAULT_ONLINE_INTERVAL


@pytest.mark.parametrize("seen_pos", [5, 20, 55])
async def test_merged_one_failed_fetch_alerts_once(hass, feeder, sent, clock, seen_pos):
    requests, present = await run_merged(
        hass, feeder, clock, seen_pos=seen_pos, fail_at=(3,)
    )
    assert counts(sent) == (1, 1, 1)
    assert present == 120


async def test_merged_long_outage_alerts_once_inside_the_window(
    hass, feeder, sent, clock
):
    """adsb.fi fails for two minutes: its aircraft leave the list, and come
    back without a second round of alerts."""
    requests, present = await run_merged(
        hass, feeder, clock, fail_at=tuple(range(3, 15))
    )
    assert counts(sent) == (1, 1, 1)
    assert 0 < present < 120


# -- overhead look-ahead and the lookup's User-Agent --------------------------
async def test_overhead_looks_further_ahead_for_adsbfi_positions(hass, feeder, clock):
    """An adsb.fi position is refreshed on the slower clock of the merged
    mode, so the overhead alert looks that much further ahead for it."""
    feeder([LOW_A])
    seen: dict[str, float] = {}

    def angles(self, plane, home_elevation_ft, lookahead_s):
        seen[plane["hex"]] = lookahead_s
        return None

    async def fetch(*args):
        return {"aircraft": [{**LOW_B, "seen_pos": 1}], "now": 1, "messages": 0}

    with (
        patch(CLIENT) as cls,
        patch.object(ADSBNotificationManager, "_overhead_angles", angles),
    ):
        cls.return_value.backing_off = False
        cls.return_value.async_fetch = fetch
        entry = await setup_entry(
            hass,
            **{CONF_DATA_SOURCE: SOURCE_MERGED, CONF_UPDATE_INTERVAL: 5,
               CONF_OVERHEAD_ENABLED: True},
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        coordinator = coordinator_of(hass, entry)
        clock.tick(5)
        await poll(hass, coordinator)

    by_hex = {a["hex"]: a for a in coordinator.data["aircraft"]}
    assert by_hex["a00009"]["position_source"] == SOURCE_ADSBFI
    assert seen == {"a00001": 5, "a00009": DEFAULT_ONLINE_INTERVAL}


async def test_overhead_lookahead_is_the_poll_interval_otherwise(hass, feeder, clock):
    feeder([LOW_A])
    seen: dict[str, float] = {}

    def angles(self, plane, home_elevation_ft, lookahead_s):
        seen[plane["hex"]] = lookahead_s
        return None

    with patch.object(ADSBNotificationManager, "_overhead_angles", angles):
        entry = await setup_entry(
            hass, **{CONF_UPDATE_INTERVAL: 5, CONF_OVERHEAD_ENABLED: True}
        )
        clock.tick(5)
        await poll(hass, coordinator_of(hass, entry))

    assert seen == {"a00001": 5}


async def test_callsign_lookup_carries_the_operator_contact(hass, feeder):
    entry = await setup_entry(hass, **{CONF_ROUTE_API_CONTACT: "me@example.test"})
    state_client = hass.data[DOMAIN][entry.entry_id]["state_client"]
    assert state_client._user_agent == build_user_agent(
        INTEGRATION_VERSION, "me@example.test"
    )
