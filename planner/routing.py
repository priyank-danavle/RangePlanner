"""One OSRM call per ordered list of waypoints. Distances come from road legs."""

import math
import threading
import time
from dataclasses import dataclass

import numpy as np
import requests
import shapely
from django.conf import settings

from .errors import PlanError
from .stations import Station, miles

METERS_PER_MILE = 1609.344
_pace = threading.Lock()
_last_request = 0.0


@dataclass
class Route:
    coordinates: np.ndarray
    legs: list[float]
    seconds: float

    @property
    def distance(self):
        return sum(self.legs)

    def geometry(self):
        line = shapely.LineString(self.coordinates).simplify(0.00025, preserve_topology=False)
        return {"type": "LineString", "coordinates": list(line.coords)}


def pace():
    """The public demo server permits at most one request per second."""
    global _last_request
    if settings.OSRM_URL != "https://router.project-osrm.org":
        return
    with _pace:
        delay = 1 + _last_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        _last_request = time.monotonic()


def drive(points):
    path = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in points)
    pace()
    try:
        response = requests.get(
            f"{settings.OSRM_URL}/route/v1/driving/{path}",
            params={
                "overview": "full",
                "geometries": "geojson",
                "generate_hints": "false",
            },
            headers={"User-Agent": "RangePlan/1.0 (Django fuel planner)"},
            timeout=(3.1, 10),
            allow_redirects=False,
        )
        if response.status_code == 429:
            raise PlanError(
                "routing_busy", "The routing service is busy. Try again shortly.", 503
            )
        data = response.json()
        if data.get("code") in {"NoRoute", "NoSegment"}:
            raise PlanError("no_route", "No driving route connects those locations.", 422)
        response.raise_for_status()
        route = data["routes"][0]
        coords = np.asarray(route["geometry"]["coordinates"], dtype=float)
        legs = [float(leg["distance"]) / METERS_PER_MILE for leg in route["legs"]]
        seconds = float(route["duration"])
        if (
            data["code"] != "Ok"
            or len(legs) != len(points) - 1
            or len(coords) < 2
            or coords.shape[1:] != (2,)
            or not np.isfinite(coords).all()
            or not all(math.isfinite(d) and d >= 0 for d in [*legs, seconds])
        ):
            raise ValueError("Incomplete route")
        if len(data["waypoints"]) != len(points):
            raise ValueError("Missing road waypoints")
        if any(float(w["distance"]) > 300 for w in data["waypoints"][1:-1]):
            raise PlanError(
                "station_off_road", "A selected station is too far from a routable road.", 422
            )
        if any(float(w["distance"]) > 5000 for w in data["waypoints"]):
            raise PlanError("off_road", "An endpoint is over 5 km from a routable road.", 422)
        if sum(legs) == 0:
            raise PlanError(
                "same_location", "Start and finish resolve to the same road location."
            )
        return Route(coords, legs, seconds)
    except requests.Timeout as exc:
        raise PlanError("routing_timeout", "Routing timed out. Please try again.", 504) from exc
    except (
        requests.RequestException,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
    ) as exc:
        raise PlanError(
            "routing_unavailable",
            "The routing service did not return a usable route.",
            502,
        ) from exc


@dataclass(frozen=True)
class Candidate:
    station: Station
    position: float
    spur: float


def corridor(route, catalog, width=3.0):
    """Project nearby POIs onto the road, retaining distance along the route, not from the start."""
    line = route.coordinates
    lengths = miles(line[:-1], line[1:])
    cumulative = np.r_[0, np.cumsum(lengths)]
    if cumulative[-1] == 0:
        return []
    # Query only points close to the actual road. Refine nearest segments in local miles.
    segments = shapely.linestrings(np.stack([line[:-1], line[1:]], axis=1))
    idx, ids = catalog.tree.query(segments, predicate="dwithin", distance=width / 40)
    if not len(ids):
        return []
    p = catalog.xy[ids]
    scale = np.column_stack((np.cos(np.radians(p[:, 1])), np.ones(len(ids))))
    v = (line[idx + 1] - line[idx]) * scale
    u = (p - line[idx]) * scale
    fraction = np.clip((u * v).sum(axis=1) / np.maximum((v * v).sum(axis=1), 1e-20), 0, 1)
    offset = np.linalg.norm(u - v * fraction[:, None], axis=1) * 69.1
    positions = (cumulative[idx] + fraction * lengths[idx]) * route.distance / cumulative[-1]
    result = {}
    for k in np.argsort(offset):
        if offset[k] > width:
            break
        i = ids[k]
        if i in result:
            continue
        # Allow for a ramp and non-straight access roads, then verify with OSRM.
        result[i] = Candidate(
            catalog.stations[i], float(positions[k]), 0.35 + 1.4 * float(offset[k])
        )
    return sorted(result.values(), key=lambda c: c.position)
