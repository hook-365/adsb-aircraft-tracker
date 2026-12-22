"""Aircraft list from adsb.fi's open data API, for installs without a feeder.

Returns the same shape the local readsb / tar1090 `aircraft.json` has, so
the coordinator treats both sources alike. adsb.fi's terms
(https://github.com/adsbfi/opendata): 1 request per second, personal
non-commercial use, attribution with a link. The caller polls far slower
than the limit; this client's part is to say who is asking, to keep the
requests apart and to stop asking for a while once the service refuses or
fails.

Spacing and back-off are not this client's own: they live in one
OnlineLimiter per Home Assistant (`hass.data`), shared by every client and
kept across reloads and setup retries, because adsb.fi sees one IP address,
not our config entries.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import (
    ADSBFI_HOME_URL,
    DOMAIN,
    ONLINE_BACKOFF,
    ONLINE_MAX_RADIUS_NM,
    ONLINE_MIN_INTERVAL,
)
from .http_agent import build_user_agent

_LOGGER = logging.getLogger(__name__)

# v3 is the documented endpoint for a point and radius (v2 of it is
# deprecated). It answers {"ac": [...], "now": <epoch ms>, "total": n, ...},
# each aircraft carrying readsb's own fields plus dst/dir from the point.
ONLINE_API_URL = "https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{dist}"
ONLINE_API_TIMEOUT = 10
ONLINE_MIN_RADIUS_NM = 1
# A Retry-After is honoured within these bounds, whatever it says
ONLINE_BACKOFF_MIN = timedelta(seconds=60)
ONLINE_BACKOFF_MAX = timedelta(hours=1)
# hass.data key of the limiter. On its own, not under hass.data[DOMAIN]
# [entry_id], and never removed: unloading an entry must not forget a pause.
LIMITER_KEY = f"{DOMAIN}_adsbfi_limiter"
# A request that comes this close (seconds) to the end of the minimum
# interval waits for it and asks, even when an answer is cached: that is a
# poll timer firing a moment early, and it wants new data
EARLY_SLACK = 1.0
# Key in a reply: when it was fetched, on the limiter's monotonic clock
FETCHED_AT = "fetched_monotonic"

# Module-level so the tests can move the clock and skip the waits
_monotonic = time.monotonic
_sleep = asyncio.sleep


class OnlineSourceError(Exception):
    """The online aircraft list could not be fetched."""


class OnlineLimiter:
    """What every adsb.fi request of this Home Assistant shares.

    - `blocked_until`: no request before this time (after a refusal/error)
    - `last_request`: when the last aircraft-list request went out
    - `lock`: one list request at a time
    - the last good reply per URL, for callers that come early
    """

    def __init__(self) -> None:
        self.blocked_until: datetime | None = None
        self.last_request: float | None = None
        self.lock = asyncio.Lock()
        self._replies: dict[str, tuple[float, dict[str, Any]]] = {}

    @property
    def blocked(self) -> bool:
        """True while a recent refusal/error has paused requests."""
        return self.blocked_until is not None and dt_util.utcnow() < self.blocked_until

    def block(self, pause: timedelta) -> None:
        """Pause every adsb.fi request for `pause` (never shortens a pause)."""
        until = dt_util.utcnow() + pause
        if self.blocked_until is None or until > self.blocked_until:
            self.blocked_until = until

    def refused(self, status: int, headers: Any) -> timedelta | None:
        """Note a non-200 answer from adsb.fi. Returns the pause it started.

        adsb.fi counts 400/401/403/404/429 answers toward a temporary IP
        restriction, so any client error pauses us, not just 403 and 429:
        repeating a request they reject every poll is what gets an IP cut off.
        """
        if not 400 <= status < 600:
            return None
        pause = _retry_after(headers) or ONLINE_BACKOFF
        self.block(pause)
        _LOGGER.warning(
            "adsb.fi (%s) returned HTTP %d; pausing requests for %s",
            ADSBFI_HOME_URL, status, pause,
        )
        return pause

    def cached(self, url: str, now: float) -> dict[str, Any] | None:
        """The last good reply for this URL, if younger than the minimum interval."""
        hit = self._replies.get(url)
        if hit is not None and now - hit[0] < ONLINE_MIN_INTERVAL:
            return hit[1]
        return None

    def store(self, url: str, now: float, data: dict[str, Any]) -> None:
        self._replies = {
            key: value
            for key, value in self._replies.items()
            if now - value[0] < ONLINE_MIN_INTERVAL
        }
        self._replies[url] = (now, data)


def get_limiter(hass: HomeAssistant) -> OnlineLimiter:
    """The one limiter of this Home Assistant, created on first use."""
    limiter = hass.data.get(LIMITER_KEY)
    if limiter is None:
        limiter = hass.data[LIMITER_KEY] = OnlineLimiter()
    return limiter


class OnlineClient:
    """Async client for the aircraft around a point, from adsb.fi."""

    def __init__(self, hass: HomeAssistant, version: str, contact: str = "") -> None:
        """Initialize. `version` and `contact` go into the User-Agent."""
        self._hass = hass
        self._limiter = get_limiter(hass)
        self._user_agent = build_user_agent(version, contact)

    @property
    def user_agent(self) -> str:
        """The User-Agent sent to adsb.fi (for diagnostics/logging)."""
        return self._user_agent

    @property
    def backing_off(self) -> bool:
        """True while a recent refusal/error has paused requests."""
        return self._limiter.blocked

    def _check_not_paused(self) -> None:
        if self._limiter.blocked:
            raise OnlineSourceError(
                "adsb.fi requests are paused until "
                f"{self._limiter.blocked_until:%H:%M:%S} UTC after a refusal or error"
            )

    async def async_fetch(self, lat: float, lon: float, radius_nm: float) -> dict[str, Any]:
        """Return the aircraft within `radius_nm` of a point, in the local shape.

        {"aircraft": [...], "now": <epoch seconds>, "messages": 0,
        FETCHED_AT: <monotonic>}. Raises OnlineSourceError on any failure,
        and at once, without a request, while backing off.

        At most one request per ONLINE_MIN_INTERVAL leaves this Home
        Assistant, whoever asks. A call that comes sooner after the last
        request (to any URL):
        - gets the last good reply for the same URL when there is one and
          more than EARLY_SLACK of the interval is left;
        - otherwise waits out the rest of the interval (always under
          ONLINE_MIN_INTERVAL) and then asks.
        """
        self._check_not_paused()
        url = _build_url(lat, lon, radius_nm)
        limiter = self._limiter
        async with limiter.lock:
            self._check_not_paused()
            now = _monotonic()
            if limiter.last_request is not None:
                remaining = ONLINE_MIN_INTERVAL - (now - limiter.last_request)
                if remaining > 0:
                    cached = limiter.cached(url, now)
                    if cached is not None and remaining > EARLY_SLACK:
                        return cached
                    await _sleep(remaining)
                    self._check_not_paused()
                    now = _monotonic()
            limiter.last_request = now
            data = await self._async_request(url)
            data[FETCHED_AT] = now
            limiter.store(url, now, data)
            return data

    async def _async_request(self, url: str) -> dict[str, Any]:
        """One GET. Raises OnlineSourceError; a refusal starts the pause."""
        try:
            session = async_get_clientsession(self._hass)
            async with asyncio.timeout(ONLINE_API_TIMEOUT):
                async with session.get(
                    url,
                    headers={"Accept": "application/json", "User-Agent": self._user_agent},
                ) as response:
                    if response.status != 200:
                        raise self._refused(response.status, response.headers)
                    try:
                        data = await response.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError) as err:
                        raise OnlineSourceError(
                            f"adsb.fi sent a reply that is not JSON: {err}"
                        ) from err
        except asyncio.TimeoutError as err:
            raise OnlineSourceError(
                f"Timeout after {ONLINE_API_TIMEOUT}s fetching aircraft from adsb.fi"
            ) from err
        except aiohttp.ClientError as err:
            raise OnlineSourceError(f"Error fetching aircraft from adsb.fi: {err}") from err

        # A pause is never lifted here: one that the per-aircraft lookup
        # started while this request was under way must stand. It expires.
        return _to_local_shape(data)

    def _refused(self, status: int, headers: Any) -> OnlineSourceError:
        """Note a non-200 answer, pausing requests when it calls for that."""
        pause = self._limiter.refused(status, headers)
        if pause is not None:
            return OnlineSourceError(
                f"adsb.fi returned HTTP {status}; requests paused for {pause}"
            )
        return OnlineSourceError(f"adsb.fi returned HTTP {status}")


def _build_url(lat: float, lon: float, radius_nm: float) -> str:
    """The request URL: position to 3 decimals (~100 m), whole miles."""
    try:
        lat, lon, radius_nm = float(lat), float(lon), float(radius_nm)
    except (TypeError, ValueError) as err:
        raise OnlineSourceError(f"Invalid position or radius for adsb.fi: {err}") from err
    if not (math.isfinite(lat) and math.isfinite(lon) and math.isfinite(radius_nm)):
        raise OnlineSourceError("Invalid position or radius for adsb.fi")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        # Never sent: an invalid request counts against us upstream
        raise OnlineSourceError(f"Position {lat}, {lon} is not on the globe")
    # Round up so the area asked for is never smaller than the one wanted
    dist = min(max(math.ceil(radius_nm), ONLINE_MIN_RADIUS_NM), ONLINE_MAX_RADIUS_NM)
    return ONLINE_API_URL.format(
        lat=f"{round(lat, 3) + 0.0:.3f}", lon=f"{round(lon, 3) + 0.0:.3f}", dist=dist
    )


def _retry_after(headers: Any) -> timedelta | None:
    """Retry-After in its seconds form, within bounds; None if absent/unreadable."""
    try:
        seconds = int(str(headers.get("Retry-After", "")).strip())
    except (AttributeError, ValueError):
        return None
    if seconds < 0:
        return None
    return min(max(timedelta(seconds=seconds), ONLINE_BACKOFF_MIN), ONLINE_BACKOFF_MAX)


def _to_local_shape(data: Any) -> dict[str, Any]:
    """adsb.fi's reply as a readsb aircraft.json: aircraft, now, messages."""
    aircraft = data.get("ac") if isinstance(data, dict) else None
    if not isinstance(aircraft, list):
        raise OnlineSourceError("adsb.fi sent a reply without an aircraft list")
    now = data.get("now")
    if isinstance(now, (int, float)) and not isinstance(now, bool) and now > 0:
        # Milliseconds here, seconds in a local feed
        now = now / 1000 if now > 1e11 else float(now)
    else:
        now = dt_util.utcnow().timestamp()
    return {
        "aircraft": [ac for ac in aircraft if isinstance(ac, dict)],
        "now": now,
        "messages": 0,
    }
