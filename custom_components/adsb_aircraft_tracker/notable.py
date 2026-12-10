"""Notable aircraft: police, air ambulance, government, firefighting, coast guard.

The groups come from plane-alert-db (sdr-enthusiasts, ODbL 1.0), a curated
list keyed by ICAO hex code. An aircraft belongs to a group only when its
hex code is in that list: no callsign or type guessing.

Pure Python (no Home Assistant imports) so it can be exercised standalone.
"""
from __future__ import annotations

import csv
import io
import re

# The groups, in the order they are listed in the dialogs
GROUPS = ("ems", "police", "government", "fire", "coastguard")

# Plain names ("Air ambulance alerts are off", "Category: Coast guard")
GROUP_NAMES = {
    "ems": "Air ambulance",
    "police": "Police",
    "government": "Government",
    "fire": "Firefighting",
    "coastguard": "Coast guard",
    "military": "Military",
}

# Shown next to the aircraft and in notifications
GROUP_ICONS = {
    "ems": "🚑",
    "police": "🚓",
    "government": "🏛️",
    "fire": "🔥",
    "coastguard": "⚓",
    "military": "🪖",
}

_EMS_CATEGORIES = {"flying doctors"}
_FIRE_CATEGORIES = {"aerial firefighter", "fire fighting"}
_COASTGUARD_CATEGORIES = {"coastguard"}
_POLICE_CATEGORIES = {"police forces", "uk national police air service"}
_GOVERNMENT_CATEGORIES = {"governments", "head of state"}

_HEX_RE = re.compile(r"[0-9A-F]{6}")
# Header names carry "$" and "#" markers ("$ICAO", "#CMPG", "$#Tag 2")
_HEADER_NOISE_RE = re.compile(r"[$#]")
_REQUIRED_COLUMNS = ("icao", "cmpg", "category")


def classify(category: str | None, cmpg: str | None) -> str | None:
    """The group of one plane-alert-db row, or None when it has none.

    First match wins. Military rows that are not also one of the specific
    groups return None: military detection has its own database.
    """
    category = (category or "").strip().lower()
    cmpg = (cmpg or "").strip().lower()
    if category in _EMS_CATEGORIES:
        return "ems"
    if category in _FIRE_CATEGORIES:
        return "fire"
    if category in _COASTGUARD_CATEGORIES:
        return "coastguard"
    if category in _POLICE_CATEGORIES or cmpg == "pol":
        return "police"
    if cmpg == "mil":
        return None
    if category in _GOVERNMENT_CATEGORIES or cmpg == "gov":
        return "government"
    return None


def parse(text: str) -> dict[str, dict[str, str]]:
    """plane-alert-db.csv as ICAO hex (upper case) -> group, operator, type.

    Rows with no group or a malformed hex code are skipped. Raises
    ValueError when the file is not the expected CSV, so a bad download
    never replaces a good copy.
    """
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError("plane-alert-db is empty") from None
    columns = {
        _HEADER_NOISE_RE.sub("", name).strip().lower(): index
        for index, name in enumerate(header)
    }
    missing = [name for name in _REQUIRED_COLUMNS if name not in columns]
    if missing:
        raise ValueError(f"plane-alert-db has no {', '.join(missing)} column")

    def cell(row: list[str], name: str) -> str:
        index = columns.get(name)
        return row[index].strip() if index is not None and index < len(row) else ""

    database: dict[str, dict[str, str]] = {}
    for row in reader:
        group = classify(cell(row, "category"), cell(row, "cmpg"))
        if group is None:
            continue
        icao_hex = cell(row, "icao").upper()
        if not _HEX_RE.fullmatch(icao_hex):
            continue
        database[icao_hex] = {
            "group": group,
            "operator": cell(row, "operator"),
            "type": cell(row, "type"),
        }
    if not database:
        raise ValueError("plane-alert-db has no aircraft in any group")
    return database


def counts(database: dict[str, dict[str, str]]) -> dict[str, int]:
    """Aircraft per group, every group present."""
    result = dict.fromkeys(GROUPS, 0)
    for info in database.values():
        result[info["group"]] += 1
    return result
