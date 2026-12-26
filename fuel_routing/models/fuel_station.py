"""
DESCRIPTION: Persistence model for a priced truck stop used by the route planner.
EXPLANATION: Stores OPIS identity, postal address, retail price, and optional
geocoded coordinates with a precision flag from the Nominatim import.
PURPOSE: Give the planner a durable, queryable station catalog after the CSV
import and the one-time geocoding pass.
"""

from django.db import models


class FuelStation(models.Model):
    """A US fuel station with a retail price and optional coordinates."""

    class GeocodePrecision(models.TextChoices):
        EXACT = "exact", "Exact"
        CITY = "city", "City"
        FAILED = "failed", "Failed"

    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=128)
    state = models.CharField(max_length=2, db_index=True)
    retail_price = models.DecimalField(max_digits=6, decimal_places=5)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    geocode_precision = models.CharField(
        max_length=16,
        choices=GeocodePrecision.choices,
        blank=True,
        default="",
    )
    opis_truckstop_id = models.IntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["address", "city", "state"],
                name="unique_fuel_station_address_city_state",
            )
        ]
        indexes = [
            models.Index(fields=["latitude", "longitude"], name="fuel_station_lat_lng_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state})"
