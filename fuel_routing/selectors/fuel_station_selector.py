"""
DESCRIPTION: In-memory catalog of priced, geocoded US fuel stations.
EXPLANATION: Loads the table once per process and serves the same list to every
route request. Callers never scan FuelStation on the hot path.
PURPOSE: Keep typical cross-country plans well under two seconds after routing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fuel_routing.models import FuelStation

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CachedFuelStation:
    """
    DESCRIPTION: Immutable station snapshot held in process memory.
    EXPLANATION: Copies the fields the planner needs so request handling does
    not touch the ORM.
    PURPOSE: Avoid N+1 queries while selecting corridor candidates.
    """

    station_id: int
    name: str
    address: str
    city: str
    state: str
    retail_price: float
    latitude: float
    longitude: float


class FuelStationSelector:
    """Loads and caches priced, geocoded stations for corridor search."""

    _cached_stations: list[CachedFuelStation] | None = None

    @staticmethod
    def get_priced_geocoded_stations() -> list[CachedFuelStation]:
        """
        DESCRIPTION: Return every US station that has a price and coordinates.
        EXPLANATION: Hits the database only on the first call in this process.
        PURPOSE: Satisfy the "load once, never per request" performance rule.
        """
        if FuelStationSelector._cached_stations is None:
            FuelStationSelector._cached_stations = FuelStationSelector._load_stations()
        return FuelStationSelector._cached_stations

    @staticmethod
    def clear_cache() -> None:
        """
        DESCRIPTION: Drop the in-memory station catalog.
        EXPLANATION: Next read reloads from the database.
        PURPOSE: Let tests and management commands observe newly imported rows.
        """
        FuelStationSelector._cached_stations = None

    @staticmethod
    def _load_stations() -> list[CachedFuelStation]:
        station_rows = (
            FuelStation.objects.filter(
                latitude__isnull=False,
                longitude__isnull=False,
            )
            .exclude(geocode_precision=FuelStation.GeocodePrecision.FAILED)
            .only(
                "id",
                "name",
                "address",
                "city",
                "state",
                "retail_price",
                "latitude",
                "longitude",
            )
        )
        cached_stations = [
            CachedFuelStation(
                station_id=station.id,
                name=station.name,
                address=station.address,
                city=station.city,
                state=station.state,
                retail_price=float(station.retail_price),
                latitude=station.latitude,
                longitude=station.longitude,
            )
            for station in station_rows
        ]
        logger.info("Loaded %s geocoded fuel stations into memory", len(cached_stations))
        return cached_stations
