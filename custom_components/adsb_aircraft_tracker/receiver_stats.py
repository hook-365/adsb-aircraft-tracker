"""The feeder's own health figures, from the stats.json beside aircraft.json.

readsb, dump1090-fa and tar1090 all write the file; its `last1min` block is
replaced once a minute. Which keys it holds depends on the decoder and on
whether the feeder has a radio of its own: one fed over the network has no
`local` block at all. Every figure is therefore optional, and only the ones
the file holds are returned.
"""
from __future__ import annotations

from typing import Any

# The file changes once a minute; asking more often learns nothing
RECEIVER_STATS_INTERVAL = 60
# A last-minute block this much older than the aircraft list is a leftover
RECEIVER_STATS_MAX_AGE = 600

_AIRCRAFT_FILE = "aircraft.json"
_STATS_FILE = "stats.json"


def stats_path_for(aircraft_path: str | None) -> str | None:
    """The stats.json next to an aircraft.json path, if the path names one."""
    path = (aircraft_path or "").strip()
    if not path.endswith("/" + _AIRCRAFT_FILE):
        return None
    return path[: -len(_AIRCRAFT_FILE)] + _STATS_FILE


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _accepted(block: Any) -> float | None:
    """Messages accepted in a `local` or `remote` block (a list by error-bit count)."""
    if not isinstance(block, dict):
        return None
    accepted = block.get("accepted")
    if not isinstance(accepted, list):
        return None
    counts = [_number(count) for count in accepted]
    if not counts or any(count is None for count in counts):
        return None
    return sum(counts)


def parse_receiver_stats(
    stats: Any, now: float | None = None
) -> dict[str, float]:
    """Pick the receiver figures out of a stats.json.

    `now` is the aircraft list's own timestamp, used to drop a stale block
    without trusting that the feeder's clock matches ours.
    """
    if not isinstance(stats, dict):
        return {}
    period = stats.get("last1min")
    if not isinstance(period, dict):
        return {}
    start, end = _number(period.get("start")), _number(period.get("end"))
    if now is not None and end is not None and abs(now - end) > RECEIVER_STATS_MAX_AGE:
        return {}
    seconds = end - start if start is not None and end is not None and end > start else 60.0

    found: dict[str, float] = {}
    local = period.get("local") if isinstance(period.get("local"), dict) else {}
    local_accepted = _accepted(local)
    remote_accepted = _accepted(period.get("remote"))

    total = _number(period.get("messages"))
    if total is None and (local_accepted is not None or remote_accepted is not None):
        total = (local_accepted or 0) + (remote_accepted or 0)
    if total is not None:
        found["message_rate"] = round(total / seconds, 1)
    if local_accepted is not None:
        found["local_message_rate"] = round(local_accepted / seconds, 1)
    if remote_accepted is not None:
        found["remote_message_rate"] = round(remote_accepted / seconds, 1)

    for key in ("signal", "peak_signal", "noise"):
        value = _number(local.get(key))
        if value is not None:
            found[key] = value

    strong = _number(local.get("strong_signals"))
    if strong is not None and local_accepted:
        found["strong_signals"] = round(100 * strong / local_accepted, 1)

    # readsb keeps the gain at the top of the file, dump1090-fa in the block
    gain = _number(stats.get("gain_db"))
    if gain is None:
        gain = _number(local.get("gain_db"))
    if gain is not None:
        found["gain"] = gain

    dropped = [_number(local.get(key)) for key in ("samples_dropped", "samples_lost")]
    if any(count is not None for count in dropped):
        found["samples_dropped"] = sum(count or 0 for count in dropped)

    # readsb only: the furthest position of the minute, in metres
    furthest = _number(period.get("max_distance"))
    if furthest:
        found["max_range"] = round(furthest / 1000, 1)
    return found
