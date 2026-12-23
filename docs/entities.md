# Entities and Services

[← Back to the README](../README.md) · [All documentation](README.md)

## Entities

The integration creates the following entities:

### Sensors

#### `sensor.adsb_all_aircraft`
- **Value**: Total aircraft count (e.g., "5 aircraft" or "12 aircraft (closest: 2.1 mi)")
- **Attributes**: Complete details for all tracked aircraft with distance, altitude, speed, type, etc. These are live only: they are excluded from the recorder (history), since a per-poll list of every aircraft would exceed Home Assistant's attribute size limit at ~30 aircraft. Templates, cards and voice tools read them normally. `data_source` is `local`, `adsbfi` or `merged` (the [merged mode](configuration.md#using-adsbfi), while adsb.fi data is in the list), whichever the last poll used. Each aircraft, here and on the other sensors, has a `source`: `local`, `adsbfi` or `local+adsbfi`. `distance_unit` is the distance unit in use (`mi`, `km` or `nm`) and `distance_limit_mi` the distance limit in miles (`0` = none).
- **Use**: Overview of all aircraft in range

#### `sensor.adsb_closest_aircraft`
- **Value**: Closest aircraft identifier (flight number, tail, or hex)
- **Attributes**: Complete details of the nearest aircraft (distance, altitude, speed, heading, type, operator, etc.; `operator` is the airline when the callsign names one, such as "United" for `UAL348`, and the registered owner otherwise, which is always in `owner`), plus its route (`route_origin`, `route_origin_name`, `route_destination`, `route_destination_name`) when [adsb.im](https://adsb.im) knows it, and its photo (`photo_thumbnail`, `photo_large`, `photo_link`, `photo_photographer`) when [planespotters.net](https://www.planespotters.net) has one. Routes are looked up for every aircraft with a callsign: new callsigns are batched into one request per poll and cached for 4 hours. Private/GA flights usually have no route
- **Use**: Track the aircraft closest to your location

#### `sensor.adsb_nearest_5_aircraft`
- **Value**: Summary count (e.g., "5 aircraft detected")
- **Attributes**: `aircraft_1` through `aircraft_5` with full details for each, including route and photo fields
- **Use**: Display the closest aircraft in cards/dashboards
- *Note: installs that predate the top-5 expansion keep their original entity id (e.g. `sensor.adsb_nearest_3_aircraft`) — Home Assistant never renames existing entities*

#### `sensor.adsb_military_aircraft_details`
- **Value**: Military detection summary (e.g., "Military aircraft detected: 2 aircraft")
- **Attributes**: Details of detected military aircraft with detection reasons
- **Use**: Monitor military aircraft activity

#### `sensor.adsb_military_database_status`
- **Value**: Number of military aircraft in database (e.g., "16543")
- **Attributes**: Database health, last update time, load status
- **Use**: Monitor military detection database

#### `sensor.adsb_notable_aircraft`
- Only exists while **Notable Aircraft** is turned on in the options
- **Value**: number of police, air ambulance, government, firefighting and coast guard aircraft in range
- **Attributes**: a count per group (`ems`, `police`, `government`, `fire`, `coastguard`), `aircraft` (a list with each aircraft's `alert_category`, `alert_icon`, `category_name`, whether it is also `military`, and the usual details), and the state of the plane-alert-db download (`database_loaded`, `database_size`, `database_groups`, `database_updated`)
- **Use**: show or count notable aircraft, e.g. `{{ state_attr('sensor.adsb_notable_aircraft', 'police') }}`

Every aircraft in the other sensors also carries `alert_category` (`military`, `ems`, `police`, `government`, `fire`, `coastguard` or empty) and `alert_icon` (🪖 🚑 🚓 🏛️ 🔥 ⚓). Without the Notable Aircraft option only `military` is ever set.

### Logbook sensors

These five only exist while **Logbook** is turned on in the options; see [Logbook](logbook.md).

#### `sensor.adsb_unique_aircraft_today`
- **Value**: number of different airframes (ICAO hex codes) seen since local midnight
- **Attributes**: `per_hour` (24 numbers, unique airframes per local hour), `yesterday`, `last_7_days` (unique airframes over the last seven days, today included), `busiest_day` and `busiest_day_count`, `logging_since`, `top_types` (today's five most common types, each with `aircraft_type`, `description` and `count`, the number of airframes)

#### `sensor.adsb_types_seen`
- **Value**: number of distinct aircraft types (ICAO type codes) ever seen
- **Attributes**: `latest` (the ten most recent first sightings, each with `aircraft_type`, `description`, `first_seen` and the airframe), `baseline_over`

#### `sensor.adsb_new_types_today`
- **Value**: number of types seen for the first time today, after the first three days of logging
- **Attributes**: `types`, in the same shape as `latest` above

#### `sensor.adsb_record_furthest`
- **Value**: the furthest aircraft position received by your own feeder, in your distance unit; positions from [adsb.fi](configuration.md#using-adsbfi) don't count. ADS-B positions only: MLAT and TIS-B positions are less precise and don't count. A position only counts once the next position of the same aircraft confirms it, so a single wrongly decoded position can't set the record
- **Attributes**: `hex`, `registration`, `callsign`, `aircraft_type` and `when`

#### `sensor.adsb_record_lowest_overhead`
- **Value**: the lowest airborne aircraft within 2 miles (about 3 km) of home, in your altitude unit, ADS-B positions only
- **Attributes**: as for the furthest record

### Receiver sensors

Your feeder's own health, read once a minute from the `stats.json` beside its
`aircraft.json` (readsb, dump1090-fa and tar1090 all write one). Each figure
covers the last minute. A sensor exists only for a figure your feeder reports:
a feeder that gets its data over the network, with no radio of its own, has
the message rates and range but no signal, noise or gain. They are diagnostic
sensors, so they sit under **Diagnostic** on the device page.

| Sensor | What it is |
|---|---|
| `sensor.adsb_receiver_message_rate` | Messages per second, all sources |
| `sensor.adsb_receiver_local_message_rate` | Messages per second from your own radio |
| `sensor.adsb_receiver_remote_message_rate` | Messages per second received over the network (MLAT results, other receivers) |
| `sensor.adsb_receiver_signal` | Mean signal level, dBFS |
| `sensor.adsb_receiver_peak_signal` | Strongest signal, dBFS |
| `sensor.adsb_receiver_noise` | Noise floor, dBFS |
| `sensor.adsb_receiver_strong_signals` | Share of your radio's messages louder than -3 dBFS. More than a few percent means the gain is too high |
| `sensor.adsb_receiver_gain` | Tuner gain, dB |
| `sensor.adsb_receiver_samples_dropped` | Samples the decoder dropped or lost: a sign of USB or CPU trouble on the feeder |
| `sensor.adsb_receiver_max_range` | Furthest position heard (readsb only) |

The same figures are in the `receiver` attribute of `sensor.adsb_all_aircraft`.
They go unavailable while the feeder is down or adsb.fi is standing in for it.

To put them on a dashboard, see the [receiver panel](cards.md#receiver-panel).

Example: tell me when the message rate collapses.

```yaml
automation:
  - alias: "ADS-B receiver gone quiet"
    trigger:
      - platform: numeric_state
        entity_id: sensor.adsb_receiver_message_rate
        below: 5
        for: "00:10:00"
    action:
      - service: notify.notify
        data:
          message: "The ADS-B receiver has been under 5 messages a second for 10 minutes."
```

### Binary Sensors

#### `binary_sensor.adsb_military_aircraft_present`
- **Value**: `on` when military aircraft detected, `off` otherwise
- **Attributes**: Count and details of military aircraft detected
- **Use**: Trigger automations for military aircraft alerts

## Services

### Manual Control
```yaml
# Refresh aircraft data immediately
service: adsb_aircraft_tracker.refresh_data

# Test military detection with current data
service: adsb_aircraft_tracker.test_military_detection

# Get details for specific aircraft
service: adsb_aircraft_tracker.get_aircraft_details
data:
  hex_code: "abc123"

# Install voice assistant sentence triggers
service: adsb_aircraft_tracker.install_sentences

# Force a fresh military database download (and plane-alert-db, when
# notable aircraft are turned on)
service: adsb_aircraft_tracker.load_military_database

# Silence alert notifications for a while (see "Quiet hours and snooze" in notifications.md)
service: adsb_aircraft_tracker.snooze_alerts
data:
  duration: 120          # minutes; 0 turns the alerts back on
  alerts: [close_aircraft, overhead]   # leave out for all except emergency

# Update the aircraft types database from tar1090-db
service: adsb_aircraft_tracker.update_aircraft_types_database

# Export the logbook to config/adsb_aircraft_tracker/exports/ (see logbook.md)
service: adsb_aircraft_tracker.logbook_export
data:
  format: csv            # or json
  days: 30               # leave out for everything that is kept

# Clear the aircraft the logbook has seen; types and records are kept
service: adsb_aircraft_tracker.logbook_clear
data:
  confirm: true
  everything: false      # true also deletes the types and the records
```
