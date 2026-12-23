"""Searching the logbook: the query itself, and the websocket command the
Logbook Browser card uses."""
from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.helpers import device_registry as dr

from custom_components.adsb_aircraft_tracker.aircraft_logbook import Logbook
from custom_components.adsb_aircraft_tracker.const import CONF_LOGBOOK_ENABLED, DOMAIN

from .conftest import AIRCRAFT, setup_entry
from .test_logbook import DAY1, flush, plane, track

SEARCH = f"{DOMAIN}/logbook/search"


@pytest.fixture
def logbook(tmp_path) -> Logbook:
    book = Logbook(str(tmp_path / DOMAIN / "logbook.db"), retention_days=90, baseline_days=3)
    book.load(DAY1)
    return book


def three_days(book: Logbook) -> None:
    """a00001 on all three days; others on one each."""
    for offset in range(3):
        track(book, DAY1 + timedelta(days=offset), "a00001", flight="UAL123", tail="N12345")
    track(book, DAY1, "a00002", flight="N57GT", tail="N57GT", aircraft_type="C172",
          distance_mi=2.5, altitude_ft=1800)
    track(book, DAY1 + timedelta(days=1, hours=1), "ae0001", flight="RCH401",
          tail="05-5140", aircraft_type="C17", alert_category="military")
    book.observe(
        [plane("a0f001", flight=None, tail="N978UA", aircraft_type="PA28", uat=True)],
        DAY1 + timedelta(days=2, hours=2),
    )
    flush(book)


def hexes(found) -> list[str]:
    return [row["hex"] for row in found["rows"]]


def test_everything_newest_first(logbook):
    three_days(logbook)
    found = logbook.search()

    assert found["total"] == 6
    assert found["airframes"] == 4
    assert hexes(found)[0] == "a0f001"
    assert hexes(found)[-1] in ("a00001", "a00002")
    first = found["rows"][0]
    assert (first["day"], first["registration"], first["uat"]) == ("2026-06-03", "N978UA", True)
    assert first["callsign"] is None


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("ual", {"a00001"}),            # callsign, any case
        ("N57", {"a00002"}),            # tail
        ("ae0001", {"ae0001"}),         # hex
        ("AE00", {"ae0001"}),
        ("c17", {"a00002", "ae0001"}),  # type code: C172 and C17
        ("  rch401 ", {"ae0001"}),
        ("zzz", set()),
        ("%", set()),                   # wildcards are plain text
        ("_", set()),
    ],
)
def test_query_matches_any_of_the_four_fields(logbook, query, expected):
    three_days(logbook)
    assert set(hexes(logbook.search(query=query))) == expected


def test_one_airframe_has_a_row_per_day(logbook):
    three_days(logbook)
    found = logbook.search(query="a00001")

    assert [row["day"] for row in found["rows"]] == ["2026-06-03", "2026-06-02", "2026-06-01"]
    assert {row["days_seen"] for row in found["rows"]} == {3}
    assert found["airframes"] == 1


def test_day_range_and_filters(logbook):
    three_days(logbook)

    assert set(hexes(logbook.search(day_from="2026-06-02", day_to="2026-06-02"))) == {
        "a00001", "ae0001",
    }
    assert logbook.search(day_from="2026-06-03")["total"] == 2
    assert logbook.search(day_to="2026-06-01")["total"] == 2
    assert hexes(logbook.search(only="flagged")) == ["ae0001"]
    assert logbook.search(only="flagged")["rows"][0]["category"] == "military"
    assert hexes(logbook.search(only="uat")) == ["a0f001"]
    assert logbook.search(query="ual", only="uat")["total"] == 0


def test_paging(logbook):
    three_days(logbook)
    everything = hexes(logbook.search(limit=100))

    first = logbook.search(limit=4)
    second = logbook.search(limit=4, offset=4)
    assert first["total"] == second["total"] == 6
    assert hexes(first) + hexes(second) == everything
    assert second["offset"] == 4
    assert logbook.search(limit=4, offset=40)["rows"] == []
    # Limits are kept in bounds
    assert len(logbook.search(limit=0)["rows"]) == 1
    assert len(logbook.search(limit=100000)["rows"]) == 6


def test_search_of_an_empty_logbook(logbook):
    assert logbook.search() == {"total": 0, "airframes": 0, "offset": 0, "rows": []}


# -- the websocket command ---------------------------------------------------
async def test_ws_search_finds_what_is_overhead_now(hass, feeder, hass_ws_client):
    entry = await setup_entry(hass, **{CONF_LOGBOOK_ENABLED: True})
    client = await hass_ws_client(hass)

    # Today's aircraft are still in memory: the search writes them out first
    await client.send_json({"id": 1, "type": SEARCH})
    answer = await client.receive_json()
    assert answer["success"], answer
    found = answer["result"]
    assert found["total"] == len({plane["hex"] for plane in AIRCRAFT})
    assert found["logging_since"]

    await client.send_json({"id": 2, "type": SEARCH, "query": "ual123", "limit": 5})
    row = (await client.receive_json())["result"]["rows"][0]
    assert row["hex"] == "a00001"
    assert row["registration"] == "N12345"
    # In the units in use (the test Home Assistant is metric)
    assert row["distance_display"].endswith(" km")
    assert row["altitude_display"][0].isdigit()
    assert row["days_seen"] == 1

    # By the tracker's device, as a card with a tracker picked sends it
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    await client.send_json({"id": 3, "type": SEARCH, "device_id": device.id, "query": "ual123"})
    assert (await client.receive_json())["result"]["total"] == 1


async def test_ws_search_says_when_the_logbook_is_off(hass, feeder, hass_ws_client):
    await setup_entry(hass)
    client = await hass_ws_client(hass)

    await client.send_json({"id": 1, "type": SEARCH})
    answer = await client.receive_json()
    assert not answer["success"]
    assert answer["error"]["code"] == "logbook_off"


async def test_ws_search_refuses_bad_input(hass, feeder, hass_ws_client):
    await setup_entry(hass, **{CONF_LOGBOOK_ENABLED: True})
    client = await hass_ws_client(hass)

    for number, bad in enumerate(
        ({"day_from": "yesterday"}, {"limit": 0}, {"limit": 5000}, {"offset": -1},
         {"only": "everything"}, {"query": "x" * 41}), start=1,
    ):
        await client.send_json({"id": number, "type": SEARCH, **bad})
        answer = await client.receive_json()
        assert not answer["success"], bad
        assert answer["error"]["code"] == "invalid_format"
