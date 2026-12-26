"""
DESCRIPTION: Django settings for the DestFuel route-planning API.
EXPLANATION: Loads environment overrides, registers fuel_routing, and exposes
the vehicle, corridor, routing, and geocoding constants used by services.
PURPOSE: Keep runtime configuration in one place so assessment defaults stay
tunable without code changes.
"""

from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv("SECRET_KEY", "django-insecure-destfuel-assessment-key")
DEBUG = os.getenv("DEBUG", "True") == "True"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "fuel_routing.apps.FuelRoutingConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "backend.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

WSGI_APPLICATION = "backend.wsgi.application"
ASGI_APPLICATION = "backend.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# In-process cache: routing and geocoding results are reused across requests
# without introducing a separate cache backend for this assessment service.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "destfuel-default",
    }
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.AllowAny",),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.getenv("THROTTLE_ANON_RATE", "200/min"),
        "fuel_routes": os.getenv("THROTTLE_FUEL_ROUTES_RATE", "60/min"),
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "DestFuel Route Planning API",
    "DESCRIPTION": "Cost-optimal fuel stops along a USA driving route.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# Maximum driving range on a full tank. 500 miles matches the assessment vehicle
# and equals 50 gallons at the configured 10 MPG economy.
VEHICLE_RANGE_MILES = 500

# Fuel economy used to convert miles into gallons. 10 MPG is the assessment
# assumption and keeps gallon math easy to audit by hand.
VEHICLE_MPG = 10

# Stations farther than this from the route polyline are ignored. Five miles
# keeps stops realistically reachable from the highway without flooding the
# planner with off-route stations.
CORRIDOR_MILES = 5

# The vehicle begins the trip with a full tank, so the first 500 miles need no
# purchase unless a later setting disables this default.
STARTS_WITH_FULL_TANK = True

# Public OSRM can stall; five seconds fails the request instead of hanging
# the API worker on a single routing call.
ROUTING_TIMEOUT_SECONDS = 5

# Identical start/finish pairs reuse the same OSRM geometry for one hour,
# which covers repeated map redraws without serving a stale road network.
ROUTE_CACHE_TIMEOUT_SECONDS = 3600

# Nominatim blocks generic library User-Agents and placeholder emails with 403.
# This value identifies the assessment app; override it with a real contact
# address through the NOMINATIM_USER_AGENT environment variable.
NOMINATIM_USER_AGENT = os.getenv(
    "NOMINATIM_USER_AGENT",
    "DestFuelRoutePlanner/1.0 (backend engineering assessment)",
)

# Nominatim can be slower than OSRM; ten seconds avoids aborting a valid lookup
# while still failing a hung geocode request.
NOMINATIM_TIMEOUT_SECONDS = 10

# City-level and address geocodes are stable; cache them for a day so repeated
# "City, ST" inputs do not hit Nominatim on every plan request.
GEOCODE_CACHE_TIMEOUT_SECONDS = 86400

# Nominatim usage policy caps traffic at one request per second.
NOMINATIM_MIN_SECONDS_BETWEEN_REQUESTS = 1.0

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "{levelname} {name} {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
}
