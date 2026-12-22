"""The adsb.fi client: reply parsing, the request it sends, spacing and
backing off (both shared by every client of one Home Assistant).

Nothing here talks to the network: Home Assistant's test session
(`aioclient_mock`) answers, and the aircraft are made up.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from unittest.mock import patch

import pytest

from custom_components.adsb_aircraft_tracker import online_client as online_module
from custom_components.adsb_aircraft_tracker.const import (
    ONLINE_BACKOFF,
    ONLINE_MAX_RADIUS_NM,
    ONLINE_MIN_INTERVAL,
)
from custom_components.adsb_aircraft_tracker.http_agent import PROJECT_URL
from custom_components.adsb_aircraft_tracker.online_client import (
    FETCHED_AT,
    LIMITER_KEY,
    OnlineClient,
    OnlineSourceError,
    get_limiter,
)
from custom_components.adsb_aircraft_tracker.route_client import (
    ROUTE_API_REPO,
    build_user_agent,
)
from custom_components.adsb_aircraft_tracker.state_client import StateClient

BASE = "https://opendata.adsb.fi/api/v3"
URL = f"{BASE}/lat/32.873/lon/-117.227/dist/25"

AIRCRAFT = [
    {"hex": "a00001", "type": "adsb_icao", "flight": "UAL123  ", "r": "N12345",
     "t": "B738", "alt_baro": 3000, "gs": 250.4, "track": 28.9, "category": "A3",
     "lat": 32.88, "lon": -117.22743, "dst": 0.4, "dir": 0.0},
    {"hex": "a00005", "r": "N500GD", "t": "B738", "alt_baro": "ground",
     "lat": 32.874, "lon": -117.22743},
]
# As adsb.fi answers: the list under "ac", times in milliseconds
REPLY = {
    "ac": AIRCRAFT,
    "msg": "No error",
    "now": 1_800_000_000_500,
    "total": 2,
    "ctime": 1_800_000_000_500,
    "ptime": 0,
}


class FakeClock:
    """The limiter's clock, moved by hand; a wait moves it and is recorded."""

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


def client(hass, contact: str = "") -> OnlineClient:
    return OnlineClient(hass, "9.9.9", contact)


async def fetch(online: OnlineClient, radius: float = 25):
    return await online.async_fetch(32.87336, -117.22743, radius)


async def test_reply_becomes_the_local_shape(hass, aioclient_mock):
    aioclient_mock.get(URL, json=REPLY)

    data = await fetch(client(hass))

    assert data == {
        "aircraft": AIRCRAFT,
        "now": 1_800_000_000.5,
        "messages": 0,
        FETCHED_AT: 1000.0,
    }
    assert isinstance(data["now"], float)
    assert aioclient_mock.call_count == 1


async def test_now_in_seconds_is_kept_and_missing_now_is_filled(
    hass, aioclient_mock, clock
):
    aioclient_mock.get(URL, json={"ac": [], "now": 1_800_000_000})
    assert (await fetch(client(hass)))["now"] == 1_800_000_000.0

    clock.tick(ONLINE_MIN_INTERVAL)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, json={"ac": []})
    data = await fetch(client(hass))
    assert data["aircraft"] == []
    assert data["now"] > 1_000_000_000


async def test_position_is_rounded_in_the_url(hass, aioclient_mock):
    aioclient_mock.get(f"{BASE}/lat/51.500/lon/-0.100/dist/10", json=REPLY)

    await client(hass).async_fetch(51.50004, -0.09996, 10)

    assert str(aioclient_mock.mock_calls[0][1]) == f"{BASE}/lat/51.500/lon/-0.100/dist/10"


@pytest.mark.parametrize(
    ("radius", "sent"),
    [(0, 1), (-5, 1), (0.2, 1), (25, 25), (25.2, 26), (250, 250), (9999, ONLINE_MAX_RADIUS_NM)],
)
async def test_radius_is_clamped(hass, aioclient_mock, radius, sent):
    aioclient_mock.get(f"{BASE}/lat/32.873/lon/-117.227/dist/{sent}", json=REPLY)

    await fetch(client(hass), radius)

    assert aioclient_mock.call_count == 1


async def test_bad_position_is_never_sent(hass, aioclient_mock):
    online = client(hass)
    for lat, lon in ((91, 0), (0, 181), (float("nan"), 0), (None, 0)):
        with pytest.raises(OnlineSourceError):
            await online.async_fetch(lat, lon, 25)
    assert aioclient_mock.call_count == 0
    assert not online.backing_off


async def test_user_agent_is_sent(hass, aioclient_mock):
    aioclient_mock.get(URL, json=REPLY)
    online = client(hass, "me@example.com")

    await fetch(online)

    assert online.user_agent == (
        f"adsb-aircraft-tracker/9.9.9 (+{PROJECT_URL}; me@example.com)"
    )
    assert aioclient_mock.mock_calls[0][3]["User-Agent"] == online.user_agent
    assert client(hass).user_agent == f"adsb-aircraft-tracker/9.9.9 (+{PROJECT_URL})"


async def test_refusal_with_retry_after_pauses_requests(hass, aioclient_mock, freezer, caplog):
    aioclient_mock.get(URL, status=429, headers={"Retry-After": "120"})
    online = client(hass)

    with caplog.at_level(logging.WARNING), pytest.raises(OnlineSourceError, match="429"):
        await fetch(online)
    assert online.backing_off
    assert aioclient_mock.call_count == 1

    # Polled again and again during the pause: no request, no further warning
    for _ in range(3):
        freezer.tick(timedelta(seconds=30))
        with pytest.raises(OnlineSourceError, match="paused"):
            await fetch(online)
    assert aioclient_mock.call_count == 1
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1

    # 120 s after the refusal the pause is over and requests go out again
    freezer.tick(timedelta(seconds=31))
    assert not online.backing_off
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, json=REPLY)
    assert (await fetch(online))["aircraft"] == AIRCRAFT
    assert aioclient_mock.call_count == 1
    assert not online.backing_off


@pytest.mark.parametrize(
    ("header", "pause"),
    [
        ("5", timedelta(seconds=60)),  # floor
        ("999999", timedelta(hours=1)),  # cap
        ("soon", ONLINE_BACKOFF),  # unreadable
        ("Wed, 21 Oct 2026 07:28:00 GMT", ONLINE_BACKOFF),  # date form: ignored
        ("-10", ONLINE_BACKOFF),
    ],
)
async def test_retry_after_is_bounded(hass, aioclient_mock, freezer, header, pause):
    aioclient_mock.get(URL, status=429, headers={"Retry-After": header})
    online = client(hass)

    with pytest.raises(OnlineSourceError):
        await fetch(online)

    freezer.tick(pause - timedelta(seconds=1))
    assert online.backing_off
    freezer.tick(timedelta(seconds=2))
    assert not online.backing_off


@pytest.mark.parametrize("status", [403, 500, 503])
async def test_error_without_retry_after_uses_the_default_pause(
    hass, aioclient_mock, freezer, status
):
    aioclient_mock.get(URL, status=status)
    online = client(hass)

    with pytest.raises(OnlineSourceError, match=str(status)):
        await fetch(online)

    freezer.tick(ONLINE_BACKOFF - timedelta(seconds=1))
    with pytest.raises(OnlineSourceError):
        await fetch(online)
    assert aioclient_mock.call_count == 1

    freezer.tick(timedelta(seconds=2))
    assert not online.backing_off
    with pytest.raises(OnlineSourceError, match=str(status)):
        await fetch(online)
    assert aioclient_mock.call_count == 2


async def test_other_client_errors_pause_too(hass, aioclient_mock):
    """adsb.fi counts 400/404 answers toward an IP restriction as well."""
    aioclient_mock.get(URL, status=404)
    online = client(hass)

    with pytest.raises(OnlineSourceError, match="404"):
        await fetch(online)
    assert online.backing_off


async def test_unexpected_status_is_an_error_without_a_pause(hass, aioclient_mock):
    aioclient_mock.get(URL, status=204)
    online = client(hass)

    with pytest.raises(OnlineSourceError, match="204"):
        await fetch(online)
    assert not online.backing_off


async def test_bad_json_is_an_error(hass, aioclient_mock):
    aioclient_mock.get(URL, text="<html>maintenance</html>")
    online = client(hass)

    with pytest.raises(OnlineSourceError, match="not JSON"):
        await fetch(online)
    assert not online.backing_off


@pytest.mark.parametrize("reply", [{"msg": "No error"}, {"ac": None}, {"ac": {}}, [], "x"])
async def test_reply_without_a_list_is_an_error(hass, aioclient_mock, reply):
    aioclient_mock.get(URL, json=reply)

    with pytest.raises(OnlineSourceError, match="aircraft list"):
        await fetch(client(hass))


async def test_timeout_and_connection_errors(hass, aioclient_mock):
    import aiohttp

    online = client(hass)
    aioclient_mock.get(URL, exc=TimeoutError())
    with pytest.raises(OnlineSourceError, match="Timeout"):
        await fetch(online)

    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, exc=aiohttp.ClientConnectionError("no route"))
    with pytest.raises(OnlineSourceError, match="no route"):
        await fetch(online)
    assert not online.backing_off


async def test_user_agent_helper_is_shared(hass):
    """The helper moved to http_agent; its old home still exports it."""
    assert ROUTE_API_REPO == PROJECT_URL
    assert build_user_agent("1.2.3", "a;b\r\n(c)") == (
        f"adsb-aircraft-tracker/1.2.3 (+{PROJECT_URL}; abc)"
    )
    # The state client no longer sends its own stale agent
    assert StateClient(hass)._user_agent.startswith("adsb-aircraft-tracker/")
    assert StateClient(hass, "1.2.3", "me@example.com")._user_agent == build_user_agent(
        "1.2.3", "me@example.com"
    )


# -- spacing: one request per ONLINE_MIN_INTERVAL, for the whole install -----
STATE_ADSBFI = "https://opendata.adsb.fi/api/v2/icao/a00001"
STATE_OTHER = "https://api.airplanes.live/v2/icao/a00001"
STATE_REPLY = {"ac": [{"hex": "a00001", "flight": "UAL123 ", "desc": "BOEING 737"}]}


async def test_limiter_is_one_per_home_assistant(hass):
    limiter = get_limiter(hass)
    assert hass.data[LIMITER_KEY] is limiter
    assert get_limiter(hass) is limiter
    assert client(hass)._limiter is limiter
    assert client(hass)._limiter is limiter


async def test_early_call_gets_the_cached_reply(hass, aioclient_mock, clock):
    aioclient_mock.get(URL, json=REPLY)
    online = client(hass)
    first = await fetch(online)

    for _ in range(4):
        clock.tick(2)
        assert await fetch(online) is first
    assert aioclient_mock.call_count == 1
    assert clock.slept == []

    clock.tick(2)  # 10 s after the request
    again = await fetch(online)
    assert again is not first
    assert again[FETCHED_AT] == first[FETCHED_AT] + ONLINE_MIN_INTERVAL
    assert aioclient_mock.call_count == 2
    assert clock.slept == []


async def test_tick_a_moment_early_waits_and_asks_once(hass, aioclient_mock, clock):
    """A 10 s poll timer that fires at 9.9 s gets new data, 10 s after the last."""
    aioclient_mock.get(URL, json=REPLY)
    online = client(hass)
    first = await fetch(online)

    clock.tick(9.9)
    again = await fetch(online)

    assert again is not first
    assert aioclient_mock.call_count == 2
    assert clock.slept == [pytest.approx(0.1)]
    assert again[FETCHED_AT] == pytest.approx(first[FETCHED_AT] + ONLINE_MIN_INTERVAL)


async def test_early_call_with_nothing_cached_waits_out_the_interval(
    hass, aioclient_mock, clock
):
    aioclient_mock.get(URL, exc=TimeoutError())
    online = client(hass)
    with pytest.raises(OnlineSourceError, match="Timeout"):
        await fetch(online)

    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, json=REPLY)
    clock.tick(3)
    data = await fetch(online)  # no error about being early

    assert data["aircraft"] == AIRCRAFT
    assert clock.slept == [pytest.approx(7)]
    assert aioclient_mock.call_count == 1


async def test_another_url_waits_too(hass, aioclient_mock, clock):
    """The spacing is per install, not per URL: a second radius does not
    double the requests."""
    other = f"{BASE}/lat/32.873/lon/-117.227/dist/100"
    aioclient_mock.get(URL, json=REPLY)
    aioclient_mock.get(other, json=REPLY)
    online = client(hass)
    await fetch(online)

    clock.tick(4)
    await fetch(online, 100)

    assert clock.slept == [pytest.approx(6)]
    assert aioclient_mock.call_count == 2


async def test_a_new_client_keeps_the_spacing(hass, aioclient_mock, clock):
    """Setup retries and reloads make new clients; adsb.fi must not notice."""
    aioclient_mock.get(URL, json=REPLY)
    first = await fetch(client(hass))

    for seconds in (0, 1, 2, 3):
        clock.tick(seconds)
        assert await fetch(client(hass)) is first
    assert aioclient_mock.call_count == 1


async def test_a_new_client_keeps_the_pause(hass, aioclient_mock, freezer):
    aioclient_mock.get(URL, status=429, headers={"Retry-After": "120"})
    with pytest.raises(OnlineSourceError, match="429"):
        await fetch(client(hass))

    other = client(hass)
    assert other.backing_off
    freezer.tick(timedelta(seconds=60))
    with pytest.raises(OnlineSourceError, match="paused"):
        await fetch(other)
    assert aioclient_mock.call_count == 1

    freezer.tick(timedelta(seconds=61))
    assert not client(hass).backing_off


async def test_concurrent_calls_make_one_request(hass, aioclient_mock):
    aioclient_mock.get(URL, json=REPLY)

    replies = await asyncio.gather(*(fetch(client(hass)) for _ in range(4)))

    assert aioclient_mock.call_count == 1
    assert all(reply is replies[0] for reply in replies)


async def test_pause_started_during_a_wait_is_respected(hass, aioclient_mock, clock):
    aioclient_mock.get(URL, exc=TimeoutError())
    online = client(hass)
    with pytest.raises(OnlineSourceError):
        await fetch(online)

    async def sleep_and_block(seconds: float) -> None:
        get_limiter(hass).block(timedelta(minutes=5))

    with patch.object(online_module, "_sleep", sleep_and_block):
        clock.tick(5)
        with pytest.raises(OnlineSourceError, match="paused"):
            await fetch(online)
    assert aioclient_mock.call_count == 1


# -- the per-aircraft lookup (voice questions) and the shared pause ----------
async def test_state_lookup_skips_adsbfi_while_paused(hass, aioclient_mock):
    aioclient_mock.get(STATE_ADSBFI, json=STATE_REPLY)
    aioclient_mock.get(STATE_OTHER, json=STATE_REPLY)
    get_limiter(hass).block(timedelta(minutes=5))

    state = await StateClient(hass).async_get_state("A00001")

    assert state.valid and state.callsign == "UAL123"
    assert [str(call[1]) for call in aioclient_mock.mock_calls] == [STATE_OTHER]


async def test_state_lookup_asks_adsbfi_first_when_not_paused(hass, aioclient_mock):
    aioclient_mock.get(STATE_ADSBFI, json=STATE_REPLY)
    aioclient_mock.get(STATE_OTHER, json=STATE_REPLY)

    state = await StateClient(hass).async_get_state("a00001")

    assert state.valid
    assert [str(call[1]) for call in aioclient_mock.mock_calls] == [STATE_ADSBFI]
    # It is not a list request: the list's spacing knows nothing of it
    assert get_limiter(hass).last_request is None
    assert not get_limiter(hass).blocked


async def test_refused_state_lookup_pauses_the_list_too(hass, aioclient_mock, freezer):
    aioclient_mock.get(STATE_ADSBFI, status=429, headers={"Retry-After": "300"})
    aioclient_mock.get(STATE_OTHER, json=STATE_REPLY)
    aioclient_mock.get(URL, json=REPLY)

    state = await StateClient(hass).async_get_state("a00001")
    assert state.valid  # the next source answered

    online = client(hass)
    assert online.backing_off
    with pytest.raises(OnlineSourceError, match="paused"):
        await fetch(online)
    assert [str(call[1]) for call in aioclient_mock.mock_calls] == [
        STATE_ADSBFI,
        STATE_OTHER,
    ]

    freezer.tick(timedelta(seconds=301))
    assert (await fetch(online))["aircraft"] == AIRCRAFT


async def test_state_lookup_does_not_satisfy_or_reset_the_spacing(
    hass, aioclient_mock, clock
):
    aioclient_mock.get(URL, json=REPLY)
    aioclient_mock.get(STATE_ADSBFI, json=STATE_REPLY)
    online = client(hass)
    first = await fetch(online)
    before = get_limiter(hass).last_request

    clock.tick(4)
    await StateClient(hass).async_get_state("a00001")
    assert get_limiter(hass).last_request == before

    clock.tick(6)
    assert await fetch(online) is not first
    assert clock.slept == []


async def test_success_does_not_lift_a_pause_set_meanwhile(hass, aioclient_mock):
    """The per-aircraft lookup is refused while a list request is under way:
    the list's good answer must not wipe that pause."""
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMockResponse,
    )

    limiter = get_limiter(hass)

    async def during(method, url, data):
        limiter.block(timedelta(minutes=5))
        return AiohttpClientMockResponse(method, url, json=REPLY)

    aioclient_mock.get(URL, side_effect=during)
    online = client(hass)

    assert (await fetch(online))["aircraft"] == AIRCRAFT
    assert limiter.blocked and online.backing_off
    with pytest.raises(OnlineSourceError, match="paused"):
        await fetch(online)
    assert aioclient_mock.call_count == 1
