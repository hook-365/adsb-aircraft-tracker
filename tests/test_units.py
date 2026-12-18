"""The Units option: presets and conversions (no Home Assistant needed)."""
import pytest

from custom_components.adsb_aircraft_tracker import units


@pytest.mark.parametrize(
    ("preset", "ha_is_metric", "distance", "altitude", "speed"),
    [
        ("auto", False, "mi", "ft", "kts"),
        ("auto", True, "km", "ft", "kts"),
        ("aeronautical", True, "nm", "ft", "kts"),
        ("imperial", True, "mi", "ft", "mph"),
        ("metric", False, "km", "m", "km/h"),
        # Anything unknown behaves like "auto"
        ("bogus", True, "km", "ft", "kts"),
        (None, False, "mi", "ft", "kts"),
    ],
)
def test_resolve(preset, ha_is_metric, distance, altitude, speed):
    system = units.resolve(preset, ha_is_metric)
    assert system.distance_label == distance
    assert system.altitude_label == altitude
    assert system.speed_label == speed


def test_formatting():
    assert units.METRIC.format_distance(10) == "16.1 km"
    assert units.IMPERIAL.format_distance(10) == "10.0 mi"
    assert units.AERONAUTICAL.format_distance(11.5078) == "10.0 nm"
    assert units.METRIC.format_altitude(10000) == "3,048 m"
    assert units.IMPERIAL.format_altitude(3000) == "3,000 ft"
    assert units.METRIC.format_speed(100) == "185 km/h"
    assert units.IMPERIAL.format_speed(100) == "115 mph"


def test_missing_distance_is_unknown():
    assert units.METRIC.format_distance(None) == "Unknown"
    assert units.METRIC.format_distance(0) == "Unknown"


@pytest.mark.parametrize("system", [units.AERONAUTICAL, units.IMPERIAL, units.METRIC])
def test_options_fields_round_trip(system):
    """A threshold shown in the user's unit and saved again is unchanged."""
    shown = system.distance_to_display(2.0)
    assert system.distance_from_display(shown) == pytest.approx(2.0, abs=0.05)
    shown = system.altitude_to_display(3000)
    assert system.altitude_from_display(shown) == pytest.approx(3000, abs=2)
