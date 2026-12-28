# Offline data and provenance

The station index contains coordinates and matching metadata. The application reads the configured price file on the first request for a plan. Rebuilding the location indexes is optional.

| File | Source and transformation |
| --- | --- |
| `data/demo.csv` | Simulated retail prices from $2.90 to $4.15 per gallon, generated independently of the assessment file. Station labels use the indexed OPIS IDs. City and state approximate the nearest place in the GeoNames lookup. Use for testing only. |
| `data/fuel-prices-for-be-assessment.csv` | Original price file, supplied separately and excluded from Git. |
| `data/places.csv` and `data/zips.csv` | [GeoNames populated places](https://download.geonames.org/export/dump/) and [US ZIP codes](https://download.geonames.org/export/zip/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Filtered to the 50 states and DC, normalized and deduplicated by city and state. Some ZIP coordinates are approximate. |
| `data/us.geojson` and `data/states.json` | [US Census Bureau 2024 cartographic boundaries](https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_500k.zip). Union of states and DC, simplified for local endpoint checks. Very near borders and coastlines, classification can be approximate. |
| `data/station_locations.csv` | Fuel POIs and motorway junctions © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), via [Overpass](https://overpass-api.de/). This derived location database is provided under [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Includes the source OSM type and ID for each match. |
| `planner/static/vendor/leaflet/` | [Leaflet 1.9.4](https://leafletjs.com/), distributed with its [license](../planner/static/vendor/leaflet/LICENSE). The map uses standard OSM tiles under the [tile usage policy](https://operations.osmfoundation.org/policies/tiles/). |

## Station matching

The builder looks near the US city in the price sheet for an OSM fuel point with a matching normalized name, operator or brand. It checks available state tags and uses exit numbers near the city to distinguish branches. Where ramps match, a pump must be within 2.5 miles of a matching ramp. Otherwise a matching locality or a small search radius is required. The process rejects close competing matches and avoids assigning a single OSM object to multiple OPIS IDs.

Of the retained matches, 1,585 use an exit and 731 use locality or proximity. Matching is heuristic. Some brands have changed ownership, some exits are ambiguous and some facilities may be missing from OSM. An OSM object center can be different from the driveway. A future supplier feed with authoritative coordinates could replace this index using the same columns.

## Optional rebuild

Run from the project root in the activated environment. The two Overpass queries are one-time bulk extracts. Use a suitable Overpass instance, respect usage limits and reuse local files. No requests to Overpass occur during normal trip planning. Rebuilding with newer extracts can change coverage.

```sh
mkdir -p .cache
curl -fL https://download.geonames.org/export/dump/cities500.zip -o .cache/cities.zip
curl -fL https://download.geonames.org/export/zip/US.zip -o .cache/zips.zip
curl -fL https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_500k.zip -o .cache/states.zip
curl -f --compressed -A 'Rangeplan/1.0' --data-urlencode data@tools/fuel.ql https://overpass-api.de/api/interpreter -o .cache/pumps.txt
curl -f --compressed -A 'Rangeplan/1.0' --data-urlencode data@tools/exits.ql https://overpass-api.de/api/interpreter -o .cache/exits.txt
python -m pip install pyshp==3.2.0
python tools/boundaries.py .cache/states.zip
python tools/locations.py .cache
```

The rebuild script expects the original assessment CSV at its default path. Only the runtime supports a custom `PRICE_FILE`. Restart Django after replacing any lookup files.
