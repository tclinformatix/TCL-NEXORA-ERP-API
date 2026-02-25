import logging
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.mixins import AuditLogMixin
from ..models import (
    Asset, AssetMaintenancePlan, AssetWorkOrder,
    AssetWorkOrderPart, AssetStatus, WorkOrderStatus,
)
from ..serializers import (
    AssetMaintenancePlanSerializer,
    AssetWorkOrderSerializer,
    AssetWorkOrderListSerializer,
    AssetWorkOrderPartSerializer,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import CompanyModelSnapShot

logger = logging.getLogger(__name__)

_WO_VALID_TRANSITIONS = {
    WorkOrderStatus.OPEN:        [WorkOrderStatus.IN_PROGRESS, WorkOrderStatus.CANCELLED],
    WorkOrderStatus.IN_PROGRESS: [WorkOrderStatus.COMPLETED,   WorkOrderStatus.CANCELLED],
    WorkOrderStatus.COMPLETED:   [],  # terminal
    WorkOrderStatus.CANCELLED:   [],  # terminal
}

# When WO moves to a given status, drive the asset to this status
_WO_TO_ASSET_STATUS = {
    WorkOrderStatus.OPEN:        AssetStatus.UNDER_MAINTENANCE,
    WorkOrderStatus.IN_PROGRESS: AssetStatus.UNDER_MAINTENANCE,
    WorkOrderStatus.COMPLETED:   AssetStatus.ACTIVE,
    WorkOrderStatus.CANCELLED:   AssetStatus.ACTIVE,
}

# ===========================================================================
# Maintenance Plan Utils
# ===========================================================================

class AssetMaintenancePlanUtils:
    """
    Business logic for maintenance plans.

    Rules:
    - At least one of interval_days or interval_hours must be set
    - next_due_date / next_due_hours are computed properties on the model
    - Deleting a plan with open/in-progress work orders is blocked
    """

    def __init__(self,request):
        self.request = request
        self.audit_logger = AuditLogMixin()
    
    def _get_queryset(self, asset):
        return AssetMaintenancePlan.objects.filter(asset=asset)
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
        
    def _get_user_company(self) -> CompanyModelSnapShot:
        """Get the user's company from request"""
        try:
            company = self.user_access_service_utils.get_user_company[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise
    
    def _get_asset(pk, company) -> Asset:
        try:
            return Asset.objects.select_related("category").get(pk=pk, company=company)
        except Asset.DoesNotExist:
            raise ValidationError(f"Asset with id {pk} not found.")

    
    def list_plans(self, asset_pk):
        company = self._get_user_company(self.request)
        asset = self._get_asset(asset_pk, company)
        qs = self._get_queryset(asset).order_by("name")
        return AssetMaintenancePlanSerializer(qs, many=True).data

    def get_plan(self, asset_pk, plan_pk):
        company = self._get_user_company(self.request)
        asset = self._get_asset(asset_pk, company)
        try:
            instance = self._get_queryset(asset).get(pk=plan_pk)
        except AssetMaintenancePlan.DoesNotExist:
            raise ValidationError(f"Maintenance plan {plan_pk} not found for this asset.")
        return AssetMaintenancePlanSerializer(instance).data

    def create_plan(self, asset_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)

            data = self.request.data.copy()
            data["asset"] = asset.id

            # At least one interval must be provided
            if not data.get("interval_days") and not data.get("interval_hours"):
                raise ValidationError(
                    "At least one of interval_days or interval_hours must be provided."
                )

            serializer = AssetMaintenancePlanSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(f"Maintenance plan '{instance.name}' created for asset {asset.asset_code}.")
            return AssetMaintenancePlanSerializer(instance).data

    def update_plan(self, asset_pk, plan_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)
            try:
                instance = self._get_queryset(asset).get(pk=plan_pk)
            except AssetMaintenancePlan.DoesNotExist:
                raise ValidationError(f"Maintenance plan {plan_pk} not found for this asset.")

            data = self.request.data.copy()
            data.pop("asset", None)  # asset is immutable

            old_data = AssetMaintenancePlanSerializer(instance).data
            serializer = AssetMaintenancePlanSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=AssetMaintenancePlanSerializer(updated).data
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Maintenance plan {plan_pk} updated.")
            return AssetMaintenancePlanSerializer(updated).data

    def delete_plan(self, asset_pk, plan_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)
            try:
                instance = self._get_queryset(asset).get(pk=plan_pk)
            except AssetMaintenancePlan.DoesNotExist:
                raise ValidationError(f"Maintenance plan {plan_pk} not found for this asset.")

            # Block if there are open/in-progress WOs linked to this plan
            active_wo = instance.work_orders.filter(
                status__in=[WorkOrderStatus.OPEN, WorkOrderStatus.IN_PROGRESS]
            )
            if active_wo.exists():
                raise ValidationError(
                    "Cannot delete this plan — it has active work orders. "
                    "Complete or cancel them first."
                )

            instance_data = AssetMaintenancePlanSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data
            )
            instance.delete()
            logger.info(f"Maintenance plan {plan_pk} deleted.")

class AssetWorkOrderUtils:
    """
    Business logic for work orders.

    Rules:
    - WO number auto-generated (model handles this in save())
    - Status transitions follow _WO_VALID_TRANSITIONS map
    - Asset status is driven by WO status changes (_WO_TO_ASSET_STATUS map)
    - Completing a WO updates the linked maintenance plan's last_service_date
      and last_service_hour_meter
    - total_cost is always recalculated as labor + parts + external
    - Parts are managed separately via add/remove part endpoints
    """

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_data=UserData(request=self.request)

    def _get_user_company(self):
        return self.user_data._get_user_company()
    
    def _get_asset(pk, company) -> Asset:
        try:
            return Asset.objects.select_related("category").get(pk=pk, company=company)
        except Asset.DoesNotExist:
            raise ValidationError(f"Asset with id {pk} not found.")

    def _get_queryset(self, asset):
        return (
            AssetWorkOrder.objects
            .filter(asset=asset)
            .select_related("asset", "maintenance_plan", "assigned_to", "project", "cost_center")
            .prefetch_related("parts")
        )
    
    def _recalculate_parts_cost(self, work_order:AssetWorkOrder):
        """Sums all part total_costs and updates parts_cost + total_cost on the WO."""
        from django.db.models import Sum
        parts_total = (
            work_order.parts.aggregate(total=Sum("total_cost"))["total"]
            or Decimal("0")
        )
        work_order.parts_cost = parts_total
        work_order.total_cost = work_order.labor_cost + parts_total + work_order.external_cost
        work_order.save(update_fields=["parts_cost", "total_cost"])

    def _update_asset_status(self, asset:Asset, new_wo_status):
        """Drives asset status based on work order status change."""
        target_asset_status = _WO_TO_ASSET_STATUS.get(new_wo_status)
        if target_asset_status and asset.status != target_asset_status:
            asset.status = target_asset_status
            asset.save(update_fields=["status"])
            logger.info(
                f"Asset {asset.asset_code} status auto-updated to "
                f"'{target_asset_status}' due to WO status change."
            )

    def _update_maintenance_plan_on_completion(self, work_order:AssetWorkOrder):
        """
        When a WO is completed and linked to a maintenance plan,
        update last_service_date and last_service_hour_meter on the plan.
        """
        if not work_order.maintenance_plan:
            return
        plan = work_order.maintenance_plan
        plan.last_service_date = (
            work_order.completed_at.date()
            if work_order.completed_at else timezone.now().date()
        )
        # Pull the latest hour meter reading for this asset as the service hour
        from ..models import AssetMeterReading, MeterType
        last_reading = (
            AssetMeterReading.objects
            .filter(asset=work_order.asset, meter_type=MeterType.HOUR_METER)
            .order_by("-reading_at")
            .first()
        )
        if last_reading:
            plan.last_service_hour_meter = last_reading.reading_value
        plan.save(update_fields=["last_service_date", "last_service_hour_meter"])
        logger.info(
            f"Maintenance plan '{plan.name}' updated after WO#{work_order.wo_number} completion."
        )

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def list_work_orders(self, asset_pk):
        company = self._get_user_company(self.request)
        asset = self._get_asset(asset_pk, company)

        qs = self._get_queryset(asset).order_by("-created_at")

        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)

        return AssetWorkOrderListSerializer(qs, many=True).data

    def get_work_order(self, asset_pk, wo_pk):
        company = self._get_user_company(self.request)
        asset = self._get_asset(asset_pk, company)
        try:
            instance = self._get_queryset(asset).get(pk=wo_pk)
        except AssetWorkOrder.DoesNotExist:
            raise ValidationError(f"Work order {wo_pk} not found for this asset.")
        return AssetWorkOrderSerializer(instance).data

    def create_work_order(self, asset_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)

            data = self.request.data.copy()
            data["asset"]  = asset.id
            data["status"] = WorkOrderStatus.OPEN  # always starts as OPEN

            # Validate maintenance_plan belongs to this asset if provided
            plan_id = data.get("maintenance_plan")
            if plan_id:
                if not AssetMaintenancePlan.objects.filter(pk=plan_id, asset=asset).exists():
                    raise ValidationError(
                        f"Maintenance plan {plan_id} does not belong to asset '{asset.asset_code}'."
                    )

            serializer = AssetWorkOrderSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            # Drive asset to UNDER_MAINTENANCE immediately
            self._update_asset_status(asset, WorkOrderStatus.OPEN)

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Work order {instance.wo_number} created for asset {asset.asset_code}."
            )
            return AssetWorkOrderSerializer(instance).data

    def update_work_order(self, asset_pk, wo_pk):
        """
        Updates editable fields on the WO.
        Status changes must go through change_status().
        """
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)
            try:
                instance = self._get_queryset(asset).get(pk=wo_pk)
            except AssetWorkOrder.DoesNotExist:
                raise ValidationError(f"Work order {wo_pk} not found for this asset.")

            if instance.status in [WorkOrderStatus.COMPLETED, WorkOrderStatus.CANCELLED]:
                raise ValidationError(
                    f"Cannot update a work order in '{instance.status}' status."
                )

            data = self.request.data.copy()
            # Protect immutable fields
            for field in ["asset", "wo_number", "status"]:
                data.pop(field, None)

            old_data = AssetWorkOrderSerializer(instance).data
            serializer = AssetWorkOrderSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            # Recalculate total_cost if any cost field changed
            updated.total_cost = updated.labor_cost + updated.parts_cost + updated.external_cost
            updated.save(update_fields=["total_cost"])

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=AssetWorkOrderSerializer(updated).data
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Work order {wo_pk} updated.")
            return AssetWorkOrderSerializer(updated).data

    # ------------------------------------------------------------------
    # Status transition
    # ------------------------------------------------------------------

    def change_status(self, asset_pk, wo_pk):
        """
        Body: {"status": "<new_status>"}
        Drives asset status automatically.
        On COMPLETED, also updates the linked maintenance plan.
        """
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)
            try:
                instance = self._get_queryset(asset).get(pk=wo_pk)
            except AssetWorkOrder.DoesNotExist:
                raise ValidationError(f"Work order {wo_pk} not found for this asset.")

            new_status = self.request.data.get("status")
            if not new_status:
                raise ValidationError("status is required.")

            allowed = _WO_VALID_TRANSITIONS.get(instance.status, [])
            if new_status not in allowed:
                raise ValidationError(
                    f"Cannot transition work order from '{instance.status}' to '{new_status}'. "
                    f"Allowed: {allowed or 'none (terminal state)'}."
                )

            old_status = instance.status
            instance.status = new_status

            # Stamp timestamps
            if new_status == WorkOrderStatus.IN_PROGRESS and not instance.started_at:
                instance.started_at = timezone.now()
            if new_status == WorkOrderStatus.COMPLETED:
                instance.completed_at = timezone.now()

            instance.save(update_fields=["status", "started_at", "completed_at"])

            # Drive asset status
            self._update_asset_status(asset, new_status)

            # Update maintenance plan on completion
            if new_status == WorkOrderStatus.COMPLETED:
                self._update_maintenance_plan_on_completion(instance)

            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=instance,
                changes={"status": {"old": old_status, "new": new_status}}
            )
            logger.info(
                f"Work order {instance.wo_number} status: {old_status} → {new_status}."
            )
            return AssetWorkOrderSerializer(instance).data

    # ------------------------------------------------------------------
    # Parts management
    # ------------------------------------------------------------------

    def add_part(self, asset_pk, wo_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)
            try:
                work_order = self._get_queryset(asset).get(pk=wo_pk)
            except AssetWorkOrder.DoesNotExist:
                raise ValidationError(f"Work order {wo_pk} not found for this asset.")

            if work_order.status == WorkOrderStatus.COMPLETED:
                raise ValidationError("Cannot add parts to a completed work order.")
            if work_order.status == WorkOrderStatus.CANCELLED:
                raise ValidationError("Cannot add parts to a cancelled work order.")

            data = self.request.data.copy()
            data["work_order"] = work_order.id

            serializer = AssetWorkOrderPartSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            part = serializer.save()

            # Sync parts_cost and total_cost on the WO
            self._recalculate_parts_cost(work_order)

            logger.info(
                f"Part '{part.part_name}' added to WO#{work_order.wo_number}."
            )
            return AssetWorkOrderPartSerializer(part).data

    def remove_part(self, asset_pk, wo_pk, part_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)
            try:
                work_order = self._get_queryset(asset).get(pk=wo_pk)
            except AssetWorkOrder.DoesNotExist:
                raise ValidationError(f"Work order {wo_pk} not found for this asset.")

            if work_order.status in [WorkOrderStatus.COMPLETED, WorkOrderStatus.CANCELLED]:
                raise ValidationError(
                    f"Cannot remove parts from a {work_order.status} work order."
                )

            try:
                part = AssetWorkOrderPart.objects.get(pk=part_pk, work_order=work_order)
            except AssetWorkOrderPart.DoesNotExist:
                raise ValidationError(f"Part {part_pk} not found on this work order.")

            part.delete()

            # Sync parts_cost and total_cost on the WO
            self._recalculate_parts_cost(work_order)

            logger.info(
                f"Part {part_pk} removed from WO#{work_order.wo_number}."
            )

