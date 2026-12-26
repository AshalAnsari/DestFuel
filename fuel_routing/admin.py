"""
DESCRIPTION: Django admin registration for FuelStation.
EXPLANATION: Lists identity, price, and geocode fields so operators can inspect
the imported catalog.
PURPOSE: Support manual verification after import_fuel_prices and geocoding.
"""

from django.contrib import admin

from fuel_routing.models import FuelStation


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "name",
        "city",
        "state",
        "retail_price",
        "geocode_precision",
        "latitude",
        "longitude",
    )
    search_fields = ("name", "address", "city", "opis_truckstop_id")
    list_filter = ("state", "geocode_precision")
