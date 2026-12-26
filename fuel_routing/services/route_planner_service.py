"""
DESCRIPTION: Orchestrates geocoding, routing, corridor search, and stop selection.
EXPLANATION: Resolves start/finish, makes one OSRM call, filters in-memory
stations to the route corridor, then runs the greedy lookahead purchase loop.
PURPOSE: Produce the GeoJSON route, recommended stops, and trip fuel totals.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from fuel_routing.services.geo_math import (
    bounding_box_for_route,
    cumulative_miles_along_route,
    geojson_coordinates_to_lat_lng,
    is_inside_bounding_box,
    is_inside_usa,
    nearest_route_point,
)

logger = logging.getLogger(__name__)

COORDINATE_PATTERN = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$"
)
CITY_STATE_PATTERN = re.compile(
    r"^\s*([^,]+)\s*,\s*([A-Za-z]{2})\s*$"
)
MILES_EPSILON = 1e-6
GALLONS_EPSILON = 1e-9


class RoutePlannerError(Exception):
    """Base error for route-planning failures."""


class InvalidLocationError(RoutePlannerError):
    """Raised when a start or finish value cannot be parsed or is outside the USA."""


class RouteNotFoundError(RoutePlannerError):
    """Raised when no driving route exists between the resolved locations."""


class UnreachableRouteError(RoutePlannerError):
    """Raised when a stretch of the route has no station within vehicle range."""


class ExternalServiceError(RoutePlannerError):
    """Raised when routing or geocoding is unavailable or timed out."""


@dataclass(frozen=True)
class CorridorStation:
    """
    DESCRIPTION: A priced station projected onto the route as a mile marker.
    EXPLANATION: mile_marker is the distance from the origin to the nearest
    polyline vertex.
    PURPOSE: Give the stop-selection loop a one-dimensional view of the trip.
    """

    station_id: int
    name: str
    address: str
    city: str
    state: str
    latitude: float
    longitude: float
    retail_price: float
    mile_marker: float


def select_optimal_fuel_stops(
    candidate_stations: list[CorridorStation],
    total_distance_miles: float,
    vehicle_range_miles: float,
    vehicle_mpg: float,
    starts_with_full_tank: bool,
) -> list[dict[str, Any]]:
    """
    DESCRIPTION: Choose cost-optimal fuel stops along a one-dimensional route.
    EXPLANATION: Walks candidate stations in mile-marker order. If a cheaper
    station is reachable, the driver buys only enough fuel to get there. If the
    current location is already the cheapest in range, the driver buys only
    enough fuel to finish when the destination is within a full tank; otherwise
    the tank is filled and the driver continues to the cheapest reachable
    station. This lookahead rule is cost-optimal for a fixed tank and fixed
    prices because it never pays more than necessary for fuel that could have
    been bought cheaper within range, it never skips a cheaper reachable
    station in favor of a more expensive one, and it never buys unused fuel
    after the last needed stop.
    PURPOSE: Minimize total fuel cost for the assessment vehicle model.
    """
    stations_by_mile_marker = sorted(candidate_stations, key=lambda station: station.mile_marker)
    current_position_miles = 0.0
    fuel_range_remaining = vehicle_range_miles if starts_with_full_tank else 0.0
    current_station: CorridorStation | None = None
    fuel_stops: list[dict[str, Any]] = []

    while current_position_miles < total_distance_miles - MILES_EPSILON:
        miles_to_destination = total_distance_miles - current_position_miles

        # Destination already reachable: spend nothing more and finish the trip.
        if miles_to_destination <= fuel_range_remaining + MILES_EPSILON:
            break

        can_refuel_here = current_station is not None
        # At a station the driver may fill the tank, so lookahead uses full range.
        search_range_miles = vehicle_range_miles if can_refuel_here else fuel_range_remaining
        reachable_stations = _stations_in_open_closed_range(
            stations_by_mile_marker,
            current_position_miles,
            current_position_miles + search_range_miles,
        )

        destination_reachable_after_refuel = miles_to_destination <= search_range_miles + MILES_EPSILON
        if not reachable_stations and not destination_reachable_after_refuel:
            raise UnreachableRouteError(
                "A stretch of the route has no fuel station within vehicle range."
            )

        if not reachable_stations and destination_reachable_after_refuel:
            # No further stations, but the destination is inside a full tank.
            gallons_purchased = _gallons_needed_to_cover_miles(
                miles_to_destination - fuel_range_remaining,
                vehicle_mpg,
            )
            _record_purchase(fuel_stops, current_station, gallons_purchased)
            break

        current_price = _price_at_current_location(current_station, reachable_stations)
        cheaper_stations = [
            station for station in reachable_stations if station.retail_price < current_price
        ]

        if cheaper_stations:
            # Buy only enough to reach the cheaper station, because fuel bought
            # here costs more than fuel further along.
            next_station = min(cheaper_stations, key=lambda station: station.mile_marker)
            miles_to_next_station = next_station.mile_marker - current_position_miles
            if miles_to_next_station > fuel_range_remaining + MILES_EPSILON:
                if not can_refuel_here:
                    raise UnreachableRouteError(
                        "A stretch of the route has no fuel station within vehicle range."
                    )
                gallons_purchased = _gallons_needed_to_cover_miles(
                    miles_to_next_station - fuel_range_remaining,
                    vehicle_mpg,
                )
                _record_purchase(fuel_stops, current_station, gallons_purchased)
                fuel_range_remaining = miles_to_next_station
        else:
            # Current location is the cheapest within range.
            if destination_reachable_after_refuel:
                # Finish is inside a full tank and no cheaper station lies
                # ahead: buy only enough to arrive, not an unused full tank.
                if can_refuel_here:
                    gallons_purchased = _gallons_needed_to_cover_miles(
                        miles_to_destination - fuel_range_remaining,
                        vehicle_mpg,
                    )
                    _record_purchase(fuel_stops, current_station, gallons_purchased)
                break

            # Destination is beyond a full tank: fill so the next purchase
            # can wait for a cheaper price beyond this horizon.
            if can_refuel_here and fuel_range_remaining < vehicle_range_miles - MILES_EPSILON:
                gallons_purchased = _gallons_needed_to_cover_miles(
                    vehicle_range_miles - fuel_range_remaining,
                    vehicle_mpg,
                )
                _record_purchase(fuel_stops, current_station, gallons_purchased)
                fuel_range_remaining = vehicle_range_miles

            if miles_to_destination <= fuel_range_remaining + MILES_EPSILON:
                break

            reachable_after_fill = _stations_in_open_closed_range(
                stations_by_mile_marker,
                current_position_miles,
                current_position_miles + fuel_range_remaining,
            )
            if not reachable_after_fill:
                raise UnreachableRouteError(
                    "A stretch of the route has no fuel station within vehicle range."
                )
            # Prefer the cheapest price, then the furthest marker, to make progress.
            next_station = min(
                reachable_after_fill,
                key=lambda station: (station.retail_price, -station.mile_marker),
            )
            miles_to_next_station = next_station.mile_marker - current_position_miles

        fuel_range_remaining -= miles_to_next_station
        current_position_miles = next_station.mile_marker
        current_station = next_station

    return fuel_stops


def find_corridor_stations(
    stations: list[Any],
    route_points_lat_lng: list[tuple[float, float]],
    corridor_miles: float,
    route_distance_miles: float,
) -> list[CorridorStation]:
    """
    DESCRIPTION: Project in-memory stations onto the route corridor.
    EXPLANATION: Applies a padded bounding box, then exact nearest-vertex
    Haversine distance, and scales the vertex mile marker onto the OSRM length.
    PURPOSE: Build the candidate list for stop selection without extra queries.
    """
    if not route_points_lat_lng:
        return []

    route_bounding_box = bounding_box_for_route(route_points_lat_lng, corridor_miles)
    cumulative_miles = cumulative_miles_along_route(route_points_lat_lng)
    polyline_length_miles = cumulative_miles[-1] if cumulative_miles else 0.0
    corridor_stations: list[CorridorStation] = []

    for station in stations:
        if not is_inside_bounding_box(station.latitude, station.longitude, route_bounding_box):
            continue
        nearest_point = nearest_route_point(
            station.latitude,
            station.longitude,
            route_points_lat_lng,
            corridor_miles,
        )
        if nearest_point is None:
            continue
        nearest_index, _distance_miles = nearest_point
        mile_marker = cumulative_miles[nearest_index]
        # Scale vertex miles onto OSRM's reported road distance so tank range
        # comparisons use the same total as the API response.
        if polyline_length_miles > MILES_EPSILON:
            mile_marker = mile_marker * (route_distance_miles / polyline_length_miles)
        corridor_stations.append(
            CorridorStation(
                station_id=station.station_id,
                name=station.name,
                address=station.address,
                city=station.city,
                state=station.state,
                latitude=station.latitude,
                longitude=station.longitude,
                retail_price=station.retail_price,
                mile_marker=mile_marker,
            )
        )
    return corridor_stations


class RoutePlannerService:
    """Builds a fuel-stop plan for one start/finish pair."""

    @staticmethod
    def plan_route(start_location: str, finish_location: str) -> dict[str, Any]:
        """
        DESCRIPTION: Return the route GeoJSON, stops, and fuel totals.
        EXPLANATION: Resolves both locations, fetches one cached OSRM route,
        selects corridor stations from memory, and runs stop selection.
        PURPOSE: Serve POST /api/fuel-routes/plan/.
        """
        from django.conf import settings

        from fuel_routing.selectors.fuel_station_selector import FuelStationSelector
        from fuel_routing.services.routing_client import (
            RouteNotFoundError as ClientRouteNotFoundError,
            RoutingClient,
            RoutingUnavailableError,
        )

        start_latitude, start_longitude = RoutePlannerService.resolve_location(start_location)
        finish_latitude, finish_longitude = RoutePlannerService.resolve_location(finish_location)

        try:
            driving_route = RoutingClient.get_driving_route(
                start_latitude,
                start_longitude,
                finish_latitude,
                finish_longitude,
            )
        except RoutingUnavailableError as exc:
            raise ExternalServiceError(str(exc)) from exc
        except ClientRouteNotFoundError as exc:
            raise RouteNotFoundError(str(exc)) from exc

        route_coordinates = driving_route["coordinates"]
        total_distance_miles = float(driving_route["distance_miles"])
        route_points_lat_lng = geojson_coordinates_to_lat_lng(route_coordinates)

        corridor_miles = float(getattr(settings, "CORRIDOR_MILES", 5))
        vehicle_range_miles = float(getattr(settings, "VEHICLE_RANGE_MILES", 500))
        vehicle_mpg = float(getattr(settings, "VEHICLE_MPG", 10))
        starts_with_full_tank = bool(getattr(settings, "STARTS_WITH_FULL_TANK", True))

        corridor_stations = find_corridor_stations(
            FuelStationSelector.get_priced_geocoded_stations(),
            route_points_lat_lng,
            corridor_miles,
            total_distance_miles,
        )
        fuel_stops = select_optimal_fuel_stops(
            corridor_stations,
            total_distance_miles,
            vehicle_range_miles,
            vehicle_mpg,
            starts_with_full_tank,
        )

        total_gallons_consumed = total_distance_miles / vehicle_mpg
        total_gallons_purchased = sum(stop["gallons_purchased"] for stop in fuel_stops)
        total_fuel_cost_usd = round(sum(stop["cost_usd"] for stop in fuel_stops), 2)

        return {
            "route": {"type": "LineString", "coordinates": route_coordinates},
            "total_distance_miles": round(total_distance_miles, 3),
            "total_gallons_consumed": round(total_gallons_consumed, 3),
            "total_gallons_purchased": round(total_gallons_purchased, 3),
            "total_fuel_cost_usd": total_fuel_cost_usd,
            "fuel_stops": fuel_stops,
        }

    @staticmethod
    def resolve_location(location_value: str) -> tuple[float, float]:
        """
        DESCRIPTION: Turn "lat,lng" or "City, ST" into USA coordinates.
        EXPLANATION: Coordinates skip Nominatim. City/state values are geocoded
        and cached. Both forms are rejected when they fall outside the USA.
        PURPOSE: Accept the two input shapes required by the assessment API.
        """
        from fuel_routing.services.geo_math import US_STATE_CODES
        from fuel_routing.services.geocoding_client import (
            GeocodingClient,
            GeocodingUnavailableError,
        )

        coordinate_match = COORDINATE_PATTERN.match(location_value)
        if coordinate_match:
            latitude = float(coordinate_match.group(1))
            longitude = float(coordinate_match.group(2))
            if not is_inside_usa(latitude, longitude):
                raise InvalidLocationError("Location is outside the supported USA regions.")
            return latitude, longitude

        city_state_match = CITY_STATE_PATTERN.match(location_value)
        if not city_state_match:
            raise InvalidLocationError(
                "Location must be 'lat,lng' or 'City, ST'."
            )

        city = city_state_match.group(1).strip()
        state = city_state_match.group(2).upper()
        if state not in US_STATE_CODES:
            raise InvalidLocationError("Location is outside the supported USA regions.")

        try:
            coordinates = GeocodingClient.geocode_city(city, state)
        except GeocodingUnavailableError as exc:
            raise ExternalServiceError(str(exc)) from exc

        if coordinates is None:
            raise InvalidLocationError(f"Could not geocode location '{location_value}'.")

        latitude, longitude = coordinates
        if not is_inside_usa(latitude, longitude):
            raise InvalidLocationError("Location is outside the supported USA regions.")
        return latitude, longitude


def _stations_in_open_closed_range(
    stations_by_mile_marker: list[CorridorStation],
    range_start_miles: float,
    range_end_miles: float,
) -> list[CorridorStation]:
    return [
        station
        for station in stations_by_mile_marker
        if range_start_miles + MILES_EPSILON < station.mile_marker <= range_end_miles + MILES_EPSILON
    ]


def _price_at_current_location(
    current_station: CorridorStation | None,
    reachable_stations: list[CorridorStation],
) -> float:
    if current_station is not None:
        return current_station.retail_price
    # Origin has no posted price; compare against the first reachable station
    # so a cheaper stop further along is still preferred as the first purchase.
    if reachable_stations:
        return reachable_stations[0].retail_price
    return float("inf")


def _gallons_needed_to_cover_miles(miles: float, vehicle_mpg: float) -> float:
    if miles <= MILES_EPSILON:
        return 0.0
    return miles / vehicle_mpg


def _record_purchase(
    fuel_stops: list[dict[str, Any]],
    station: CorridorStation | None,
    gallons_purchased: float,
) -> None:
    if station is None or gallons_purchased <= GALLONS_EPSILON:
        return
    cost_usd = gallons_purchased * station.retail_price
    fuel_stops.append(
        {
            "station_name": station.name,
            "address": station.address,
            "city": station.city,
            "state": station.state,
            "latitude": station.latitude,
            "longitude": station.longitude,
            "mile_marker": round(station.mile_marker, 3),
            "gallons_purchased": round(gallons_purchased, 3),
            "price_per_gallon_usd": round(station.retail_price, 3),
            "cost_usd": round(cost_usd, 2),
        }
    )
