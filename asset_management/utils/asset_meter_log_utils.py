import logging
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from ..models import Asset, AssetMeterReading
from ..serializers.asset_meter_log_serializer import (
    AssetMeterReadingSerializer,
    AssetMeterReadingListSerializer,
    AssetMeterReadingCreateSerializer,
    AssetMeterReadingUpdateSerializer,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import CompanyModelSnapShot

logger = logging.getLogger(__name__)


class AssetMeterLogUtils:
    """Business logic for asset meter readings."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_user_company(self) -> CompanyModelSnapShot:
        try:
            company = self.user_access_service_utils.get_user_company()[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def _get_asset(self, asset_pk, company) -> Asset:
        try:
            return Asset.objects.get(pk=asset_pk, company=company)
        except Asset.DoesNotExist:
            raise ValidationError(f"Asset with id {asset_pk} not found.")

    def _get_instance(self, asset, log_pk) -> AssetMeterReading:
        try:
            return AssetMeterReading.objects.get(pk=log_pk, asset=asset)
        except AssetMeterReading.DoesNotExist:
            raise ValidationError(f"Meter reading with id {log_pk} not found for this asset.")

    def _get_queryset(self, asset):
        return (
            AssetMeterReading.objects
            .filter(asset=asset)
            .order_by("-reading_at")
        )

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    def list_meter_readings(self, asset_pk):
        company = self._get_user_company()
        asset = self._get_asset(asset_pk, company)

        qs = self._get_queryset(asset)

        meter_type = self.request.query_params.get("meter_type")
        date_from  = self.request.query_params.get("date_from")
        date_to    = self.request.query_params.get("date_to")

        if meter_type:
            qs = qs.filter(meter_type=meter_type)
        if date_from:
            qs = qs.filter(reading_at__date__gte=date_from)
        if date_to:
            qs = qs.filter(reading_at__date__lte=date_to)

        return AssetMeterReadingListSerializer(qs, many=True).data

    def get_meter_reading(self, asset_pk, log_pk):
        company = self._get_user_company()
        asset = self._get_asset(asset_pk, company)
        instance = self._get_instance(asset, log_pk)
        return AssetMeterReadingSerializer(instance).data

    def create_meter_reading(self, asset_pk):
        with transaction.atomic():
            company = self._get_user_company()
            asset = self._get_asset(asset_pk, company)

            data = self.request.data.copy()
            data["asset"] = asset.id

            serializer = AssetMeterReadingCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Meter reading created for asset {asset.asset_code} "
                f"| type={instance.meter_type} | value={instance.reading_value}"
            )
            return AssetMeterReadingSerializer(instance).data

    def update_meter_reading(self, asset_pk, log_pk):
        with transaction.atomic():
            company = self._get_user_company()
            asset = self._get_asset(asset_pk, company)
            instance = self._get_instance(asset, log_pk)

            old_data = AssetMeterReadingSerializer(instance).data

            serializer = AssetMeterReadingUpdateSerializer(
                instance, data=self.request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=AssetMeterReadingSerializer(updated).data,
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Meter reading {log_pk} updated for asset {asset.asset_code}.")
            return AssetMeterReadingSerializer(updated).data

    def delete_meter_reading(self, asset_pk, log_pk):
        with transaction.atomic():
            company = self._get_user_company()
            asset = self._get_asset(asset_pk, company)
            instance = self._get_instance(asset, log_pk)

            if instance.work_logs.exists():
                raise ValidationError(
                    "Cannot delete this meter reading — it is linked to one or more work logs."
                )

            instance_data = AssetMeterReadingSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data,
            )
            instance.delete()
            logger.info(f"Meter reading {log_pk} deleted for asset {asset.asset_code}.")
