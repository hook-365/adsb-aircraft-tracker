# Notifications

[← Back to the README](../README.md) · [All documentation](README.md)

The integration automatically sends mobile notifications for:

## Military Aircraft
- **Trigger**: Military aircraft detected on radar
- **Message**: Aircraft details, distance, detection reasons
- **Action**: Tap to open ADSB tracker
- Each aircraft alerts once per visit: not again until it has been out of the list for 5 minutes, so one flickering at the edge of reception alerts once.

## Low Aircraft
- **Trigger**: Aircraft within 2 miles and below 3,000 ft (both thresholds configurable in options, in your chosen [units](configuration.md#units))
- **Message**: Aircraft type, altitude, distance  
- **Action**: Tap to open ADSB tracker
- The closest such aircraft is announced, once per visit: not again until it has been out of that zone for 5 minutes.

## Overhead
- **Trigger**: an aircraft is inside a cone around straight up, at any altitude. Off by default; turn it on in **CONFIGURE → Notifications**
- **Message**: aircraft, altitude, how many degrees from straight up, type, speed and direction of travel
- **Action**: Tap to open ADSB tracker

The **Overhead angle** is how far from straight up still counts, in degrees. The default is 15°, about 3% of the sky. For scale, a fist held at arm's length covers about 10°.

![Side view of an observer with cones of 5°, 15°, 30° and 45° around straight up, covering 0.4%, 3%, 13% and 29% of the sky](https://raw.githubusercontent.com/hook-365/adsb-aircraft-tracker/main/custom_components/adsb_aircraft_tracker/frontend/overhead-cone.svg)

| Angle | Share of the sky | Circle at 3,000 ft | at 10,000 ft | at 35,000 ft |
|-------|------------------|--------------------|--------------|--------------|
| 5° | 0.4% | 0.1 mi across | 0.3 mi | 1.2 mi |
| 15° (default) | 3% | 0.3 mi | 1.0 mi | 3.6 mi |
| 30° | 13% | 0.7 mi | 2.2 mi | 7.7 mi |
| 45° | 29% | 1.1 mi | 3.8 mi | 13.3 mi |

Details:
- Height is measured above your home, using the elevation set in Home Assistant (**Settings → System → General**). Geometric altitude is used when the feeder sends it, barometric otherwise.
- A narrow cone is crossed in less than one update at low altitude, so the aircraft's straight-line path until the next update is checked as well (in the merged mode, until the next adsb.fi refresh for a position that came from adsb.fi). The alert usually arrives just before the pass.
- Each aircraft alerts once per pass: not again until it has been out of the cone for 5 minutes, so a circling aircraft or hovering helicopter alerts once.
- An aircraft that matches both this and the Low Aircraft alert is announced once, by whichever fires first.
- **Overhead maximum altitude** ignores aircraft above that altitude, if you only want ones low enough to see or hear. 0 = no limit.

## Emergency Squawks
- **Trigger**: Aircraft broadcasting 7700, 7600, or 7500 codes
- **Message**: Emergency type and aircraft details
- **Action**: Tap to open ADSB tracker
- Once per aircraft and code. A different emergency code from the same aircraft alerts at once; the same code again only after it has been gone for 5 minutes.

## Watched aircraft
- **Trigger**: an aircraft on your own list comes into range. Empty by default; fill it in under **CONFIGURE → Notifications → Watched Aircraft**
- **Message**: aircraft, altitude, distance, type, speed, tail number and operator
- **Action**: Tap to open ADSB tracker

The list takes tail numbers (registrations), ICAO hex codes and callsigns, separated by commas:

```
N628TS, 3C6444, RCH285
```

Details:
- Upper or lower case and dashes don't matter: `d-aima`, `D-AIMA` and `DAIMA` are the same.
- A tail number or hex code follows one airframe. A callsign follows a flight number, whichever airframe flies it. Entries must match in full; `N628` does not match `N628TS`.
- Tail numbers need a feeder that sends registrations (readsb, tar1090) or the downloaded aircraft database, which the integration uses automatically. The hex code always works.
- Each aircraft alerts once per visit: not again until it has been out of range for 15 minutes.
- Only aircraft inside your **Distance Limit** count, like every other alert.
- A watched aircraft that is also military, low or overhead gets those alerts too.

Two more fields catch aircraft you can't list one by one:

- **Watched Aircraft Types** takes ICAO type codes, e.g. `B52, C17, A388`. Every aircraft of that type alerts, whichever tail number it has. End a code with a star for everything that starts that way: `B74*` is every 747. The type code is what your feeder's map shows as the aircraft type.
- **Watched Operators** takes owner or operator names, e.g. `NASA, Air Force`. Both the airline shown for a flight ("United") and the aircraft's registered owner are checked. An entry matches when it is part of the operator name, in any case: `air force` matches `United States Air Force`. Where the feeder sends no operator, the registered owner from the downloaded aircraft database is used, so this works with every feeder.

A common type or a big airline alerts for every one of them, once per visit each. Start narrow.

## Notable aircraft

Police, air ambulance, government, firefighting and coast guard aircraft. Off by default; turn it on under **CONFIGURE → Notable Aircraft**.

| | Group | `alert_category` | What is in it |
|---|---|---|---|
| 🚑 | Air ambulance | `ems` | air ambulances and medevac helicopters |
| 🚓 | Police | `police` | police helicopters and aircraft |
| 🏛️ | Government | `government` | government and state aircraft, heads of state |
| 🔥 | Firefighting | `fire` | water bombers, air tankers, air attack |
| ⚓ | Coast guard | `coastguard` | coast guard and search and rescue |

How it works:
- The aircraft come from [plane-alert-db](https://github.com/sdr-enthusiasts/plane-alert-db), a community-maintained list (about 4,000 aircraft in these groups). An aircraft is in a group only when its ICAO hex code is on that list. Nothing is guessed from callsigns or types, the same rule as military detection.
- The list (about 2.5 MB) is downloaded to your Home Assistant when you turn the option on and once a day after that. Nothing is downloaded while the option is off.
- **Use plane-alert-db categories** turns on the download, the `alert_category` / `alert_icon` attributes, the icons on the cards and [`sensor.adsb_notable_aircraft`](entities.md#sensoradsb_notable_aircraft). The five switches below it turn on the alert for each group, so you can have the icons without any alerts.
- Each group is an alert of its own: its own title and message under **CONFIGURE → Alert Wording: notable aircraft**, its own tick in [quiet hours](#quiet-hours-and-snooze), its own Snooze button and its own `kind` in the [alert event](#alert-events).
- Each aircraft alerts once per visit: not again until it has been out of range for 15 minutes.
- An aircraft that is also in the military database (many coast guard aircraft are) sends the military alert when that alert is on, with a `Category:` line naming the group. It never sends both.
- When the feeder sends no operator or type for a listed aircraft, plane-alert-db's are used.
- Government is the broadest group. Besides government fleets and heads of state it holds everything plane-alert-db flags as government-operated, such as border patrol and survey aircraft.
- Military detection is unchanged and keeps using its own database.

## Quiet hours and snooze

Go to **CONFIGURE → Quiet Hours & Snooze**.

**Quiet hours** silence the alerts you tick between two times of day, e.g. 22:00 to 07:00 (the end may be the next morning). By default military, low aircraft, overhead and the [notable aircraft](#notable-aircraft) alerts go quiet, and emergency squawks and your watched aircraft still come through. Quiet hours are off until you turn them on.

**Snooze**: every alert notification has a **🔕 Snooze 1 h** button. It silences that kind of alert only, so snoozing the low-aircraft alerts during a busy afternoon does not hide a military one. Every configured device gets a short note saying what is off and until when. Change the time under **Snooze time**; 0 removes the button. Emergency squawk alerts have no snooze button.

Details:
- A silenced alert is not sent later. It still fires its [alert event](#alert-events), with `notified: false`.
- A snooze is kept across an options change but not across a Home Assistant restart.
- The `adsb_aircraft_tracker.snooze_alerts` service snoozes from an automation or a dashboard button: `duration` in minutes (0 = back on), `alerts` to pick the kinds (default: all except emergency), `confirm: true` to send the note to the devices.

## Alert events

Every alert also fires an `adsb_aircraft_tracker_alert` event, so automations can react to an alert directly. It fires whether or not a notify device is configured, and also while the alert is silenced by quiet hours or a snooze.

| Field | Content |
|-------|---------|
| `kind` | `military`, `close_aircraft`, `overhead`, `emergency`, `watchlist`, or a [notable aircraft](#notable-aircraft) group: `ems`, `police`, `government`, `fire`, `coastguard`, or `new_type` (the [logbook](logbook.md)'s new type alert) |
| `title`, `message` | the notification text, with your own wording if you set one |
| `notified` | `true` when a notification was sent |
| `muted_by` | `quiet_hours` or `snooze` when it was silenced, otherwise empty |
| `alert_category` | the aircraft's category, whatever the kind of alert: `military`, one of the notable groups, or empty |
| `matched` | watchlist alerts only: `hex`, `tail`, `flight`, `type` or `operator` |
| `hex`, `tail`, `flight`, `aircraft_type`, `description`, `operator` | the aircraft |
| `altitude_ft`, `speed_kts`, `vertical_rate_fpm`, `squawk` | flight data, always in feet and knots |
| `distance_mi`, `direction`, `heading`, `latitude`, `longitude` | position: miles and bearing from home, and where it is going |
| `route_origin`, `route_destination` | airport codes, when the route is known |
| `url`, `photo` | the tap-through link and the photo, when there is one |
| `entry_id` | which feeder, if you have more than one |

Values that are not known are empty.

## Logbook

The logbook and its new type alert have a page of their own: [Logbook](logbook.md).

## Your own wording

Every alert has a built-in title and message. To change them, go to **CONFIGURE → Alert Wording** and edit the title and/or message of the alerts you want to reword. The [notable aircraft](#notable-aircraft) alerts have a page of their own, **CONFIGURE → Alert Wording: notable aircraft**.

Put these in curly braces and they are filled in for each aircraft:

| Token | Becomes |
|---|---|
| `{name}` | callsign, or the tail number when there is no callsign |
| `{flight}` | callsign |
| `{tail}` | tail number / registration |
| `{hex}` | ICAO hex code |
| `{type}` | aircraft type, e.g. Boeing 737-800 |
| `{operator}` | the airline when the callsign names one, else the registered owner |
| `{altitude}` | altitude as a number in your chosen [units](configuration.md#units), e.g. 3,000 |
| `{altitude_unit}` | unit of the altitude: ft or m |
| `{speed}` | ground speed as a number in your chosen units |
| `{speed_unit}` | unit of the speed: kts, mph or km/h |
| `{distance}` | distance from home with its unit, e.g. 1.4 mi |
| `{direction}` | where it is from home, e.g. northwest |
| `{heading}` | where it is going, e.g. south |
| `{trend}` | ↗️ climbing, ↘️ descending, → level |
| `{emoji}` | icon for the alert or aircraft (🚁 🛫 🛬 🛩️ ✈️ 🪖 ⬆️ ⚠️ ⭐ 🚑 🚓 🏛️ 🔥 ⚓) |
| `{group}` | Air ambulance, Police, Government, Firefighting or Coast guard (notable aircraft) |
| `{angle}` | degrees from straight up (overhead alert) |
| `{where}` | e.g. "13° from straight up" (overhead alert) |
| `{squawk}` | squawk code (emergency alert) |
| `{emergency}` | GENERAL EMERGENCY, RADIO FAILURE or HIJACK (emergency alert) |
| `{reasons}` | why it was flagged (military alert) |

For example, a close aircraft message of

```
{emoji} {name} is {distance} to the {direction} at {altitude} ft
{type}, heading {heading}
Operator: {operator}
```

sends "🛬 UAL12 is 1.4 mi to the northwest at 2,500 ft / Boeing 737-800, heading south / Operator: United Airlines". A line whose values are all unknown is left out, so the operator line disappears when the operator isn't known. The fields start out filled with the built-in wording, so you can edit it in place. To go back to the built-in wording, clear the field, or tick the alert under **Restore built-in wording** at the bottom of the page and press Submit.
