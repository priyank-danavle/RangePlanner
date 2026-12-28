"""Join the submitted OPIS price sheet to the offline OpenStreetMap matches."""

import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import cache
from statistics import median

import numpy as np
import shapely
from django.conf import settings

from .errors import PlanError


@dataclass(frozen=True, slots=True)
class Station:
    id: str
    name: str
    city: str
    state: str
    address: str
    price: Decimal
    xy: tuple[float, float]
    osm: str
    match: str


def read_stations(prices, locations):
    indexed = {r["opis_id"]: r for r in csv.DictReader(locations)}
    cheapest = {}
    for row in csv.DictReader(prices):
        sid = row["OPIS Truckstop ID"].strip()
        loc = indexed.get(sid)
        if not loc:
            continue
        price = Decimal(row["Retail Price"])
        if not price.is_finite() or price <= 0:
            raise ValueError("Invalid retail price")
        if sid not in cheapest or price < cheapest[sid].price:
            cheapest[sid] = Station(
                sid,
                row["Truckstop Name"].strip(),
                row["City"].strip(),
                row["State"].strip(),
                row["Address"].strip(),
                price,
                (float(loc["lon"]), float(loc["lat"])),
                loc["osm"],
                loc["match"],
            )
    if not cheapest:
        raise ValueError("No matching OPIS IDs")
    return list(cheapest.values())


class Catalog:
    def __init__(self, stations):
        self.stations = stations
        self.xy = np.array([s.xy for s in stations])
        self.tree = shapely.STRtree(shapely.points(self.xy))
        self.median_price = median(s.price for s in stations)

    def origin_quote(self, origin):
        distances = miles(self.xy, origin)
        i = int(distances.argmin())
        if distances[i] > 50:
            return self.median_price, {"method": "national_median"}
        s = self.stations[i]
        return s.price, {
            "method": "nearest_station",
            "opis_id": s.id,
            "station": s.name,
            "distance_miles": round(float(distances[i]), 2),
        }


def miles(a, b):
    """Vectorized great-circle distance between lon/lat pairs."""
    lon1, lat1 = np.radians(a).T
    lon2, lat2 = np.radians(b).T
    h = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 3958.7613 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))


@cache
def catalog():
    try:
        with (
            settings.PRICE_FILE.open(encoding="utf-8-sig") as prices,
            (settings.DATA_DIR / "station_locations.csv").open() as loc,
        ):
            return Catalog(read_stations(prices, loc))
    except (OSError, KeyError, ValueError, InvalidOperation, csv.Error) as exc:
        raise PlanError(
            "price_data_unavailable", "Check the assessment CSV and station index.", 503
        ) from exc
