"""
DESCRIPTION: Management command that geocodes FuelStation rows via Nominatim.
EXPLANATION: Skips stations that already have coordinates, tries an exact
address query, then a city fallback, and writes geocode_precision.
PURPOSE: Attach latitude/longitude once so API requests never geocode the catalog.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from fuel_routing.models import FuelStation
from fuel_routing.selectors.fuel_station_selector import FuelStationSelector
from fuel_routing.services.geocoding_client import GeocodingClient, GeocodingUnavailableError


class Command(BaseCommand):
    help = "Geocode fuel stations that do not yet have latitude and longitude."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Optional maximum number of stations to geocode in this run.",
        )

    def handle(self, *args, **options):
        stations = FuelStation.objects.filter(latitude__isnull=True).order_by("id")
        limit = options["limit"]
        if limit:
            stations = stations[:limit]

        geocoded_count = 0
        failed_count = 0
        processed_count = 0
        for station in stations.iterator():
            try:
                precision = self._geocode_station(station)
            except GeocodingUnavailableError as exc:
                raise CommandError(f"Geocoding stopped: {exc}") from exc

            processed_count += 1
            if precision == FuelStation.GeocodePrecision.FAILED:
                failed_count += 1
            else:
                geocoded_count += 1

            if processed_count % 50 == 0:
                self.stdout.write(
                    f"Processed {processed_count} stations "
                    f"({geocoded_count} geocoded, {failed_count} failed)."
                )

        FuelStationSelector.clear_cache()
        self.stdout.write(
            self.style.SUCCESS(
                f"Geocoded {geocoded_count} stations; {failed_count} failed."
            )
        )

    def _geocode_station(self, station: FuelStation) -> str:
        coordinates = GeocodingClient.geocode_station_address(
            station.address,
            station.city,
            station.state,
        )
        precision = FuelStation.GeocodePrecision.EXACT
        if coordinates is None:
            # Street address missed; city centroid still lets the station sit
            # near the corridor, at the cost of a coarser mile marker.
            coordinates = GeocodingClient.geocode_city(station.city, station.state)
            precision = FuelStation.GeocodePrecision.CITY

        if coordinates is None:
            station.geocode_precision = FuelStation.GeocodePrecision.FAILED
            station.save(update_fields=["geocode_precision"])
            return FuelStation.GeocodePrecision.FAILED

        station.latitude, station.longitude = coordinates
        station.geocode_precision = precision
        station.save(update_fields=["latitude", "longitude", "geocode_precision"])
        return precision
