"""
DESCRIPTION: Request and response serializers for the route-plan endpoint.
EXPLANATION: Validates that start and finish are present strings. Coordinate
and USA checks that need geocoding run in the service after parsing.
PURPOSE: Document the API contract for drf-spectacular and reject empty input.
"""

from rest_framework import serializers

from fuel_routing.services.geo_math import is_inside_usa
from fuel_routing.services.route_planner_service import (
    CITY_STATE_PATTERN,
    COORDINATE_PATTERN,
)


class RoutePlanRequestSerializer(serializers.Serializer):
    """
    DESCRIPTION: Incoming start and finish locations.
    EXPLANATION: Accepts 'lat,lng' or 'City, ST'. Coordinate pairs are checked
    against the USA bounding boxes immediately; city names are format-checked
    here and resolved later.
    PURPOSE: Return HTTP 400 for missing or malformed input before routing.
    """

    start = serializers.CharField(max_length=128)
    finish = serializers.CharField(max_length=128)

    def validate_start(self, value: str) -> str:
        return self._validate_location_format(value, "start")

    def validate_finish(self, value: str) -> str:
        return self._validate_location_format(value, "finish")

    def _validate_location_format(self, value: str, field_name: str) -> str:
        location_value = value.strip()
        if not location_value:
            raise serializers.ValidationError(f"{field_name} is required.")

        coordinate_match = COORDINATE_PATTERN.match(location_value)
        if coordinate_match:
            latitude = float(coordinate_match.group(1))
            longitude = float(coordinate_match.group(2))
            if not is_inside_usa(latitude, longitude):
                raise serializers.ValidationError(
                    "Location is outside the supported USA regions "
                    "(continental US, Alaska, and Hawaii)."
                )
            return location_value

        if CITY_STATE_PATTERN.match(location_value):
            return location_value

        raise serializers.ValidationError("Location must be 'lat,lng' or 'City, ST'.")


class FuelStopSerializer(serializers.Serializer):
    """Serialized recommended fuel stop."""

    station_name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    mile_marker = serializers.FloatField()
    gallons_purchased = serializers.FloatField()
    price_per_gallon_usd = serializers.FloatField()
    cost_usd = serializers.FloatField()


class GeoJSONLineStringSerializer(serializers.Serializer):
    """GeoJSON LineString for the driving route."""

    type = serializers.CharField()
    coordinates = serializers.ListField(child=serializers.ListField(child=serializers.FloatField()))


class RoutePlanResponseSerializer(serializers.Serializer):
    """Successful route-plan payload."""

    route = GeoJSONLineStringSerializer()
    total_distance_miles = serializers.FloatField()
    total_gallons_consumed = serializers.FloatField()
    total_gallons_purchased = serializers.FloatField()
    total_fuel_cost_usd = serializers.FloatField()
    fuel_stops = FuelStopSerializer(many=True)

