import logging
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from ..models import Asset, AssetMeterReading, AssetWorkLog, MeterType
from ..serializers import (
    AssetMeterReadingSerializer,
    AssetWorkLogSerializer,
    AssetWorkLogListSerializer,
)
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils


logger = logging.getLogger(__name__)

class AssetMeterReadingUtils:
    """
    Business logic for meter readings.

    Rules enforced:
    - reading_value must be >= 0
    - New reading must be >= the last recorded reading for the same meter type
      (meters never go backwards)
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
    
    def _last_reading(self, asset, meter_type):
        """Returns the most recent reading value for an asset+meter_type, or None."""
        last = (
            AssetMeterReading.objects
            .filter(asset=asset, meter_type=meter_type)
            .order_by("-reading_at")
            .first()
        )
        return last.reading_value if last else None
    
    def list_readings(self, asset_pk):
        company = self._get_user_company(self.request)
        asset = self._get_asset(asset_pk, company)

        meter_type = self.request.query_params.get("meter_type")
        qs = AssetMeterReading.objects.filter(asset=asset).order_by("-reading_at")
        if meter_type:
            if meter_type not in MeterType.values:
                raise ValidationError(f"Invalid meter_type '{meter_type}'.")
            qs = qs.filter(meter_type=meter_type)

        return AssetMeterReadingSerializer(qs, many=True).data
    
    def create_reading(self, asset_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)

            data = self.request.data.copy()
            data["asset"] = asset.id

            meter_type    = data.get("meter_type", MeterType.HOUR_METER)
            reading_value = data.get("reading_value")

            if reading_value is None:
                raise ValidationError("reading_value is required.")

            try:
                reading_value = Decimal(str(reading_value))
            except Exception:
                raise ValidationError("reading_value must be a valid number.")

            if reading_value < 0:
                raise ValidationError("reading_value cannot be negative.")

            # Monotonic check — meter must not go backwards
            last = self._last_reading(asset, meter_type)
            if last is not None and reading_value < last:
                raise ValidationError(
                    f"New reading ({reading_value}) cannot be less than the last "
                    f"recorded reading ({last}) for meter type '{meter_type}'."
                )

            serializer = AssetMeterReadingSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Meter reading created for asset {asset.asset_code}: "
                f"{meter_type}={reading_value}"
            )
            return AssetMeterReadingSerializer(instance).data

class AssetWorkLogUtils:
    """
    Business logic for daily work logs.

    Rules enforced:
    - One log per asset per day (unique_together on model + validated here)
    - run_hours auto-calculated from meter delta when start_meter & end_meter provided
    - end_meter must be >= start_meter
    - run_hours must be >= 0
    - Cannot update a work log that already has fuel entries (fuel is tied to it)
    """
    def __init__(self,request):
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
    
    def _calculate_run_hours(self, start_meter, end_meter, provided_run_hours):
        """
        Returns run_hours to save.
        Priority: meter delta > manually provided > 0.
        """
        if start_meter is not None and end_meter is not None:
            delta = Decimal(str(end_meter)) - Decimal(str(start_meter))
            if delta < 0:
                raise ValidationError(
                    f"end_meter ({end_meter}) cannot be less than start_meter ({start_meter})."
                )
            return delta
        if provided_run_hours is not None:
            hours = Decimal(str(provided_run_hours))
            if hours < 0:
                raise ValidationError("run_hours cannot be negative.")
            return hours
        return Decimal("0")
    
    def list_work_logs(self, asset_pk):
        company = self.get(self.request)
        asset = self._get_user_company(asset_pk, company)

        qs = AssetWorkLog.objects.filter(asset=asset).order_by("-work_date")

        # Optional date range filters
        date_from = self.request.query_params.get("date_from")
        date_to   = self.request.query_params.get("date_to")
        if date_from:
            qs = qs.filter(work_date__gte=date_from)
        if date_to:
            qs = qs.filter(work_date__lte=date_to)

        return AssetWorkLogListSerializer(qs, many=True).data
    
    def get_work_log(self, asset_pk, log_pk):
        company = self._get_user_company(self.request)
        asset = self._get_asset(asset_pk, company)
        try:
            instance = AssetWorkLog.objects.get(pk=log_pk, asset=asset)
        except AssetWorkLog.DoesNotExist:
            raise ValidationError(f"Work log with id {log_pk} not found for this asset.")
        return AssetWorkLogSerializer(instance).data

    def create_work_log(self, asset_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)

            data = self.request.data.copy()
            work_date = data.get("work_date")
            if not work_date:
                raise ValidationError("work_date is required.")

            # Block duplicate log for same asset + date
            if AssetWorkLog.objects.filter(asset=asset, work_date=work_date).exists():
                raise ValidationError(
                    f"A work log already exists for asset '{asset.asset_code}' "
                    f"on {work_date}."
                )

            # Auto-calculate run_hours
            run_hours = self._calculate_run_hours(
                start_meter=data.get("start_meter"),
                end_meter=data.get("end_meter"),
                provided_run_hours=data.get("run_hours"),
            )

            data["asset"]     = asset.id
            data["run_hours"] = str(run_hours)

            serializer = AssetWorkLogSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Work log created for asset {asset.asset_code} on {work_date} "
                f"| run_hours={run_hours}"
            )
            return AssetWorkLogSerializer(instance).data
    
    def update_work_log(self, asset_pk, log_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)

            try:
                instance = AssetWorkLog.objects.get(pk=log_pk, asset=asset)
            except AssetWorkLog.DoesNotExist:
                raise ValidationError(f"Work log with id {log_pk} not found for this asset.")

            # Protect logs that have fuel entries attached
            if instance.fuel_entries.exists():
                raise ValidationError(
                    "Cannot update this work log — it has fuel entries linked to it. "
                    "Remove the fuel entries first."
                )

            data = self.request.data.copy()

            # Recalculate run_hours if meter values are being updated
            start_meter = data.get("start_meter", instance.start_meter)
            end_meter   = data.get("end_meter",   instance.end_meter)
            provided_rh = data.get("run_hours",   None)

            run_hours = self._calculate_run_hours(
                start_meter=start_meter,
                end_meter=end_meter,
                provided_run_hours=provided_rh,
            )
            data["run_hours"] = str(run_hours)

            # Protect these fields from being changed
            data.pop("asset",     None)
            data.pop("work_date", None)

            old_data = AssetWorkLogSerializer(instance).data
            serializer = AssetWorkLogSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetWorkLogSerializer(updated).data
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE",
                instance=updated, changes=changes
            )
            logger.info(f"Work log {log_pk} updated for asset {asset.asset_code}.")
            return AssetWorkLogSerializer(updated).data
    
    def delete_work_log(self, asset_pk, log_pk):
        with transaction.atomic():
            company = self._get_user_company(self.request)
            asset = self._get_asset(asset_pk, company)

            try:
                instance = AssetWorkLog.objects.get(pk=log_pk, asset=asset)
            except AssetWorkLog.DoesNotExist:
                raise ValidationError(f"Work log with id {log_pk} not found for this asset.")

            if instance.fuel_entries.exists():
                raise ValidationError(
                    "Cannot delete this work log — it has fuel entries linked to it. "
                    "Delete the fuel entries first."
                )

            instance_data = AssetWorkLogSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data
            )
            instance.delete()
            logger.info(f"Work log {log_pk} deleted for asset {asset.asset_code}.")


