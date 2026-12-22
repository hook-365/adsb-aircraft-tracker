# Troubleshooting

[← Back to the README](../README.md) · [All documentation](README.md)

## No Aircraft Data
- Verify your ADSB feeder is accessible at the configured IP/port
- Test the URL manually: `http://YOUR_IP:8085/data/aircraft.json` (or wherever your source serves its JSON; see **Data Path** in [Configuration](configuration.md#initial-setup))
- "None of the data paths returned aircraft data" means the host answered but not at any standard path. Enter your source's path in the **Data Path** field
- Check Home Assistant logs for connection errors

## Notifications Not Working
- Verify mobile app device is selected in options
- Check notification permissions on your mobile device
- Test notifications with other Home Assistant integrations

## Database Issues
- Check `sensor.adsb_military_database_status` for database health
- Use the `load_military_database` service to force a fresh database download
- Notable aircraft: `sensor.adsb_notable_aircraft` shows `database_loaded`, `database_size` and `database_updated` for plane-alert-db; the same service reloads it
- The database also refreshes automatically every 24 hours
