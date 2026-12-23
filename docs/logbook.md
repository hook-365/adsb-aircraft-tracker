# Logbook

[← Back to the README](../README.md) · [All documentation](README.md)

Turn on **CONFIGURE → Logbook** to keep a small local history of the aircraft your receiver has seen: how many different aircraft passed today, which types it picked up for the first time, and your personal records. Off by default.

- It logs exactly what the integration tracks, after the distance limit, from the data the integration already polls. No extra requests are made.
- Per airframe per local day it keeps first and last seen, callsign, registration, type, closest distance, lowest altitude, military/notable category, and whether the position came from MLAT or TIS-B. Per type it keeps when and by which airframe it was first seen. Positions and tracks are not stored, only distances, and the receiver location is never stored.
- The data lives in a SQLite file per feeder, `adsb_aircraft_tracker/logbook_<entry id>.db` in your configuration folder, written once a minute and when the integration unloads. Per-day rows older than **Keep per-day details for** (default 90 days) are deleted; the types and records are kept. A busy receiver logs about 2,000 airframes a day.
- Turning the option off removes the [logbook sensors](entities.md#logbook-sensors) but keeps the file. Removing the integration deletes it.
- The **ADSB Logbook** [dashboard card](cards.md) shows it all in one place, and the **ADSB Logbook Browser** card [searches it](cards.md#logbook-browser) by callsign, tail number, hex or type.

**Export and clear.** Two actions (**Developer tools → Actions**, administrators only) work on the logbook:

- `adsb_aircraft_tracker.logbook_export` writes it to `adsb_aircraft_tracker/exports/` in your configuration folder: with `format: csv` (the default) three files, for the aircraft per day, the types and the records; with `format: json` one file. `days` limits the aircraft to the last so many days; the types and records are always whole. Times are in Home Assistant's time zone, distances in miles and altitudes in feet, whatever units you display. The response lists the files. The files stay until you delete them.
- `adsb_aircraft_tracker.logbook_clear` with `confirm: true` deletes the aircraft seen, so today's count, the hourly and seven-day numbers and the busiest day start over. The types seen and the records are kept. Add `everything: true` to delete those too, for a moved receiver or a record you don't believe; the three days before new types are announced then start again. It cannot be undone, so export first if you want a copy.

With more than one feeder, both work on every feeder that has a logbook, unless you pick one with `feeder`.

**New type alert.** Tick **Notify me about new aircraft types** in **CONFIGURE → Logbook** to get a notification the first time your receiver picks up a type, on the devices you chose for the other alerts. It is an alert like the rest: its own title and message (in the same dialog; the [placeholders](notifications.md#your-own-wording) work, plus `{type_code}` and `{types_seen}`), its own tick under [quiet hours](notifications.md#quiet-hours-and-snooze) (quiet at night by default), its own Snooze button, and an `adsb_aircraft_tracker_alert` event with `kind: new_type`. Off by default, and like the event below it waits for the first three days of logging.

For your own automations, a type seen for the first time also fires an `adsb_aircraft_tracker_new_type` event with `aircraft_type`, `description`, `hex`, `registration`, `callsign` and `entry_id`. It only fires after the first three days of logging, so the first days don't announce every airliner. For example:

```yaml
automation:
  - alias: "New aircraft type seen"
    triggers:
      - trigger: event
        event_type: adsb_aircraft_tracker_new_type
    actions:
      - action: notify.mobile_app_your_phone
        data:
          title: "New type: {{ trigger.event.data.aircraft_type }}"
          message: >-
            {{ trigger.event.data.description }}
            ({{ trigger.event.data.registration or trigger.event.data.hex }})
```
