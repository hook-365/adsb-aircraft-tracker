# Dashboard Cards

[← Back to the README](../README.md) · [All documentation](README.md)

The integration ships seven dashboard cards. There's nothing to install: they load automatically with the integration. Edit a dashboard → **Add card** → **By card** tab → search **ADSB**. The picker previews each card with your live traffic, photos included; pick one and it's done.

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/dashboard-cards.png" alt="The seven ADSB cards in Home Assistant's Add card picker with live previews, plus two tiles that are not cards: a receiver panel built from the receiver sensors, and the details that open when you tap an aircraft" width="720">

| Card | Shows |
|------|-------|
| **ADSB Aircraft Tracker** (`custom:adsb-aircraft-tracker-card`) | The nearest 1–5 aircraft: callsign, tail, route, distance, altitude, speed and operator, with a military flag and an icon next to military and [notable](notifications.md#notable-aircraft) aircraft. Military and notable aircraft are listed first, even when other aircraft are closer |
| **ADSB Closest Aircraft** (`custom:adsb-closest-aircraft-card`) | The closest aircraft in detail: photo, type, operator, route with city names, distance, altitude with climb/descent, speed, heading, emergency squawks, and the aircraft's category when it has one |
| **ADSB Military Alert** (`custom:adsb-military-card`) | A green "all clear", or a red alert listing each military aircraft detected |
| **ADSB Stats** (`custom:adsb-stats-card`) | Tracked aircraft, closest distance and military count; notable aircraft count when that option is on. A **UAT** tile when a [UAT list](configuration.md#uat-978-mhz-receivers) is read. A **Receiver** line with message rate, signal, noise, strong signals and gain when the feeder reports [receiver stats](entities.md#receiver-sensors). A database tile appears only if the military or notable database failed to load |
| **ADSB Logbook** (`custom:adsb-logbook-card`) | With the [logbook](logbook.md) on: unique aircraft today with a bar per hour, yesterday, the last seven days and your busiest day, the most common types today, the newest types (today's marked **new**), and the furthest and lowest-overhead records |
| **ADSB Logbook Browser** (`custom:adsb-logbook-browser-card`) | With the [logbook](logbook.md) on: search everything it holds by callsign, tail number, hex or type, for one day or all of them, newest first. Tap an aircraft for its details and the days it was seen |
| **ADSB Radar** (`custom:adsb-radar-card`) | Aircraft around your home by bearing and distance, north up: range rings in your distance unit out to 150 miles at most, a short trail behind each aircraft, callsign and altitude for the nearest, and the airports and runways in range. Tap an aircraft for its details. No map tiles and no outside requests |

Every card finds your tracker's entities by itself, so they work whatever your entity IDs are. If you have more than one feeder, pick which tracker in the card editor. Tap an aircraft for its [details](#aircraft-details); tap anything else (a stats tile, a logbook record) for the sensor behind it.

```yaml
type: custom:adsb-aircraft-tracker-card   # or any of the card types above
title: Aircraft   # optional
count: 5          # optional, nearest-aircraft card only (1-5)
notable_first: true # optional, nearest-aircraft card only; false = strictly nearest first
operator: true    # optional, nearest-aircraft card only; false hides the operator line
photos: thumbnail # optional, see below
tap: details      # optional, cards that list aircraft; more-info opens the sensor instead
device_id: ...    # optional; the editor fills this in when you pick a tracker
```

## Aircraft details

Tap an aircraft on the nearest, closest, military or radar card, or in the
Logbook Browser, and a dialog shows that aircraft in full:

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/aircraft-details.png" alt="Aircraft details dialog for a Delta Airbus A320: its photo, callsign, tail number and hex, operator and registered owner, route from Washington to Minneapolis, distance, altitude, speed, heading and squawk, and the three days it was logged" width="340">

- its photo, callsign, tail number, hex, type and year built
- the operator, the registered owner when that is someone else, and its
  military or notable category
- while it is in range: the route, distance and direction, altitude and
  whether it is climbing or descending, speed, heading and squawk
- with the [logbook](logbook.md) on: on how many days you have seen it, since
  when, how close and how low it has come, and its last ten days with the
  callsign it used
- **Open on the map**, which follows your [external URL](configuration.md#advanced-options)

An aircraft opened from the Logbook Browser that is not in range has no
route or position; it shows what the aircraft database and the logbook know,
and its photo is looked up when the dialog opens.

Before 1.17 a tap opened the sensor's attribute list. To keep that on a card,
set `tap: more-info`; the dialog also has a **Sensor attributes** link.

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/logbook-card.png" alt="ADSB Logbook card: unique aircraft today with a bar per hour, yesterday, seven days and busiest day, the most common and newest types, and the records" width="420">

The logbook card has its own options:

```yaml
type: custom:adsb-logbook-card
title: Logbook    # optional
top_types: 5      # optional, most common types today to list (0-5, 0 hides them)
latest_types: 5   # optional, newest types to list (0-10, 0 hides them)
records: true     # optional, false hides the records
```

## Logbook browser

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/logbook-browser-card.png" alt="ADSB Logbook Browser card: a search box and a day field, filters for all, military and notable, and UAT, and a page of today's sightings with how close and how low each aircraft came and when it was heard" width="420">

The logbook card is the summary; the browser is for looking things up. It
reads the logbook's own file, so it reaches back as far as your retention
setting, and it includes the aircraft overhead right now.

- **Search** looks for your text anywhere in the callsign, tail number, hex
  code and type code: `ual`, `N57`, `C17`, `ae0`.
- **The day field** limits the list to one day. Empty, every day is searched.
- **Military & notable** keeps only aircraft the integration put in a
  category; **UAT** only those heard on 978 MHz.
- **Tap an aircraft** for its [details](#aircraft-details) and the days it was seen.
- **‹ Newer** and **Older ›** page through the list.

Each line is one aircraft on one day: its callsign, tail and type, how close
and how low it came, on how many days you have logged it, and when it was
first and last heard that day.

```yaml
type: custom:adsb-logbook-browser-card
title: Logbook Browser   # optional
page_size: 10            # optional, sightings per page (5-50)
```

The logbook keeps one line per aircraft per day, so this is not a flight
log: two visits on the same day are one line, with the day's last callsign,
and there are no tracks. Operator and route are not kept, so they cannot be
searched.

## Radar

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/radar-card.png" alt="ADSB Radar card: aircraft around home as arrows with trails on range rings out to 50 miles, callsigns and altitudes on the nearest, nearby airports and runways, and the selected aircraft's details below" width="420">

*Example traffic around Seattle, drawn by the card from sample data.*

The radar card has its own options:

```yaml
type: custom:adsb-radar-card
title: Radar      # optional
range: 50         # optional, in your distance unit; leave out for your distance limit, or far enough for the furthest aircraft
labels: 6         # optional, nearest aircraft to label with callsign and altitude (0-20)
trails: true      # optional, false hides the trails
airports: true    # optional, false hides the airports and runways
photos: thumbnail # optional, photo in the details of the aircraft you tap; none hides it
```

The range never goes beyond 150 miles (240 km, 130 nm), whatever `range` or your distance limit say; aircraft further out are counted in the corner ("+3 beyond 150 mi"). Tap the range, top right, to zoom: near, mid and the most (15, 50 and 150 mi; 25, 80 and 240 km; 15, 50 and 130 nm), then back to the automatic range. The zoom is not saved. The trails are kept in the browser only, from the moment the card is opened. With [adsb.fi merged in](configuration.md#using-adsbfi), aircraft only adsb.fi sees are drawn hollow. Airport and runway outlines are from [OurAirports](https://ourairports.com/data/), which is in the public domain. They ship with the integration (`frontend/airports.json`, rebuilt with `scripts/update-airports.sh`); nothing is asked of OurAirports while it runs.

## Receiver panel

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/receiver-panel.png" alt="A receiver panel built from standard Home Assistant cards: message rate, network message rate and max range, with a graph of the message rate over the last hour" width="420">

*From a feeder with no radio of its own, so there is no signal, noise or gain.*

<img src="https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/stats-card.png" alt="ADSB Stats card: tracked aircraft, closest distance and military count, with a Receiver line showing the message rate, signal, noise, strong signals and gain" width="340">

The stats card's **Receiver** line is the summary: message rate, signal,
noise, strong signals and gain, whichever your feeder reports. It needs no
option, and it is not shown when the feeder reports none of them. Strong
signals turn red above 5%, and so does a count of dropped samples.

For the detail and the history, the [receiver sensors](entities.md#receiver-sensors)
work in Home Assistant's own cards. This is a whole receiver panel: the
figures, then graphs of the last day. Leave out the sensors your feeder does
not have (one with no radio of its own has only the message rates and range).

```yaml
type: vertical-stack
cards:
  - type: entities
    title: Receiver
    entities:
      - entity: sensor.adsb_receiver_message_rate
        name: Message rate
      - entity: sensor.adsb_receiver_signal
        name: Signal
      - entity: sensor.adsb_receiver_noise
        name: Noise
      - entity: sensor.adsb_receiver_strong_signals
        name: Strong signals
      - entity: sensor.adsb_receiver_gain
        name: Gain
      - entity: sensor.adsb_receiver_max_range
        name: Max range (last minute)
  - type: history-graph
    title: Message rate
    hours_to_show: 24
    entities:
      - entity: sensor.adsb_receiver_local_message_rate
        name: Radio
      - entity: sensor.adsb_receiver_remote_message_rate
        name: Network
  - type: history-graph
    title: Signal and noise
    hours_to_show: 24
    entities:
      - entity: sensor.adsb_receiver_signal
        name: Signal
      - entity: sensor.adsb_receiver_peak_signal
        name: Peak
      - entity: sensor.adsb_receiver_noise
        name: Noise
```

A gauge is a quick read on the gain: green while few messages are too loud,
red when the tuner is being overdriven.

```yaml
type: gauge
entity: sensor.adsb_receiver_strong_signals
name: Strong signals
min: 0
max: 20
severity:
  green: 0
  yellow: 3
  red: 5
```

## Photos on the cards

![Closest-aircraft card with a photo banner, nearest-aircraft list with thumbnails, and the same cards with photos off](https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/images/card-photos.png)

With **Aircraft photos** on (the default, see [Configuration](configuration.md#advanced-options)), each card can
show the airframe's photo from [planespotters.net](https://www.planespotters.net).
Pick the style in the card editor or with `photos:`:

| Card | `photos` values | Default |
|------|-----------------|---------|
| ADSB Closest Aircraft | `banner` (large photo above the details, with credit), `thumbnail` (small photo next to the callsign), `none` | `banner` |
| ADSB Aircraft Tracker | `thumbnail` (small photo per row), `none` | `thumbnail` |
| ADSB Military Alert | `thumbnail` (small photo per row), `none` | `thumbnail` |

Aircraft without a photo (most GA traffic) fall back to the airplane icon,
so mixed lists stay aligned. Every photo credits the photographer and
links to its planespotters.net page.

To add one from the UI: edit a dashboard → **Add card** → **By card** →
search **ADSB** → pick a card. The preview already shows the photo, and the
**Photo** dropdown in the editor switches the style. In YAML, this is the whole "photo
dashboard" from the picture above (a closest-aircraft banner with the
nearest five under it):

```yaml
type: vertical-stack
cards:
  - type: custom:adsb-closest-aircraft-card
    photos: banner
  - type: custom:adsb-aircraft-tracker-card
    count: 5
    photos: thumbnail
```

Photos are also available to your own cards and automations as sensor
attributes (`photo_thumbnail`, `photo_large`, `photo_link`,
`photo_photographer`). A plain Markdown card, no extras needed:

```yaml
type: markdown
content: >-
  {% set a = states.sensor.adsb_closest_aircraft.attributes %}
  {% if a.photo_large %}
  ![{{ a.flight or a.registration }}]({{ a.photo_large }})

  [Photo © {{ a.photo_photographer }} · planespotters.net]({{ a.photo_link }})
  {% else %}No photo for {{ a.flight or a.registration or 'the closest aircraft' }}.{% endif %}
```
