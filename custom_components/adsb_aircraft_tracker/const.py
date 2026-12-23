"""Constants for ADSB Aircraft Tracker integration."""
from datetime import timedelta

from .notable import GROUP_NAMES, GROUPS as NOTABLE_GROUPS

DOMAIN = "adsb_aircraft_tracker"

# Single source of truth for the version, together with manifest.json.
# Home Assistant reads manifest.json; our code (device sw_version, the
# route-lookup User-Agent, the card cache-buster) reads this constant.
# Bump BOTH with scripts/release.sh X.Y.Z — CI fails if they differ.
INTEGRATION_VERSION = "1.16.2"

# tar1090-db, the aircraft database tar1090 itself uses (rebuilt daily):
# registration, type, year and owner of every aircraft, and the military flag
AIRCRAFT_DB_URL = (
    "https://raw.githubusercontent.com/wiedehopf/tar1090-db"
    "/csv/aircraft.csv.gz"
)
MILITARY_DB_REFRESH_INTERVAL = timedelta(hours=24)

# plane-alert-db (sdr-enthusiasts, ODbL 1.0): the police, air ambulance,
# government, firefighting and coast guard groups (see notable.py). Downloaded
# only when the user turns the option on, refreshed with the military database.
PLANE_ALERT_DB_URL = (
    "https://raw.githubusercontent.com/sdr-enthusiasts/plane-alert-db"
    "/main/plane-alert-db.csv"
)

# Entity ids suggested for NEW installs (keyed by sensor_type, which is also
# each entity's translation_key). HA 2026.x otherwise prefixes the device
# name ("ADSB Tracker (<host>)") into generated ids, which broke every README
# example. Existing entities keep whatever id the registry already has; a
# second feeder gets "_2" suffixes. The dashboard card finds entities by
# device + translation_key, so it never depends on these.
SUGGESTED_OBJECT_IDS = {
    "closest_aircraft": "adsb_closest_aircraft",
    "top_aircraft": "adsb_nearest_5_aircraft",
    "all_aircraft": "adsb_all_aircraft",
    "military_details": "adsb_military_aircraft_details",
    "military_database_status": "adsb_military_database_status",
    "military_aircraft": "adsb_military_aircraft_present",
    "notable_aircraft": "adsb_notable_aircraft",
    "logbook_unique_today": "adsb_unique_aircraft_today",
    "logbook_types_seen": "adsb_types_seen",
    "logbook_new_types_today": "adsb_new_types_today",
    "logbook_record_furthest": "adsb_record_furthest",
    "logbook_record_lowest_overhead": "adsb_record_lowest_overhead",
    "receiver_message_rate": "adsb_receiver_message_rate",
    "receiver_local_message_rate": "adsb_receiver_local_message_rate",
    "receiver_remote_message_rate": "adsb_receiver_remote_message_rate",
    "receiver_signal": "adsb_receiver_signal",
    "receiver_peak_signal": "adsb_receiver_peak_signal",
    "receiver_noise": "adsb_receiver_noise",
    "receiver_strong_signals": "adsb_receiver_strong_signals",
    "receiver_gain": "adsb_receiver_gain",
    "receiver_samples_dropped": "adsb_receiver_samples_dropped",
    "receiver_max_range": "adsb_receiver_max_range",
}

# Configuration keys
CONF_ADSB_HOST = "adsb_host"
CONF_ADSB_PORT = "adsb_port"
CONF_ADSB_PATH = "adsb_path"
CONF_UPDATE_INTERVAL = "update_interval"
# Where the aircraft list comes from. Entries created before this option
# existed have no value and are local-only.
CONF_DATA_SOURCE = "data_source"
SOURCE_LOCAL = "local"
SOURCE_ADSBFI = "adsbfi"
SOURCE_LOCAL_FALLBACK = "local_fallback"
# Local feeder polled as usual, with adsb.fi's list (fetched on its own,
# slower clock) merged in: local wins per aircraft, adsb.fi adds the rest.
SOURCE_MERGED = "local_merged"
DATA_SOURCES = (SOURCE_LOCAL, SOURCE_ADSBFI, SOURCE_LOCAL_FALLBACK, SOURCE_MERGED)
DEFAULT_DATA_SOURCE = SOURCE_LOCAL

# adsb.fi open data (https://github.com/adsbfi/opendata): 1 request per
# second per user, personal non-commercial use, attribution with a link.
# We stay well under the limit and stop asking after a refusal.
ADSBFI_HOME_URL = "https://adsb.fi"
ADSBFI_ATTRIBUTION = "Data from adsb.fi"
ADSBFI_GLOBE_URL = "https://globe.adsb.fi/?icao={hex}"
# Fastest poll, in seconds, whenever adsb.fi can be the source of the list
ONLINE_MIN_INTERVAL = 10
# Pause after a 403/429/5xx when the reply carries no Retry-After
ONLINE_BACKOFF = timedelta(minutes=5)
# Search radius in nautical miles: used when no distance limit is set / the most adsb.fi serves
ONLINE_DEFAULT_RADIUS_NM = 50
ONLINE_MAX_RADIUS_NM = 250
# Fallback mode: local failures in a row before adsb.fi takes over, and how
# often the local feeder is tried again while it does
# Merged mode: seconds between adsb.fi requests (option, never below
# ONLINE_MIN_INTERVAL), and how old an adsb.fi-only position may be before
# the aircraft is left out of the merged list
CONF_ONLINE_INTERVAL = "online_interval"
# Optional second local list: tar1090's copy of a 978 MHz (UAT) receiver's
# aircraft.json. Blank = not read.
CONF_UAT_PATH = "uat_path"
UAT_SUGGESTED_PATH = "/tar1090/chunks/978.json"
# With no path set these are tried once, after the feeder first answers:
# tar1090 under /tar1090 (PiAware-style installs), tar1090 at the root
# (containers), then dump978-fa's own SkyAware978
UAT_PATH_CANDIDATES = (
    UAT_SUGGESTED_PATH,
    "/chunks/978.json",
    "/skyaware978/data/aircraft.json",
)
# Typed in place of a path: never look for a UAT list
UAT_OFF = "off"
# A 978 list this much older or newer than the feeder's own is left out
UAT_MAX_AGE = 60
DEFAULT_ONLINE_INTERVAL = 30
MAX_ONLINE_INTERVAL = 60
MERGED_MAX_POSITION_AGE = 60
FALLBACK_AFTER_FAILURES = 3
LOCAL_RETRY_INTERVAL = timedelta(seconds=60)
CONF_DISTANCE_LIMIT = "distance_limit"
CONF_NOTIFICATION_DEVICE = "notification_device"
CONF_EXTERNAL_URL = "external_url"
CONF_MILITARY_NOTIFICATIONS = "military_notifications"
CONF_CLOSE_AIRCRAFT_ENABLED = "close_aircraft_enabled"
CONF_CLOSE_AIRCRAFT_DISTANCE = "close_aircraft_distance"
CONF_CLOSE_AIRCRAFT_ALTITUDE = "close_aircraft_altitude"
CONF_EMERGENCY_NOTIFICATIONS = "emergency_notifications"
# Overhead alert: aircraft inside a cone around straight up. The angle is
# degrees away from straight up; max altitude 0 = no limit.
CONF_OVERHEAD_ENABLED = "overhead_enabled"
CONF_OVERHEAD_ANGLE = "overhead_angle"
CONF_OVERHEAD_MAX_ALTITUDE = "overhead_max_altitude"
# Watched aircraft: the user's own list of tail numbers, ICAO hex codes or
# callsigns, as one comma-separated string. Empty = no watchlist alert.
CONF_WATCHLIST = "watchlist"

# More ways onto the watchlist: ICAO type codes (B52, C17, B74* with a star
# for "anything starting with") and operator names (matched as part of the
# operator the feeder reports). Comma-separated strings like the list itself.
CONF_WATCHLIST_TYPES = "watchlist_types"
CONF_WATCHLIST_OPERATORS = "watchlist_operators"

# Notable aircraft (plane-alert-db): off until the user turns this on, which
# starts the download. Each group is then an alert kind of its own, with its
# own on/off option, wording, quiet hours and snooze.
CONF_NOTABLE_ENABLED = "notable_enabled"
DEFAULT_NOTABLE_ENABLED = False
# group -> option that turns its notifications on
NOTABLE_ALERT_OPTIONS = {group: f"{group}_notifications" for group in NOTABLE_GROUPS}
DEFAULT_NOTABLE_NOTIFICATIONS = False

# Logbook: a local history of what the receiver has seen (aircraft_logbook.py).
# Off until the user turns it on. Per-day rows older than the retention are
# deleted; the type list and the records are kept.
CONF_LOGBOOK_ENABLED = "logbook_enabled"
CONF_LOGBOOK_RETENTION_DAYS = "logbook_retention_days"
DEFAULT_LOGBOOK_ENABLED = False
DEFAULT_LOGBOOK_RETENTION_DAYS = 90
MAX_LOGBOOK_RETENTION_DAYS = 3650
# "New type" is only announced after this many days of logging, so the
# first days don't announce every A320
LOGBOOK_BASELINE_DAYS = 3
# Changes are written to disk this often (and on unload)
LOGBOOK_FLUSH_INTERVAL = timedelta(minutes=1)
# Fired on the event bus for every type the logbook sees for the first time
EVENT_NEW_TYPE = f"{DOMAIN}_new_type"
# The same moment as a notification: an alert kind of its own ("new_type"),
# with its own wording, quiet hours and snooze. Needs the logbook.
CONF_NEW_TYPE_NOTIFICATIONS = "new_type_notifications"
DEFAULT_NEW_TYPE_NOTIFICATIONS = False

# The alert kinds that existed before the notable groups; they share the
# first wording dialog
CORE_ALERT_KINDS = ("military", "close_aircraft", "overhead", "emergency", "watchlist")
# Every kind of alert, in the order they are listed in the dialogs
ALERT_KINDS = CORE_ALERT_KINDS + NOTABLE_GROUPS + ("new_type",)
# Plain names for messages about an alert kind ("Low aircraft alerts are off")
ALERT_KIND_NAMES = {
    "military": "Military aircraft",
    "close_aircraft": "Low aircraft",
    "overhead": "Overhead",
    "emergency": "Emergency squawk",
    "watchlist": "Watched aircraft",
    "ems": "Air ambulance",
    "police": "Police aircraft",
    "government": "Government aircraft",
    "fire": "Firefighting aircraft",
    "coastguard": "Coast guard aircraft",
    "new_type": "New aircraft type",
}
assert set(ALERT_KIND_NAMES) == set(ALERT_KINDS) and set(NOTABLE_GROUPS) <= set(GROUP_NAMES)

# Custom alert wording: alert kind -> (title option, message option).
# Empty or unset means the built-in text.
ALERT_TEXT_OPTIONS = {
    kind: (f"{kind}_title", f"{kind}_message") for kind in ALERT_KINDS
}

# Quiet hours: between start and end (local time, may run past midnight) the
# alert kinds listed in CONF_QUIET_ALERTS send no notification. The event
# still fires, so automations keep working.
CONF_QUIET_ENABLED = "quiet_hours_enabled"
CONF_QUIET_START = "quiet_hours_start"
CONF_QUIET_END = "quiet_hours_end"
CONF_QUIET_ALERTS = "quiet_hours_alerts"
DEFAULT_QUIET_ENABLED = False
DEFAULT_QUIET_START = "22:00:00"
DEFAULT_QUIET_END = "07:00:00"
# Emergencies and the user's own watchlist come through unless they say otherwise
DEFAULT_QUIET_ALERTS = ["military", "close_aircraft", "overhead", *NOTABLE_GROUPS, "new_type"]
# How long the "Snooze" button on a notification silences that kind of alert;
# 0 = no snooze button
CONF_SNOOZE_MINUTES = "snooze_minutes"
DEFAULT_SNOOZE_MINUTES = 60
MAX_SNOOZE_MINUTES = 1440

# Fired on the Home Assistant event bus for every alert, sent or silenced
EVENT_ALERT = f"{DOMAIN}_alert"
# Contact (email or URL) sent to adsb.im in the User-Agent of route lookups.
# They ask callers for one; empty = the project URL only, never the author's.
CONF_ROUTE_API_CONTACT = "route_api_contact"
# Display units: auto (distance follows Home Assistant, altitude in feet,
# speed in knots), aeronautical, imperial or metric. See units.py.
CONF_UNITS = "units"
DEFAULT_UNITS = "auto"
# Aircraft photos from planespotters.net (nearest aircraft + military)
CONF_AIRCRAFT_PHOTOS = "aircraft_photos"

# Default values
DEFAULT_ADSB_PORT = 8085
DEFAULT_ADSB_PATH = "/data/aircraft.json"

# Paths probed in order when the user leaves the data path blank. Covers
# readsb/tar1090 (bare and under a subpath), FlightAware SkyAware/dump1090-fa,
# and adapters that serve aircraft.json directly or at the root.
ADSB_PATH_CANDIDATES = (
    DEFAULT_ADSB_PATH,
    "/tar1090/data/aircraft.json",
    "/skyaware/data/aircraft.json",
    "/dump1090-fa/data/aircraft.json",
    "/dump1090/data/aircraft.json",
    "/aircraft.json",
    "/",
)
DEFAULT_UPDATE_INTERVAL = 10
DEFAULT_DISTANCE_LIMIT = 0
DEFAULT_MILITARY_NOTIFICATIONS = True
DEFAULT_CLOSE_AIRCRAFT_ENABLED = True
DEFAULT_CLOSE_AIRCRAFT_DISTANCE = 2.0
DEFAULT_CLOSE_AIRCRAFT_ALTITUDE = 3000
DEFAULT_EMERGENCY_NOTIFICATIONS = True
DEFAULT_OVERHEAD_ENABLED = False
DEFAULT_OVERHEAD_ANGLE = 15
DEFAULT_OVERHEAD_MAX_ALTITUDE = 0
# Diagram of the overhead cone, served for the notification options dialog
OVERHEAD_DIAGRAM_URL = f"/{DOMAIN}/overhead-cone.svg"
DEFAULT_AIRCRAFT_PHOTOS = True

# ICAO 3-letter airline codes to spoken names for TTS
AIRLINE_CODE_MAP = {
    "AAL": "American",
    "AAR": "Asiana",
    "AAY": "Allegiant",
    "ABX": "ABX Air",
    "ACA": "Air Canada",
    "AFR": "Air France",
    "AIC": "Air India",
    "AJT": "Amerijet",
    "AMF": "Ameriflight",
    "AMX": "Aeromexico",
    "ANA": "All Nippon",
    "ANZ": "Air New Zealand",
    "ASA": "Alaska",
    "ASH": "Mesa",
    "ATN": "Air Transport International",
    "AUA": "Austrian",
    "AVA": "Avianca",
    "AWI": "Air Wisconsin",
    "AZU": "Azul",
    "BAW": "British Airways",
    "CAL": "China Airlines",
    "CCA": "Air China",
    "CES": "China Eastern",
    "CJT": "Cargojet",
    "CKS": "Kalitta Air",
    "CLX": "Cargolux",
    "CMP": "Copa",
    "CPA": "Cathay Pacific",
    "CSN": "China Southern",
    "DAL": "Delta",
    "DLH": "Lufthansa",
    "EDV": "Endeavor",
    "EIN": "Aer Lingus",
    "EJA": "NetJets",
    "ELY": "El Al",
    "ENY": "Envoy",
    "ETD": "Etihad",
    "ETH": "Ethiopian",
    "EVA": "EVA Air",
    "EZY": "easyJet",
    "FDX": "FedEx",
    "FFT": "Frontier",
    "FIN": "Finnair",
    "FLE": "Flair",
    "GJS": "GoJet",
    "GLO": "Gol",
    "GTI": "Atlas Air",
    "HAL": "Hawaiian",
    "IBE": "Iberia",
    "ICE": "Icelandair",
    "JAL": "Japan Airlines",
    "JBU": "JetBlue",
    "JIA": "PSA Airlines",
    "JZA": "Jazz",
    "KAL": "Korean Air",
    "KAP": "Cape Air",
    "KLM": "KLM",
    "LOT": "LOT Polish",
    "LXJ": "Flexjet",
    "MXY": "Breeze",
    "NAX": "Norwegian",
    "NKS": "Spirit",
    "PAC": "Polar Air Cargo",
    "PDT": "Piedmont",
    "POE": "Porter",
    "QFA": "Qantas",
    "QTR": "Qatar Airways",
    "QXE": "Horizon Air",
    "ROU": "Air Canada Rouge",
    "RPA": "Republic",
    "RYR": "Ryanair",
    "SAS": "SAS",
    "SCX": "Sun Country",
    "SIA": "Singapore Airlines",
    "SKW": "SkyWest",
    "SVA": "Saudia",
    "SWA": "Southwest",
    "SWG": "Sunwing",
    "SWR": "Swiss",
    "TAP": "TAP Air Portugal",
    "THY": "Turkish",
    "TSC": "Air Transat",
    "UAE": "Emirates",
    "UAL": "United",
    "UPS": "UPS",
    "VIR": "Virgin Atlantic",
    "VIV": "Viva Aerobus",
    "VOI": "Volaris",
    "VXP": "Avelo",
    "WEN": "WestJet Encore",
    "WJA": "WestJet",
    "WZZ": "Wizz Air",
}

# Aviation abbreviations to keep uppercase during title-casing
AVIATION_ABBREVIATIONS = {
    "ERJ", "CRJ", "ATR", "EMB", "MD", "DC", "DHC",
    "BAE", "RJ", "SF", "PC", "TBM", "SR",
    "E75", "E70", "E90", "E45",
    "II", "III", "IV", "MAX", "ER", "LR",
}

# Maps spoken aircraft type words to filter criteria
# "engine_type" values come from the ICAO types database field
# "category_prefix" matches the first char of the ICAO aircraft_type code
AIRCRAFT_TYPE_KEYWORDS = {
    "helicopter": {
        "terms": ["helicopter", "helicopters", "chopper", "choppers", "heli", "helis", "rotorcraft"],
        "category_prefix": "H",
        "description_keywords": ["HELICOPTER"],
    },
    "jet": {
        "terms": ["jet", "jets", "airliner", "airliners"],
        "engine_type": "Jet",
        "description_keywords": [],
    },
    "turboprop": {
        "terms": ["turboprop", "turboprops", "prop", "props", "propeller"],
        "engine_type": "Turboprop",
        "description_keywords": [],
    },
    "piston": {
        "terms": ["piston", "cessna", "small plane", "small planes", "light aircraft"],
        "engine_type": "Piston",
        "description_keywords": ["CESSNA", "PIPER", "BEECH", "CIRRUS", "MOONEY"],
    },
}
