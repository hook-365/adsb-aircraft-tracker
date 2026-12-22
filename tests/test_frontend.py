"""The files the dashboard cards need: served by Home Assistant, and sound.

`frontend/airports.json` is generated (scripts/update-airports.sh), so its
shape is checked here: a bad regeneration should fail the tests, not leave
the radar card without outlines.
"""
from __future__ import annotations

import json
import os
from unittest.mock import AsyncMock, patch

from homeassistant.setup import async_setup_component

import custom_components.adsb_aircraft_tracker as integration
from custom_components.adsb_aircraft_tracker import AIRPORTS_URL, CARD_URL

from .conftest import setup_entry

FRONTEND = os.path.join(os.path.dirname(integration.__file__), "frontend")


async def test_card_files_are_served(hass, feeder, no_frontend):
    assert await async_setup_component(hass, "http", {})
    with patch.object(
        hass.http, "async_register_static_paths", AsyncMock()
    ) as register:
        await setup_entry(hass)

    served = {config.url_path: config.path for config in register.call_args.args[0]}
    assert AIRPORTS_URL == "/adsb_aircraft_tracker/airports.json"  # the card asks for this
    assert {CARD_URL, AIRPORTS_URL} <= set(served)
    for path in served.values():
        assert os.path.isfile(path), path
    assert no_frontend.call_args.args[1].startswith(f"{CARD_URL}?v=")


def test_airports_file_has_the_shape_the_radar_card_reads():
    path = os.path.join(FRONTEND, "airports.json")
    assert os.path.getsize(path) < 700_000  # every radar card user downloads it
    with open(path, encoding="utf-8") as f:
        airports = json.load(f)["airports"]

    assert len(airports) > 3000
    by_ident = {}
    for airport in airports:
        ident, iata, name, lat, lon, size, runways = airport
        assert isinstance(ident, str) and ident
        assert isinstance(iata, str) and isinstance(name, str)
        assert -90 <= lat <= 90 and -180 <= lon <= 180
        assert size in (0, 1, 2)
        for runway in runways:
            lat1, lon1, lat2, lon2 = runway
            assert -90 <= lat1 <= 90 and -90 <= lat2 <= 90
            assert -180 <= lon1 <= 180 and -180 <= lon2 <= 180
        by_ident[ident] = airport
    assert len(by_ident) == len(airports)
    # A large airport everyone knows, with its runways near its own position
    heathrow = by_ident["EGLL"]
    assert heathrow[1] == "LHR" and heathrow[5] == 2 and len(heathrow[6]) >= 2
    assert all(abs(r[0] - heathrow[3]) < 0.1 for r in heathrow[6])
