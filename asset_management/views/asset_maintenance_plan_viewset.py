import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_maintenance_utils import AssetMaintenancePlanUtils, AssetWorkOrderUtils

logger = logging.getLogger(__name__)

class AssetMaintenancePlanViewSet(viewsets.ViewSet):
    """
    Maintenance plan endpoints nested under /asset/{asset_pk}/maintenance-plan/...
    """

    def _utils(self, request):
        return AssetMaintenancePlanUtils(request)

    # GET /asset/{asset_pk}/maintenance-plan/list/
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_plans(self, request, asset_pk=None):
        try:
            data = self._utils(request).list_plans(asset_pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing maintenance plans for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # GET /asset/{asset_pk}/maintenance-plan/{pk}/detail/
    @action(detail=True, methods=["GET"], url_path="detail", permission_classes=[IsAuthenticated])
    def get_plan(self, request, asset_pk=None, pk=None):
        try:
            data = self._utils(request).get_plan(asset_pk, pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching maintenance plan {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # POST /asset/{asset_pk}/maintenance-plan/create/
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_plan(self, request, asset_pk=None):
        """
        Body:
          - name (required)
          - interval_days (required if interval_hours not set)
          - interval_hours (required if interval_days not set)
          - last_service_date, last_service_hour_meter: optional, seeds next_due calculations
          - active: defaults to true
        """
        try:
            data = self._utils(request).create_plan(asset_pk)
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating maintenance plan for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # PUT /asset/{asset_pk}/maintenance-plan/{pk}/update/
    @action(detail=True, methods=["PUT"], url_path="update", permission_classes=[IsAuthenticated])
    def update_plan(self, request, asset_pk=None, pk=None):
        try:
            data = self._utils(request).update_plan(asset_pk, pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating maintenance plan {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # DELETE /asset/{asset_pk}/maintenance-plan/{pk}/delete/
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_plan(self, request, asset_pk=None, pk=None):
        """Blocked if there are open or in-progress work orders on this plan."""
        try:
            self._utils(request).delete_plan(asset_pk, pk)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting maintenance plan {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class AssetWorkOrderViewSet(viewsets.ViewSet):
    """
    Work order endpoints nested under /asset/{asset_pk}/work-order/...
    """

    def _utils(self, request):
        return AssetWorkOrderUtils(request)

    # GET /asset/{asset_pk}/work-order/list/
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_work_orders(self, request, asset_pk=None):
        """
        Query params (optional):
          - status: OPEN | IN_PROGRESS | COMPLETED | CANCELLED
        """
        try:
            data = self._utils(request).list_work_orders(asset_pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing work orders for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # GET /asset/{asset_pk}/work-order/{pk}/detail/
    @action(detail=True, methods=["GET"], url_path="detail", permission_classes=[IsAuthenticated])
    def get_work_order(self, request, asset_pk=None, pk=None):
        try:
            data = self._utils(request).get_work_order(asset_pk, pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching work order {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # POST /asset/{asset_pk}/work-order/create/
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_work_order(self, request, asset_pk=None):
        """
        Body:
          - maintenance_type (required): PREVENTIVE | CORRECTIVE | EMERGENCY
          - description (optional)
          - failure_details (optional): for CORRECTIVE / EMERGENCY
          - scheduled_date (optional)
          - maintenance_plan (optional): id of plan that triggered this WO
          - assigned_to, vendor_name, project, cost_center, remarks: optional
          - labor_cost, external_cost: optional, default 0

        wo_number is auto-generated.
        status always starts as OPEN.
        Asset is automatically moved to UNDER_MAINTENANCE.
        """
        try:
            data = self._utils(request).create_work_order(asset_pk)
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating work order for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # PUT /asset/{asset_pk}/work-order/{pk}/update/
    @action(detail=True, methods=["PUT"], url_path="update", permission_classes=[IsAuthenticated])
    def update_work_order(self, request, asset_pk=None, pk=None):
        """
        Updates editable WO fields.
        Blocked on COMPLETED or CANCELLED work orders.
        Use change-status for status transitions.
        """
        try:
            data = self._utils(request).update_work_order(asset_pk, pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating work order {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # PATCH /asset/{asset_pk}/work-order/{pk}/change-status/
    @action(detail=True, methods=["PATCH"], url_path="change-status", permission_classes=[IsAuthenticated])
    def change_status(self, request, asset_pk=None, pk=None):
        """
        Body: {"status": "<new_status>"}

        Allowed transitions:
          OPEN        → IN_PROGRESS | CANCELLED
          IN_PROGRESS → COMPLETED   | CANCELLED
          COMPLETED   → (terminal — no further transitions)
          CANCELLED   → (terminal — no further transitions)

        Side effects:
          - Asset status is automatically updated
          - Completing a WO stamps completed_at and updates the linked maintenance plan
          - Starting a WO stamps started_at
        """
        try:
            data = self._utils(request).change_status(asset_pk, pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error changing status for work order {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # POST /asset/{asset_pk}/work-order/{pk}/add-part/
    @action(detail=True, methods=["POST"], url_path="add-part", permission_classes=[IsAuthenticated])
    def add_part(self, request, asset_pk=None, pk=None):
        """
        Adds a part/spare to the work order.
        total_cost per part is auto-calculated as quantity × unit_cost.
        WO parts_cost and total_cost are recalculated automatically.

        Body:
          - part_name (required)
          - quantity (required):  decimal > 0
          - unit_cost (required): decimal > 0
          - part_number, supplier, notes: optional
        """
        try:
            data = self._utils(request).add_part(asset_pk, pk)
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding part to work order {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # DELETE /asset/{asset_pk}/work-order/{pk}/remove-part/{part_pk}/
    @action(detail=True, methods=["DELETE"], url_path="remove-part/(?P<part_pk>[^/.]+)", permission_classes=[IsAuthenticated])
    def remove_part(self, request, asset_pk=None, pk=None, part_pk=None):
        """
        Removes a part from the work order.
        WO parts_cost and total_cost are recalculated automatically.
        Blocked on COMPLETED or CANCELLED work orders.
        """
        try:
            self._utils(request).remove_part(asset_pk, pk, part_pk)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error removing part {part_pk} from work order {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
