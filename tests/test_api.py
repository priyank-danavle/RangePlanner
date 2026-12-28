from decimal import Decimal
from io import StringIO
from unittest.mock import Mock, patch

import numpy as np
import requests
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from planner.errors import PlanError
from planner.locations import resolve
from planner.routing import Route, corridor, drive
from planner.service import select_route
from planner.stations import Catalog, read_stations
from tests.test_optimizer import point

START = (-87.65, 41.85)
FINISH = (-104.98, 39.74)
TRIP = {"start": "Chicago, IL", "finish": "Denver, CO"}
URL = "/api/route/"


def road(*legs):
    return Route(np.array([START, (-96, 41), FINISH]), list(legs), 3600)


class LookupTests(SimpleTestCase):
    def test_normalization(self):
        p = resolve(" Chicago, illinois ", "start")
        self.assertEqual(p, resolve("Chicago IL", "start"))
        self.assertEqual(resolve("NYC", "start"), resolve("New York City, NY", "finish"))
        self.assertIn("Boston", resolve("02108", "start").label)
        self.assertEqual(resolve("35.1,-111.2", "start").xy, (-111.2, 35.1))

    def test_invalid_places(self):
        for value in (
            "Toronto, ON",
            "49.2827,-123.1207",
            "00000",
            "Springfield",
            [],
            None,
            "90, 230",
        ):
            with self.subTest(value=value), self.assertRaises(PlanError):
                resolve(value, "start")

    def test_price_join(self):
        prices = StringIO(
            "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
            "123,Test,Exit 1, Denver ,CO,1,3.59\n"
            "123,Test,Exit 1, Denver ,CO,1,3.19\n"
            "44,Other,Exit,Calgary,AB,2,0.5\n"
        )
        locations = StringIO("opis_id,lon,lat,osm,match\n123,-105,39.75,node/1,name+exit\n")
        result = read_stations(prices, locations)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].price, Decimal("3.19"))
        self.assertEqual(result[0].city, "Denver")

    def test_projection_uses_route_mileage(self):
        cat = Catalog([point(0, 3).station])
        r = Route(np.array([[-110.0, 39.0], [-110.0, 40.0], [-112.0, 40.0]]), [200], 1)
        match = corridor(r, cat)
        self.assertEqual(len(match), 1)
        self.assertAlmostEqual(match[0].position, 139.5, delta=1)
        self.assertEqual(corridor(road(700), cat), [])

    def test_median_when_no_local_quote(self):
        cat = Catalog([point(1, 3).station, point(2, 4).station])
        self.assertEqual(
            cat.origin_quote(START), (Decimal("3.5"), {"method": "national_median"})
        )


@override_settings(OSRM_URL="https://router.invalid")
class RoutingTests(SimpleTestCase):
    @patch("planner.routing.requests.get")
    def test_one_request_with_lon_first_and_all_waypoints(self, get):
        get.return_value.json.return_value = {
            "code": "Ok",
            "waypoints": [{"distance": 0}] * 3,
            "routes": [
                {
                    "legs": [{"distance": 1609.344}, {"distance": 3218.688}],
                    "duration": 600,
                    "geometry": {"coordinates": [START, (-95, 41), FINISH]},
                }
            ],
        }
        self.assertEqual(drive([START, (-95, 41), FINISH]).legs, [1, 2])
        get.assert_called_once()
        self.assertIn("-87.650000,41.850000;-95.000000,41.000000;", get.call_args.args[0])

    @patch("planner.routing.requests.get")
    def test_provider_failure_modes(self, get):
        for payload, status in [({"code": "NoRoute"}, 422), ({"code": "Ok"}, 502), ([], 502)]:
            get.return_value.json.return_value = payload
            with self.assertRaises(PlanError) as error:
                drive([START, FINISH])
            self.assertEqual(error.exception.status, status)
        get.side_effect = requests.Timeout
        with self.assertRaises(PlanError) as error:
            drive([START, FINISH])
        self.assertEqual(error.exception.status, 504)

    @patch("planner.service.drive", side_effect=[road(900), road(501, 401), road(451, 451)])
    @patch("planner.service.corridor", return_value=[point(450, 4), point(499, 2)])
    def test_replan_once_if_real_leg_exceeds_range(self, matches, routing):
        r, stops, calls = select_route(START, FINISH, None)
        self.assertEqual((calls, routing.call_count), (3, 3))
        self.assertEqual(stops[0].position, 450)
        self.assertLessEqual(max(r.legs), 500)


class ApiTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        catalog = Mock()
        catalog.origin_quote.return_value = (Decimal(3), {"method": "national_median"})
        fake = patch("planner.service.catalog", return_value=catalog)
        fake.start()
        self.addCleanup(fake.stop)

    @patch("planner.service.drive", side_effect=[road(900), road(460, 442)])
    @patch("planner.service.corridor", return_value=[point(450, 2)])
    def test_post_then_cached_get_and_map(self, matches, routing):
        response = self.client.post(URL, TRIP, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["distance_miles"], 902)
        self.assertEqual(data["fuel_stops"][0]["gallons"], 40.2)
        self.assertEqual(data["total_fuel_cost_usd"], 230.4)
        self.assertEqual(data["en_route_cost_usd"], 80.4)
        self.assertEqual(data["routing_calls"], 2)
        self.assertEqual(data["geometry"]["type"], "LineString")
        self.assertContains(self.client.get(data["map_url"]), 'id="map"')
        repeat = self.client.get(URL, TRIP).json()
        self.assertTrue(repeat["cached"])
        self.assertEqual(repeat["routing_calls"], 0)
        self.assertEqual(routing.call_count, 2)

    @patch("planner.service.drive", return_value=road(210))
    def test_short(self, routing):
        data = self.client.get(URL, TRIP).json()
        self.assertEqual(data["fuel_stops"], [])
        self.assertEqual(data["total_fuel_cost_usd"], 63)
        self.assertEqual(data["routing_calls"], 1)

    @patch("planner.service.drive", return_value=road(999))
    @patch("planner.service.corridor", return_value=[])
    def test_data_gap(self, matches, routing):
        response = self.client.get(URL, TRIP)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "insufficient_coverage")

    @patch("planner.service.drive")
    def test_validation_before_routing(self, routing):
        for value in (
            {},
            {"start": "Chicago, IL", "finish": "Chicago IL"},
            {**TRIP, "start": "Toronto, ON"},
        ):
            self.assertEqual(self.client.get(URL, value).status_code, 400)
        self.assertEqual(
            self.client.post(URL, "{", content_type="application/json").status_code, 400
        )
        self.assertEqual(self.client.post(URL, TRIP).status_code, 415)
        self.assertEqual(self.client.put(URL).status_code, 405)
        routing.assert_not_called()
