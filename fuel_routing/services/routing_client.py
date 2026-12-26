"""
DESCRIPTION: OSRM HTTP client for a single driving route.
EXPLANATION: Requests overview=full GeoJSON geometry, converts meters to miles,
and caches the parsed route per start/finish pair.
PURPOSE: Guarantee one routing call per API request and reuse repeats.
"""

from __future__ import annotations

import logging
from typing import Any

import requests

from fuel_routing.services.geo_math import meters_to_miles

logger = logging.getLogger(__name__)

OSRM_ROUTE_URL = "https://router.project-osrm.org/route/v1/driving/{coordinates}"


class RoutingClient:
    """Fetches one driving route from the public OSRM API."""

    @staticmethod
    def get_driving_route(
        start_latitude: float,
        start_longitude: float,
        finish_latitude: float,
        finish_longitude: float,
    ) -> dict[str, Any]:
        """
        DESCRIPTION: Return distance_miles and GeoJSON LineString coordinates.
        EXPLANATION: Reads the cache first; on a miss, calls OSRM once and
        stores the first route.
        PURPOSE: Keep routing off the per-station path and inside the timeout.
        """
        cache_key = RoutingClient._cache_key(
            start_latitude,
            start_longitude,
            finish_latitude,
            finish_longitude,
        )
        cached_route = RoutingClient._read_cache(cache_key)
        if cached_route is not None:
            return cached_route

        route = RoutingClient._fetch_route(
            start_latitude,
            start_longitude,
            finish_latitude,
            finish_longitude,
        )
        RoutingClient._write_cache(cache_key, route)
        return route

    @staticmethod
    def _fetch_route(
        start_latitude: float,
        start_longitude: float,
        finish_latitude: float,
        finish_longitude: float,
    ) -> dict[str, Any]:
        timeout_seconds = RoutingClient._timeout_seconds()
        coordinates = (
            f"{start_longitude},{start_latitude};{finish_longitude},{finish_latitude}"
        )
        try:
            response = requests.get(
                OSRM_ROUTE_URL.format(coordinates=coordinates),
                params={"overview": "full", "geometries": "geojson"},
                timeout=timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("OSRM routing failed: %s", exc)
            raise RoutingUnavailableError("Routing service unavailable or timed out.") from exc

        if payload.get("code") != "Ok" or not payload.get("routes"):
            # OSRM understood the request but could not build a driving route.
            raise RouteNotFoundError("No driving route found between the given locations.")

        first_route = payload["routes"][0]
        geometry = first_route.get("geometry") or {}
        coordinates_lng_lat = geometry.get("coordinates") or []
        if len(coordinates_lng_lat) < 2:
            raise RouteNotFoundError("No driving route found between the given locations.")

        return {
            "distance_miles": meters_to_miles(float(first_route["distance"])),
            "coordinates": coordinates_lng_lat,
        }

    @staticmethod
    def _cache_key(
        start_latitude: float,
        start_longitude: float,
        finish_latitude: float,
        finish_longitude: float,
    ) -> str:
        return (
            "osrm:"
            f"{start_latitude:.5f},{start_longitude:.5f}:"
            f"{finish_latitude:.5f},{finish_longitude:.5f}"
        )

    @staticmethod
    def _timeout_seconds() -> float:
        try:
            from django.conf import settings

            return float(getattr(settings, "ROUTING_TIMEOUT_SECONDS", 5))
        except Exception:
            return 5.0

    @staticmethod
    def _read_cache(cache_key: str) -> dict[str, Any] | None:
        try:
            from django.core.cache import cache

            return cache.get(cache_key)
        except Exception:
            return None

    @staticmethod
    def _write_cache(cache_key: str, route: dict[str, Any]) -> None:
        try:
            from django.conf import settings
            from django.core.cache import cache

            timeout_seconds = int(getattr(settings, "ROUTE_CACHE_TIMEOUT_SECONDS", 3600))
            cache.set(cache_key, route, timeout_seconds)
        except Exception:
            return


class RoutingUnavailableError(Exception):
    """Raised when OSRM is unreachable or times out."""


class RouteNotFoundError(Exception):
    """Raised when OSRM returns no usable driving route."""
