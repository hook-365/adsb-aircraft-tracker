# Configuration

[← Back to the README](../README.md) · [All documentation](README.md)

## Initial Setup

Setup first asks for the **Data source**:

- **Local feeder** (default): your own dump1090, tar1090 or compatible feeder on your network.
- **adsb.fi**: no receiver needed. The aircraft around your Home Assistant home location come from [adsb.fi](https://adsb.fi); see [Using adsb.fi](#using-adsbfi). Setup then only asks for the update interval and the distance limit.
- **Local feeder, adsb.fi as fallback**: your feeder is used. After three failed polls in a row adsb.fi takes over, the feeder is tried again every 60 seconds, and the integration switches back as soon as it answers.
- **Local feeder + adsb.fi (merged)**: your feeder is polled as usual, and adsb.fi adds the aircraft beyond your receiver's reach, on its own **adsb.fi Refresh** setting (default `30` seconds, `10` to `60`). See [Using adsb.fi](#using-adsbfi).

With a local feeder, in any of these modes:

1. **ADSB Host**: IP address of your dump1090/tar1090 feeder (e.g., `192.168.1.100`)
2. **ADSB Port**: Port number (default: `8085`)
3. **Data Path** (optional): Leave blank to auto-detect. Setup tries `/data/aircraft.json` (tar1090/readsb), `/tar1090/data/aircraft.json`, `/skyaware/data/aircraft.json`, `/dump1090-fa/data/aircraft.json`, `/dump1090/data/aircraft.json`, `/aircraft.json`, then `/`, and keeps the first one that returns aircraft JSON. Set it explicitly for adapters that serve data somewhere else.
4. **Update Interval**: How often to fetch data (default: `10` seconds; never under 10 seconds with adsb.fi alone or as fallback. In the merged mode this is your feeder's rate, and adsb.fi has its own)
5. **Distance Limit**: Aircraft range in miles, or kilometers if Home Assistant is set to metric (`0` = unlimited)

Any source that returns readsb-style JSON (a top-level `"aircraft"` list with `hex`, `lat`/`lon`, `alt_baro`, `gs`, `track`, `flight`) works, including bridges from other services. Older dump1090 builds that use the legacy field names `altitude`, `speed` and `vert_rate` (such as the dump1090 bundled in the Flightradar24 feeder image) are read too. The content type doesn't matter; `text/plain` is accepted.

## Using adsb.fi

[adsb.fi](https://adsb.fi) is a community network of ADS-B receivers that shares its data openly. With it as the data source, everything works without a receiver of your own.

- Their [open data](https://github.com/adsbfi/opendata) is for personal, non-commercial use.
- The data is credited: the sensors carry the attribution **Data from adsb.fi**, and the dashboard cards show it with a link to [adsb.fi](https://adsb.fi), only while adsb.fi data is in the list.
- One Home Assistant asks adsb.fi for the aircraft list at most every 10 seconds, however many trackers you have set up and however often they are reloaded, with a User-Agent that names this integration. If adsb.fi refuses a request or answers with an error, every request to adsb.fi stops for a while, the voice assistant's callsign lookup included: five minutes, or the wait adsb.fi names, between one minute and one hour. A Home Assistant restart forgets a pause in progress, which costs adsb.fi one more request.
- The area asked for is your distance limit around home, 50 nautical miles when the limit is `0`, and never more than 250 nautical miles.
- Alerts for very close or low aircraft can be less precise than with a local receiver: positions are refreshed every 10 seconds at best.
- The [logbook](logbook.md) works, except that positions from adsb.fi never set the furthest record, which measures your own receiver.
- You can change the data source later in **CONFIGURE → Basic Connection & Data Settings**. An entry set up for adsb.fi only has no feeder address; to use a local feeder, add the integration again.

**Merged mode.** With **Local feeder + adsb.fi (merged)** your receiver always wins: nothing it reports about an aircraft is replaced. adsb.fi fills in what it lacks (a callsign, a type, a position for an aircraft your receiver hears but can't place) and adds the aircraft your receiver doesn't hear at all.

- Your feeder is polled at the update interval; adsb.fi's list is fetched on the **adsb.fi Refresh** setting (default 30 seconds, 10 to 60). Positions from adsb.fi can lag by about that much; the aircraft your receiver hears are unaffected.
- A position that was already older than 60 seconds when adsb.fi answered is left out. What adsb.fi sent stays in the list until the next refresh; if adsb.fi stops answering it is asked again every 10 seconds, and its aircraft are dropped after two refresh intervals.
- Expect more aircraft than with your feeder alone, and so more alerts. Set a distance limit if that is too many.
- adsb.fi's aircraft appear from the second poll after a start. If adsb.fi is down you get your feeder's list alone; if your feeder is down, adsb.fi takes over as in the fallback mode, still fetched on the **adsb.fi Refresh** setting.
- Every aircraft has a `source` attribute (`local`, `adsbfi`, or `local+adsbfi` for a local aircraft completed by adsb.fi), and the nearest-aircraft card marks the ones only adsb.fi sees with a small **adsb.fi**.

If you can run a receiver, please [feed adsb.fi](https://adsb.fi): the data exists because people do.

## UAT (978 MHz) receivers

Some US feeders have a second receiver for 978 MHz (UAT), which small general-aviation aircraft use below 18,000 ft. Where that receiver feeds readsb (ultrafeeder, adsb.im images), its aircraft are already in the list and there is nothing to set.

With a PiAware-style setup (dump1090-fa and dump978-fa side by side, tar1090 showing both through `ENABLE_978=yes`), the 978 aircraft are in a list of their own. The integration finds it by itself: once at each start, after your feeder first answers, it looks on the same host and port for

1. `/tar1090/chunks/978.json` (tar1090's copy, PiAware-style installs)
2. `/chunks/978.json` (tar1090 at the root, as in containers)
3. `/skyaware978/data/aircraft.json` (dump978-fa's SkyAware978)

and uses the first that answers with an aircraft list. A feeder without UAT answers "not found" three times and is not asked again until the next start.

- Each poll then reads both lists. An aircraft heard on both frequencies keeps its 1090 MHz record.
- UAT aircraft are marked **UAT** in the nearest-aircraft list, have `uat: true` in the sensors' attributes, and are counted in a **UAT** tile on the stats card and in the `uat_count` attribute of `sensor.adsb_all_aircraft`.
- The [logbook](logbook.md) counts them too: the logbook card shows "12 on UAT" next to today's count, the unique-today sensor has a `uat_today` attribute, and the export has a `uat` column. An aircraft counts once it has been heard on 978 MHz only, even if 1090 picks it up later that day.
- They often send no callsign, registration or type. Those are filled in from the aircraft database where the aircraft is in it.
- If the 978 list can't be read, or has stopped updating for a minute, you get your 1090 list alone and one warning in the log.
- **CONFIGURE → Basic Connection & Data Settings** tries the paths as it opens and lists each one with a ✅ and its aircraft count, or a ❌ and why (not found, no answer, not an aircraft list), so you can see what works on your feeder. Under **UAT (978 MHz) Data Path** enter a path if yours is somewhere else (it is checked before it is saved), or `off` to never look.

## Receiver stats

Nothing to set up: the integration looks for `stats.json` next to your
feeder's aircraft list (for `/tar1090/data/aircraft.json`, that is
`/tar1090/data/stats.json`) and reads it once a minute. The path check under
**CONFIGURE → Basic Connection & Data Settings** shows whether it was found
and what it reports. See [Receiver sensors](entities.md#receiver-sensors).

## Units

Go to **CONFIGURE → Units** to choose how distance, altitude and speed are shown:

| Setting | Distance | Altitude | Speed |
|---|---|---|---|
| Automatic (default) | miles or kilometers, following Home Assistant | feet | knots |
| Aeronautical | nautical miles | feet | knots |
| Imperial | miles | feet | miles per hour |
| Metric | kilometers | meters | kilometers per hour |

The choice applies to the dashboard cards, notifications, voice answers, and the range and alert thresholds in the options (they are shown and entered in your units).

The sensor attributes `distance_mi`, `altitude_ft` and `speed_kts` always stay in miles, feet and knots, so automations that compare them keep working whatever you pick. For text in your units, use `distance_display`, `altitude_display` and `speed_display`.

## Flightradar24 Receivers

A local Flightradar24 receiver doesn't serve `aircraft.json` itself. Brian O'Hern's [FR24 dump1090 Bridge](https://github.com/brian-r-ohern/fr24-dump1090-bridge) is a Home Assistant app that polls the receiver's local `/flights.js` feed and republishes it at `/data/aircraft.json`. Position, altitude, speed, heading, callsign and Mode-S hex are translated conservatively, and aircraft without a position stay in the feed (they count toward totals but not closest/nearest).

1. **Settings → Apps → Install app**, open the repository menu and add `https://github.com/brian-r-ohern/fr24-dump1090-bridge`
2. Install **FR24 dump1090 Bridge**, enter your receiver's host, port, username and password, and start it
3. Set up this integration with **ADSB Host** = the hostname on the bridge's **Info** page, **Port** = `8085`, and leave **Data Path** blank

## Advanced Options

After initial setup, click **CONFIGURE** on your integration to access advanced options:

- **Devices for alerts**: one or more notify services. Phones with the Home Assistant mobile app and any [notify groups](https://www.home-assistant.io/integrations/group/#notify-groups) you have defined are listed; every alert goes to all of them
- **External URL**: website an alert opens when tapped. Defaults to your feeder. Put `{hex}`, `{flight}` or `{registration}` in it to open that aircraft, e.g. `https://my-tar1090/?icao={hex}`
- **Overhead alerts** (default off), **Overhead angle** (default 15°) and **Overhead maximum altitude** (default no limit):: see [Overhead](notifications.md#overhead)
- **Watched Aircraft** (default empty): your own list of tail numbers, ICAO hex codes or callsigns to be alerted about; see [Watched aircraft](notifications.md#watched-aircraft)
- **Notable Aircraft** (default off): police, air ambulance, government, firefighting and coast guard aircraft, with an alert per group; see [Notable aircraft](notifications.md#notable-aircraft)
- **Logbook** (default off) and **Keep per-day details for** (default 90 days): a local history of what your receiver has seen; see [Logbook](logbook.md)
- **Update Interval**: Adjust data refresh frequency
- **Distance Limit**: Set maximum tracking range
- **Aircraft photos** (default on): look up a photo of each nearby, military or notable airframe on [planespotters.net](https://www.planespotters.net) for the cards and notifications. One request per newly seen airframe, nearest five plus military only, cached 24 hours either way; photographer credit and a link to the photo page are shown, as their API terms ask. The route lookup contact below is sent in the User-Agent here too.
- **Route lookup contact** (optional): email or URL sent to [adsb.im](https://adsb.im) in the User-Agent of flight-route lookups (`adsb-aircraft-tracker/<version> (+repo; contact)`). adsb.im is a one-person hobby service and asks callers to identify themselves; empty sends only the project URL.
