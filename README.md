# ADSB Aircraft Tracker for Home Assistant

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)
[![Active installs][installs-shield]][installs]

A comprehensive Home Assistant integration for tracking aircraft using ADSB data from dump1090/tar1090 feeders, or from [adsb.fi](https://adsb.fi) if you have no receiver, with built-in dashboard cards, voice queries and military aircraft alerts.

![ADSB Aircraft Tracker dashboard cards: closest aircraft with its photo and route, receiver stats (tracked, closest, military), the nearest-aircraft list with thumbnails, routes and operators, the military all-clear, and the logbook card](https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/dashboard-cards.png)

## Features

- 📊 **Six built-in dashboard cards**, in the **Add card** picker with a live preview and a visual editor: nearest aircraft, closest aircraft detail, military alert, receiver stats, logbook and radar. They find your tracker's entities by themselves and work with multiple feeders.
- 🛩️ **Aircraft tracking** within a configurable distance of your Home Assistant home location: tail number, flight, altitude, speed, type, operator and flight route, in aeronautical, imperial or metric units. Registration and type are filled in from the tar1090-db database when the feeder doesn't send them.
- 📡 **Any readsb-style `aircraft.json` source** (tar1090, readsb, dump1090-fa/SkyAware, or bridges from other receivers), with the data path auto-detected, or [adsb.fi](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md#using-adsbfi) with no receiver at all.
- 🖼️ **Aircraft photos** from [planespotters.net](https://www.planespotters.net) on the cards and in notifications, cached a day and credited.
- 📱 **Notifications** to one phone, several, or a notify group: military, low, overhead, emergency squawk (7700/7600/7500) and watched aircraft (your own tail numbers, hex codes, callsigns, types and operators), with your own wording, quiet hours, a Snooze button and an event for every alert.
- 🚓 **Notable aircraft** (optional): police, air ambulance, government, firefighting and coast guard aircraft, recognised by ICAO hex code from [plane-alert-db](https://github.com/sdr-enthusiasts/plane-alert-db), with an alert per group.
- 📒 **Logbook** (optional): a local history of unique aircraft per day, types seen and your records.
- 🗣️ **Voice / Assist**: 7 intents with 77 sentence variations and TTS-friendly answers, also exposed as LLM tools for AI conversation agents (Home Assistant 2026.8+).
- 🔧 **Runtime configuration** (no restart required) and services for testing and manual control.

## Requirements

- **Home Assistant** 2023.7 or newer (service response support)
- **ADSB Feeder** (dump1090/tar1090) running on your network, or no receiver at all with [adsb.fi](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md#using-adsbfi) as the data source
- **Mobile App** (optional, for notifications)

## Installation

### Via HACS (Recommended)

1. Open HACS in Home Assistant
2. Click on "Integrations"
3. Click the three dots in the top right corner
4. Select "Custom repositories"
5. Add this repository URL: `https://github.com/hook-365/adsb-aircraft-tracker`
6. Select "Integration" as the category
7. Click "Add"
8. Find "ADSB Aircraft Tracker" in the integration list and install
9. Restart Home Assistant
10. Go to Settings → Devices & Services → Add Integration
11. Search for "ADSB Aircraft Tracker" and follow the setup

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

The integration ships six dashboard cards. There's nothing to install: they load automatically with the integration. Edit a dashboard → **Add card** → **By card** tab → search **ADSB**. The picker previews each card with your live traffic, photos included; pick one and it's done.

![Home Assistant's Add card picker showing four ADSB cards with live previews: the aircraft tracker, closest aircraft, military alert and stats](https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/card-picker.png)

| Card | Shows |
|------|-------|
| **ADSB Aircraft Tracker** (`custom:adsb-aircraft-tracker-card`) | The nearest 1–5 aircraft: callsign, tail, route, distance, altitude, speed and operator, with a military flag and an icon next to military and [notable](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/notifications.md#notable-aircraft) aircraft. Military and notable aircraft are listed first, even when other aircraft are closer |
| **ADSB Closest Aircraft** (`custom:adsb-closest-aircraft-card`) | The closest aircraft in detail: photo, type, operator, route with city names, distance, altitude with climb/descent, speed, heading, emergency squawks, and the aircraft's category when it has one |
| **ADSB Military Alert** (`custom:adsb-military-card`) | A green "all clear", or a red alert listing each military aircraft detected |
| **ADSB Stats** (`custom:adsb-stats-card`) | Tracked aircraft, closest distance and military count; notable aircraft count when that option is on. A database tile appears only if the military or notable database failed to load |
| **ADSB Logbook** (`custom:adsb-logbook-card`) | With the [logbook](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/logbook.md) on: unique aircraft today with a bar per hour, yesterday, the last seven days and your busiest day, the most common types today, the newest types (today's marked **new**), and the furthest and lowest-overhead records |
| **ADSB Radar** (`custom:adsb-radar-card`) | Aircraft around your home by bearing and distance, north up: range rings in your distance unit out to 150 miles at most, a short trail behind each aircraft, callsign and altitude for the nearest, and the airports and runways in range. Tap an aircraft for its details. No map tiles and no outside requests |

Every card finds your tracker's entities by itself, so they work whatever your entity IDs are. If you have more than one feeder, pick which tracker in the card editor. Tap any card or row for details.

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/radar-card.png" alt="ADSB Radar card: aircraft around home as arrows with trails on range rings out to 50 miles, callsigns and altitudes on the nearest, nearby airports and runways, and the selected aircraft's details below" width="420">

*The radar card, drawn from sample traffic around Seattle.*

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/logbook-card.png" alt="ADSB Logbook card: unique aircraft today with a bar per hour, yesterday, seven days and busiest day, the most common and newest types, and the records" width="420">

*The logbook card, with the [logbook](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/logbook.md) turned on.*

See [Dashboard Cards](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/cards.md) for each card's YAML options, the radar card and [photos on the cards](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/cards.md#photos-on-the-cards).

## Documentation

| Page | What is in it |
|------|---------------|
| [Configuration](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md) | Initial setup, the data sources (adsb.fi, fallback and merged mode), units, Flightradar24 receivers and the advanced options |
| [Dashboard Cards](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/cards.md) | The six built-in cards, their YAML options, the radar card and photos on the cards |
| [Notifications](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/notifications.md) | Military, low, overhead, emergency, watched and notable aircraft alerts, quiet hours and snooze, alert events, your own wording |
| [Logbook](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/logbook.md) | The local history of what your receiver has seen: export, clear and the new type alert |
| [Voice / Assist Support](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/voice.md) | Setup, the seven intents with example phrases, TTS-friendly output |
| [Entities and Services](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/entities.md) | Every sensor and its attributes, and the services |
| [Examples](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/examples.md) | Automations, and dashboards built from Mushroom and standard Home Assistant cards |
| [Troubleshooting](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/troubleshooting.md) | No aircraft data, notifications not working, database issues |

## What's new

**1.16.0**

- **No receiver needed.** A new **Data source** setting takes the aircraft around your home from [adsb.fi](https://adsb.fi) instead of a feeder on your network, uses adsb.fi only while your feeder is down, or merges the two. See [Using adsb.fi](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/docs/configuration.md#using-adsbfi).
- **Radar card.** A sixth dashboard card: the aircraft around your home by bearing and distance, with range rings, trails, and the airports and runways in range.
- **Operator in the nearest-aircraft list**; `operator: false` on the card hides it.
- **Military, emergency squawk and low aircraft alerts are once per visit**: the same aircraft does not alert again until it has been gone for 5 minutes.

Every release lists its changes in [CHANGELOG.md](https://github.com/hook-365/adsb-aircraft-tracker/blob/main/CHANGELOG.md), newest first.
The same notes appear on the [GitHub release][releases] and in HACS when it
offers you the update, so you can see what changed before you install it.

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

[commits-shield]: https://img.shields.io/github/commit-activity/y/hook-365/adsb-aircraft-tracker.svg?style=for-the-badge
[commits]: https://github.com/hook-365/adsb-aircraft-tracker/commits/main
[installs-shield]: https://img.shields.io/badge/dynamic/json?style=for-the-badge&label=active%20installs&color=41BDF5&url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json&query=%24.adsb_aircraft_tracker.total
[installs]: https://analytics.home-assistant.io/custom_integrations.json
[license-shield]: https://img.shields.io/github/license/hook-365/adsb-aircraft-tracker.svg?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/hook-365/adsb-aircraft-tracker.svg?style=for-the-badge
[releases]: https://github.com/hook-365/adsb-aircraft-tracker/releases
