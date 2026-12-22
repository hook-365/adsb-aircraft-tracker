#!/usr/bin/env bash
# Rebuild the airport outlines of the radar card: scripts/update-airports.sh
#
# Downloads OurAirports' airports.csv and runways.csv (public domain,
# https://ourairports.com/data/) once each and writes
#   custom_components/adsb_aircraft_tracker/frontend/airports.json
# which the radar card fetches from Home Assistant itself; nothing is asked
# of OurAirports at runtime.
#
# Kept: large and medium airports, plus any other open airport with a
# hard-surface runway of at least 2,000 m. Closed airports, heliports and
# seaplane bases are left out, and so are closed runways and runways without
# coordinates for both ends.
#
# File format (arrays, not keys, to keep it small):
#   {"source": ..., "license": ..., "generated": "YYYY-MM-DD",
#    "airports": [[ident, iata, name, lat, lon, size, [[lat1, lon1, lat2, lon2], ...]], ...]}
#   size: 2 large, 1 medium, 0 other. Coordinates have 4 decimals (about 11 m).
#
# Run it by hand now and then (airports change slowly), then commit the file.
set -euo pipefail
cd "$(dirname "$0")/.."
out=custom_components/adsb_aircraft_tracker/frontend/airports.json
python3 - "$out" <<'PY'
import csv, datetime, io, json, sys, urllib.request

BASE = "https://davidmegginson.github.io/ourairports-data/"
MIN_HARD_RUNWAY_FT = 6562  # 2,000 m
HARD = ("ASP", "CON", "BIT", "PEM", "TAR", "PAV", "MAC")
SIZES = {"large_airport": 2, "medium_airport": 1, "small_airport": 0}


def rows(name):
    request = urllib.request.Request(BASE + name, headers={"User-Agent": "adsb-aircraft-tracker build script"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return list(csv.DictReader(io.StringIO(response.read().decode("utf-8-sig"))))


def number(text):
    try:
        return round(float(text), 4)
    except (TypeError, ValueError):
        return None


runways = {}   # airport ident -> [[lat1, lon1, lat2, lon2], ...]
hard = set()   # airports with a long hard-surface runway
for row in rows("runways.csv"):
    if row.get("closed") == "1":
        continue
    ident = row["airport_ident"]
    surface = (row.get("surface") or "").upper()
    try:
        length = float(row.get("length_ft") or 0)
    except ValueError:
        length = 0
    if length >= MIN_HARD_RUNWAY_FT and surface.startswith(HARD):
        hard.add(ident)
    ends = [number(row.get(key)) for key in (
        "le_latitude_deg", "le_longitude_deg", "he_latitude_deg", "he_longitude_deg")]
    if None not in ends and ends[:2] != ends[2:]:
        runways.setdefault(ident, []).append(ends)

airports = []
for row in rows("airports.csv"):
    size = SIZES.get(row["type"])
    if size is None or (size == 0 and row["ident"] not in hard):
        continue
    lat, lon = number(row["latitude_deg"]), number(row["longitude_deg"])
    if lat is None or lon is None:
        continue
    name = row["name"]
    for word in (" International Airport", " Regional Airport", " Municipal Airport", " Airport"):
        if name.endswith(word):
            name = name[: -len(word)]
            break
    airports.append([
        row["ident"], row.get("iata_code") or "", name[:40], lat, lon, size,
        runways.get(row["ident"], []),
    ])
airports.sort(key=lambda a: a[0])

data = {
    "source": "OurAirports (https://ourairports.com/data/)",
    "license": "Public domain",
    "generated": datetime.date.today().isoformat(),
    "airports": airports,
}
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    f.write("\n")
counts = [sum(1 for a in airports if a[5] == size) for size in (2, 1, 0)]
print(f"{len(airports)} airports (large {counts[0]}, medium {counts[1]}, other {counts[2]}), "
      f"{sum(len(a[6]) for a in airports)} runways")
PY
echo "wrote $out ($(wc -c < "$out") bytes)"
