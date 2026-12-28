# RangePlanner

RangePlanner is a Django API for planning fuel purchases on US road trips. Give it a start and finish and it returns an interactive map, a GeoJSON route, the gallons to buy at each stop and the total cost in USD. The planner accounts for **500 miles of range**, **10 mpg** and a **50-gallon tank**.

[Quick start](#quick-start) · [API](#api) · [Postman and tests](#postman-and-tests) · [How it works](#how-it-works) · [Data sources](docs/data.md)

![Chicago to Denver on the interactive map, with three example fuel stops in Iowa, Nebraska and Colorado](docs/route.png)

In this example, the vehicle drives **1,006.6 miles** from Chicago to Denver. The departure fuel costs **$159.50**, and three further purchases cost **$148.72**. The **$308.22** total uses the simulated prices included in this repository.

## Quick start

Use Python 3.12 or 3.13. The project pins Django 6.1.4 and its other direct dependencies in [requirements.txt](requirements.txt). No API key, database or migrations are required. Routing and map tiles require internet access.

```sh
git clone https://github.com/priyank-danavle/RangePlanner.git
cd RangePlanner
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
PRICE_FILE=data/demo.csv python manage.py runserver 127.0.0.1:8741
```

Open the [interactive planner](http://127.0.0.1:8741/) or the [Chicago to Denver JSON response](http://127.0.0.1:8741/api/route/?start=Chicago%2C+IL&finish=Denver%2C+CO). Each numbered stop on the map shows the gallons, price and cost of that purchase.

### Use the supplied fuel prices

The public [demo CSV](data/demo.csv) contains simulated prices for all 2,316 indexed station locations. The original assessment CSV stays local. To run with the original prices, stop the demo server, place the supplied CSV at `data/fuel-prices-for-be-assessment.csv` and run the following command in the activated environment.

```sh
python manage.py runserver 127.0.0.1:8741
```

Alternatively, set `PRICE_FILE` to the path of your CSV. The file must include `OPIS Truckstop ID`, `Truckstop Name`, `Address`, `City`, `State` and `Retail Price` in USD per gallon. Only IDs in [the station index](data/station_locations.csv) can be routed. Restart the server after changing files. A missing or unusable price file returns HTTP 503, so the app never silently substitutes demo prices.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/route/` | Plan a trip from a JSON body |
| `GET` | `/api/route/?start=02108&finish=10001` | Plan the same way using query parameters |
| `GET` | `/api/places/?q=den` | Return up to six location suggestions |
| `GET` | `/` | Open the map, optionally with `start` and `finish` in the URL |

Both endpoints of the trip are required strings. Use a US city and state such as `Chicago, IL`, a five-digit ZIP such as `02108`, or decimal latitude and longitude such as `39.7392,-104.9903`. Include the state for ambiguous city names. Street addresses are unsupported.

```sh
curl -sS http://127.0.0.1:8741/api/route/ \
  -H 'Content-Type: application/json' \
  -d '{"start":"Chicago, IL","finish":"Denver, CO"}'
```

### Example response

These selected fields come from the demo trip above. The route and exact amounts can change as the road network changes.

```json
{
  "start": "Chicago, IL",
  "finish": "Denver, CO",
  "map_url": "http://127.0.0.1:8741/?start=Chicago%2C+IL&finish=Denver%2C+CO",
  "distance_miles": 1006.635,
  "leg_miles": [228.369, 253.604, 492.239, 32.423],
  "fuel_gallons": 100.66346,
  "en_route_cost_usd": 148.72,
  "total_fuel_cost_usd": 308.22,
  "cached": false,
  "routing_calls": 2
}
```

The full response also includes the following fields.

| Field | Meaning |
| --- | --- |
| `fuel_stops` | Ordered stops with station IDs, addresses, coordinates, price per gallon, arrival fuel, gallons to buy, receipt amount and an OpenStreetMap link |
| `departure_fuel` | Gallons purchased at the start, the price estimate and its source |
| `geometry` | GeoJSON LineString in **longitude, latitude** order, simplified for display |
| `driving_minutes` | Estimated time on the road, excluding time at the pump |
| `vehicle` | Range, fuel economy and tank capacity used for the calculation |

### Errors

The API returns a JSON error with a stable code and a readable message. For example, a trip starting in Toronto, Ontario returns HTTP 400.

```json
{"error":{"code":"invalid_state","message":"Use a U.S. state for start."}}
```

| HTTP status | Cause |
| --- | --- |
| 400 | Missing, malformed, ambiguous, non-US or identical endpoints |
| 405, 413, 415 | Unsupported method, request body over 8 KiB or unsupported content type |
| 422 | No route, excessive distance from a road, insufficient station coverage or an unverified leg over 500 miles |
| 502, 503, 504 | Invalid routing response, rate limit, unavailable price data or upstream timeout |

## Postman and tests

Import the [Postman collection](docs/Rangeplan.postman_collection.json) into Postman Desktop. With Django running, use **Run collection** in the listed order. The `baseUrl` variable defaults to `http://127.0.0.1:8741`. The four requests check a multi-stop trip, a cached repeat, a short trip and a non-US endpoint. Open the returned `map_url` in a browser to inspect a trip.

To run the same 12 assertions from a terminal with Node.js installed, use Newman.

```sh
npx --yes newman@6 run docs/Rangeplan.postman_collection.json
```

The Django suite runs offline without the original CSV or a running server.

```sh
python manage.py check
python manage.py test
```

The [optimizer tests](tests/test_optimizer.py) compare the algorithm with exhaustive search on 120 seeded small trips. The [API tests](tests/test_api.py) cover geocoding, price matching, request validation, route verification, upstream errors and caching.

## How it works

1. **Resolve the endpoints.** [Local lookups](planner/locations.py) use GeoNames and US Census boundaries. [The station catalog](planner/stations.py) joins prices to coordinates by OPIS ID and builds a Shapely spatial index once per process.
2. **Find candidate stations.** [OSRM](https://project-osrm.org/) supplies the direct route. For trips over 500 miles, [the routing module](planner/routing.py) projects stations onto the full road geometry and converts their positions to road miles. It searches within three miles of the route and widens to eight miles if needed.
3. **Choose purchases.** [Dynamic programming](planner/optimizer.py) compares the fuel cost of moving forward through candidate stations, including estimated detours. Each one-way detour is modeled as 0.35 miles plus 1.4 times the offset from the route. A cheaper pump can justify a longer detour. The algorithm keeps the lowest cost for each possible arrival fuel level.
4. **Verify and bill.** [The planning service](planner/service.py) sends all selected stops as waypoints in one request. If a leg exceeds 500 miles, it can retry once with a 480-mile planning limit. It rejects any plan that still exceeds range. Using measured road distances, it buys enough to reach the next cheaper or equally priced stop when possible. It uses decimal arithmetic and rounds every receipt to cents before summing.

### Routing calls and performance

| Request | Calls to OSRM |
| --- | ---: |
| Cached trip | 0 |
| Trip within one tank | 1 |
| Longer trip with verified stops | 2 |
| Longer trip requiring another verification | 3 |

Successful plans are cached by ordered coordinate pair for one hour. Within a process, identical simultaneous requests share one calculation. The map reuses the same cache. Browser requests for map tiles are separate from routing calls.

### Assumptions and limits

- The vehicle leaves with enough fuel for the trip or a full tank, whichever is smaller. The initial price comes from the nearest matched station within 50 straight-line miles, or the median of all matched prices if none is nearby. The trip starts at the requested location.
- The original file has 8,151 rows and 6,626 unique US station IDs. Where multiple prices lack timestamps, the lowest quote wins. The [offline matching process](docs/data.md) located 2,316 stations. Missing or approximate matches can affect coverage.
- The cost estimate optimizes purchases along the selected route. It does not search every alternative road. The verified distance includes station detours. The model assumes no reserve, idling, tolls or time spent refueling.
- Both endpoints must be in the US. A route may cross a border. The OSRM driving profile does not check commercial vehicle restrictions. Verify station access, availability and current prices before traveling.

### Configuration

The default [OSRM demo server](https://github.com/Project-OSRM/osrm-backend/wiki/Demo-server) is suitable for light testing. This client limits requests to one per second per process. For a higher-traffic deployment, set `OSRM_URL` to a dedicated server, add shared caching and rate limiting, configure `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS`, set `DJANGO_DEBUG=0` and serve collected static files. OSRM receives route coordinates. The browser requests tiles for the visible map area from OpenStreetMap.

Routing by [OSRM](https://project-osrm.org/), map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), locations by [GeoNames](https://www.geonames.org/) and map rendering by [Leaflet](https://leafletjs.com/). See [data sources, licenses and rebuild instructions](docs/data.md).
