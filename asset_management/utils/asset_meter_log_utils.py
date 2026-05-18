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
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError 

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

    def list_meter_readings_by_asset(self,asset_pk):
        try:
            qs = AssetMeterReading.objects.filter(asset__pk=asset_pk).order_by('-created_at')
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
    
    def get_meter_reading_by_asset(self,asset_pk,asset_meter_reading_pk):
        try:
            instance = SystemManager.validate_user_access(AssetMeterReading,asset_meter_reading_pk,self.user_companies,{"asset__company__in": self.user_companies})
            instance = AssetMeterReading.objects.get(asset__pk=asset_pk,pk=asset_meter_reading_pk)
        except Asset.DoesNotExist:
            raise ValidationError(f"Asset Meter Log with id {asset_meter_reading_pk} not found.")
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
    def create_meter_reading_by_asset(self,asset_pk):
        try:
            data = self.request.data.copy()
            data['asset'] = asset_pk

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
    def update_meter_reading_by_asset(self, asset_pk,pk):
        try:
            try:
                instance = AssetMeterReading.objects.get(pk=pk,asset__pk=asset_pk)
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

            work_logs_count = instance.work_logs.count()
            if work_logs_count > 0:
                raise ValidationError(f"Cannot delete meter reading, as it is associated with {work_logs_count} work log(s).")

            instance_data = AssetMeterReadingDetailSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data,
            )
            logger.info(f"Meter reading {pk} deleted for asset {instance.asset.asset_code}.")
            instance.delete()
        except Exception:
            raise

    @transaction.atomic
    def delete_meter_reading_by_asset(self,asset_pk,pk):
        try:
            try:
                instance = AssetMeterReading.objects.get(pk=pk,asset__pk=asset_pk)
            except AssetMeterReading.DoesNotExist:
                raise ValidationError(f"Asset Meter Reading with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.asset.company.id)

            work_logs_count = instance.work_logs.count()
            if work_logs_count > 0:
                raise ValidationError(f"Cannot delete meter reading, as it is associated with {work_logs_count} work log(s).")

            instance_data = AssetMeterReadingDetailSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data,
            )
            logger.info(f"Meter reading {pk} deleted for asset {instance.asset.asset_code}.")
            instance.delete()
        except Exception:
            raise

    def get_asset_meter_history(self,pk):
        try:
            asset_meter = SystemManager.validate_user_access(AssetMeterReading,pk,self.user_companies,{"asset__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(asset_meter).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_meter_id":str(asset_meter.pk),
                    "total_changes":0,
                    "message":"No history available for this asset meter log",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":localtime(log_entry.timestamp).isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        old_value=change_data.get('old','N/A')
                        new_value=change_data.get('new','N/A')
                        
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "Asset Meter Log created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Meter Log deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "asset_meter_pk":asset_meter.pk,
                "asset_name":asset_meter.asset.name,
                "meter_type":asset_meter.meter_type,
                "reading_at":asset_meter.reading_at,
                "reading_value":asset_meter.reading_value,
                "source_note":asset_meter.source_note,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Meter Log")
            
            return response_data
        
        except AssetMeterReading.DoesNotExist:
            logger.warning(f"Asset Meter Log with ID {pk} does not exist.")
            raise ValidationError(f"Asset Meter Log with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Meter Log history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Meter Log history: {str(e)}", exc_info=True)
            raise
