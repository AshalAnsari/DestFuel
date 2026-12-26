"""
DESCRIPTION: Nominatim HTTP client for address and city geocoding.
EXPLANATION: Sends a descriptive User-Agent, waits at least one second between
live requests, and caches each unique query string under a memcached-safe key.
PURPOSE: Geocode CSV stations once and resolve "City, ST" API inputs without
violating Nominatim usage policy.
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

import requests

logger = logging.getLogger(__name__)

NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
DEFAULT_NOMINATIM_USER_AGENT = "DestFuelRoutePlanner/1.0 (backend engineering assessment)"
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class GeocodingClient:
    """Thin Nominatim wrapper used by import-time jobs and request geocoding."""

    _last_request_monotonic: float = 0.0
    _query_cache: dict[str, tuple[float, float] | None] = {}

    @staticmethod
    def geocode_query(query: str) -> tuple[float, float] | None:
        """
        DESCRIPTION: Resolve a free-text query to (latitude, longitude).
        EXPLANATION: Returns a cached result when present; otherwise calls
        Nominatim, limited to the USA, and stores the outcome including misses.
        PURPOSE: Guarantee each unique address is looked up at most once.
        """
        normalized_query = " ".join(query.split())
        if normalized_query in GeocodingClient._query_cache:
            return GeocodingClient._query_cache[normalized_query]

        django_cached = GeocodingClient._read_django_cache(normalized_query)
        if django_cached is not _CACHE_MISS:
            GeocodingClient._query_cache[normalized_query] = django_cached
            return django_cached

        coordinates = GeocodingClient._fetch_coordinates(normalized_query)
        GeocodingClient._query_cache[normalized_query] = coordinates
        GeocodingClient._write_django_cache(normalized_query, coordinates)
        return coordinates

    @staticmethod
    def geocode_station_address(address: str, city: str, state: str) -> tuple[float, float] | None:
        """
        DESCRIPTION: Geocode a station as "<Address>, <City>, <State>, USA".
        EXPLANATION: Delegates to the shared query helper.
        PURPOSE: Match the assessment query format for exact station lookup.
        """
        return GeocodingClient.geocode_query(f"{address}, {city}, {state}, USA")

    @staticmethod
    def geocode_city(city: str, state: str) -> tuple[float, float] | None:
        """
        DESCRIPTION: Geocode a city and state inside the USA.
        EXPLANATION: Used as the station fallback and for "City, ST" inputs.
        PURPOSE: Recover a usable point when the street address is unknown.
        """
        return GeocodingClient.geocode_query(f"{city}, {state}, USA")

    @staticmethod
    def cache_key_for_query(query: str) -> str:
        """
        DESCRIPTION: Build a cache key that is safe for every Django backend.
        EXPLANATION: Hashes the query so spaces, commas, and '&' never appear
        in the key. LocMem tolerates those characters; memcached does not.
        PURPOSE: Avoid CacheKeyWarning and keep cache lookups stable.
        """
        digest = hashlib.sha256(query.encode("utf-8")).hexdigest()
        return f"nominatim:{digest}"

    @staticmethod
    def _fetch_coordinates(query: str) -> tuple[float, float] | None:
        user_agent, timeout_seconds = GeocodingClient._nominatim_settings()
        last_error: Exception | None = None

        for attempt_number in range(1, 4):
            GeocodingClient._enforce_rate_limit()
            try:
                response = requests.get(
                    NOMINATIM_SEARCH_URL,
                    params={
                        "q": query,
                        "format": "json",
                        "limit": 1,
                        "countrycodes": "us",
                    },
                    headers={
                        "User-Agent": user_agent,
                        "Accept": "application/json",
                    },
                    timeout=timeout_seconds,
                )
            except requests.RequestException as exc:
                last_error = exc
                logger.warning(
                    "Nominatim lookup failed for %s on attempt %s: %s",
                    query,
                    attempt_number,
                    exc,
                )
                continue

            if response.status_code == 403:
                # Public Nominatim blocks generic or placeholder User-Agents.
                raise GeocodingUnavailableError(
                    "Nominatim returned 403 Forbidden. Set NOMINATIM_USER_AGENT "
                    "to a string that identifies this application."
                )

            if response.status_code in RETRYABLE_STATUS_CODES:
                last_error = requests.HTTPError(
                    f"{response.status_code} from Nominatim",
                    response=response,
                )
                logger.warning(
                    "Nominatim returned %s for %s on attempt %s",
                    response.status_code,
                    query,
                    attempt_number,
                )
                continue

            try:
                response.raise_for_status()
                payload: list[dict[str, Any]] = response.json()
            except (requests.RequestException, ValueError) as exc:
                logger.warning("Nominatim lookup failed for %s: %s", query, exc)
                raise GeocodingUnavailableError(
                    "Geocoding service unavailable or timed out."
                ) from exc

            if not payload:
                return None
            return float(payload[0]["lat"]), float(payload[0]["lon"])

        raise GeocodingUnavailableError(
            "Geocoding service unavailable or timed out."
        ) from last_error

    @staticmethod
    def _enforce_rate_limit() -> None:
        min_interval = GeocodingClient._min_seconds_between_requests()
        elapsed = time.monotonic() - GeocodingClient._last_request_monotonic
        remaining = min_interval - elapsed
        if remaining > 0:
            time.sleep(remaining)
        GeocodingClient._last_request_monotonic = time.monotonic()

    @staticmethod
    def _nominatim_settings() -> tuple[str, float]:
        try:
            from django.conf import settings

            user_agent = getattr(
                settings,
                "NOMINATIM_USER_AGENT",
                DEFAULT_NOMINATIM_USER_AGENT,
            )
            timeout_seconds = float(getattr(settings, "NOMINATIM_TIMEOUT_SECONDS", 10))
            return user_agent, timeout_seconds
        except Exception:
            return DEFAULT_NOMINATIM_USER_AGENT, 10.0

    @staticmethod
    def _min_seconds_between_requests() -> float:
        try:
            from django.conf import settings

            return float(getattr(settings, "NOMINATIM_MIN_SECONDS_BETWEEN_REQUESTS", 1.0))
        except Exception:
            return 1.0

    @staticmethod
    def _read_django_cache(query: str) -> tuple[float, float] | None | object:
        try:
            from django.core.cache import cache

            return cache.get(GeocodingClient.cache_key_for_query(query), _CACHE_MISS)
        except Exception:
            return _CACHE_MISS

    @staticmethod
    def _write_django_cache(query: str, coordinates: tuple[float, float] | None) -> None:
        try:
            from django.conf import settings
            from django.core.cache import cache

            timeout_seconds = int(getattr(settings, "GEOCODE_CACHE_TIMEOUT_SECONDS", 86400))
            cache.set(
                GeocodingClient.cache_key_for_query(query),
                coordinates,
                timeout_seconds,
            )
        except Exception:
            return


class GeocodingUnavailableError(Exception):
    """Raised when Nominatim is unreachable, forbidden, or times out."""


_CACHE_MISS = object()
