# ADSB Aircraft Tracker for Home Assistant

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)
[![Active installs][installs-shield]][installs]
[![Tests][tests-shield]][tests]
[![Downloads][downloads-shield]][releases]

Track the aircraft around your home in Home Assistant, from your own dump1090/tar1090 feeder or from [adsb.fi](https://adsb.fi) if you have no receiver. Built-in dashboard cards, alerts for the aircraft you care about, and voice queries.

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/dashboard-cards.png" alt="The seven ADSB cards in Home Assistant's Add card picker, each with a live preview: aircraft tracker, closest aircraft with its photo and route, logbook, logbook browser, military alert, radar and stats. Two more tiles show the receiver sensors as a panel with message rate and max range graphs, and the details that open when you tap an aircraft: photo, operator, route, live figures and logbook history" width="720">

## What's new

**1.17.0**

- **Aircraft details.** Tap an aircraft on any card for its photo, operator and owner, route, live figures and the days you have seen it. See [Aircraft details](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/cards.md#aircraft-details).
- **Logbook Browser card.** Search everything the logbook holds by callsign, tail, hex or type.
- **Receiver health sensors.** Message rate, signal, noise, strong signals, gain, dropped samples and max range from your feeder's `stats.json`, read once a minute, ready to graph. Nothing to set up. See [Receiver sensors](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/entities.md#receiver-sensors).
- **Receiver line on the stats card**: message rate, signal, noise, strong signals and gain.
- **The settings show whether receiver stats were found**, with the other feeder paths.
- **Tapping an aircraft opens its details, not the sensor.** Set `tap: more-info` on a card to keep the old behaviour.

**1.16.2**

- **Operator is the airline, not the bank.** A flight whose callsign names an airline shows that airline (`UAL348` → United) instead of the registered owner, which moves to a new `owner` attribute.

**1.16.1**

- **UAT (978 MHz) aircraft.** A feeder's separate 978 MHz list (PiAware with dump978-fa, tar1090 with `ENABLE_978`) is found automatically and added to yours, and counted on the stats card and in the logbook. See [UAT receivers](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md#uat-978-mhz-receivers).
- **The settings show which feeder paths work**, each with a ✅ or ❌.
- **Year built** on the closest-aircraft card.

**1.16.0**

- **No receiver needed.** A new **Data source** setting takes the aircraft around your home from [adsb.fi](https://adsb.fi) instead of a feeder on your network, uses adsb.fi only while your feeder is down, or merges the two. See [Using adsb.fi](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md#using-adsbfi).
- **Radar card.** A sixth dashboard card: the aircraft around your home by bearing and distance, with range rings, trails, and the airports and runways in range.
- **Operator in the nearest-aircraft list**; `operator: false` on the card hides it.
- **Military, emergency squawk and low aircraft alerts are once per visit**: the same aircraft does not alert again until it has been gone for 5 minutes.

Every release lists its changes in [CHANGELOG.md](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/CHANGELOG.md), newest first.
The same notes appear on the [GitHub release][releases] and in the Marketplace when it
offers you the update, so you can see what changed before you install it.

## Features

- Seven built-in [dashboard cards](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/cards.md)
- Aircraft tracking around your home, with routes and photos
- Tap any aircraft for its details and your history with it
- Works with any tar1090 / readsb / dump1090 feeder, or [adsb.fi](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md#using-adsbfi) with no receiver
- [Notifications](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/notifications.md) for military, low, overhead, emergency and watched aircraft
- Notable aircraft: police, air ambulance, government and more
- [Logbook](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/logbook.md) of the aircraft and types you've seen
- [Receiver health sensors](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/entities.md#receiver-sensors): message rate, signal, noise and gain
- [Voice / Assist](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/voice.md) support
- Configured in the UI, no restart needed

## Requirements

- **Home Assistant** 2023.7 or newer (service response support)
- **ADSB Feeder** (dump1090/tar1090) running on your network, or no receiver at all with [adsb.fi](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md#using-adsbfi) as the data source
- **Mobile App** (optional, for notifications)

## Installation

### From the Marketplace (recommended)

1. Open this repository in the **Marketplace** in Home Assistant and install it:

   [![Open this repository in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=hook-365&repository=adsb-aircraft-tracker&category=integration)

   Or open the Marketplace yourself and search for **ADSB Aircraft Tracker**.
2. Restart Home Assistant
3. Add the integration and follow the setup:

   [![Add the integration to Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=adsb_aircraft_tracker)

   Or go to Settings → Devices & Services → Add Integration and search for "ADSB Aircraft Tracker".

### Manual Installation

1. Download the latest release from [GitHub][releases]
2. Extract the files to your `custom_components/adsb_aircraft_tracker/` directory
3. Restart Home Assistant
4. Go to Settings → Devices & Services → Add Integration
5. Search for "ADSB Aircraft Tracker"

## Quick start

After installing, add the integration (**Settings → Devices & Services → Add Integration → ADSB Aircraft Tracker**). Setup first asks for the **Data source**:

- **Local feeder** (default): your own dump1090, tar1090 or compatible feeder on your network.
- **adsb.fi**: no receiver needed. The aircraft around your Home Assistant home location come from [adsb.fi](https://adsb.fi).
- **Local feeder, adsb.fi as fallback**: your feeder is used; adsb.fi takes over after three failed polls in a row, until the feeder answers again.
- **Local feeder + adsb.fi (merged)**: your feeder is polled as usual, and adsb.fi adds the aircraft beyond your receiver's reach.

With a local feeder, enter the **ADSB Host** (e.g. `192.168.1.100`) and **ADSB Port** (default `8085`); leave **Data Path** blank to auto-detect. Then set the **Update Interval** (default `10` seconds) and the **Distance Limit** (`0` = unlimited).

Everything else (alerts, units, notable aircraft, the logbook, photos) is under **CONFIGURE** on the integration. See [Configuration](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md) for every setting and for [how adsb.fi is used](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md#using-adsbfi).

## Dashboard cards

Seven cards load with the integration; there is nothing to install. Edit a dashboard → **Add card** → **By card** tab → search **ADSB**.

- **ADSB Aircraft Tracker**: the nearest 1–5 aircraft with callsign, route, distance, altitude and operator
- **ADSB Closest Aircraft**: the closest aircraft in detail, with its photo and route
- **ADSB Military Alert**: all clear, or a list of the military aircraft detected
- **ADSB Stats**: tracked aircraft, closest distance and military count, and your receiver's message rate and signal
- **ADSB Radar**: aircraft around your home by bearing and distance, with range rings, trails and nearby airports
- **ADSB Logbook**: today's count, common and new types, and your records (needs the [logbook](#logbook) turned on)
- **ADSB Logbook Browser**: search the logbook by callsign, tail, hex or type (needs the [logbook](#logbook) turned on)

Tap an aircraft on any card for its details: photo, operator, route, live figures and the days you have seen it.

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/aircraft-details.png" alt="Aircraft details dialog for a Delta Airbus A320: photo, operator and owner, route, distance, altitude, speed, heading and squawk, and the days it was logged" width="300">

The cards find your tracker's entities by themselves. See [Dashboard Cards](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/cards.md) for options and YAML.

## Logbook

The logbook is off by default. Turn it on under **CONFIGURE → Logbook** to keep a local history of the aircraft your receiver has seen: unique aircraft per day, types seen for the first time, and your records. The ADSB Logbook and Logbook Browser cards and the logbook sensors only work while it is on. See [Logbook](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/logbook.md).

## Documentation

| Page | What is in it |
|------|---------------|
| [Configuration](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md) | Initial setup, the data sources (adsb.fi, fallback and merged mode), UAT, receiver stats, units, Flightradar24 receivers and the advanced options |
| [Dashboard Cards](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/cards.md) | The seven built-in cards, their YAML options, the radar card, the logbook browser, photos on the cards and a receiver panel |
| [Notifications](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/notifications.md) | Military, low, overhead, emergency, watched and notable aircraft alerts, quiet hours and snooze, alert events, your own wording |
| [Logbook](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/logbook.md) | The local history of what your receiver has seen: export, clear and the new type alert |
| [Voice / Assist Support](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/voice.md) | Setup, the seven intents with example phrases, TTS-friendly output |
| [Entities and Services](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/entities.md) | Every sensor and its attributes, and the services |
| [Examples](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/examples.md) | Automations, and dashboards built from Mushroom and standard Home Assistant cards |
| [Troubleshooting](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/troubleshooting.md) | No aircraft data, notifications not working, database issues |

## Troubleshooting

No aircraft data, notifications not arriving or a database that won't load: see [Troubleshooting](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/troubleshooting.md).

## Credits

This integration uses the following open-source databases and APIs:

- **[tar1090-db](https://github.com/wiedehopf/tar1090-db)** by wiedehopf - the aircraft database tar1090 uses, rebuilt daily: registration, type, year and owner for 600,000+ aircraft, and the military flag on 23,000+ of them
- **[plane-alert-db](https://github.com/sdr-enthusiasts/plane-alert-db)** by sdr-enthusiasts and its contributors - the police, air ambulance, government, firefighting and coast guard aircraft behind the optional notable-aircraft groups. Made available under the [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/); the integration downloads it to your Home Assistant at runtime and does not redistribute it
- **ICAO Aircraft Types Database** - Comprehensive aircraft type information for 85,000+ aircraft models
- **[adsb.im](https://adsb.im)** - Flight route API for origin/destination airport lookups
- **[adsb.fi](https://adsb.fi)** - the aircraft list when adsb.fi is your data source, alone, as fallback or merged with your feeder, and the callsign, operator and type lookup behind voice answers when your feeder lacks them. Their [open data](https://github.com/adsbfi/opendata) is for personal, non-commercial use; wherever it is shown, the sensors and cards say **Data from adsb.fi** with a link to their home page
- **[airplanes.live](https://airplanes.live)** - second source for that lookup
- **[planespotters.net](https://www.planespotters.net)** - aircraft photos, each credited to its photographer with a link to the photo page
- **[OurAirports](https://ourairports.com/data/)** - the airports and runways on the radar card (public domain)

The logbook (unique aircraft per day, types seen, records) was proposed and written by [@the-cyberspace](https://github.com/the-cyberspace) ([#14](https://github.com/hook-365/adsb-aircraft-tracker/issues/14)), along with the fix for automatic units on metric systems.

Voice/Assist support was inspired by [@nwithan8](https://github.com/nwithan8)'s [tutorial and concept](https://github.com/hook-365/adsb-aircraft-tracker/issues/1).

Special thanks to the ADSB community for maintaining these valuable resources.

## Contributing

Contributions are welcome! Please check the [contribution guidelines](CONTRIBUTING.md).

## License

This project is under the [MIT License](LICENSE).

---

[tests-shield]: https://img.shields.io/github/actions/workflow/status/hook-365/adsb-aircraft-tracker/tests.yml?branch=main&label=tests&style=for-the-badge
[tests]: https://github.com/hook-365/adsb-aircraft-tracker/actions/workflows/tests.yml
[downloads-shield]: https://img.shields.io/github/downloads/hook-365/adsb-aircraft-tracker/total.svg?style=for-the-badge
[commits-shield]: https://img.shields.io/github/commit-activity/y/hook-365/adsb-aircraft-tracker.svg?style=for-the-badge
[commits]: https://github.com/hook-365/adsb-aircraft-tracker/commits/main
[installs-shield]: https://img.shields.io/badge/dynamic/json?style=for-the-badge&label=active%20installs&color=41BDF5&url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json&query=%24.adsb_aircraft_tracker.total
[installs]: https://analytics.home-assistant.io/custom_integrations.json
[license-shield]: https://img.shields.io/github/license/hook-365/adsb-aircraft-tracker.svg?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/hook-365/adsb-aircraft-tracker.svg?style=for-the-badge
[releases]: https://github.com/hook-365/adsb-aircraft-tracker/releases
