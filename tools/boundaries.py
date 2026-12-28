"""Convert Census state polygons to a compact country boundary and name lookup."""

import json
import sys
from pathlib import Path

import shapefile
from shapely import geometry, set_precision, to_geojson, union_all

with shapefile.Reader(sys.argv[1]) as reader:
    states = [s for s in reader if int(s.record.STATEFP) <= 56]
    names = {s.record.NAME: s.record.STUSPS for s in states}
    country = union_all([geometry.shape(s.shape) for s in states])
    country = set_precision(country.simplify(0.002), 0.0001)
    Path("data/us.geojson").write_text(to_geojson(country))
    Path("data/states.json").write_text(json.dumps(names, indent=2, sort_keys=True) + "\n")
