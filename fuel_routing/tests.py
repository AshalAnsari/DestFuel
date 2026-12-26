"""
DESCRIPTION: Unit and API tests for fuel routing.
EXPLANATION: Covers Haversine, mile markers, stop selection, unreachable
routes, and endpoint error mapping with OSRM and Nominatim mocked.
PURPOSE: Verify planner math without live network calls or a seeded catalog.
"""

from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APIClient

from fuel_routing.models import FuelStation
from fuel_routing.selectors.fuel_station_selector import FuelStationSelector
from fuel_routing.services.geocoding_client import GeocodingClient
from fuel_routing.services.geo_math import cumulative_miles_along_route, haversine_miles
from fuel_routing.services.route_planner_service import (
    CorridorStation,
    UnreachableRouteError,
    select_optimal_fuel_stops,
)
from fuel_routing.services.routing_client import RouteNotFoundError, RoutingUnavailableError


def _station(station_id, mile_marker, price, name=None):
    return CorridorStation(
        station_id=station_id,
        name=name or f"Station {station_id}",
        address=f"{station_id} Highway",
        city="Testville",
        state="KS",
        latitude=39.0,
        longitude=-98.0,
        retail_price=price,
        mile_marker=mile_marker,
    )


class HaversineTests(SimpleTestCase):
    def test_new_york_to_los_angeles_matches_known_distance(self):
        distance_miles = haversine_miles(40.7128, -74.0060, 34.0522, -118.2437)
        # Published NYC–LA great-circle distance is about 2,445 miles.
        self.assertAlmostEqual(distance_miles, 2445.56, delta=5.0)


class GeocodingCacheKeyTests(SimpleTestCase):
    def test_cache_key_strips_unsafe_address_characters(self):
        cache_key = GeocodingClient.cache_key_for_query(
            "I-44, EXIT 283 & US-69, Big Cabin, OK, USA"
        )
        self.assertTrue(cache_key.startswith("nominatim:"))
        self.assertNotIn(" ", cache_key)
        self.assertNotIn(",", cache_key)
        self.assertNotIn("&", cache_key)


class MileMarkerTests(SimpleTestCase):
    def test_cumulative_miles_along_handmade_route(self):
        route_points = [(40.0, -100.0), (40.0, -99.0), (41.0, -99.0)]
        markers = cumulative_miles_along_route(route_points)
        first_leg = haversine_miles(40.0, -100.0, 40.0, -99.0)
        second_leg = haversine_miles(40.0, -99.0, 41.0, -99.0)

        self.assertEqual(markers[0], 0.0)
        self.assertAlmostEqual(markers[1], first_leg, places=6)
        self.assertAlmostEqual(markers[2], first_leg + second_leg, places=6)


class StopSelectionTests(SimpleTestCase):
    def test_buys_only_enough_to_reach_cheaper_station_beyond_first_range(self):
        # Cheap station C sits just beyond the origin's 500-mile range, so the
        # driver must stop earlier and buy only enough to reach C.
        stations = [
            _station(1, 100.0, 4.00, "A"),
            _station(2, 400.0, 3.50, "B"),
            _station(3, 600.0, 2.50, "C"),
        ]
        fuel_stops = select_optimal_fuel_stops(
            stations,
            total_distance_miles=900.0,
            vehicle_range_miles=500.0,
            vehicle_mpg=10.0,
            starts_with_full_tank=True,
        )

        self.assertEqual([stop["station_name"] for stop in fuel_stops], ["B", "C"])
        self.assertAlmostEqual(fuel_stops[0]["gallons_purchased"], 10.0, places=3)
        self.assertAlmostEqual(fuel_stops[1]["gallons_purchased"], 30.0, places=3)
        total_cost = sum(stop["cost_usd"] for stop in fuel_stops)
        self.assertAlmostEqual(total_cost, 110.0, places=2)

    def test_fills_tank_when_origin_is_already_cheapest_within_range(self):
        stations = [
            _station(1, 200.0, 3.00, "A"),
            _station(2, 400.0, 3.50, "B"),
        ]
        fuel_stops = select_optimal_fuel_stops(
            stations,
            total_distance_miles=700.0,
            vehicle_range_miles=500.0,
            vehicle_mpg=10.0,
            starts_with_full_tank=True,
        )

        self.assertEqual(len(fuel_stops), 1)
        self.assertEqual(fuel_stops[0]["station_name"], "A")
        # Arrive at A with 300 miles left; fill 20 gallons to finish 500 miles.
        self.assertAlmostEqual(fuel_stops[0]["gallons_purchased"], 20.0, places=3)
        self.assertAlmostEqual(fuel_stops[0]["cost_usd"], 60.0, places=2)

    def test_buys_only_enough_to_finish_when_no_cheaper_station_lies_ahead(self):
        # The last cheap stop is within 500 miles of the finish, and a pricier
        # station still sits ahead. Filling the tank would buy unused gallons.
        stations = [
            _station(1, 100.0, 4.00, "ExpensiveStart"),
            _station(2, 400.0, 3.00, "CheapLast"),
            _station(3, 500.0, 4.50, "PricierAhead"),
        ]
        fuel_stops = select_optimal_fuel_stops(
            stations,
            total_distance_miles=700.0,
            vehicle_range_miles=500.0,
            vehicle_mpg=10.0,
            starts_with_full_tank=True,
        )

        self.assertEqual([stop["station_name"] for stop in fuel_stops], ["CheapLast"])
        # Arrive at CheapLast with 100 miles left; finish is 300 miles away.
        self.assertAlmostEqual(fuel_stops[0]["gallons_purchased"], 20.0, places=3)
        self.assertAlmostEqual(fuel_stops[0]["cost_usd"], 60.0, places=2)

    def test_unreachable_route_raises(self):
        stations = [_station(1, 100.0, 3.00, "A")]
        with self.assertRaises(UnreachableRouteError):
            select_optimal_fuel_stops(
                stations,
                total_distance_miles=800.0,
                vehicle_range_miles=500.0,
                vehicle_mpg=10.0,
                starts_with_full_tank=True,
            )


class RoutePlanEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        FuelStationSelector.clear_cache()
        FuelStation.objects.create(
            name="Corridor Stop",
            address="I-70 Exit 1",
            city="Denver",
            state="CO",
            retail_price=Decimal("3.199"),
            latitude=39.7392,
            longitude=-104.9903,
            geocode_precision=FuelStation.GeocodePrecision.EXACT,
            opis_truckstop_id=1,
        )
        FuelStationSelector.clear_cache()

    def test_missing_input_returns_400(self):
        response = self.client.post("/api/fuel-routes/plan/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_location_outside_usa_returns_400(self):
        response = self.client.post(
            "/api/fuel-routes/plan/",
            {"start": "51.5074,-0.1278", "finish": "39.7392,-104.9903"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("fuel_routing.services.routing_client.RoutingClient.get_driving_route")
    def test_successful_plan_returns_route_and_totals(self, mock_get_driving_route):
        mock_get_driving_route.return_value = {
            "distance_miles": 120.0,
            "coordinates": [[-104.9903, 39.7392], [-104.5000, 39.7400]],
        }
        response = self.client.post(
            "/api/fuel-routes/plan/",
            {"start": "39.7392,-104.9903", "finish": "39.7400,-104.5000"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["route"]["type"], "LineString")
        self.assertEqual(response.data["total_distance_miles"], 120.0)
        self.assertEqual(response.data["total_gallons_consumed"], 12.0)
        self.assertEqual(response.data["fuel_stops"], [])
        mock_get_driving_route.assert_called_once()

    @patch("fuel_routing.services.routing_client.RoutingClient.get_driving_route")
    def test_no_route_maps_to_422(self, mock_get_driving_route):
        mock_get_driving_route.side_effect = RouteNotFoundError("No driving route found")
        response = self.client.post(
            "/api/fuel-routes/plan/",
            {"start": "39.7392,-104.9903", "finish": "34.0522,-118.2437"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)

    @patch("fuel_routing.services.routing_client.RoutingClient.get_driving_route")
    def test_routing_timeout_maps_to_503(self, mock_get_driving_route):
        mock_get_driving_route.side_effect = RoutingUnavailableError("timed out")
        response = self.client.post(
            "/api/fuel-routes/plan/",
            {"start": "39.7392,-104.9903", "finish": "34.0522,-118.2437"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)

    @patch("fuel_routing.services.routing_client.RoutingClient.get_driving_route")
    def test_unreachable_stretch_maps_to_422(self, mock_get_driving_route):
        mock_get_driving_route.return_value = {
            "distance_miles": 900.0,
            "coordinates": [[-104.9903, 39.7392], [-95.0000, 39.0000]],
        }
        FuelStation.objects.all().delete()
        FuelStationSelector.clear_cache()
        response = self.client.post(
            "/api/fuel-routes/plan/",
            {"start": "39.7392,-104.9903", "finish": "39.0000,-95.0000"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)
