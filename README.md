# DestFuel

Django REST API that plans a USA driving route and recommends cost-optimal fuel stops.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py import_fuel_prices fuel-prices-for-be-assessment.csv
python manage.py geocode_fuel_stations
python manage.py runserver
```

`geocode_fuel_stations` calls OpenStreetMap Nominatim at most once per second, so a full catalog run takes a few hours. Re-running skips stations that already have coordinates. Use `--limit 50` for a short smoke run.

Nominatim rejects generic User-Agents with HTTP 403. The default `NOMINATIM_USER_AGENT` identifies this app. Override it with a real contact string if you run a large geocode job:

```bash
export NOMINATIM_USER_AGENT="DestFuelRoutePlanner/1.0 (your-real-contact-email)"
```

If the app is running in Docker, rebuild the image after code changes, then re-run the command inside the container.

## Tests

```bash
python manage.py test fuel_routing
```

Tests mock OSRM and Nominatim. They do not make network calls.

## Example request

```bash
curl -X POST http://127.0.0.1:8000/api/fuel-routes/plan/ \
  -H "Content-Type: application/json" \
  -d '{"start": "39.7392,-104.9903", "finish": "34.0522,-118.2437"}'
```

`start` and `finish` also accept `"City, ST"`. Coordinates are preferred because they skip geocoding.

Example response shape:

```json
{
  "route": { "type": "LineString", "coordinates": [[-104.9903, 39.7392], [-118.2437, 34.0522]] },
  "total_distance_miles": 1015.2,
  "total_gallons_consumed": 101.52,
  "total_gallons_purchased": 51.52,
  "total_fuel_cost_usd": 164.86,
  "fuel_stops": [
    {
      "station_name": "Example Stop",
      "address": "I-70 Exit 1",
      "city": "Denver",
      "state": "CO",
      "latitude": 39.7392,
      "longitude": -104.9903,
      "mile_marker": 210.4,
      "gallons_purchased": 20.0,
      "price_per_gallon_usd": 3.199,
      "cost_usd": 63.98
    }
  ]
}
```

The numbers above are illustrative. Live totals depend on the OSRM route and the geocoded station catalog.

OpenAPI docs: `http://127.0.0.1:8000/api/docs/`

## Assumptions

- The vehicle starts with a full tank (`STARTS_WITH_FULL_TANK = True`).
- Range is 500 miles and economy is 10 MPG, so a full tank is 50 gallons.
- Duplicate CSV rows that share a normalized `(Address, City, State)` keep the lowest retail price.
- A station is a candidate only when it lies within a 5-mile corridor of the route polyline.
- Canadian provinces in the source CSV are excluded; only US states and DC are imported.
- Stations are geocoded with Nominatim using `"<Address>, <City>, <State>, USA"`. If that lookup fails, the command falls back to a city-level query and records `geocode_precision` as `exact`, `city`, or `failed`.
- Fuel is bought only at listed stations. The origin is not a fuel stop.
- Supported locations are the continental USA, Alaska, and Hawaii (bounding-box check).
- Each API request makes one OSRM routing call. Station search uses the in-memory catalog, not per-station routing.
