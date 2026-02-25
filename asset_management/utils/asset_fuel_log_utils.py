import logging
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from audit.mixins import AuditLogMixin
from ..models import Asset, AssetFuelLog, AssetWorkLog
from ..serializers import AssetFuelLogSerializer, AssetFuelLogListSerializer

from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils


logger = logging.getLogger(__name__)

class AssetFuelLogUtils:
    """
    Business logic for fuel logs.

    Rules enforced:
    - quantity and rate_per_unit must be > 0
    - total_cost is always auto-calculated (quantity × rate_per_unit) — never accepted from payload
    - If work_log is provided, it must belong to the same asset
    - A fuel log cannot be deleted once it has a GL link (accounting entry posted)
    """
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
    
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


    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _validate_work_log(self, work_log_id, asset):
        """Ensures the referenced work log belongs to the same asset."""
        try:
            work_log = AssetWorkLog.objects.get(pk=work_log_id)
        except AssetWorkLog.DoesNotExist:
            raise ValidationError(f"Work log with id {work_log_id} not found.")
        if work_log.asset_id != asset.id:
            raise ValidationError(
                f"Work log {work_log_id} does not belong to asset '{asset.asset_code}'."
            )
        return work_log
    
    def _parse_decimal(self, value, field_name):
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError):
            raise ValidationError(f"{field_name} must be a valid number.")
        if result <= 0:
            raise ValidationError(f"{field_name} must be greater than 0.")
        return result

    def _get_queryset(self, asset):
        return (
            AssetFuelLog.objects
            .filter(asset=asset)
            .select_related("work_log", "supplier")
            .order_by("-fuel_date")
        )
    
    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    def list_fuel_logs(self, asset_pk):
        company = self._get_user_company(self.request)
        asset = self._get_asset(asset_pk, company)

        qs = self._get_queryset(asset)

        # Optional filters
        date_from = self.request.query_params.get("date_from")
        date_to   = self.request.query_params.get("date_to")
        fuel_type = self.request.query_params.get("fuel_type")

        if date_from:
            qs = qs.filter(fuel_date__gte=date_from)
        if date_to:
            qs = qs.filter(fuel_date__lte=date_to)
        if fuel_type:
            qs = qs.filter(fuel_type=fuel_type)

        return AssetFuelLogListSerializer(qs, many=True).data
    
    def get_fuel_log(self, asset_pk, log_pk):
        company = self._get_user_company(self.request)
        asset = self._get_asset(asset_pk, company)
        try:
            instance = AssetFuelLog.objects.get(pk=log_pk, asset=asset)
        except AssetFuelLog.DoesNotExist:
            raise ValidationError(f"Fuel log with id {log_pk} not found for this asset.")
        return AssetFuelLogSerializer(instance).data
    
    def create_fuel_log(self, asset_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)

            data = self.request.data.copy()

            # Validate and parse required numeric fields
            quantity       = self._parse_decimal(data.get("quantity"),       "quantity")
            rate_per_unit  = self._parse_decimal(data.get("rate_per_unit"),  "rate_per_unit")

            # Always calculate total_cost — never trust the payload
            total_cost = quantity * rate_per_unit

            # Validate work_log linkage if provided
            work_log_id = data.get("work_log")
            if work_log_id:
                self._validate_work_log(work_log_id, asset)

            # Validate fuel_date is present
            if not data.get("fuel_date"):
                raise ValidationError("fuel_date is required.")

            payload = {
                **data,
                "asset":      asset.id,
                "quantity":   str(quantity),
                "rate_per_unit": str(rate_per_unit),
                "total_cost": str(total_cost),
            }

            serializer = AssetFuelLogSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Fuel log created for asset {asset.asset_code} on {instance.fuel_date} "
                f"| qty={quantity} | total_cost={total_cost}"
            )
            return AssetFuelLogSerializer(instance).data
    
    def delete_fuel_log(self, asset_pk, log_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)

            try:
                instance = AssetFuelLog.objects.get(pk=log_pk, asset=asset)
            except AssetFuelLog.DoesNotExist:
                raise ValidationError(f"Fuel log with id {log_pk} not found for this asset.")

            # Block deletion if an accounting entry has already been posted for this fuel log
            from django.contrib.contenttypes.models import ContentType
            from ..models import AssetGLLink
            ct = ContentType.objects.get_for_model(AssetFuelLog)
            if AssetGLLink.objects.filter(
                event_content_type=ct, event_ref_id=str(instance.pk)
            ).exists():
                raise ValidationError(
                    "Cannot delete this fuel log — an accounting entry has already been posted. "
                    "Reverse the journal entry first."
                )

            instance_data = AssetFuelLogSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data
            )
            instance.delete()
            logger.info(f"Fuel log {log_pk} deleted for asset {asset.asset_code}.")
    
    # ------------------------------------------------------------------
    # Summary / reporting helpers (used by report endpoints later)
    # ------------------------------------------------------------------

    def fuel_summary(self, asset_pk):
        """
        Returns total fuel cost, total quantity, and fuel-per-run-hour
        for the asset within an optional date range.
        """
        company = self._get_user_company(self.request)
        asset = self._get_asset(asset_pk, company)

        qs = self._get_queryset(asset)
        date_from = self.request.query_params.get("date_from")
        date_to   = self.request.query_params.get("date_to")
        if date_from:
            qs = qs.filter(fuel_date__gte=date_from)
        if date_to:
            qs = qs.filter(fuel_date__lte=date_to)

        totals = qs.aggregate(
            total_quantity=Sum("quantity"),
            total_cost=Sum("total_cost"),
        )

        # Fuel per run hour: sum run_hours from linked work logs
        work_log_ids = qs.exclude(work_log=None).values_list("work_log_id", flat=True)
        total_run_hours = (
            AssetWorkLog.objects
            .filter(id__in=work_log_ids)
            .aggregate(total=Sum("run_hours"))["total"]
            or Decimal("0")
        )

        total_quantity = totals["total_quantity"] or Decimal("0")
        total_cost     = totals["total_cost"]     or Decimal("0")

        fuel_per_hour = (
            round(total_quantity / total_run_hours, 4)
            if total_run_hours > 0 else None
        )

        return {
            "total_quantity":  total_quantity,
            "total_cost":      total_cost,
            "total_run_hours": total_run_hours,
            "fuel_per_hour":   fuel_per_hour,
        }

