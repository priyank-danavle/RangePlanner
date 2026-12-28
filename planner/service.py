"""Plan on the direct route, then verify the actual drive through the chosen stations."""

from decimal import Decimal
from itertools import accumulate
from threading import Lock

from django.conf import settings
from django.core.cache import cache

from .errors import PlanError
from .optimizer import MPG, RANGE, choose, purchases
from .routing import corridor, drive
from .stations import catalog

# Coalesce identical cold requests without serializing unrelated trips.
_locks = [Lock() for _ in range(64)]


def plan(start, finish):
    if start.xy == finish.xy:
        raise PlanError("same_location", "Choose a different finish location.")
    key = f"plan:v1:{start.lon},{start.lat}:{finish.lon},{finish.lat}"
    with _locks[hash(key) % len(_locks)]:
        result = cache.get(key)
        if result is not None:
            return result, True
        result = compute(start, finish)
        cache.set(key, result, settings.ROUTE_CACHE_SECONDS)
        return result, False


def select_route(start, finish, stations):
    direct = drive([start, finish])
    if direct.distance <= RANGE:
        return direct, [], 1
    candidates = corridor(direct, stations)
    stops = choose(candidates, direct.distance)
    if stops is None:
        candidates = corridor(direct, stations, width=8)
        stops = choose(candidates, direct.distance)
    if stops is None:
        raise PlanError(
            "insufficient_coverage",
            "No sequence of matched fuel stations bridges this route within 500 miles.",
            422,
        )
    for calls in (2, 3):
        route = drive([start, *(c.station.xy for c in stops), finish])
        if max(route.legs) <= RANGE:
            return route, stops, calls
        if calls == 2:
            # A longer real access road may invalidate an estimated leg.
            safe = choose(candidates, direct.distance, capacity=RANGE - 20)
            if not safe or safe == stops:
                break
            stops = safe
    raise PlanError(
        "range_exceeded",
        "Unable to verify a drive with every leg within 500 miles.",
        422,
    )


def compute(start, finish):
    stations = catalog()
    route, stops, calls = select_route(start.xy, finish.xy, stations)
    price, source = stations.origin_quote(start.xy)
    items = purchases(route.legs, [price, *(stop.station.price for stop in stops)])
    origin_gal, origin_cost, _ = items[0]
    on_road = sum((cost for _, cost, _ in items[1:]), Decimal(0))
    markers = []
    paid_legs = []
    last_stop = 0
    for i, (distance, candidate) in enumerate(
        zip(accumulate(route.legs[:-1]), stops, strict=True), 1
    ):
        gallons, cost, balance = items[i]
        if not gallons:
            continue
        paid_legs.append(round(distance - last_stop, 3))
        last_stop = distance
        s = candidate.station
        markers.append(
            {
                "number": len(markers) + 1,
                "opis_id": s.id,
                "name": s.name,
                "address": s.address,
                "city": s.city,
                "state": s.state,
                "coordinates": s.xy,
                "at_mile": round(distance, 3),
                "price_per_gallon": float(s.price),
                "arrival_gallons": round(float(balance), 5),
                "gallons": round(float(gallons), 5),
                "cost_usd": float(cost),
                "location_match": s.match,
                "osm_url": "https://www.openstreetmap.org/" + s.osm,
            }
        )
    return {
        "routing_calls": calls,
        "distance_miles": round(route.distance, 3),
        "driving_minutes": round(route.seconds / 60),
        "fuel_gallons": round(route.distance / MPG, 5),
        "total_fuel_cost_usd": float(origin_cost + on_road),
        "en_route_cost_usd": float(on_road),
        "departure_fuel": {
            "gallons": float(origin_gal.quantize(Decimal("0.00001"))),
            "price_per_gallon": float(price),
            "cost_usd": float(origin_cost),
            "price_source": source,
        },
        "vehicle": {"mpg": MPG, "range_miles": RANGE, "tank_gallons": RANGE // MPG},
        "fuel_stops": markers,
        "leg_miles": [*paid_legs, round(route.distance - last_stop, 3)],
        "attribution": "OSRM · © OpenStreetMap contributors · GeoNames",
        "geometry": route.geometry(),
    }
