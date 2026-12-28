"""Local U.S. geocoding. Coordinates within the API use GeoJSON order."""

import csv
import json
import math
import re
from dataclasses import dataclass
from functools import cache

import shapely
from django.conf import settings

from .errors import PlanError


@dataclass(frozen=True, slots=True)
class Place:
    label: str
    lon: float
    lat: float

    @property
    def xy(self):
        return self.lon, self.lat


def normalize(value):
    return re.sub("[^a-z0-9]", "", value.lower()).replace("saint", "st").replace("fort", "ft")


@cache
def country():
    shape = shapely.from_geojson((settings.DATA_DIR / "us.geojson").read_text())
    shapely.prepare(shape)
    return shape


def coordinates(lat, lon):
    if (
        not math.isfinite(lat)
        or not math.isfinite(lon)
        or not shapely.contains_xy(country(), lon, lat)
    ):
        raise PlanError(
            "outside_us", "Coordinates must be inside a U.S. state or Washington, DC."
        )
    return Place(f"{lat:.6f}, {lon:.6f}", lon, lat)


@cache
def gazetteer():
    names = json.loads((settings.DATA_DIR / "states.json").read_text())
    suffixes = {k.lower(): v for k, v in names.items()} | {s.lower(): s for s in names.values()}
    cities = {}
    by_name = {}
    with (settings.DATA_DIR / "places.csv").open(encoding="utf8") as f:
        next(f)
        for city, state, lon, lat, pop in csv.reader(f):
            p = Place(f"{city}, {state}", float(lon), float(lat))
            name = normalize(city)
            cities[name, state] = p
            by_name.setdefault(name, []).append((int(pop), p))
    ranked = sorted(
        ((pop, place) for items in by_name.values() for pop, place in items),
        key=lambda x: -x[0],
    )
    return (
        suffixes,
        cities,
        by_name,
        [(normalize(place.label), place.label) for _, place in ranked],
    )


@cache
def postal_codes():
    with (settings.DATA_DIR / "zips.csv").open(encoding="utf8") as f:
        next(f)
        return {
            code: Place(f"{city}, {state} {code}", float(lon), float(lat))
            for code, city, state, lon, lat in csv.reader(f)
        }


def suggestions(query):
    prefix = normalize(query)
    if len(prefix) < 2:
        return []
    if prefix.isdigit():
        return [code for code in postal_codes() if code.startswith(prefix)][:6]
    result = []
    for key, label in gazetteer()[3]:
        if key.startswith(prefix):
            result.append(label)
            if len(result) == 6:
                break
    return result


def resolve(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 120:
        raise PlanError(
            "invalid_input",
            f"Provide {field} as a city and state, ZIP code or latitude, longitude.",
        )
    value = " ".join(value.strip().lower().split())
    if re.fullmatch(r"-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?", value):
        return coordinates(*[float(x) for x in value.split(",")])
    if value.isdigit():
        if value in postal_codes():
            return postal_codes()[value]
        raise PlanError("unknown_zip", f"Unknown U.S. ZIP code for {field}.")
    states, cities, by_name, _ = gazetteer()
    value = re.sub(r",\s*(usa|us|united states)$", "", value)
    value = re.sub(r"^new york city\b", "new york", value)
    value = {"nyc": "new york, ny", "washington d.c.": "washington, dc"}.get(value, value)
    if "," in value:
        city, state = [part.strip() for part in value.rsplit(",", 1)]
        state = states.get(state.replace(".", ""))
        if not state:
            raise PlanError("invalid_state", f"Use a U.S. state for {field}.")
        match = cities.get((normalize(city), state))
        if match:
            return match
    else:
        options = sorted(by_name.get(normalize(value), []), key=lambda x: -x[0])
        if len(options) == 1 or (
            options and options[0][0] >= 100000 and options[0][0] > 10 * options[1][0]
        ):
            return options[0][1]
        if options:
            raise PlanError(
                "ambiguous_city",
                f"Include the state for {field}, for example {options[0][1].label}.",
            )
        for suffix in sorted(states, key=len, reverse=True):
            if value.endswith(" " + suffix):
                return resolve(value[: -len(suffix)] + ", " + suffix, field)
    raise PlanError(
        "unknown_place",
        f"Unknown {field}. Try a U.S. city and state, ZIP or latitude, longitude.",
    )
