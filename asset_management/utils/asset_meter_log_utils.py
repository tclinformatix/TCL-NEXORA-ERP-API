import logging
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from ..models import AssetMeterReading,MeterType,Asset
from ..serializers.asset_meter_log_serializer import (
    AssetMeterReadingSerializer,
    AssetMeterReadingListSerializer,
    AssetMeterReadingCreateSerializer,
    AssetMeterReadingUpdateSerializer
)
from ..serializers.asset_serializer import (AssetListSerializer) 
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.db.models import Q
from system_manager.utils.pagination_utils import Pagination

logger = logging.getLogger(__name__)


class AssetMeterLogUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            
            information['meter_type'] = dict(MeterType.choices)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['assets'] = self._get_asset(company_id)
            return information

        except Exception:
            raise

    def _get_asset(self,company_id):
        try:
            asset = Asset.objects.filter(company__id=company_id).order_by('-created_at')
            return AssetListSerializer(asset,many=True).data
        except Exception:
            raise

    def list_meter_readings(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            asset_id = self.request.query_params.get('asset_id')
            meter_type = self.request.query_params.get('meter_type')
            date_from  = self.request.query_params.get('date_from')
            date_to    = self.request.query_params.get('date_to')
            search = self.request.query_params.get('search')

            qs = AssetMeterReading.objects.filter(asset__company__id=company_id).order_by('-created_at')

            if asset_id:
                qs = qs.filter(asset__pk=asset_id)
            if meter_type:
                qs = qs.filter(meter_type=meter_type)
            if date_from:
                qs = qs.filter(reading_at__date__gte=date_from)
            if date_to:
                qs = qs.filter(reading_at__date__lte=date_to)
            if search:
                qs = qs.filter(
                    Q(asset__name__icontains=search)|
                    Q(meter_type__icontains=search))


            return AssetMeterReadingListSerializer(qs, many=True).data
        except Exception:
            raise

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
