# Changelog

All notable changes to this integration are listed here, newest first.
The **Unreleased** section collects changes since the last release; the
release script turns it into the next version's entry and into the GitHub
release notes, which HACS shows when it offers the update.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.17.0] - 2026-12-23

### Added
- **Aircraft details.** Tap an aircraft on any card and a dialog shows it in
  full: photo, type and year built, operator and registered owner, route, and
  its distance, altitude, speed, heading and squawk while it is in range. With
  the logbook on it also shows the days you have seen it, and how close and
  how low it has come. It works for aircraft that are no longer in range,
  from the Logbook Browser.
- **Logbook Browser card.** A seventh dashboard card that searches everything
  the logbook holds: type part of a callsign, tail number, hex or type code,
  pick a day, or keep only military and notable aircraft or UAT. Each line is
  one aircraft on one day with how close and how low it came; tap it for every
  that aircraft's details and the days it was seen. Needs the logbook turned on.
- **Receiver health sensors.** The feeder's `stats.json`, the file beside its
  `aircraft.json` that graphs1090 draws from, is read once a minute and turned
  into sensors: message rate (total, from your radio, from the network), signal,
  peak signal and noise in dBFS, strong signals as a percentage, gain, dropped
  samples and the furthest position of the last minute. Only the figures your
  feeder reports get a sensor, so a feeder with no radio of its own gets the
  message rate and range but no signal or gain. Nothing to set up. (#21)
- **Receiver line on the stats card**, under the tiles: message rate, signal,
  noise, strong signals and gain. Strong signals turn red above 5%.
- **The settings show whether receiver stats were found**, with the other
  feeder paths under CONFIGURE → Basic Connection & Data Settings.

### Changed
- **Tapping an aircraft opens its details, not the sensor.** The nearest,
  closest, military and radar cards used to open the sensor's attribute list.
  Set `tap: more-info` on a card (or pick it in the card editor) to keep that;
  the dialog also has a **Sensor attributes** link. Tiles that are not an
  aircraft, like the stats and the logbook records, are unchanged.

## [1.16.2] - 2026-12-22

### Changed
- **Operator is the airline, not the bank.** Airliners are usually registered
  to a bank or a leasing trust, so a United flight could show "WILMINGTON
  TRUST CO TRUSTEE". When the callsign starts with a known airline code
  (`UAL348`), the operator on the cards, in notifications and in the sensors
  is now that airline ("United"); about 90 airlines are known. Other aircraft
  keep the registered owner, which is also in a new `owner` attribute.
  Watched operators match either one. Suggested by @maxhayim
  ([#19](https://github.com/hook-365/adsb-aircraft-tracker/issues/19)).

## [1.16.1] - 2026-12-22

### Added
- **UAT (978 MHz) aircraft.** If your feeder also has a 978 MHz receiver whose
  aircraft are in a list of their own (PiAware with dump978-fa, tar1090 with
  `ENABLE_978`), that list is now found automatically and added to yours:
  tar1090's copy (`/tar1090/chunks/978.json` or `/chunks/978.json`) and
  SkyAware978 are looked for once at start. The aircraft get registration,
  type and operator from the aircraft database like any other, are marked
  **UAT** in the nearest-aircraft list and `uat: true` in the sensors'
  attributes, and are counted on the stats card and in the logbook ("12 on
  UAT" next to today's count; `uat_today` on the sensor; a `uat` column in
  the export). A new **UAT (978 MHz) Data Path** setting in **CONFIGURE →
  Basic Connection & Data Settings** takes a path of your own, or `off`
  ([#18](https://github.com/hook-365/adsb-aircraft-tracker/issues/18)).
- **The settings show which paths work.** **CONFIGURE → Basic Connection &
  Data Settings** now tries your feeder's aircraft list and the UAT paths as
  it opens and lists each with a ✅ and its aircraft count, or a ❌ and the
  reason (not found, no answer, not an aircraft list). A UAT path you type is
  checked before it is saved.
- **Year built on the closest-aircraft card**, next to the operator, when the
  database has it.

## [1.16.0] - 2026-12-22

### Added
- **Data source: no receiver needed.** A new **Data source** setting, at
  setup and in **CONFIGURE → Basic Connection & Data Settings**, with four
  choices: **Local feeder** (the default, as before), **adsb.fi** (the
  aircraft around your Home Assistant home location from
  [adsb.fi](https://adsb.fi), no receiver needed), **Local feeder, adsb.fi
  as fallback** (adsb.fi takes over after three failed polls of your feeder,
  which is tried again every minute) and **Local feeder + adsb.fi (merged)**
  (your feeder as usual, plus the aircraft only adsb.fi sees, refreshed on
  their own **adsb.fi refresh** setting, 30 seconds by default, 10 to 60;
  your receiver's data always wins). One Home Assistant asks adsb.fi for aircraft
  at most every 10 seconds and pauses after any refusal. The sensors and
  cards credit adsb.fi while its data is shown. Their open data is for
  personal, non-commercial use
  ([#19](https://github.com/hook-365/adsb-aircraft-tracker/issues/19)).
- Each aircraft in the sensors' attributes has a `source`: `local`, `adsbfi`
  or `local+adsbfi`. In the merged mode the nearest-aircraft card marks the
  ones that only adsb.fi sees.
- **Radar card.** A sixth dashboard card, **ADSB Radar**
  (`custom:adsb-radar-card`): the aircraft around your home by bearing and
  distance, with range rings, trails, and the airports and runways in range
  (from [OurAirports](https://ourairports.com/data/), shipped with the
  integration). Tap an aircraft for its details, and the range to zoom
  between three steps; it shows 150 miles at most. No map tiles and no
  outside requests. For it, `sensor.adsb_all_aircraft` has two new attributes,
  `distance_unit` and `distance_limit_mi`.
- **Operator in the nearest-aircraft list.** Each aircraft shows its operator
  on a line of its own, as the closest-aircraft card does; `operator: false`
  on the card hides it (#20).

### Changed
- **Stats card is quieter.** The Military DB and Notable DB tiles, with their
  check mark and row count, are gone; a tile appears only if that database
  failed to load.
- **Military, emergency squawk and low aircraft alerts are once per visit.**
  The same aircraft does not alert again until it has been gone for 5
  minutes, as the overhead alert already worked. Before, an aircraft that
  dropped out of the list for a single update (the edge of reception) alerted
  again when it came back. A different emergency code from the same aircraft
  still alerts at once. This applies with a local feeder too.
- The `data_source` attribute of `sensor.adsb_all_aircraft` is now `local`,
  `adsbfi` or `merged`, whichever the last poll used. It was always
  `ADSB Feeder`.
- **Logbook:** the furthest record only counts positions from your own
  receiver, not those from adsb.fi, since it measures your receiver's reach.
- The callsign lookup now identifies itself with the integration's
  User-Agent, like the other lookups, with your contact if you set one, and
  leaves adsb.fi alone while its requests are paused.

## [1.15.0] - 2026-12-22

### Added
- Owner, year built and full type name are now filled in for every aircraft
  on any feeder, from tar1090's own daily-updated database
  ([#18](https://github.com/hook-365/adsb-aircraft-tracker/issues/18)).

## [1.14.0] - 2026-12-20

### Added
- **Logbook card.** A fifth dashboard card, **ADSB Logbook**
  (`custom:adsb-logbook-card`), in the **Add card** picker: unique aircraft
  today with a bar per hour, yesterday, the last seven days and your busiest
  day, the most common types today, the newest types (today's marked
  **new**) and the two records. Needs the logbook turned on. For it,
  `sensor.adsb_unique_aircraft_today` has a new `top_types` attribute
  ([#14](https://github.com/hook-365/adsb-aircraft-tracker/issues/14)).
- **Logbook export and clear.** Two actions for administrators.
  `adsb_aircraft_tracker.logbook_export` writes the logbook to CSV or JSON
  files in `adsb_aircraft_tracker/exports/` in your configuration folder.
  `adsb_aircraft_tracker.logbook_clear` (with `confirm: true`) deletes the
  aircraft seen and keeps the types and the records; `everything: true`
  deletes those as well and starts the logbook over
  ([#14](https://github.com/hook-365/adsb-aircraft-tracker/issues/14)).
- **New type alert.** With the logbook on, tick **Notify me about new
  aircraft types** in **CONFIGURE → Logbook** to get a notification the first
  time your receiver picks up a type. It is an alert kind of its own
  (`new_type`): its own title and message, its own tick in quiet hours (quiet
  at night by default), its own Snooze button and an
  `adsb_aircraft_tracker_alert` event. Off by default; like the
  `adsb_aircraft_tracker_new_type` event, it waits for the first three days
  of logging
  ([#14](https://github.com/hook-365/adsb-aircraft-tracker/issues/14)).

### Changed
- **Logbook: the furthest record needs a second position.** A position only
  counts once the next position of the same aircraft confirms it, so one
  wrongly decoded position can no longer become a permanent record. A record
  already set by such a position is not removed.

### Fixed
- **Voice assistant tools:** Home Assistant 2026.12 no longer warns at every
  start that the integration "provides the LLM tool ... without an
  integration" and "LLM tools that are not prefixed". The seven tools an LLM
  voice assistant sees are now named `adsb_aircraft_tracker__ADSBWhatPlane`
  and so on, and say which integration they belong to, as Home Assistant
  2027.3 and 2027.10 will require. The intents keep their names, so
  sentences and automations are not affected; if your assistant's own prompt
  names a tool, such as `ADSBWhatPlane`, update it to the new name
  ([#17](https://github.com/hook-365/adsb-aircraft-tracker/issues/17)).
- **Logbook:** Home Assistant no longer logs `module ... logbook has no
  attribute 'async_describe_events'` at every start (1.13.0). The
  integration's `logbook.py` was mistaken for a plug-in to Home Assistant's
  own Logbook; it is now `aircraft_logbook.py`.

## [1.13.0] - 2026-12-18

### Added
- **Logbook: what your receiver has seen.** Turn on **CONFIGURE → Logbook**
  for a small local history in a SQLite file: unique aircraft today (per
  hour, yesterday, last seven days, busiest day), types seen, new types
  today, and records for the furthest aircraft and the lowest aircraft
  overhead (ADS-B positions only). A type seen for the first time fires the
  `adsb_aircraft_tracker_new_type` event, after the first three days of
  logging. Off by default; nothing is written until you turn it on. Per-day
  rows are kept for 90 days by default
  ([#14](https://github.com/hook-365/adsb-aircraft-tracker/issues/14),
  proposed and built by [@the-cyberspace](https://github.com/the-cyberspace),
  thank you).

### Fixed
- **Units: Automatic** now follows a metric Home Assistant. The check
  compared the `length()` conversion method with `"km"`, which is never true,
  so distances were always shown in miles. If your Home Assistant is metric
  and Units is left on Automatic, distances switch from miles to kilometers
  with this update; choose **Imperial** in **CONFIGURE → Units** to keep
  miles (found and fixed by
  [@the-cyberspace](https://github.com/the-cyberspace)).
- **Logbook:** unloading the integration after Home Assistant has started
  shutting down no longer logs `Unable to remove unknown job listener`.

## [1.12.1] - 2026-12-11

### Changed
- **Military and notable aircraft now lead the nearest-aircraft card.** A
  police helicopter or air ambulance further out than the five nearest
  aircraft used to be counted on the stats card but missing from the list;
  now it is listed first, nearest of them at the top, followed by the nearest
  other aircraft. To keep the list strictly nearest-first, turn off
  **Military and notable aircraft first** in the card editor
  (`notable_first: false`). The sensors are unchanged
  ([#13](https://github.com/hook-365/adsb-aircraft-tracker/issues/13),
  suggested by [@vblimits](https://github.com/vblimits)).

## [1.12.0] - 2026-12-10

### Added
- **Notable aircraft: police, air ambulance, government, firefighting and
  coast guard.** Turn on **CONFIGURE → Notable Aircraft** and the integration
  recognises these aircraft by ICAO hex code from
  [plane-alert-db](https://github.com/sdr-enthusiasts/plane-alert-db), a
  community list downloaded to your Home Assistant once a day. Off by
  default; nothing is downloaded until you turn it on
  ([#13](https://github.com/hook-365/adsb-aircraft-tracker/issues/13),
  thanks [@vblimits](https://github.com/vblimits)).
  - **An alert per group**, each with its own on/off switch, its own title
    and message (**CONFIGURE → Alert Wording: notable aircraft**), its own
    tick in quiet hours and its own Snooze button. The new alerts start out
    silenced during quiet hours.
  - **`alert_category` and `alert_icon` on every aircraft** in the sensors
    and in the alert event: `ems` 🚑, `police` 🚓, `government` 🏛️, `fire` 🔥,
    `coastguard` ⚓, and `military` 🪖 for the existing military database.
  - **`sensor.adsb_notable_aircraft`**: how many are in range, a count per
    group and the list of aircraft.
  - **Cards** show the category icon next to the callsign, and the stats
    card gains notable-aircraft tiles.
  - An aircraft that is in a group and also military sends the military
    alert when that alert is on, now with a `Category:` line, never both.
  - Photos are looked up for notable aircraft, and plane-alert-db fills in
    the operator or type when the feeder sends none.

### Changed
- The built-in military alert message gains a `Category:` line for aircraft
  that are also in a notable group, and custom wording gains a `{group}`
  token. Military detection itself is unchanged.

## [1.11.2] - 2026-12-09

### Changed
- **Releases now ship as a zip file.** HACS downloads
  `adsb_aircraft_tracker.zip` from each release instead of copying files from
  the repository, which also lets the HACS store show a download count.
  Nothing changes in how you install or update.

## [1.11.1] - 2026-11-21

### Fixed
- **Low-aircraft alert failed for aircraft with no type code.** When the
  closest low aircraft had no ICAO type (common for TIS-B and ADS-R targets
  and unregistered hexes), the alert raised
  `'NoneType' object has no attribute 'startswith'` on every update and was
  never sent. While that aircraft stayed closest, emergency-squawk and
  watchlist alerts were skipped too. Such aircraft now get the alert as an
  unknown type ([#12](https://github.com/hook-365/adsb-aircraft-tracker/issues/12)).
- **One failing alert check no longer blocks the others.** Each check
  (military, overhead, low aircraft, emergency squawk, watchlist) now runs
  on its own; if one fails it is logged with a traceback and the rest still
  run.

## [1.11.0] - 2026-11-15

### Added
- **Quiet hours.** A new **CONFIGURE → Quiet Hours & Snooze** page: pick a
  start and end time and which alerts stay quiet in between (by default
  military, low aircraft and overhead; emergency squawks and your watched
  aircraft still come through). Off until you turn it on.
- **Snooze.** Alert notifications have a **Snooze** button that silences
  that kind of alert for an hour (adjustable, 0 removes the button; emergency
  squawks have none). Every configured device gets a short note saying what
  is off and until when. The new `adsb_aircraft_tracker.snooze_alerts`
  service does the same from an automation.
- **Alert events.** Every alert also fires an `adsb_aircraft_tracker_alert`
  event with the alert kind, the aircraft's details and the notification
  text, so an automation can flash a light or announce it on a speaker
  without reading sensor attributes. It fires with no notify device set up
  and during quiet hours or a snooze too (`notified` is then false).
- **Watch aircraft types and operators.** Two new fields next to the
  watchlist: ICAO type codes (`B52, C17, B74*`, a star matches everything
  that starts that way) and operator names (`NASA, Air Force`), for aircraft
  you want to know about without knowing the tail number.

## [1.10.1] - 2026-11-15

### Added
- **Restore built-in wording.** The **Alert Wording** page has a checklist at
  the bottom: tick an alert and press Submit to put its title and message
  back to the built-in text. Requested by @Dtrieb in #11.

## [1.10.0] - 2026-11-14

### Added
- **Watched aircraft.** Your own list of aircraft to be alerted about: put
  tail numbers, ICAO hex codes or callsigns in **CONFIGURE → Notifications →
  Watched Aircraft**, separated by commas, and you get a notification
  whenever one of them comes into range. Once per visit, with the photo and
  tap-through link like the other alerts, and its own title and message in
  **Alert Wording**. Requested by @Dtrieb in #10.

## [1.9.0] - 2026-11-12

### Added
- **Choose your units.** A new **Units** page in the integration options
  switches between aeronautical (nautical miles, feet, knots), imperial
  (miles, feet, miles per hour) and metric (kilometers, meters, kilometers
  per hour). It applies to the dashboard cards, notifications, voice
  answers, and the range and alert thresholds in the options, which are now
  shown and entered in your units. The default, Automatic, is what the
  integration did before: distance follows Home Assistant, altitude in feet,
  speed in knots. Requested by @medivb in #9.
- **`altitude_display` and `speed_display` attributes** on the aircraft
  sensors, next to `distance_display`: the value in your units, ready to
  show. `distance_mi`, `altitude_ft` and `speed_kts` are unchanged and
  always in miles, feet and knots.
- **`{altitude_unit}` and `{speed_unit}` tokens** for custom alert wording.

### Changed
- **`{altitude}` and `{speed}` in custom alert wording follow your units.**
  If you wrote your own wording with a literal `ft` or `kts` after them and
  then switch units, replace those with `{altitude_unit}` and
  `{speed_unit}`. Wording you never changed needs nothing.

### Fixed
- **Range limit entered during setup on a metric Home Assistant** was saved
  as miles although the field asked for kilometers, so the range came out
  1.6 times too large. Existing installs: open **CONFIGURE → Basic
  Settings** and check the number.
- **Range limit no longer shrinks each time the options are saved** on a
  metric Home Assistant (100 km became 99 km, then 98 km).

## [1.8.3] - 2026-11-10

### Changed
- **Dashboard cards no longer color aircraft by altitude.** The colored
  strip on the left edge of small photos is gone, and airplane icons use
  the theme's primary color instead of blue/orange by altitude band. The
  altitude is still shown as a number on every row.

### Fixed
- **Rows without a photo line up with the rest.** The airplane icon that
  stands in for a missing photo now takes the photo's width, so callsigns
  start at the same place on every row.

## [1.8.2] - 2026-11-10

### Added
- **Overhead alerts.** A new notification for aircraft almost straight above
  you, at any altitude: anything inside a cone around straight up. The angle
  defaults to 15° from straight up (about 3% of the sky) and is adjustable
  from 1° to 60°, with an optional maximum altitude. Off by default; enable
  it in Options → Notifications, where a diagram shows how narrow the cone
  is. Height is measured above your Home Assistant home elevation, the path
  to the next update is checked so fast low passes aren't missed, each
  aircraft alerts once per pass, and an aircraft that also triggers the low
  aircraft alert is announced once, not twice.
- **Your own alert wording.** A new Options → Alert Wording page takes a
  title and a message for each kind of alert (military, close aircraft,
  overhead, emergency), with tokens such as `{name}`, `{altitude}`,
  `{distance}` and `{type}` filled in per aircraft. The fields start with the
  built-in wording, and a line whose values are all unknown is left out.

## [1.8.1] - 2026-11-10

### Fixed
- **Altitude, speed and vertical rate from older dump1090 feeders.** Builds
  that use the legacy `aircraft.json` field names `altitude`, `speed` and
  `vert_rate` (including the dump1090 bundled in the Flightradar24 feeder
  image) showed 0 for all three. They are now read when the readsb names
  `alt_baro`, `gs` and `baro_rate` are absent. (#8)

## [1.8.0] - 2026-11-06

### Added
- **Alerts to several devices or a notify group.** Options → Notifications →
  "Devices for alerts" is now a multi-select, and it lists notify groups
  (`notify.family_alerts` style, from the `group` platform) as well as
  mobile-app phones. Every alert goes to each selected service; a failing
  one is logged and doesn't stop the others. Existing single-device setups
  keep working unchanged.
- **Alerts open the aircraft.** The external URL may contain `{hex}`,
  `{flight}` or `{registration}`, filled in per alert, so tapping opens
  that aircraft on tar1090, adsb-3d or a public tracker.

## [1.7.0] - 2026-11-06

### Added
- **Aircraft photos.** The closest-aircraft card shows a photo of the
  airframe, the nearest-aircraft list shows a thumbnail per row, and
  military, low-overhead and emergency notifications carry the picture.
  Photos come from [planespotters.net](https://www.planespotters.net)'s
  public API: one small request per newly seen airframe, nearest five and
  military only, cached for 24 hours (including "no photo", common for GA
  aircraft), with the same polite User-Agent and backoff as route lookups.
  Photographer credit and a link to the photo page are shown, as their
  terms ask. Sensor attributes gain `photo_thumbnail`, `photo_large`,
  `photo_link` and `photo_photographer`. Options → Basic settings →
  "Aircraft photos" turns it off (on by default).
- **Photo style per card.** A `photos` option (also in the visual editor):
  the closest-aircraft card takes `banner` (default), `thumbnail` or
  `none`; the nearest-aircraft and military cards take `thumbnail`
  (default) or `none`. Small photos keep the altitude color on their left
  edge and fall back to the airplane icon when there is no photo. Military
  rows in the details sensor carry the photo fields too. Cards added from
  the **Add card** picker come with the photo option filled in, and the
  picker descriptions mention photos.

### Fixed
- **Card script cache-busting.** The card URL now carries a content hash as
  well as the version, so a changed card loads without a hard refresh even
  when the version didn't change (dev builds, manual installs).

## [1.6.7] - 2026-11-05

### Changed
- **Brand icon is readable on light themes.** The bundled icon was white
  artwork on a transparent background, so it nearly vanished on light
  backgrounds. `icon.png` / `icon@2x.png` are now dark slate, and the white
  version ships as `dark_icon.png` / `dark_icon@2x.png`, which Home Assistant
  picks automatically in dark mode.

## [1.6.6] - 2026-10-30

### Changed
- **Logo says what the integration is.** The brand icon's subtitle read
  "ADSB Airplane Tracker"; it now reads "ADSB Aircraft Tracker", matching the
  integration name everywhere else. No functional changes.

## [1.6.5] - 2026-10-30

Addresses the HACS review feedback on hacs/default#9755.

### Changed
- The bundled aircraft-types database is now read through
  `async_add_executor_job`; the `aiofiles` import (not a core dependency) and
  its blocking fallback are gone.
- `install_sentences` and `update_aircraft_types_database` write into the
  config directory and are now admin-only services. `install_sentences` keeps
  its optional response.

No functional changes for existing installs: entities, attributes, voice
intents and all six services behave as before.

## [1.6.4] - 2026-10-28

### Fixed
- **One version number.** The device `sw_version` said 1.6.2 while the route
  User-Agent said 1.6.3, and two differently-behaving builds both reported
  1.6.3 to adsb.im (#7). `manifest.json` and `INTEGRATION_VERSION` are now
  written together by a release script and CI fails if they ever differ or
  don't match the tag.
- **Your contact, not ours.** The adsb.im User-Agent had the author's email
  hardcoded. New optional setting **Route lookup contact** (Configure → Basic
  Settings) is sent as
  `adsb-aircraft-tracker/<version> (+https://github.com/hook-365/adsb-aircraft-tracker; <your contact>)`;
  left empty, only the project URL is sent. adsb.im is a one-person hobby
  service and asks callers to identify themselves, so please fill it in.

## [1.6.3] - 2026-10-28

### Fixed
- **Flight routes were silently empty.** adsb.im's route API began refusing
  Home Assistant's default User-Agent, so every `route_origin` /
  `route_destination` attribute went null. The integration now identifies
  itself with its own User-Agent, uses plain http, collects unknown callsigns
  for 2 minutes and sends them in one request, and on a refusal logs a warning
  once and pauses lookups for 10 minutes (#7). Thanks to Dirk for running the
  service and for the clear request.
- **Recorder warnings about `sensor.adsb_all_aircraft`** (#6). The
  all-aircraft and military-details sensors' attributes are excluded from
  history; they stay live for templates, cards and voice tools.
- **"Intent … is being overwritten" on reload or reinstall** (#6). Intent
  handlers register once per Home Assistant process and are removed when the
  last config entry unloads. Thanks to @brian-r-ohern for the report.

## [1.6.2] - 2026-09-29

- Dashboard cards load reliably (card-registration race fixed).
- Flightradar24 receiver setup documented (FR24 bridge).

## [1.6.1] - 2026-09-29

- Four built-in dashboard cards in the **Add card** picker.
- Short suggested entity IDs for new installs that match the docs.

## [1.6.0] - 2026-09-28

- Distances in true statute miles.
- Tail number and aircraft type filled in from tar1090-db for PiAware/dump1090-fa feeders.
- Flight routes for every aircraft with a callsign.

Older releases: see the [GitHub releases page](https://github.com/hook-365/adsb-aircraft-tracker/releases).

[Unreleased]: https://github.com/hook-365/adsb-aircraft-tracker/compare/v1.17.0...HEAD
[1.17.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.17.0
[1.16.2]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.16.2
[1.16.1]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.16.1
[1.16.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.16.0
[1.15.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.15.0
[1.14.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.14.0
[1.13.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.13.0
[1.12.1]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.12.1
[1.12.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.12.0
[1.11.2]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.11.2
[1.11.1]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.11.1
[1.11.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.11.0
[1.10.1]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.10.1
[1.10.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.10.0
[1.9.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.9.0
[1.8.3]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.8.3
[1.8.2]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.8.2
[1.8.1]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.8.1
[1.8.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.8.0
[1.7.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.7.0
[1.6.7]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.6.7
[1.6.6]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.6.6
[1.6.5]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.6.5
[1.6.4]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.6.4
[1.6.3]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.6.3
[1.6.2]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.6.2
[1.6.1]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.6.1
[1.6.0]: https://github.com/hook-365/adsb-aircraft-tracker/releases/tag/v1.6.0
