"""Choosing where the aircraft list comes from: setup and options dialogs.

Four choices: the local feeder, adsb.fi, the feeder with adsb.fi as
fallback, or the feeder with adsb.fi's aircraft merged in. These tests walk the dialogs the way a user would. The integration
itself is not started (`no_setup`), so the only HTTP request a test can see
is the setup dialog's own check of the feeder.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adsb_aircraft_tracker.const import (
    CONF_ADSB_HOST,
    CONF_ADSB_PATH,
    CONF_ADSB_PORT,
    CONF_DATA_SOURCE,
    CONF_DISTANCE_LIMIT,
    CONF_ONLINE_INTERVAL,
    CONF_UPDATE_INTERVAL,
    DATA_SOURCES,
    DEFAULT_ONLINE_INTERVAL,
    DOMAIN,
    ONLINE_MIN_INTERVAL,
    SOURCE_ADSBFI,
    SOURCE_LOCAL,
    SOURCE_LOCAL_FALLBACK,
    SOURCE_MERGED,
)

from .conftest import FEEDER_URL, feeder_json, make_entry

FEEDER_FORM = {CONF_ADSB_HOST: "feeder.test", CONF_ADSB_PORT: 8080}


@pytest.fixture(autouse=True)
def no_setup():
    """Create entries without starting the integration behind them."""
    with patch(
        "custom_components.adsb_aircraft_tracker.async_setup_entry", return_value=True
    ) as setup:
        yield setup


@pytest.fixture
def feeder_probe(aioclient_mock):
    """Answer the setup dialog's check of the feeder."""
    aioclient_mock.get(FEEDER_URL, text=feeder_json())
    return aioclient_mock


async def start(hass, source: str):
    """Open the setup dialog and pick a data source."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DATA_SOURCE: source}
    )


async def finish(hass, result):
    """Leave the summary page with "configure notifications later"."""
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "summary"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"setup_choice": "configure_later"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result


def selector_options(result, key: str) -> list[str]:
    """The choices a form offers in one of its dropdowns."""
    for field, selector in result["data_schema"].schema.items():
        if field == key:
            return list(selector.config["options"])
    raise AssertionError(f"no {key} field in the form")


def default_of(result, key: str):
    """The value a form field is pre-filled with."""
    for field in result["data_schema"].schema:
        if field == key:
            return field.default()
    raise AssertionError(f"no {key} field in the form")


async def open_basic_settings(hass, entry):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"config_area": "basic"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "basic_settings"
    return result


# -- setup ------------------------------------------------------------------
async def test_first_step_offers_the_four_sources(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert selector_options(result, CONF_DATA_SOURCE) == [
        SOURCE_LOCAL, SOURCE_ADSBFI, SOURCE_LOCAL_FALLBACK, SOURCE_MERGED,
    ]
    assert selector_options(result, CONF_DATA_SOURCE) == list(DATA_SOURCES)
    assert default_of(result, CONF_DATA_SOURCE) == SOURCE_LOCAL
    assert result["description_placeholders"]["adsbfi_url"] == "https://adsb.fi"


async def test_local_feeder(hass, feeder_probe):
    result = await start(hass, SOURCE_LOCAL)
    assert result["step_id"] == "local"
    # adsb.fi's own refresh rate is only asked in the merged mode
    assert CONF_ONLINE_INTERVAL not in result["data_schema"].schema

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], FEEDER_FORM
    )
    assert "feeder.test:8080/data/aircraft.json" in (
        result["description_placeholders"]["summary_text"]
    )
    result = await finish(hass, result)

    # The entry as it always was, plus the source
    assert result["title"] == "ADSB Tracker (feeder.test:8080)"
    assert result["data"] == {
        CONF_ADSB_HOST: "feeder.test",
        CONF_ADSB_PORT: 8080,
        CONF_ADSB_PATH: "/data/aircraft.json",
        CONF_UPDATE_INTERVAL: 10,
        CONF_DISTANCE_LIMIT: 0,
        CONF_DATA_SOURCE: SOURCE_LOCAL,
    }
    assert result["result"].unique_id == "feeder.test:8080"


async def test_local_feeder_may_be_polled_every_5_seconds(hass, feeder_probe):
    result = await start(hass, SOURCE_LOCAL)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**FEEDER_FORM, CONF_UPDATE_INTERVAL: 5}
    )
    result = await finish(hass, result)
    assert result["data"][CONF_UPDATE_INTERVAL] == 5


async def test_adsbfi_needs_no_feeder(hass, aioclient_mock):
    result = await start(hass, SOURCE_ADSBFI)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "online"
    fields = [str(field) for field in result["data_schema"].schema]
    assert fields == [CONF_UPDATE_INTERVAL, CONF_DISTANCE_LIMIT]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    summary = result["description_placeholders"]["summary_text"]
    assert "adsb.fi" in summary and "Connection Successful" not in summary
    result = await finish(hass, result)

    assert result["title"] == "ADSB Aircraft Tracker (adsb.fi)"
    assert result["data"] == {
        CONF_UPDATE_INTERVAL: 10,
        CONF_DISTANCE_LIMIT: 0,
        CONF_DATA_SOURCE: SOURCE_ADSBFI,
    }
    assert result["result"].unique_id == "adsbfi"
    # Nothing was asked of anyone: no feeder, and not adsb.fi either
    assert aioclient_mock.call_count == 0


async def test_adsbfi_with_notifications_configured_now(hass, aioclient_mock):
    result = await start(hass, SOURCE_ADSBFI)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"setup_choice": "configure_now"}
    )
    assert result["step_id"] == "notifications"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DATA_SOURCE] == SOURCE_ADSBFI
    assert CONF_ADSB_HOST not in result["data"]
    assert aioclient_mock.call_count == 0


async def test_second_adsbfi_entry_is_refused(hass):
    result = await start(hass, SOURCE_ADSBFI)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await finish(hass, result)

    result = await start(hass, SOURCE_ADSBFI)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "adsbfi_already_configured"


async def test_adsbfi_next_to_a_local_feeder(hass):
    make_entry(hass)
    result = await start(hass, SOURCE_ADSBFI)
    assert result["step_id"] == "online"


async def test_fallback_asks_for_the_feeder_and_checks_it(hass, feeder_probe):
    result = await start(hass, SOURCE_LOCAL_FALLBACK)
    assert result["step_id"] == "local"
    assert CONF_ADSB_HOST in result["data_schema"].schema

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], FEEDER_FORM
    )
    assert feeder_probe.call_count == 1
    assert "adsb.fi" in result["description_placeholders"]["summary_text"]
    result = await finish(hass, result)

    assert result["title"] == "ADSB Tracker (feeder.test:8080)"
    assert result["data"][CONF_ADSB_HOST] == "feeder.test"
    assert result["data"][CONF_ADSB_PATH] == "/data/aircraft.json"
    assert result["data"][CONF_DATA_SOURCE] == SOURCE_LOCAL_FALLBACK
    assert result["result"].unique_id == "feeder.test:8080"


async def test_fallback_with_an_unreachable_feeder(hass, aioclient_mock):
    aioclient_mock.get(FEEDER_URL, status=404)
    result = await start(hass, SOURCE_LOCAL_FALLBACK)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**FEEDER_FORM, CONF_ADSB_PATH: "/data/aircraft.json"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "local"
    assert result["errors"] == {"base": "invalid_host"}
    # The form comes back as it was typed
    assert default_of(result, CONF_ADSB_HOST) == "feeder.test"


@pytest.mark.parametrize("source", [SOURCE_ADSBFI, SOURCE_LOCAL_FALLBACK])
async def test_adsbfi_is_polled_at_most_every_10_seconds(hass, feeder_probe, source):
    result = await start(hass, source)
    step = result["step_id"]
    form = {} if source == SOURCE_ADSBFI else FEEDER_FORM
    assert default_of(result, CONF_UPDATE_INTERVAL) >= ONLINE_MIN_INTERVAL

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**form, CONF_UPDATE_INTERVAL: ONLINE_MIN_INTERVAL - 1}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == step
    assert result["errors"] == {CONF_UPDATE_INTERVAL: "interval_too_fast"}
    # Refused before the feeder was contacted
    assert feeder_probe.call_count == 0

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**form, CONF_UPDATE_INTERVAL: ONLINE_MIN_INTERVAL}
    )
    result = await finish(hass, result)
    assert result["data"][CONF_UPDATE_INTERVAL] == ONLINE_MIN_INTERVAL


async def test_merged_asks_for_the_feeder_and_checks_it(hass, feeder_probe):
    result = await start(hass, SOURCE_MERGED)
    assert result["step_id"] == "local"
    assert CONF_ADSB_HOST in result["data_schema"].schema
    assert default_of(result, CONF_ONLINE_INTERVAL) == DEFAULT_ONLINE_INTERVAL

    # The feeder keeps its 5 second floor: adsb.fi has a clock of its own
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**FEEDER_FORM, CONF_UPDATE_INTERVAL: 5}
    )
    assert feeder_probe.call_count == 1
    summary = result["description_placeholders"]["summary_text"]
    assert "feeder.test:8080" in summary and "merged every 30 seconds" in summary
    result = await finish(hass, result)

    assert result["title"] == "ADSB Tracker (feeder.test:8080)"
    assert result["data"] == {
        CONF_ADSB_HOST: "feeder.test",
        CONF_ADSB_PORT: 8080,
        CONF_ADSB_PATH: "/data/aircraft.json",
        CONF_UPDATE_INTERVAL: 5,
        CONF_ONLINE_INTERVAL: DEFAULT_ONLINE_INTERVAL,
        CONF_DISTANCE_LIMIT: 0,
        CONF_DATA_SOURCE: SOURCE_MERGED,
    }
    assert result["result"].unique_id == "feeder.test:8080"


@pytest.mark.parametrize("seconds", [ONLINE_MIN_INTERVAL - 1, 301])
async def test_merged_adsbfi_refresh_has_limits(hass, feeder_probe, seconds):
    result = await start(hass, SOURCE_MERGED)
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {**FEEDER_FORM, CONF_ONLINE_INTERVAL: seconds}
        )
    assert feeder_probe.call_count == 0

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**FEEDER_FORM, CONF_ONLINE_INTERVAL: ONLINE_MIN_INTERVAL}
    )
    result = await finish(hass, result)
    assert result["data"][CONF_ONLINE_INTERVAL] == ONLINE_MIN_INTERVAL


# -- options ----------------------------------------------------------------
async def test_options_entry_from_before_the_choice_is_local(hass):
    entry = make_entry(hass)
    assert CONF_DATA_SOURCE not in entry.data

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["description_placeholders"]["current_source"] == "feeder.test:8080"
    result = await open_basic_settings(hass, entry)

    assert default_of(result, CONF_DATA_SOURCE) == SOURCE_LOCAL
    assert selector_options(result, CONF_DATA_SOURCE) == [
        SOURCE_LOCAL, SOURCE_ADSBFI, SOURCE_LOCAL_FALLBACK, SOURCE_MERGED,
    ]
    assert selector_options(result, CONF_DATA_SOURCE) == list(DATA_SOURCES)


async def test_options_turn_the_fallback_on(hass):
    entry = make_entry(hass)
    result = await open_basic_settings(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DATA_SOURCE: SOURCE_LOCAL_FALLBACK}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_DATA_SOURCE] == SOURCE_LOCAL_FALLBACK
    # The feeder is still there, and so are the other options
    assert entry.data[CONF_ADSB_HOST] == "feeder.test"
    assert entry.options["aircraft_photos"] is False

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["description_placeholders"]["current_source"] == (
        "feeder.test:8080, adsb.fi as fallback"
    )
    result = await open_basic_settings(hass, entry)
    assert default_of(result, CONF_DATA_SOURCE) == SOURCE_LOCAL_FALLBACK


async def test_options_switch_to_merged(hass):
    entry = make_entry(hass, **{CONF_UPDATE_INTERVAL: 5})
    result = await open_basic_settings(hass, entry)
    # On the form whatever the mode, as the mode is chosen on the same form
    assert default_of(result, CONF_ONLINE_INTERVAL) == DEFAULT_ONLINE_INTERVAL

    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_DATA_SOURCE: SOURCE_MERGED, CONF_ONLINE_INTERVAL: ONLINE_MIN_INTERVAL - 1},
        )

    # The feeder's 5 seconds stay: no interval_too_fast in the merged mode
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_DATA_SOURCE: SOURCE_MERGED, CONF_ONLINE_INTERVAL: 60},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_DATA_SOURCE] == SOURCE_MERGED
    assert entry.options[CONF_ONLINE_INTERVAL] == 60
    assert entry.options[CONF_UPDATE_INTERVAL] == 5
    assert CONF_ONLINE_INTERVAL not in entry.data

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["description_placeholders"]["current_source"] == (
        "feeder.test:8080 + adsb.fi (merged)"
    )
    result = await open_basic_settings(hass, entry)
    assert default_of(result, CONF_DATA_SOURCE) == SOURCE_MERGED
    assert default_of(result, CONF_ONLINE_INTERVAL) == 60


async def test_options_adsbfi_only_keeps_the_feeder_address(hass):
    entry = make_entry(hass)
    result = await open_basic_settings(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DATA_SOURCE: SOURCE_ADSBFI}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_DATA_SOURCE] == SOURCE_ADSBFI
    assert entry.data[CONF_ADSB_HOST] == "feeder.test"

    # ...so the local modes are still on offer
    result = await open_basic_settings(hass, entry)
    assert SOURCE_LOCAL in selector_options(result, CONF_DATA_SOURCE)


async def test_options_interval_rule(hass):
    entry = make_entry(hass)

    # A local feeder may still be polled every 5 seconds
    result = await open_basic_settings(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DATA_SOURCE: SOURCE_LOCAL, CONF_UPDATE_INTERVAL: 5}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_UPDATE_INTERVAL] == 5

    # Turning the fallback on with those 5 seconds still set is refused
    result = await open_basic_settings(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DATA_SOURCE: SOURCE_LOCAL_FALLBACK}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "basic_settings"
    assert result["errors"] == {CONF_UPDATE_INTERVAL: "interval_too_fast"}
    assert default_of(result, CONF_DATA_SOURCE) == SOURCE_LOCAL_FALLBACK
    assert CONF_DATA_SOURCE not in entry.options or (
        entry.options[CONF_DATA_SOURCE] == SOURCE_LOCAL
    )

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_DATA_SOURCE: SOURCE_LOCAL_FALLBACK, CONF_UPDATE_INTERVAL: 10},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_DATA_SOURCE] == SOURCE_LOCAL_FALLBACK
    assert entry.options[CONF_UPDATE_INTERVAL] == 10


async def test_options_entry_without_a_feeder_stays_on_adsbfi(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="ADSB Aircraft Tracker (adsb.fi)",
        unique_id="adsbfi",
        data={
            CONF_DATA_SOURCE: SOURCE_ADSBFI,
            CONF_UPDATE_INTERVAL: 10,
            CONF_DISTANCE_LIMIT: 0,
        },
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["description_placeholders"]["current_source"] == "adsb.fi"
    result = await open_basic_settings(hass, entry)
    assert selector_options(result, CONF_DATA_SOURCE) == [SOURCE_ADSBFI]
    # No feeder to merge with, so no second refresh rate either
    assert CONF_ONLINE_INTERVAL not in result["data_schema"].schema

    # A local mode sent anyway is not accepted
    for source in (SOURCE_LOCAL, SOURCE_MERGED):
        with pytest.raises(InvalidData):
            await hass.config_entries.options.async_configure(
                result["flow_id"], {CONF_DATA_SOURCE: source}
            )

    result = await open_basic_settings(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DATA_SOURCE: SOURCE_ADSBFI, CONF_UPDATE_INTERVAL: 5}
    )
    assert result["errors"] == {CONF_UPDATE_INTERVAL: "interval_too_fast"}
