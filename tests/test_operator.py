"""The operator shown for an aircraft: the airline its callsign names, else
the registered owner."""
from __future__ import annotations

import pytest

from custom_components.adsb_aircraft_tracker.coordinator import airline_from_callsign
from custom_components.adsb_aircraft_tracker.watchlist import build, match

from .conftest import AIRCRAFT_DB, FEEDER_URL, coordinator_of, feeder_json, setup_entry
from custom_components.adsb_aircraft_tracker.const import AIRCRAFT_DB_URL


@pytest.mark.parametrize(
    ("callsign", "airline"),
    [
        ("UAL348", "United"),
        ("ual348  ", "United"),
        ("AAL304", "American"),
        ("SKW4058", "SkyWest"),
        ("JZA717", "Jazz"),
        ("UAL", None),        # no flight number
        ("UALX12", None),     # four letters: not that airline's code
        ("N57GT", None),      # a tail number
        ("RCH123", None),     # not in the list
        ("", None),
        (None, None),
    ],
)
def test_airline_from_callsign(callsign, airline):
    assert airline_from_callsign(callsign) == airline


async def test_operator_prefers_the_airline(hass, feeder, aioclient_mock):
    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRCRAFT_DB_URL, content=AIRCRAFT_DB)
    aioclient_mock.get(FEEDER_URL, text=feeder_json([
        {"hex": "c00001", "flight": "UAL348  ", "ownOp": "WILMINGTON TRUST CO TRUSTEE",
         "lat": 32.88, "lon": -117.22, "alt_baro": 30000},
        {"hex": "c00002", "flight": "N57GT   ", "ownOp": "CCI AIR LLC",
         "lat": 32.89, "lon": -117.22, "alt_baro": 9000},
        {"hex": "c00003", "flight": "DAL416  ", "lat": 32.90, "lon": -117.22},
        {"hex": "c00004", "ownOp": "SOME OWNER", "lat": 32.91, "lon": -117.22},
    ]))
    entry = await setup_entry(hass)
    coordinator = coordinator_of(hass, entry)
    await coordinator.async_refresh()
    by_hex = {plane["hex"]: plane for plane in coordinator.data["aircraft"]}

    assert by_hex["c00001"]["operator"] == "United"
    assert by_hex["c00001"]["owner"] == "WILMINGTON TRUST CO TRUSTEE"
    assert by_hex["c00002"]["operator"] == "CCI AIR LLC"
    assert by_hex["c00002"]["owner"] == "CCI AIR LLC"
    assert by_hex["c00003"]["operator"] == "Delta"
    assert by_hex["c00004"]["operator"] == "SOME OWNER"


def test_watched_operator_matches_airline_or_owner():
    plane = {"hex": "c00001", "operator": "United", "owner": "WILMINGTON TRUST CO TRUSTEE"}
    assert match(plane, build(operators="united")) == "operator"
    assert match(plane, build(operators="Wilmington Trust")) == "operator"
    assert match(plane, build(operators="delta")) is None
