import logging
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from ..models import AssetMeterReading,MeterType,Asset
from ..serializers.asset_meter_log_serializer import (
    AssetMeterReadingDetailSerializer,
    AssetMeterReadingListSerializer,
    AssetMeterReadingCreateSerializer,
    AssetMeterReadingUpdateSerializer
)
from ..serializers.asset_serializer import (AssetListSerializer) 
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.db.models import Q
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager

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

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = AssetMeterReadingListSerializer(page,many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        
        except Exception:
            raise

    def get_meter_reading(self,pk):
        try:
            instance = SystemManager.validate_user_access(AssetMeterReading,pk,self.user_companies,{"asset__company__in": self.user_companies})
        except Asset.DoesNotExist:
            raise ValidationError(f"Asset Meter Log with id {pk} not found.")
        return AssetMeterReadingDetailSerializer(instance).data
    
    @transaction.atomic
    def create_meter_reading(self):
        try:
            data = self.request.data.copy()

            serializer = AssetMeterReadingCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            SystemManager._check_user_company_permission(self.user_companies,instance.asset.company.pk)

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Meter reading created for asset with pk {data['asset']}"
                f"| type={instance.meter_type} | value={instance.reading_value}"
            )
            return AssetMeterReadingDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def update_meter_reading(self, pk):
        try:
            try:
                instance = AssetMeterReading.objects.get(pk=pk)
            except AssetMeterReading.DoesNotExist:
                raise ValidationError(f"Asset Meter Reading with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.asset.company.id)

            old_data = AssetMeterReadingDetailSerializer(instance).data

            serializer = AssetMeterReadingUpdateSerializer(
                instance, data=self.request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=AssetMeterReadingDetailSerializer(updated).data,
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Meter reading {pk} updated for asset {instance.asset.asset_code}.")
            return AssetMeterReadingDetailSerializer(updated).data
        except Exception:
            raise

    @transaction.atomic
    def delete_meter_reading(self,pk):
        try:
            try:
                instance = AssetMeterReading.objects.get(pk=pk)
            except AssetMeterReading.DoesNotExist:
                raise ValidationError(f"Asset Meter Reading with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.asset.company.id)

            instance_data = AssetMeterReadingDetailSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data,
            )
            logger.info(f"Meter reading {pk} deleted for asset {instance.asset.asset_code}.")
            instance.delete()
        except Exception:
            raise