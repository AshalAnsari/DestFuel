"""
DESCRIPTION: Management command that loads the OPIS fuel-price CSV.
EXPLANATION: Reads UTF-8 with BOM, keeps US states, deduplicates on normalized
address/city/state, and bulk-creates FuelStation rows.
PURPOSE: One-time catalog load before geocoding and serving route plans.
"""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from fuel_routing.models import FuelStation
from fuel_routing.selectors.fuel_station_selector import FuelStationSelector
from fuel_routing.services.geo_math import US_STATE_CODES

BULK_CREATE_BATCH_SIZE = 500


class Command(BaseCommand):
    help = "Import US fuel stations from the OPIS retail-price CSV."

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str, help="Path to the fuel prices CSV file.")

    def handle(self, *args, **options):
        csv_path = Path(options["csv_path"])
        if not csv_path.is_file():
            raise CommandError(f"CSV file not found: {csv_path}")

        stations_by_location = self._read_deduplicated_us_stations(csv_path)
        created_count = self._upsert_stations(stations_by_location)
        FuelStationSelector.clear_cache()
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {len(stations_by_location)} unique US stations "
                f"({created_count} newly created)."
            )
        )

    def _read_deduplicated_us_stations(self, csv_path: Path) -> dict[tuple[str, str, str], dict]:
        stations_by_location: dict[tuple[str, str, str], dict] = {}
        # utf-8-sig strips the BOM; csv handles quoted addresses that contain commas.
        with csv_path.open(newline="", encoding="utf-8-sig") as csv_file:
            reader = csv.DictReader(csv_file)
            for row in reader:
                parsed_station = self._parse_row(row)
                if parsed_station is None:
                    continue
                location_key = (
                    parsed_station["address"].lower(),
                    parsed_station["city"].lower(),
                    parsed_station["state"],
                )
                existing_station = stations_by_location.get(location_key)
                # Duplicate (Address, City, State) rows keep the lowest retail
                # price so the planner never overpays for the same physical stop.
                if existing_station is None or parsed_station["retail_price"] < existing_station["retail_price"]:
                    stations_by_location[location_key] = parsed_station
        return stations_by_location

    def _parse_row(self, row: dict) -> dict | None:
        state = (row.get("State") or "").strip().upper()
        # Canadian provinces appear in the source file and are out of scope.
        if state not in US_STATE_CODES:
            return None

        address = (row.get("Address") or "").strip()
        city = (row.get("City") or "").strip()
        name = (row.get("Truckstop Name") or "").strip()
        if not address or not city or not name:
            return None

        try:
            retail_price = Decimal(str(row.get("Retail Price")).strip())
            opis_truckstop_id = int(str(row.get("OPIS Truckstop ID")).strip())
        except (InvalidOperation, TypeError, ValueError):
            return None

        return {
            "name": name,
            "address": address,
            "city": city,
            "state": state,
            "retail_price": retail_price,
            "opis_truckstop_id": opis_truckstop_id,
        }

    def _upsert_stations(self, stations_by_location: dict[tuple[str, str, str], dict]) -> int:
        existing_keys = {
            (address.lower(), city.lower(), state)
            for address, city, state in FuelStation.objects.values_list("address", "city", "state")
        }
        stations_to_create = [
            FuelStation(**station_fields)
            for location_key, station_fields in stations_by_location.items()
            if location_key not in existing_keys
        ]
        created_count = 0
        for batch_start in range(0, len(stations_to_create), BULK_CREATE_BATCH_SIZE):
            batch = stations_to_create[batch_start : batch_start + BULK_CREATE_BATCH_SIZE]
            FuelStation.objects.bulk_create(batch, ignore_conflicts=True)
            created_count += len(batch)
        return created_count
