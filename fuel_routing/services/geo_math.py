"""
DESCRIPTION: Pure geographic helpers for distance, corridors, and mile markers.
EXPLANATION: Uses Haversine distance on a spherical Earth and walks a route
polyline to measure how far each vertex sits from the trip origin.
PURPOSE: Keep corridor filtering and mile-marker math unit-testable without
Django, a database, or a network call.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

EARTH_RADIUS_MILES = 3958.7613
METERS_PER_MILE = 1609.344

# Continental US, Alaska, and Hawaii. Used to reject inputs outside the USA.
USA_BOUNDING_BOXES = (
    (24.396308, 49.384358, -124.848974, -66.885444),
    (51.214183, 71.365162, -179.148909, -129.979506),
    (18.910361, 22.236428, -160.247100, -154.806773),
    (51.200000, 54.000000, 172.300000, 179.999999),  # western Aleutians
)

US_STATE_CODES = frozenset(
    {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA",
        "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA",
        "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY",
        "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX",
        "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    }
)


def haversine_miles(
    start_latitude: float,
    start_longitude: float,
    finish_latitude: float,
    finish_longitude: float,
) -> float:
    """
    DESCRIPTION: Great-circle distance in miles between two WGS84 points.
    EXPLANATION: Converts degrees to radians and applies the Haversine formula.
    PURPOSE: Measure station-to-route distance and polyline segment length.
    """
    start_latitude_radians = math.radians(start_latitude)
    finish_latitude_radians = math.radians(finish_latitude)
    delta_latitude = math.radians(finish_latitude - start_latitude)
    delta_longitude = math.radians(finish_longitude - start_longitude)

    haversine_of_central_angle = (
        math.sin(delta_latitude / 2) ** 2
        + math.cos(start_latitude_radians)
        * math.cos(finish_latitude_radians)
        * math.sin(delta_longitude / 2) ** 2
    )
    central_angle = 2 * math.asin(min(1.0, math.sqrt(haversine_of_central_angle)))
    return EARTH_RADIUS_MILES * central_angle


def meters_to_miles(distance_meters: float) -> float:
    """
    DESCRIPTION: Convert OSRM meters to statute miles.
    EXPLANATION: Divides by the international miles-to-meters constant.
    PURPOSE: Keep planner math in miles, matching the vehicle range units.
    """
    return distance_meters / METERS_PER_MILE


def is_inside_usa(latitude: float, longitude: float) -> bool:
    """
    DESCRIPTION: Return True when a coordinate falls in a supported US region.
    EXPLANATION: Tests continental US, Alaska, Hawaii, and the western Aleutians.
    PURPOSE: Reject start/finish points outside the USA before routing.
    """
    for min_latitude, max_latitude, min_longitude, max_longitude in USA_BOUNDING_BOXES:
        if min_latitude <= latitude <= max_latitude and min_longitude <= longitude <= max_longitude:
            return True
    return False


def cumulative_miles_along_route(
    route_points_lat_lng: Sequence[tuple[float, float]],
) -> list[float]:
    """
    DESCRIPTION: Mile marker of every polyline vertex, starting at 0.
    EXPLANATION: Accumulates Haversine length of each consecutive segment.
    PURPOSE: Convert the nearest route vertex of a station into a mile_marker.
    """
    if not route_points_lat_lng:
        return []

    cumulative_miles = [0.0]
    miles_so_far = 0.0
    for point_index in range(1, len(route_points_lat_lng)):
        previous_latitude, previous_longitude = route_points_lat_lng[point_index - 1]
        current_latitude, current_longitude = route_points_lat_lng[point_index]
        miles_so_far += haversine_miles(
            previous_latitude,
            previous_longitude,
            current_latitude,
            current_longitude,
        )
        cumulative_miles.append(miles_so_far)
    return cumulative_miles


def nearest_route_point(
    station_latitude: float,
    station_longitude: float,
    route_points_lat_lng: Sequence[tuple[float, float]],
    corridor_miles: float,
) -> tuple[int, float] | None:
    """
    DESCRIPTION: Index and distance of the route vertex closest to a station.
    EXPLANATION: Skips vertices whose degree delta cannot fall inside the
    corridor, then keeps the smallest Haversine distance.
    PURPOSE: Decide corridor membership and the station mile_marker cheaply.
    """
    latitude_margin = corridor_miles / 69.0
    longitude_margin = corridor_miles / max(
        69.0 * math.cos(math.radians(station_latitude)),
        0.01,
    )

    nearest_index = -1
    nearest_distance_miles = float("inf")
    for point_index, (route_latitude, route_longitude) in enumerate(route_points_lat_lng):
        # Degree window is cheaper than Haversine and cannot drop a true corridor hit.
        if abs(route_latitude - station_latitude) > latitude_margin:
            continue
        if abs(route_longitude - station_longitude) > longitude_margin:
            continue
        distance_miles = haversine_miles(
            station_latitude,
            station_longitude,
            route_latitude,
            route_longitude,
        )
        if distance_miles < nearest_distance_miles:
            nearest_distance_miles = distance_miles
            nearest_index = point_index

    if nearest_index < 0 or nearest_distance_miles > corridor_miles:
        return None
    return nearest_index, nearest_distance_miles


def bounding_box_for_route(
    route_points_lat_lng: Sequence[tuple[float, float]],
    corridor_miles: float,
) -> tuple[float, float, float, float]:
    """
    DESCRIPTION: Axis-aligned box around a route, padded by the corridor.
    EXPLANATION: Expands min/max latitude and longitude by corridor miles
    converted to degrees at the route's extreme latitudes.
    PURPOSE: Drop stations that cannot be near the route before Haversine work.
    """
    latitudes = [point[0] for point in route_points_lat_lng]
    longitudes = [point[1] for point in route_points_lat_lng]
    min_latitude = min(latitudes)
    max_latitude = max(latitudes)
    min_longitude = min(longitudes)
    max_longitude = max(longitudes)

    latitude_padding = corridor_miles / 69.0
    extreme_latitude = max(abs(min_latitude), abs(max_latitude))
    longitude_padding = corridor_miles / max(
        69.0 * math.cos(math.radians(extreme_latitude)),
        0.01,
    )
    return (
        min_latitude - latitude_padding,
        max_latitude + latitude_padding,
        min_longitude - longitude_padding,
        max_longitude + longitude_padding,
    )


def is_inside_bounding_box(
    latitude: float,
    longitude: float,
    bounding_box: tuple[float, float, float, float],
) -> bool:
    """
    DESCRIPTION: Test whether a point lies inside a lat/lng bounding box.
    EXPLANATION: Inclusive comparison against the four box edges.
    PURPOSE: First-pass corridor filter before exact nearest-vertex distance.
    """
    min_latitude, max_latitude, min_longitude, max_longitude = bounding_box
    return (
        min_latitude <= latitude <= max_latitude
        and min_longitude <= longitude <= max_longitude
    )


def geojson_coordinates_to_lat_lng(
    geojson_coordinates: Iterable[Sequence[float]],
) -> list[tuple[float, float]]:
    """
    DESCRIPTION: Convert GeoJSON [lng, lat] pairs into (lat, lng) tuples.
    EXPLANATION: OSRM and GeoJSON store longitude first; planner math uses lat first.
    PURPOSE: Keep Haversine inputs consistent after the routing call.
    """
    return [(float(pair[1]), float(pair[0])) for pair in geojson_coordinates]
