"""Notification system for ADSB Aircraft Tracker."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.util import dt as dt_util

from .const import (
    CONF_NEW_TYPE_NOTIFICATIONS,
    DEFAULT_NEW_TYPE_NOTIFICATIONS,
    DOMAIN,
    CONF_NOTIFICATION_DEVICE,
    CONF_EXTERNAL_URL,
    CONF_MILITARY_NOTIFICATIONS,
    CONF_CLOSE_AIRCRAFT_ENABLED,
    CONF_CLOSE_AIRCRAFT_DISTANCE,
    CONF_CLOSE_AIRCRAFT_ALTITUDE,
    CONF_EMERGENCY_NOTIFICATIONS,
    CONF_OVERHEAD_ENABLED,
    CONF_OVERHEAD_ANGLE,
    CONF_OVERHEAD_MAX_ALTITUDE,
    CONF_WATCHLIST,
    CONF_WATCHLIST_TYPES,
    CONF_WATCHLIST_OPERATORS,
    CONF_QUIET_ENABLED,
    CONF_QUIET_START,
    CONF_QUIET_END,
    CONF_QUIET_ALERTS,
    CONF_SNOOZE_MINUTES,
    NOTABLE_ALERT_OPTIONS,
    NOTABLE_GROUPS,
    DEFAULT_NOTABLE_NOTIFICATIONS,
    ALERT_KINDS,
    ALERT_KIND_NAMES,
    ALERT_TEXT_OPTIONS,
    EVENT_ALERT,
    DEFAULT_QUIET_ENABLED,
    DEFAULT_QUIET_START,
    DEFAULT_QUIET_END,
    DEFAULT_QUIET_ALERTS,
    DEFAULT_SNOOZE_MINUTES,
    DEFAULT_MILITARY_NOTIFICATIONS,
    DEFAULT_CLOSE_AIRCRAFT_ENABLED,
    DEFAULT_CLOSE_AIRCRAFT_DISTANCE,
    DEFAULT_CLOSE_AIRCRAFT_ALTITUDE,
    DEFAULT_EMERGENCY_NOTIFICATIONS,
    DEFAULT_OVERHEAD_ENABLED,
    DEFAULT_OVERHEAD_ANGLE,
    DEFAULT_OVERHEAD_MAX_ALTITUDE,
    DEFAULT_UPDATE_INTERVAL,
    SOURCE_ADSBFI,
    SOURCE_MERGED,
)
from . import alert_text, notable, quiet, watchlist
from .coordinator import ADSBDataUpdateCoordinator
from .geo import distance_and_bearing, min_ground_distance_ahead, zenith_angle
from .tts_format import heading_to_cardinal
from .units import M_TO_FT

# One alert per aircraft pass: an aircraft that was overhead (or already got
# the low-aircraft alert) is not announced again for this long.
OVERHEAD_RENOTIFY_SECONDS = 300
# Military, emergency-squawk and low-aircraft alerts: once per visit, the
# same way. An aircraft that drops out of the list for a moment (the edge of
# reception, a late adsb.fi refresh in the merged mode) and comes back
# within this long is not announced again.
RENOTIFY_SECONDS = OVERHEAD_RENOTIFY_SECONDS
# A watched aircraft is announced when it shows up and not again until it
# has been out of range for this long, so one flickering at the edge of
# reception alerts once.
WATCHLIST_RENOTIFY_SECONDS = 900
# The same for a police, air ambulance, government, firefighting or coast
# guard aircraft
NOTABLE_RENOTIFY_SECONDS = 900

# Notification icon and color for each notable group
NOTABLE_STYLE = {
    "ems": ("mdi:ambulance", "red"),
    "police": ("mdi:police-badge", "blue"),
    "government": ("mdi:bank", "purple"),
    "fire": ("mdi:fire", "#ff6d00"),
    "coastguard": ("mdi:anchor", "teal"),
}

# hass.data key: entry id -> {alert kind -> time (UTC) the snooze ends}. Kept
# outside the entry's own data so a snooze survives the reload that follows
# an options change.
SNOOZE_DATA = f"{DOMAIN}_snooze"
# The "Snooze" button on a notification comes back from the mobile app as
# this event, carrying the action id "<SNOOZE_ACTION>_<entry id>_<alert kind>"
MOBILE_APP_ACTION_EVENT = "mobile_app_notification_action"
SNOOZE_ACTION = "ADSB_SNOOZE"
# Emergencies get no snooze button and are left out of "snooze everything"
SNOOZABLE_KINDS = tuple(kind for kind in ALERT_KINDS if kind != "emergency")

_LOGGER = logging.getLogger(__name__)


class ADSBNotificationManager:
    """Manages notifications for ADSB aircraft events."""
    
    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: ADSBDataUpdateCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize notification manager."""
        self.hass = hass
        self.coordinator = coordinator
        self.config_entry = config_entry
        # hex -> monotonic time a military aircraft was last in the list
        self._military_last_seen: dict[str, float] = {}
        self._last_close_aircraft: str | None = None
        # hex -> monotonic time an aircraft announced as low was last low
        self._close_last_seen: dict[str, float] = {}
        # (hex, squawk) -> monotonic time the emergency was last seen
        self._emergency_last_seen: dict[tuple[str, str], float] = {}
        # hex -> monotonic time it was last inside the overhead cone
        self._overhead_last_seen: dict[str, float] = {}
        # hex -> monotonic time a watched aircraft was last in range
        self._watchlist_last_seen: dict[str, float] = {}
        # hex -> monotonic time a notable aircraft was last in range
        self._notable_last_seen: dict[str, float] = {}

    @property
    def notification_devices(self) -> list[str]:
        """Configured notify services (mobile devices and/or notify groups).

        Stored as a list since 1.8.0; older entries hold a single string.
        """
        value = (
            self.config_entry.options.get(CONF_NOTIFICATION_DEVICE) or
            self.config_entry.data.get(CONF_NOTIFICATION_DEVICE)
        )
        if isinstance(value, str):
            return [value] if value else []
        return [v for v in (value or []) if v]

    @property
    def notification_device(self) -> str | None:
        """First configured notify service (kept for callers of the old name)."""
        devices = self.notification_devices
        return devices[0] if devices else None
    
    @property 
    def external_url(self) -> str:
        """Get external ADSB URL for notifications."""
        return (
            self.config_entry.options.get(CONF_EXTERNAL_URL) or
            self.config_entry.data.get(CONF_EXTERNAL_URL) or
            # The feeder's own map; adsb.fi's globe ({hex} is filled per
            # aircraft by aircraft_url) when there is no feeder
            self.coordinator.aircraft_link()
        )
    
    # Placeholders the external URL may contain, filled per aircraft
    URL_PLACEHOLDERS = ("hex", "flight", "registration", "tail")

    def aircraft_url(self, aircraft: dict[str, Any] | None) -> str:
        """External URL with {hex}/{flight}/{registration} filled in for this aircraft.

        Lets the tap-through open the aircraft itself on tar1090, adsb-3d or
        a public tracker, e.g. `https://my.tar1090/?icao={hex}`. An unknown
        value leaves an empty string; the URL is otherwise passed through.
        """
        url = self.external_url
        for key in self.URL_PLACEHOLDERS:
            token = "{" + key + "}"
            if token in url:
                value = (aircraft or {}).get(key) or ""
                url = url.replace(token, str(value).strip())
        return url

    @property
    def military_notifications_enabled(self) -> bool:
        """Check if military aircraft notifications are enabled."""
        return (
            self.config_entry.options.get(CONF_MILITARY_NOTIFICATIONS,
            self.config_entry.data.get(CONF_MILITARY_NOTIFICATIONS, DEFAULT_MILITARY_NOTIFICATIONS))
        )
    
    @property
    def close_aircraft_enabled(self) -> bool:
        """Check if close aircraft notifications are enabled."""
        return (
            self.config_entry.options.get(CONF_CLOSE_AIRCRAFT_ENABLED,
            self.config_entry.data.get(CONF_CLOSE_AIRCRAFT_ENABLED, DEFAULT_CLOSE_AIRCRAFT_ENABLED))
        )
    
    @property
    def close_aircraft_distance(self) -> float:
        """Get close aircraft distance threshold in miles."""
        value = self.config_entry.options.get(
            CONF_CLOSE_AIRCRAFT_DISTANCE,
            self.config_entry.data.get(CONF_CLOSE_AIRCRAFT_DISTANCE),
        )
        return DEFAULT_CLOSE_AIRCRAFT_DISTANCE if value is None else value

    @property
    def close_aircraft_altitude(self) -> int:
        """Get close aircraft altitude threshold in feet."""
        value = self.config_entry.options.get(
            CONF_CLOSE_AIRCRAFT_ALTITUDE,
            self.config_entry.data.get(CONF_CLOSE_AIRCRAFT_ALTITUDE),
        )
        return DEFAULT_CLOSE_AIRCRAFT_ALTITUDE if value is None else value
    
    @property
    def emergency_notifications_enabled(self) -> bool:
        """Check if emergency squawk notifications are enabled."""
        return (
            self.config_entry.options.get(CONF_EMERGENCY_NOTIFICATIONS,
            self.config_entry.data.get(CONF_EMERGENCY_NOTIFICATIONS, DEFAULT_EMERGENCY_NOTIFICATIONS))
        )
    
    @property
    def overhead_enabled(self) -> bool:
        """Check if overhead (straight up) notifications are enabled."""
        return (
            self.config_entry.options.get(CONF_OVERHEAD_ENABLED,
            self.config_entry.data.get(CONF_OVERHEAD_ENABLED, DEFAULT_OVERHEAD_ENABLED))
        )

    @property
    def overhead_angle(self) -> float:
        """Half-angle of the overhead cone, in degrees from straight up."""
        value = self.config_entry.options.get(
            CONF_OVERHEAD_ANGLE, self.config_entry.data.get(CONF_OVERHEAD_ANGLE)
        )
        return DEFAULT_OVERHEAD_ANGLE if value is None else value

    @property
    def overhead_max_altitude(self) -> int:
        """Ignore aircraft above this altitude (feet) for overhead alerts; 0 = no limit."""
        value = self.config_entry.options.get(
            CONF_OVERHEAD_MAX_ALTITUDE, self.config_entry.data.get(CONF_OVERHEAD_MAX_ALTITUDE)
        )
        return DEFAULT_OVERHEAD_MAX_ALTITUDE if value is None else value

    @property
    def watched_aircraft(self) -> watchlist.Watch:
        """The user's watchlist in comparison form; empty (falsy) = alert off."""
        options = self.config_entry.options
        return watchlist.build(
            options.get(CONF_WATCHLIST),
            options.get(CONF_WATCHLIST_TYPES),
            options.get(CONF_WATCHLIST_OPERATORS),
        )

    @property
    def notable_alert_groups(self) -> frozenset[str]:
        """The notable groups whose alert is on; empty when the feature is off."""
        if not self.coordinator.notable_enabled:
            return frozenset()
        options = self.config_entry.options
        return frozenset(
            group for group, key in NOTABLE_ALERT_OPTIONS.items()
            if options.get(key, DEFAULT_NOTABLE_NOTIFICATIONS)
        )

    @property
    def new_type_notifications_enabled(self) -> bool:
        """New-type alert: the option is on and the logbook is running."""
        return bool(
            self.coordinator.logbook is not None
            and self.config_entry.options.get(
                CONF_NEW_TYPE_NOTIFICATIONS, DEFAULT_NEW_TYPE_NOTIFICATIONS
            )
        )

    @property
    def snooze_minutes(self) -> int:
        """How long the Snooze button silences an alert kind; 0 = no button."""
        value = self.config_entry.options.get(CONF_SNOOZE_MINUTES)
        return DEFAULT_SNOOZE_MINUTES if value is None else int(value)

    @property
    def _snoozed(self) -> dict[str, datetime]:
        """Alert kind -> time (UTC) its snooze ends."""
        return self.hass.data.setdefault(SNOOZE_DATA, {}).setdefault(
            self.config_entry.entry_id, {}
        )

    def snoozed_until(self) -> dict[str, datetime]:
        """The snoozes still running; ended ones are dropped."""
        now = dt_util.utcnow()
        snoozed = self._snoozed
        for kind in [kind for kind, until in snoozed.items() if until <= now]:
            del snoozed[kind]
        return dict(snoozed)

    def in_quiet_hours(self, kind: str) -> bool:
        """True when quiet hours are on, cover this alert kind, and it is that time."""
        options = self.config_entry.options
        if not options.get(CONF_QUIET_ENABLED, DEFAULT_QUIET_ENABLED):
            return False
        if kind not in options.get(CONF_QUIET_ALERTS, DEFAULT_QUIET_ALERTS):
            return False
        return quiet.in_window(
            dt_util.now().time(),
            quiet.parse_time(options.get(CONF_QUIET_START, DEFAULT_QUIET_START)),
            quiet.parse_time(options.get(CONF_QUIET_END, DEFAULT_QUIET_END)),
        )

    def muted_by(self, kind: str) -> str | None:
        """"snooze" or "quiet_hours" when this alert kind is silenced right now."""
        if kind in self.snoozed_until():
            return "snooze"
        if self.in_quiet_hours(kind):
            return "quiet_hours"
        return None

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Listen for the Snooze button; returns the function that stops it."""
        return self.hass.bus.async_listen(MOBILE_APP_ACTION_EVENT, self._async_handle_action)

    def _snooze_action(self, kind: str) -> str:
        """Action id of the Snooze button for one alert kind of this entry."""
        return f"{SNOOZE_ACTION}_{self.config_entry.entry_id}_{kind}"

    async def _async_handle_action(self, event: Event) -> None:
        """A notification button was pressed on a phone: is it our Snooze?"""
        action = event.data.get("action") or ""
        prefix = self._snooze_action("")
        if not action.startswith(prefix):
            return
        kind = action[len(prefix):]
        if kind in ALERT_KINDS:
            await self.async_snooze([kind], self.snooze_minutes or DEFAULT_SNOOZE_MINUTES)

    async def async_snooze(
        self, kinds: list[str] | None = None, minutes: int | None = None, confirm: bool = True
    ) -> dict[str, datetime]:
        """Silence alert kinds for a while; 0 minutes ends their snooze.

        No kinds = every kind except emergencies. With `confirm`, the
        configured devices are told, so a snooze started from one phone
        is not a mystery on the others. Returns the snoozes now running.
        """
        kinds = [kind for kind in (kinds or SNOOZABLE_KINDS) if kind in ALERT_KINDS]
        minutes = self.snooze_minutes or DEFAULT_SNOOZE_MINUTES if minutes is None else minutes
        snoozed = self._snoozed
        if minutes > 0:
            until = dt_util.utcnow() + timedelta(minutes=minutes)
            snoozed.update({kind: until for kind in kinds})
            title = "🔕 Alerts snoozed"
            state = f"off until {dt_util.as_local(until).strftime('%H:%M')}"
        else:
            for kind in kinds:
                snoozed.pop(kind, None)
            title = "🔔 Alerts back on"
            state = "back on"
        _LOGGER.debug("Alerts %s: %s", state, ", ".join(kinds))

        if confirm and kinds:
            names = [ALERT_KIND_NAMES[kind] for kind in kinds]
            if set(NOTABLE_GROUPS) <= set(kinds):
                # All five groups at once ("snooze everything"): one name
                names = [
                    ALERT_KIND_NAMES[kind] for kind in kinds if kind not in NOTABLE_GROUPS
                ] + ["Notable aircraft"]
            listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
            await self._async_call_notify({
                "title": title,
                "message": f"{listed} alerts are {state}.",
                "data": {
                    "notification_icon": "mdi:bell-sleep" if minutes > 0 else "mdi:bell-ring",
                    # One snooze notice at a time, replaced by the next
                    "tag": f"{DOMAIN}_snooze_{self.config_entry.entry_id}",
                },
            })
        return self.snoozed_until()

    def _text_values(self, aircraft: dict[str, Any], **extra: Any) -> dict[str, str]:
        """Values for the {tokens} of a custom alert title or message."""
        flight = (aircraft.get("flight") or "").strip()
        tail = aircraft.get("tail") or ""
        if tail == "Unknown":
            tail = ""
        operator = aircraft.get("operator") or ""
        vrate = aircraft.get("vertical_rate_fpm") or 0
        units = self.coordinator.units
        values = {
            "name": flight or tail or "Unknown",
            "flight": flight,
            "tail": tail,
            "hex": aircraft.get("hex") or "",
            "type": aircraft.get("description") or "Unknown aircraft",
            "operator": "" if operator == "Unknown" else operator,
            "altitude": units.altitude_text(aircraft.get("altitude_ft")),
            "altitude_unit": units.altitude_label,
            "speed": units.speed_text(aircraft.get("speed_kts")),
            "speed_unit": units.speed_label,
            "distance": self.coordinator.format_distance(aircraft.get("distance_mi") or 0),
            "direction": heading_to_cardinal(aircraft.get("direction")) or "",
            "heading": heading_to_cardinal(aircraft.get("heading")) or "",
            "trend": "↗️" if vrate > 500 else "↘️" if vrate < -500 else "→",
            "emoji": "✈️",
            "group": notable.GROUP_NAMES.get(aircraft.get("alert_category"), "")
            if aircraft.get("alert_category") in NOTABLE_GROUPS else "",
            "angle": "",
            "where": "",
            "squawk": aircraft.get("squawk") or "",
            "emergency": "",
            "reasons": ", ".join(aircraft.get("_detection_reasons") or []),
            "type_code": aircraft.get("aircraft_type") or "",
            "types_seen": "",
        }
        values.update({key: str(value) for key, value in extra.items()})
        return values

    def _alert_text(
        self, kind: str, title: str, message: str, aircraft: dict[str, Any], **extra: Any
    ) -> tuple[str, str]:
        """The user's wording for this alert kind, or the built-in title/message."""
        title_key, message_key = ALERT_TEXT_OPTIONS[kind]
        options = self.config_entry.options
        if not (options.get(title_key) or options.get(message_key)):
            return title, message
        values = self._text_values(aircraft, **extra)
        return (
            alert_text.render(options.get(title_key), values) or title,
            alert_text.render(options.get(message_key), values) or message,
        )

    async def check_and_notify(
        self, aircraft_list: list[dict[str, Any]] | None = None
    ) -> None:
        """Check for notification conditions and send alerts.

        The coordinator passes the just-fetched aircraft list; falls back to
        the last stored data if called without one.
        """
        # Runs without a notify device too: every alert is also an event
        if aircraft_list is None:
            if not self.coordinator.data:
                return
            aircraft_list = self.coordinator.data.get("aircraft", [])

        # Each check runs on its own: one that fails is logged and the rest
        # still run, so a bug in one alert can't silence the others (#12)
        checks: list[tuple[str, Any, tuple[Any, ...]]] = []

        if self.military_notifications_enabled:
            checks.append(("military", self._check_military_aircraft, (aircraft_list,)))

        # Overhead runs before the low-aircraft check so that an aircraft
        # matching both gets one alert, not two
        if self.overhead_enabled:
            checks.append(("overhead", self._check_overhead_aircraft, (aircraft_list,)))

        if self.close_aircraft_enabled:
            checks.append(("low aircraft", self._check_close_aircraft, (aircraft_list,)))

        if self.emergency_notifications_enabled:
            checks.append(("emergency squawk", self._check_emergency_squawks, (aircraft_list,)))

        # The user's own watched aircraft
        watched = self.watched_aircraft
        if watched:
            checks.append(("watchlist", self._check_watchlist, (aircraft_list, watched)))
        else:
            self._watchlist_last_seen = {}

        # Police, air ambulance, government, firefighting, coast guard
        groups = self.notable_alert_groups
        if groups:
            checks.append(("notable aircraft", self._check_notable, (aircraft_list, groups)))
        else:
            self._notable_last_seen = {}

        # A type the logbook saw for the first time in this poll
        if self.new_type_notifications_enabled and self.coordinator.new_types:
            checks.append(("new type", self._check_new_types, (aircraft_list,)))

        for name, check, args in checks:
            try:
                await check(*args)
            except Exception:  # noqa: BLE001 - keep the other alerts working
                _LOGGER.exception("Error in the %s alert check", name)

    async def _check_military_aircraft(self, aircraft_list: list[dict[str, Any]]) -> None:
        """Check and notify about military aircraft."""
        military_aircraft = self.coordinator.detect_military_aircraft(aircraft_list)

        # Once per visit: not again until it has been gone for RENOTIFY_SECONDS
        now_ts = time.monotonic()
        for aircraft in military_aircraft:
            hex_code = aircraft.get("hex")
            if not hex_code:
                continue
            last = self._military_last_seen.get(hex_code)
            self._military_last_seen[hex_code] = now_ts
            if last is None:
                await self._send_military_notification(aircraft)

        self._military_last_seen = {
            hex_code: seen
            for hex_code, seen in self._military_last_seen.items()
            if now_ts - seen <= RENOTIFY_SECONDS
        }
    
    def _overhead_angles(
        self, plane: dict[str, Any], home_elevation_ft: float, lookahead_s: float
    ) -> tuple[float, float] | None:
        """(angle now, smallest angle over the next update) from straight up, in degrees.

        None for aircraft that can't be placed in the sky: on the ground, no
        position, or no known altitude above the home.
        """
        if plane.get("on_ground"):
            return None
        lat, lon = plane.get("latitude"), plane.get("longitude")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            return None
        altitude = plane.get("altitude_geom")
        if not isinstance(altitude, (int, float)) or isinstance(altitude, bool):
            altitude = plane.get("altitude_ft") or 0
        if altitude <= 0:
            return None
        max_altitude = self.overhead_max_altitude
        if max_altitude and altitude > max_altitude:
            return None
        height = altitude - home_elevation_ft
        # Recomputed from the position: distance_mi is rounded to 0.1 mi,
        # too coarse for a narrow cone at low altitude
        distance, bearing = distance_and_bearing(
            self.hass.config.latitude, self.hass.config.longitude, lat, lon
        )
        now = zenith_angle(distance, height)
        if now is None:
            return None
        ahead = now
        heading, speed = plane.get("heading"), plane.get("speed_kts")
        if isinstance(heading, (int, float)) and isinstance(speed, (int, float)) and speed > 0:
            # A narrow cone is crossed in less than one update at low
            # altitude, so also test the straight path until the next one
            closest = min_ground_distance_ahead(distance, bearing, heading, speed, lookahead_s)
            ahead = zenith_angle(closest, height) or now
        return now, min(now, ahead)

    async def _check_overhead_aircraft(self, aircraft_list: list[dict[str, Any]]) -> None:
        """Notify when an aircraft is (about to be) nearly straight above the home.

        Once per pass: an aircraft is announced when it enters the cone and
        not again until it has been out of it for OVERHEAD_RENOTIFY_SECONDS,
        so a circling aircraft or a hovering helicopter alerts once.
        """
        now_ts = time.monotonic()
        threshold = self.overhead_angle
        home_elevation_ft = (self.hass.config.elevation or 0) * M_TO_FT
        interval = self.coordinator.update_interval
        lookahead_s = interval.total_seconds() if interval else DEFAULT_UPDATE_INTERVAL
        # Merged mode: a position from adsb.fi is refreshed on its own,
        # slower clock, so such an aircraft is looked further ahead
        online_lookahead_s = lookahead_s
        if getattr(self.coordinator, "data_source", None) == SOURCE_MERGED:
            online_lookahead_s = max(lookahead_s, self.coordinator.online_interval)

        for plane in aircraft_list or []:
            hex_code = plane.get("hex")
            if not hex_code:
                continue
            angles = self._overhead_angles(
                plane,
                home_elevation_ft,
                online_lookahead_s
                if plane.get("position_source") == SOURCE_ADSBFI
                else lookahead_s,
            )
            if angles is None or angles[1] > threshold:
                continue
            last = self._overhead_last_seen.get(hex_code)
            self._overhead_last_seen[hex_code] = now_ts
            if last is not None and now_ts - last <= OVERHEAD_RENOTIFY_SECONDS:
                continue
            if hex_code == self._last_close_aircraft:
                # Already announced by the low-aircraft alert on its way in
                continue
            await self._send_overhead_notification(plane, angles[0], angles[1], threshold)

        self._overhead_last_seen = {
            hex_code: seen
            for hex_code, seen in self._overhead_last_seen.items()
            if now_ts - seen <= OVERHEAD_RENOTIFY_SECONDS
        }

    async def _check_close_aircraft(self, aircraft_list: list[dict[str, Any]]) -> None:
        """Check and notify about very close/low aircraft.

        The closest low aircraft is announced, once per visit: not again
        until it has been out of the low zone for RENOTIFY_SECONDS.
        """
        if not aircraft_list:
            return
        now_ts = time.monotonic()
        self._close_last_seen = {
            hex_code: seen
            for hex_code, seen in self._close_last_seen.items()
            if now_ts - seen <= RENOTIFY_SECONDS
        }
        
        distance_threshold = self.close_aircraft_distance
        altitude_threshold = self.close_aircraft_altitude
            
        # Find aircraft within configured distance and altitude thresholds
        # Note: Use "or 999" to handle None values (get() default only works if key is missing)
        close_aircraft = [
            plane for plane in aircraft_list
            if ((plane.get("distance_mi") or 999) <= distance_threshold and
                (plane.get("altitude_ft") or 50000) < altitude_threshold and
                (plane.get("distance_mi") or 999) > 0 and
                # the overhead alert already covered this aircraft
                plane.get("hex") not in self._overhead_last_seen)
        ]
        
        if not close_aircraft:
            self._last_close_aircraft = None
            return
            
        # Still low: the ones already announced stay announced
        for plane in close_aircraft:
            if plane.get("hex") in self._close_last_seen:
                self._close_last_seen[plane.get("hex")] = now_ts

        closest = min(close_aircraft, key=lambda x: x.get("distance_mi") or 999)
        closest_hex = closest.get("hex")

        # Only notify if it's a different aircraft, and one not announced
        # on this visit already
        if self._last_close_aircraft != closest_hex:
            if closest_hex not in self._close_last_seen:
                await self._send_close_aircraft_notification(closest)
            if closest_hex:
                self._close_last_seen[closest_hex] = now_ts
            self._last_close_aircraft = closest_hex
    
    async def _check_emergency_squawks(self, aircraft_list: list[dict[str, Any]]) -> None:
        """Check and notify about emergency squawk codes.

        Notifies once per (aircraft, squawk), not every update cycle. A
        different emergency code from the same aircraft notifies at once;
        the same code again only after it has been gone (cleared, or the
        aircraft out of the list) for RENOTIFY_SECONDS.
        """
        emergency_squawks = {"7700", "7600", "7500"}
        now_ts = time.monotonic()

        for aircraft in aircraft_list:
            squawk = aircraft.get("squawk") or ""
            if squawk in emergency_squawks:
                key = (aircraft.get("hex") or "", squawk)
                last = self._emergency_last_seen.get(key)
                self._emergency_last_seen[key] = now_ts
                if last is None:
                    await self._send_emergency_notification(aircraft)

        self._emergency_last_seen = {
            key: seen
            for key, seen in self._emergency_last_seen.items()
            if now_ts - seen <= RENOTIFY_SECONDS
        }
    
    async def _check_watchlist(
        self, aircraft_list: list[dict[str, Any]], watched: watchlist.Watch
    ) -> None:
        """Notify when an aircraft on the user's watchlist comes into range.

        Once per visit: not again until the aircraft has been gone for
        WATCHLIST_RENOTIFY_SECONDS.
        """
        now_ts = time.monotonic()
        for plane in aircraft_list or []:
            hex_code = plane.get("hex")
            matched = watchlist.match(plane, watched) if hex_code else None
            if not matched:
                continue
            last = self._watchlist_last_seen.get(hex_code)
            self._watchlist_last_seen[hex_code] = now_ts
            if last is None:
                await self._send_watchlist_notification(plane, matched)

        self._watchlist_last_seen = {
            hex_code: seen
            for hex_code, seen in self._watchlist_last_seen.items()
            if now_ts - seen <= WATCHLIST_RENOTIFY_SECONDS
        }

    async def _check_notable(
        self, aircraft_list: list[dict[str, Any]], groups: frozenset[str]
    ) -> None:
        """Notify when an aircraft of an enabled notable group comes into range.

        Once per visit, like the watchlist. An aircraft that is also in the
        military database is left to the military alert when that is on
        (which then names the group), so it is announced once, not twice.
        """
        now_ts = time.monotonic()
        military_on = self.military_notifications_enabled
        for plane in aircraft_list or []:
            hex_code = plane.get("hex")
            group = plane.get("alert_category")
            if not hex_code or group not in groups:
                continue
            last = self._notable_last_seen.get(hex_code)
            self._notable_last_seen[hex_code] = now_ts
            if last is not None:
                continue
            if military_on and self.coordinator.is_military(hex_code):
                continue
            await self._send_notable_notification(plane, group)

        self._notable_last_seen = {
            hex_code: seen
            for hex_code, seen in self._notable_last_seen.items()
            if now_ts - seen <= NOTABLE_RENOTIFY_SECONDS
        }

    async def _check_new_types(self, aircraft_list: list[dict[str, Any]]) -> None:
        """Notify about each type the logbook saw for the first time in this poll.

        The logbook only reports a type once, and not during its first days
        (the baseline), so there is nothing to remember here.
        """
        by_hex = {
            (plane.get("hex") or "").lower(): plane for plane in aircraft_list or []
        }
        for new_type in self.coordinator.new_types:
            aircraft = by_hex.get(new_type.hex or "")
            if aircraft is not None:
                await self._send_new_type_notification(aircraft, new_type.type_code)

    async def _send_new_type_notification(
        self, aircraft: dict[str, Any], type_code: str
    ) -> None:
        """Send the "first time your receiver has seen this type" alert."""
        tail = aircraft.get("tail") or "Unknown"
        flight = (aircraft.get("flight") or "").strip()
        identifier = flight or (tail if tail != "Unknown" else (aircraft.get("hex") or "").upper())
        units = self.coordinator.units
        description = aircraft.get("description") or "Unknown aircraft"
        if description == "Unknown aircraft":
            description = type_code
        vrate = aircraft.get("vertical_rate_fpm") or 0
        trend = "↗️" if vrate > 500 else "↘️" if vrate < -500 else "→"
        logbook = self.coordinator.logbook
        types_seen = len(logbook.types) if logbook is not None else 0

        message = (
            f"🆕 First {description} your receiver has seen\n"
            f"{identifier} at {units.altitude_text(aircraft.get('altitude_ft') or 0)}"
            f"{units.altitude_label} {trend}"
        )
        # No position yet (Mode S only): leave the distance out
        if aircraft.get("distance_mi"):
            message += f" {units.format_distance(aircraft['distance_mi'])} away"
        if tail not in ("Unknown", identifier):
            message += f"\nTail: {tail}"
        operator = aircraft.get("operator")
        if operator and operator != "Unknown":
            message += f"\nOperator: {operator}"
        message += f"\nType number {types_seen} in your logbook"

        title, message = self._alert_text(
            "new_type", "🆕 NEW AIRCRAFT TYPE", message, aircraft,
            emoji="🆕", type=description, type_code=type_code, types_seen=types_seen,
        )
        await self._send_notification(
            title=title,
            message=message,
            kind="new_type",
            notification_icon="mdi:new-box",
            color="teal",
            image=aircraft.get("photo_large"),
            aircraft=aircraft,
            event_extra={"types_seen": types_seen},
        )

    async def _send_notable_notification(self, aircraft: dict[str, Any], group: str) -> None:
        """Send the alert for a police, air ambulance, ... aircraft."""
        emoji = notable.GROUP_ICONS[group]
        tail = aircraft.get("tail") or "Unknown"
        flight = (aircraft.get("flight") or "").strip()
        identifier = flight or (tail if tail != "Unknown" else (aircraft.get("hex") or "").upper())
        units = self.coordinator.units
        description = aircraft.get("description") or "Unknown aircraft"
        vrate = aircraft.get("vertical_rate_fpm") or 0
        trend = "↗️" if vrate > 500 else "↘️" if vrate < -500 else "→"

        message = (
            f"{emoji} {identifier} at {units.altitude_text(aircraft.get('altitude_ft') or 0)}"
            f"{units.altitude_label} {trend}"
        )
        # No position yet (Mode S only): leave the distance out
        if aircraft.get("distance_mi"):
            message += f" {units.format_distance(aircraft['distance_mi'])} away"
        message += (
            f"\n{description} • {units.speed_text(aircraft.get('speed_kts') or 0)}{units.speed_label}"
        )
        if tail not in ("Unknown", identifier):
            message += f"\nTail: {tail}"
        operator = aircraft.get("operator")
        if operator and operator != "Unknown":
            message += f"\nOperator: {operator}"

        title, message = self._alert_text(
            group, alert_text.NOTABLE_TITLES[group], message, aircraft, emoji=emoji
        )
        icon, color = NOTABLE_STYLE[group]
        await self._send_notification(
            title=title,
            message=message,
            kind=group,
            notification_icon=icon,
            color=color,
            image=aircraft.get("photo_large"),
            aircraft=aircraft,
        )

    async def _send_military_notification(self, aircraft: dict[str, Any]) -> None:
        """Send military aircraft notification."""
        tail = aircraft.get("tail", "Unknown")
        flight = (aircraft.get("flight") or "").strip()
        distance = aircraft.get("distance_mi", 0)
        altitude = aircraft.get("altitude_ft", 0)
        units = self.coordinator.units
        description = aircraft.get("description", "Unknown aircraft")
        reasons = aircraft.get("_detection_reasons", [])
        speed = aircraft.get("speed_kts", 0)
        
        # Format vertical rate trend
        vrate = aircraft.get("vertical_rate_fpm", 0)
        trend = "↗️" if vrate > 500 else "↘️" if vrate < -500 else "→"
        
        identifier = flight if flight else tail
        
        message = (
            f"🪖 {identifier} at {units.altitude_text(altitude)}{units.altitude_label} {trend} {units.format_distance(distance)} away\n"
            f"Type: {description}\n"
            f"Speed: {units.speed_text(speed)}{units.speed_label}"
        )
        
        if flight:
            message += f"\nCallsign: {flight}"

        # Also in one of the notable groups (a coast guard aircraft, say)
        group = aircraft.get("alert_category")
        if group in NOTABLE_GROUPS:
            message += f"\nCategory: {notable.GROUP_NAMES[group]}"

        if reasons:
            message += f"\nDetected by: {', '.join(reasons)}"
        
        _LOGGER.debug("Sending military notification with external_url: %s", self.external_url)
        title, message = self._alert_text(
            "military", "🪖 MILITARY AIRCRAFT DETECTED", message, aircraft, emoji="🪖"
        )
        await self._send_notification(
            title=title,
            message=message,
            kind="military",
            notification_icon="mdi:shield-airplane",
            color="green",
            image=aircraft.get("photo_large"),
            aircraft=aircraft,
        )
    
    async def _send_close_aircraft_notification(self, aircraft: dict[str, Any]) -> None:
        """Send close aircraft notification."""
        tail = aircraft.get("tail", "Unknown")
        flight = (aircraft.get("flight") or "").strip()
        distance = aircraft.get("distance_mi", 0)
        altitude = aircraft.get("altitude_ft", 0)
        units = self.coordinator.units
        speed = aircraft.get("speed_kts", 0)
        # "or", not a .get() default: the keys are always present and can be None
        description = aircraft.get("description") or "Unknown aircraft"

        vrate = aircraft.get("vertical_rate_fpm") or 0
        trend = "↗️" if vrate > 500 else "↘️" if vrate < -500 else "→"

        # Determine aircraft type emoji
        is_small = any(term in description.upper() for term in ["CESSNA", "PIPER", "BEECH", "CIRRUS"])
        is_heli = "HELICOPTER" in description.upper() or (aircraft.get("aircraft_type") or "").startswith("H")
        
        if is_heli:
            emoji = "🚁"
        elif vrate > 500:
            emoji = "🛫"
        elif vrate < -500:
            emoji = "🛬"
        elif is_small:
            emoji = "🛩️"
        else:
            emoji = "✈️"
        
        identifier = flight if flight else tail
        
        message = (
            f"{emoji} {identifier} at {units.altitude_text(altitude)}{units.altitude_label} {trend} {units.format_distance(distance)} away\n"
            f"{description} • {units.speed_text(speed)}{units.speed_label}"
        )
        
        if flight:
            message += f"\nFlight: {flight}"
        
        operator = aircraft.get("operator")
        if operator and operator != "Unknown":
            message += f"\nOperator: {operator}"
        
        title, message = self._alert_text(
            "close_aircraft", "✈️ LOW AIRCRAFT OVERHEAD", message, aircraft, emoji=emoji
        )
        await self._send_notification(
            title=title,
            message=message,
            kind="close_aircraft",
            notification_icon="mdi:airplane-alert",
            color="red",
            image=aircraft.get("photo_large"),
            aircraft=aircraft,
        )
    
    async def _send_overhead_notification(
        self, aircraft: dict[str, Any], angle_now: float, angle_min: float, threshold: float
    ) -> None:
        """Send the "look up" notification."""
        tail = aircraft.get("tail", "Unknown")
        flight = (aircraft.get("flight") or "").strip()
        altitude = aircraft.get("altitude_ft", 0)
        units = self.coordinator.units
        speed = aircraft.get("speed_kts", 0)
        description = aircraft.get("description", "Unknown aircraft")
        identifier = flight if flight else tail

        if angle_now <= threshold:
            where = f"{angle_now:.0f}° from straight up"
        else:
            # Caught by the look-ahead: still on its way in
            came_from = heading_to_cardinal(aircraft.get("direction"))
            where = f"about to pass within {angle_min:.0f}° of straight up"
            if came_from:
                where += f", coming from the {came_from}"

        message = (
            f"⬆️ {identifier} at {units.altitude_text(altitude)}{units.altitude_label}, {where}\n"
            f"{description} • {units.speed_text(speed)}{units.speed_label}"
        )
        going = heading_to_cardinal(aircraft.get("heading"))
        if going:
            message += f" heading {going}"

        operator = aircraft.get("operator")
        if operator and operator != "Unknown":
            message += f"\nOperator: {operator}"

        title, message = self._alert_text(
            "overhead", "⬆️ AIRCRAFT OVERHEAD", message, aircraft,
            emoji="⬆️", where=where, angle=f"{min(angle_now, angle_min):.0f}",
        )
        await self._send_notification(
            title=title,
            message=message,
            kind="overhead",
            notification_icon="mdi:airplane",
            color="blue",
            image=aircraft.get("photo_large"),
            aircraft=aircraft,
        )

    async def _send_emergency_notification(self, aircraft: dict[str, Any]) -> None:
        """Send emergency squawk notification."""
        tail = aircraft.get("tail", "Unknown")
        flight = (aircraft.get("flight") or "").strip()
        squawk = aircraft.get("squawk", "")
        distance = aircraft.get("distance_mi", 0)
        
        emergency_types = {
            "7700": "GENERAL EMERGENCY",
            "7600": "RADIO FAILURE", 
            "7500": "HIJACK"
        }
        
        emergency_type = emergency_types.get(squawk, "EMERGENCY")
        identifier = flight if flight else tail
        
        message = f"{identifier} squawking {squawk} ({emergency_type}) at {self.coordinator.format_distance(distance)}"
        
        title, message = self._alert_text(
            "emergency", "⚠️ EMERGENCY SQUAWK", message, aircraft,
            emoji="⚠️", emergency=emergency_type,
        )
        await self._send_notification(
            title=title,
            message=message,
            kind="emergency",
            notification_icon="mdi:alert",
            color="red",
            priority="high",
            image=aircraft.get("photo_large"),
            aircraft=aircraft,
        )
    
    async def _send_watchlist_notification(
        self, aircraft: dict[str, Any], matched: str | None = None
    ) -> None:
        """Send the "one of your watched aircraft is here" notification.

        `matched` is what put it on the list: hex, tail, flight, type or operator.
        """
        tail = aircraft.get("tail") or "Unknown"
        flight = (aircraft.get("flight") or "").strip()
        # Watched by hex code and nothing else known: show the hex code
        identifier = flight or (tail if tail != "Unknown" else (aircraft.get("hex") or "").upper())
        units = self.coordinator.units
        description = aircraft.get("description") or "Unknown aircraft"
        vrate = aircraft.get("vertical_rate_fpm") or 0
        trend = "↗️" if vrate > 500 else "↘️" if vrate < -500 else "→"

        message = (
            f"⭐ {identifier} at {units.altitude_text(aircraft.get('altitude_ft') or 0)}"
            f"{units.altitude_label} {trend}"
        )
        # No position yet (Mode S only): leave the distance out
        if aircraft.get("distance_mi"):
            message += f" {units.format_distance(aircraft['distance_mi'])} away"
        message += (
            f"\n{description} • {units.speed_text(aircraft.get('speed_kts') or 0)}{units.speed_label}"
        )
        if tail not in ("Unknown", identifier):
            message += f"\nTail: {tail}"
        operator = aircraft.get("operator")
        if operator and operator != "Unknown":
            message += f"\nOperator: {operator}"

        title, message = self._alert_text(
            "watchlist", "⭐ WATCHED AIRCRAFT", message, aircraft, emoji="⭐"
        )
        await self._send_notification(
            title=title,
            message=message,
            kind="watchlist",
            notification_icon="mdi:star",
            color="yellow",
            image=aircraft.get("photo_large"),
            aircraft=aircraft,
            event_extra={"matched": matched},
        )

    def _fire_event(
        self,
        kind: str,
        title: str,
        message: str,
        aircraft: dict[str, Any] | None,
        url: str,
        muted_by: str | None,
        notified: bool,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """Put the alert on the event bus, for automations.

        Fired for every alert, also one silenced by quiet hours or a snooze
        (`notified` false, `muted_by` says which) and with no notify device
        configured at all.
        """
        plane = aircraft or {}
        tail = plane.get("tail")
        operator = plane.get("operator")
        data = {
            "entry_id": self.config_entry.entry_id,
            "kind": kind,
            "title": title,
            "message": message,
            "notified": notified,
            "muted_by": muted_by,
            "url": url,
            "hex": plane.get("hex"),
            "tail": None if tail == "Unknown" else tail,
            "flight": (plane.get("flight") or "").strip() or None,
            "aircraft_type": plane.get("aircraft_type"),
            "description": plane.get("description"),
            "operator": None if operator == "Unknown" else operator,
            "altitude_ft": plane.get("altitude_ft"),
            "speed_kts": plane.get("speed_kts"),
            "vertical_rate_fpm": plane.get("vertical_rate_fpm"),
            "distance_mi": plane.get("distance_mi"),
            "direction": plane.get("direction"),
            "heading": plane.get("heading"),
            "latitude": plane.get("latitude"),
            "longitude": plane.get("longitude"),
            "squawk": plane.get("squawk"),
            "route_origin": plane.get("route_origin"),
            "route_destination": plane.get("route_destination"),
            "photo": plane.get("photo_large"),
            "alert_category": plane.get("alert_category"),
        }
        data.update(extra or {})
        self.hass.bus.async_fire(EVENT_ALERT, data)

    async def _async_call_notify(self, data: dict[str, Any]) -> None:
        """Call every configured notify service with the same payload."""
        for service in self.notification_devices:
            try:
                await self.hass.services.async_call("notify", service, data)
                _LOGGER.debug("Sent notification to notify.%s: %s", service, data.get("title"))
            except Exception as err:  # noqa: BLE001 - one bad target must not stop the others
                _LOGGER.error("Failed to send notification to notify.%s: %s", service, err)

    async def _send_notification(
        self,
        title: str,
        message: str,
        kind: str,
        notification_icon: str = "mdi:airplane",
        color: str = "blue",
        priority: str = "normal",
        image: str | None = None,
        aircraft: dict[str, Any] | None = None,
        event_extra: dict[str, Any] | None = None,
    ) -> None:
        """Fire the alert event and notify every configured notify service.

        The event always fires; the notification is left out during quiet
        hours and while the alert kind is snoozed.
        """
        url = self.aircraft_url(aircraft)
        muted_by = self.muted_by(kind)
        devices = self.notification_devices
        self._fire_event(
            kind, title, message, aircraft, url, muted_by,
            notified=bool(devices) and muted_by is None, extra=event_extra,
        )
        if muted_by:
            _LOGGER.debug("%s alert not sent (%s): %s", kind, muted_by, title)
            return
        if not devices:
            return

        actions = [
            {
                "action": "URI",
                "title": "🗺️ View on ADSB Tracker",
                "uri": url,
            }
        ]
        snooze_minutes = self.snooze_minutes
        if snooze_minutes > 0 and kind in SNOOZABLE_KINDS:
            actions.append({
                "action": self._snooze_action(kind),
                "title": f"🔕 Snooze {quiet.duration_text(snooze_minutes)}",
            })

        data = {
            "title": title,
            "message": message,
            "data": {
                "notification_icon": notification_icon,
                "color": color,
                "clickAction": url,
                "actions": actions,
            }
        }

        if image:
            # Shown by the mobile apps as the expanded notification picture
            data["data"]["image"] = image

        if priority == "high":
            data["data"]["ttl"] = 0
            data["data"]["priority"] = "high"

        _LOGGER.debug("Notification data with url %s: %s", url, data)
        await self._async_call_notify(data)
