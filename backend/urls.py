"""
DESCRIPTION: Root URL configuration for DestFuel.
EXPLANATION: Exposes health, OpenAPI docs, and mounts fuel_routing under /api/.
PURPOSE: Match the EasyStories include() pattern used for feature apps.
"""

from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView


def health_check(_request):
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("health", health_check, name="health-check"),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("admin/", admin.site.urls),
    path("api/", include("fuel_routing.urls")),
]
