"""Cross-check the continuous optimizer against an independent discrete search."""

import random
from decimal import Decimal
from functools import cache

from django.test import SimpleTestCase

from planner.errors import PlanError
from planner.optimizer import choose, purchases
from planner.routing import Candidate
from planner.stations import Station


def point(position, price, spur=0):
    pump = Station(
        str(position),
        "Pump",
        "City",
        "UT",
        "Exit",
        Decimal(price),
        (-111, 40),
        "node/1",
        "name+exit",
    )
    return Candidate(pump, position, spur)


def exhaustive(stops, distance, capacity):
    # Integer distances and capacity admit an integer optimum. Explore all
    # affordable next stops AND every possible quantity in one-mile increments.
    @cache
    def visit(index, fuel):
        here = stops[index] if index >= 0 else point(0, 0)
        best = float("inf")
        for departure in range(fuel, capacity + 1):
            cost = (departure - fuel) * int(here.station.price)
            if distance - here.position + here.spur <= departure:
                best = min(best, cost)
            for j in range(index + 1, len(stops)):
                travel = stops[j].position - here.position + here.spur + stops[j].spur
                if travel <= departure:
                    best = min(best, cost + visit(j, departure - travel))
        return best

    return visit(-1, capacity)


class OptimizationTests(SimpleTestCase):
    def test_small_instances_against_exhaustive_search(self):
        rng = random.Random(727)
        for _ in range(120):
            route = sorted(rng.sample(range(1, 24), 7))
            candidates = [
                point(x, rng.randrange(2, 7), rng.choice((0, 0, 1, 2))) for x in route
            ]
            best = exhaustive(candidates, 24, 10)
            chosen = choose(candidates, 24, capacity=10)
            if best == float("inf"):
                self.assertIsNone(chosen)
            else:
                self.assertIsNotNone(chosen)
                # Scale each unit to 50 miles (5 gallons).
                path = [point(0, 0), *chosen, point(24, 0)]
                legs = [
                    (b.position - a.position + a.spur + b.spur) * 50
                    for a, b in zip(path[:-1], path[1:], strict=True)
                ]
                bill = purchases(legs, [c.station.price for c in path[:-1]])
                self.assertEqual(sum(row[1] for row in bill), best * 5)

    def test_short_trip_and_range_boundary(self):
        self.assertEqual(choose([], 500), [])
        self.assertIsNone(choose([], 500.01))
        self.assertEqual(purchases([120], [Decimal("3.50")]), [(12, 42, 0)])
        with self.assertRaises(PlanError):
            purchases([500.01], [Decimal("3.50")])

    def test_detour_can_make_a_low_price_unattractive(self):
        a, b = point(320, "2.999", 5), point(370, "3.0", 0)
        self.assertEqual(choose([a, b], 725), [b])

    def test_buy_only_to_next_cheaper_station(self):
        rows = purchases([410, 180, 240], [Decimal(4), Decimal(5), Decimal(3)])
        self.assertEqual(rows, [(50, 200, 0), (9, 45, 9), (24, 72, 0)])

    def test_fill_at_lower_price_and_round_each_receipt(self):
        rows = purchases([300, 400, 400], [Decimal(3), Decimal(2), Decimal(4)])
        self.assertEqual(rows, [(50, 150, 0), (30, 60, 20), (30, 120, 10)])
        self.assertEqual(purchases([10], [Decimal("3.005")])[0][1], Decimal("3.01"))
