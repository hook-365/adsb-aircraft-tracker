"""Shared fixtures: a fake feeder, a fake aircraft database, a config entry.

Nothing here talks to the network. Home Assistant's test session
(`aioclient_mock`) answers the feeder and database URLs, and any other
request fails the lookup that made it.
"""
from __future__ import annotations

import gzip
import json
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adsb_aircraft_tracker.const import (
    CONF_ADSB_HOST,
    CONF_ADSB_PATH,
    CONF_ADSB_PORT,
    CONF_AIRCRAFT_PHOTOS,
    DOMAIN,
    AIRCRAFT_DB_URL,
)

FEEDER_URL = "http://feeder.test:8080/data/aircraft.json"

# The test Home Assistant sits at 32.87336, -117.22743. Positions below are
# made up around that point; none of this is real traffic.
AIRCRAFT = [
    # Low and close: sets the "lowest overhead" record (about 0.5 mi away)
    {"hex": "a00001", "flight": "UAL123  ", "r": "N12345", "t": "B738",
     "lat": 32.88, "lon": -117.22743, "alt_baro": 3000, "gs": 250.4},
    # Far away, own ADS-B position: sets the "furthest" record (about 69 mi)
    {"hex": "a00002", "flight": "DAL456", "r": "N67890", "t": "A320",
     "lat": 33.87336, "lon": -117.22743, "alt_baro": 35000, "gs": 450},
    # Further still, but the position is MLAT: must not set the record
    {"hex": "a00003", "r": "N172SP", "t": "C172", "type": "mlat",
     "mlat": ["lat", "lon"], "lat": 35.0, "lon": -117.22743, "alt_baro": 1000},
    # Military (see AIRCRAFT_DB), no position
    {"hex": "ae0004", "flight": "RCH801", "t": "C17", "alt_baro": 20000},
    # Taxiing right next to home
    {"hex": "a00005", "r": "N500GD", "t": "B738", "alt_baro": "ground",
     "lat": 32.874, "lon": -117.22743},
]

# Same shape as tar1090-db's aircraft.csv.gz:
# hex;registration;type code;flags;type name;year;owner;
AIRCRAFT_DB = gzip.compress(
    b"A00001;N12345;B738;00;BOEING 737-800;2015;UNITED AIRLINES INC;\n"
    b"A00009;N9PA;PA24;00;PIPER PA-24 Comanche;1959;BRAKE IT LLC;\n"
    b"A0000A;N10CX;ZZZZ;00;CX4;;CANCELLED/NOT ASSIGNED;\n"
    b"AE0004;00-0001;C17;10;BOEING C-17 Globemaster 3;;UNITED STATES AIR FORCE;\n"
)


def feeder_json(aircraft: list[dict] | None = None) -> str:
    """An aircraft.json body, as readsb / dump1090 serve it."""
    return json.dumps(
        {
            "now": 1_800_000_000,
            "messages": 12345,
            "aircraft": AIRCRAFT if aircraft is None else aircraft,
        }
    )


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load the integration from custom_components/."""
    yield


@pytest.fixture(autouse=True)
def no_frontend():
    """Stand in for Home Assistant's dashboard frontend.

    The integration depends on `frontend` to load its cards, and the real
    one needs the large `home-assistant-frontend` package. The tests are
    about the Python side, so the frontend sets up as a no-op and the card
    registration is recorded instead of carried out.
    """
    with (
        patch("homeassistant.components.frontend.async_setup", return_value=True),
        patch("custom_components.adsb_aircraft_tracker.add_extra_js_url") as add_url,
    ):
        yield add_url


@pytest.fixture(autouse=True)
def no_uat_discovery(request, monkeypatch):
    """Tests don't look for a 978 MHz list unless marked `uat_discovery`."""
    if "uat_discovery" not in request.keywords:
        monkeypatch.setattr(
            "custom_components.adsb_aircraft_tracker.coordinator.UAT_PATH_CANDIDATES", ()
        )
    yield


@pytest.fixture(autouse=True)
def no_receiver_stats(request, monkeypatch):
    """Tests don't read the feeder's stats.json unless marked `receiver_stats`."""
    if "receiver_stats" not in request.keywords:
        monkeypatch.setattr(
            "custom_components.adsb_aircraft_tracker.coordinator.stats_path_for",
            lambda _path: None,
        )
        monkeypatch.setattr(
            "custom_components.adsb_aircraft_tracker.config_flow.stats_path_for",
            lambda _path: None,
        )
    yield


@pytest.fixture(autouse=True)
def config_dir(hass, tmp_path):
    """Give every test its own config directory (the logbook writes there)."""
    hass.config.config_dir = str(tmp_path)
    return tmp_path


@pytest.fixture
def feeder(aioclient_mock):
    """Answer the feeder and the aircraft database. Returns a setter for the
    feeder's aircraft list."""
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    aioclient_mock.get(FEEDER_URL, text=feeder_json())

    def set_aircraft(aircraft: list[dict]) -> None:
        aioclient_mock.clear_requests()
        aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
        aioclient_mock.get(FEEDER_URL, text=feeder_json(aircraft))

    return set_aircraft


def make_entry(hass, **options) -> MockConfigEntry:
    """A config entry for the fake feeder, added to Home Assistant."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test feeder",
        data={
            CONF_ADSB_HOST: "feeder.test",
            CONF_ADSB_PORT: 8080,
            CONF_ADSB_PATH: "/data/aircraft.json",
        },
        # Photo lookups go to planespotters.net; keep the tests offline
        options={CONF_AIRCRAFT_PHOTOS: False, **options},
    )
    entry.add_to_hass(hass)
    return entry


async def setup_entry(hass, **options) -> MockConfigEntry:
    """Add the entry and set the integration up."""
    entry = make_entry(hass, **options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def coordinator_of(hass, entry):
    return hass.data[DOMAIN][entry.entry_id]["coordinator"]
