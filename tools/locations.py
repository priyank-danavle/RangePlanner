"""Build the offline location files. Run from the repository root with the extracts in one directory."""

import csv
import re
import sys
from collections import defaultdict
from math import cos, hypot, radians
from pathlib import Path
from zipfile import ZipFile

from shapely import Point, STRtree, points

DATA = Path("data")
STATES = set(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)


def key(name):
    return re.sub("[^a-z0-9]", "", name.lower()).replace("saint", "st").replace("fort", "ft")


def rows(archive, member):
    with ZipFile(archive) as z, z.open(member) as f:
        for line in f:
            yield line.decode("utf8").rstrip("\n").split("\t")


def gazetteer(root):
    places, zips = {}, {}
    for r in rows(root / "cities.zip", "cities500.txt"):
        if r[8] != "US" or r[10] not in STATES or r[7] in {"PPLX", "PPLH", "PPLQ"}:
            continue
        city, state = r[1], r[10]
        if city == "New York City" and state == "NY":
            city = "New York"
        k = key(city), state
        pop = int(r[14])
        if k not in places or pop > places[k][-1]:
            places[k] = (city, state, float(r[5]), float(r[4]), pop)
    for r in rows(root / "zips.zip", "US.txt"):
        if r[4] not in STATES:
            continue
        city, state = r[2], r[4]
        loc = (city, state, float(r[10]), float(r[9]), 0)
        zips[r[1]] = loc
        places.setdefault((key(city), state), loc)
    with (DATA / "places.csv").open("w") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["city", "state", "lon", "lat", "population"])
        writer.writerows(sorted(places.values()))
    with (DATA / "zips.csv").open("w") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["zip", "city", "state", "lon", "lat"])
        for code, loc in sorted(zips.items()):
            writer.writerow([code, *loc[:4]])
    return places


def read_osm(path):
    with path.open() as f:
        return list(csv.DictReader(f, delimiter="|", quoting=csv.QUOTE_NONE))


def xy(p):
    return float(p["@lon"]), float(p["@lat"])


def miles(a, b):
    return 69 * hypot((a[0] - b[0]) * cos(radians(a[1])), a[1] - b[1])


CHAINS = (
    "loves",
    "pilot",
    "flyingj",
    "speedway",
    "kwiktrip",
    "kwikstar",
    "circlek",
    "caseys",
    "quiktrip",
    "maverik",
    "travelcentersofamerica",
    "7eleven",
    "allsups",
    "petro",
    "sappbros",
    "hucks",
    "one9",
    "thorntons",
    "shell",
    "quarles",
    "racetrac",
    "kumgo",
    "sheetz",
    "marathon",
    "chevron",
    "sunoco",
    "bp",
    "cefco",
    "rutters",
    "exxon",
    "stripes",
)


def brand(name):
    if re.match(r"^TA\b", name, re.I):
        return "travelcentersofamerica"
    token = key(name.split("#")[0])
    for chain in CHAINS:
        if token.startswith(chain):
            return chain
    return token


def match(station, center, exits, tree, pumps):
    """Keep named matches, using exit numbers to disambiguate nearby branches."""
    name = brand(station["Truckstop Name"])
    if not name:
        return None
    numbers = re.findall(r"\bEXIT[ -]*(\d+)", station["Address"], re.I)
    ramps = [pt for num in numbers for pt in exits[num] if miles(pt, center) < 18]
    city = key(station["City"])
    candidates = []
    for idx in tree.query(Point(center), predicate="dwithin", distance=0.36):
        p = pumps[idx]
        if name not in p["brands"]:
            continue
        if (
            p["addr:state"]
            and len(p["addr:state"]) == 2
            and p["addr:state"] != station["State"]
        ):
            continue
        dist = miles(xy(p), center)
        ramp = min((miles(xy(p), pt) for pt in ramps), default=100)
        same_city = key(p["addr:city"]) == city
        if ramps and ramp > 2.5:
            continue
        if not ramps and not (same_city or dist <= 4):
            continue
        if not ramps and p["addr:city"] and not same_city:
            continue
        score = ramp if ramps else dist
        candidates.append((score, p))
    candidates.sort(key=lambda item: item[0])
    if not candidates:
        return None
    best, p = candidates[0]
    for other, q in candidates[1:]:
        if miles(xy(p), xy(q)) > 0.1 and (not ramps or other - best < 0.45):
            return None
    return (best, p, "name+exit" if ramps else "name+locality")


def main(root):
    places = gazetteer(root)
    pumps = read_osm(root / "pumps.txt")
    for p in pumps:
        p["brands"] = {brand(p[k]) for k in ("name", "brand", "operator")}
    tree = STRtree(points([xy(p) for p in pumps]))
    exits = defaultdict(list)
    for e in read_osm(root / "exits.txt"):
        for num in re.findall(r"\d+", e["ref"]):
            exits[num].append(xy(e))
    matches = {}
    with (DATA / "fuel-prices-for-be-assessment.csv").open(encoding="utf-8-sig") as f:
        for s in csv.DictReader(f):
            center = places.get((key(s["City"]), s["State"]))
            if not center:
                continue
            result = match(s, center[2:4], exits, tree, pumps)
            if result:
                score, p, method = result
                station_id = s["OPIS Truckstop ID"]
                if station_id not in matches or score < matches[station_id][0]:
                    matches[station_id] = (score, p, method)
    # Avoid assigning a single POI to multiple OPIS IDs.
    seen = set()
    with (DATA / "station_locations.csv").open("w") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["opis_id", "lon", "lat", "osm", "match"])
        for station_id, (_, p, method) in sorted(matches.items(), key=lambda item: item[1][0]):
            osm = p["@type"] + "/" + p["@id"]
            if osm in seen:
                continue
            seen.add(osm)
            writer.writerow([station_id, *xy(p), osm, method])
    print(len(places), "US places,", len(seen), "matched locations")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
