"""
DESCRIPTION: HTTP view for POST /api/fuel-routes/plan/.
EXPLANATION: Validates the body, calls RoutePlannerService, and maps service
exceptions onto 400, 422, and 503 responses.
PURPOSE: Expose the assessment API with OpenAPI metadata and request throttling.
"""

import logging

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from fuel_routing.serializers import RoutePlanRequestSerializer, RoutePlanResponseSerializer
from fuel_routing.services.route_planner_service import (
    ExternalServiceError,
    InvalidLocationError,
    RouteNotFoundError,
    RoutePlannerService,
    UnreachableRouteError,
)

logger = logging.getLogger(__name__)


class FuelRouteRateThrottle(AnonRateThrottle):
    """
    DESCRIPTION: Per-client throttle for fuel-route planning.
    EXPLANATION: Uses the fuel_routes rate from REST_FRAMEWORK settings, the
    same scoped-rate pattern as the existing feed throttle.
    PURPOSE: Protect the public OSRM/Nominatim dependencies from burst traffic.
    """

    scope = "fuel_routes"


class RoutePlanView(APIView):
    """Create a cost-optimal fuel plan for a USA driving route."""

    permission_classes = [AllowAny]
    throttle_classes = [FuelRouteRateThrottle]

    # -------------------------------
    # Create Route Plan
    # -------------------------------
    @extend_schema(
        request=RoutePlanRequestSerializer,
        responses={
            200: RoutePlanResponseSerializer,
            400: None,
            422: None,
            503: None,
        },
    )
    def post(self, request):
        serializer = RoutePlanRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            route_plan = RoutePlannerService.plan_route(
                start_location=serializer.validated_data["start"],
                finish_location=serializer.validated_data["finish"],
            )
        except InvalidLocationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except (RouteNotFoundError, UnreachableRouteError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except ExternalServiceError as exc:
            logger.warning("Route plan external service failure: %s", exc)
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        return Response(route_plan, status=status.HTTP_200_OK)
