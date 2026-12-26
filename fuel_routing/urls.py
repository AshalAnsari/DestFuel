"""
DESCRIPTION: URL routes for the fuel_routing app.
EXPLANATION: Maps plan/ onto RoutePlanView. The project mounts this under /api/.
PURPOSE: Expose POST /api/fuel-routes/plan/.
"""

from django.urls import path

from fuel_routing.views import RoutePlanView

urlpatterns = [
    path("fuel-routes/plan/", RoutePlanView.as_view(), name="fuel-route-plan"),
]
