import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_fuel_log_utils import AssetFuelLogUtils

logger = logging.getLogger(__name__)

class AssetFuelLogViewSet(viewsets.ViewSet):
    """
    Fuel log endpoints scoped to a specific asset.
    All URLs are nested under /asset/{asset_pk}/fuel-log/...
    """

    def _utils(self, request):
        return AssetFuelLogUtils(request)
    
    # GET /asset/{asset_pk}/fuel-log/list/
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_fuel_logs(self, request, asset_pk=None):
        """
        Query params (all optional):
          - date_from:  YYYY-MM-DD
          - date_to:    YYYY-MM-DD
          - fuel_type:  DIESEL | GASOLINE_PETROL | etc.
        """
        try:
            data = self._utils(request).list_fuel_logs(asset_pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing fuel logs for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # GET /asset/{asset_pk}/fuel-log/{pk}/detail/
    @action(detail=True, methods=["GET"], url_path="detail", permission_classes=[IsAuthenticated])
    def get_fuel_log(self, request, asset_pk=None, pk=None):
        try:
            data = self._utils(request).get_fuel_log(asset_pk, pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching fuel log {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # POST /asset/{asset_pk}/fuel-log/create/
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_fuel_log(self, request, asset_pk=None):
        """
        Required fields:
          - fuel_date:      YYYY-MM-DD
          - quantity:       decimal > 0
          - rate_per_unit:  decimal > 0
          - fuel_type:      DIESEL | GASOLINE_PETROL | LPG | CNG | ...
          - unit:           LTR | GAL | BBL | CFT | KG | KWH

        Optional fields:
          - work_log:   id of an AssetWorkLog for the same asset
                        (links fuel consumption to a specific working day)
          - supplier:   supplier id
          - slip_no:    fuel slip / receipt number
          - notes

        total_cost is always calculated as quantity × rate_per_unit.
        Any total_cost value in the payload is ignored.
        """
        try:
            data = self._utils(request).create_fuel_log(asset_pk)
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating fuel log for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # DELETE /asset/{asset_pk}/fuel-log/{pk}/delete/
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_fuel_log(self, request, asset_pk=None, pk=None):
        """
        Blocked if an accounting journal entry has already been posted for this fuel log.
        Reverse the journal entry first before deleting.
        """
        try:
            self._utils(request).delete_fuel_log(asset_pk, pk)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting fuel log {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # GET /asset/{asset_pk}/fuel-log/summary/
    @action(detail=False, methods=["GET"], url_path="summary", permission_classes=[IsAuthenticated])
    def fuel_summary(self, request, asset_pk=None):
        """
        Returns aggregated fuel stats for the asset.

        Query params (optional):
          - date_from: YYYY-MM-DD
          - date_to:   YYYY-MM-DD

        Response:
          - total_quantity:  sum of all fuel issued
          - total_cost:      total fuel cost
          - total_run_hours: sum of run hours on linked work logs
          - fuel_per_hour:   total_quantity / total_run_hours (null if no linked work logs)
        """
        try:
            data = self._utils(request).fuel_summary(asset_pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error computing fuel summary for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
