from system_manager.utils.metadata_builder import MetadataBuilder
import logging
from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError

from audit.mixins import AuditLogMixin
from ..models import AssetFuelLog, FuelTypes, FuelUnits, Asset
from ..serializers.asset_fuel_log_serializer import (
    AssetFuelLogDetailSerializer,
    AssetFuelLogListSerializer,
    AssetFuelLogCreateSerializer,
    AssetFuelLogUpdateSerializer,
)
from ..serializers.asset_serializer import AssetListSerializer
from supplier_management.models import Supplier
from supplier_management.serializers.supplier_serializers import SupplierListSerializer
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.db.models import Q,Sum
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name, _format_change_display

logger = logging.getLogger(__name__)


class AssetFuelLogUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def utility_information(self):
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        if builder.wants('static'):
            builder.add_choices('fuel_type', FuelTypes.choices)
            builder.add_choices('fuel_unit', FuelUnits.choices)
            builder.add_companies(self.user_companies)
        if builder.wants('assets'):
            builder.add_page('assets', Asset.objects.filter(
                company__id=builder.require_company(), requires_fuel_log=True,
                current_location__in=self.user_locations).order_by('-created_at'),
                lambda objs: AssetListSerializer(objs, many=True).data, ['asset_code', 'name'])
        if builder.wants('suppliers'):
            builder.add_page('suppliers', Supplier.objects.filter(
                company__id=builder.require_company()).order_by('supplier_name'),
                lambda objs: SupplierListSerializer(objs, many=True).data, ['supplier_name'])
        return builder.build()

    def _get_asset(self,company_id):
        try:
            asset = Asset.objects.filter(
                company__id=company_id,
                requires_fuel_log=True,
                current_location__in=self.user_locations
            ).order_by('-created_at')
            return AssetListSerializer(asset, many=True).data
        except Exception:
            raise

    def _get_suppliers(self, company_id):
        try:
            suppliers = Supplier.objects.filter(company__id=company_id).order_by('supplier_name')
            return SupplierListSerializer(suppliers, many=True).data
        except Exception:
            raise

    def list_fuel_logs(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")

            asset_id   = self.request.query_params.get('asset_id')
            fuel_type  = self.request.query_params.get('fuel_type')
            date_from  = self.request.query_params.get('date_from')
            date_to    = self.request.query_params.get('date_to')
            search     = self.request.query_params.get('search')

            qs = AssetFuelLog.objects.filter(asset__company__id=company_id).order_by('-fuel_date')

            grand_cost = qs.aggregate(
                total_cost=Sum('total_cost')
            )

            if asset_id:
                qs = qs.filter(asset__pk=asset_id)
            if fuel_type:
                qs = qs.filter(fuel_type=fuel_type)
            if date_from:
                qs = qs.filter(fuel_date__gte=date_from)
            if date_to:
                qs = qs.filter(fuel_date__lte=date_to)
            if search:
                qs = qs.filter(
                    Q(asset__name__icontains=search) |
                    Q(fuel_type__icontains=search) |
                    Q(slip_no__icontains=search)
                )

            filtered_cost = qs.aggregate(filtered_total=Sum('total_cost'))

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = AssetFuelLogListSerializer(page, many=True)
            response = paginator.get_paginated_response(serializer.data)
            response['grand_total_cost'] = grand_cost['total_cost']
            response['filtered_total_cost'] = filtered_cost['filtered_total']
            return response

        except Exception:
            raise

    def get_fuel_log(self, pk):
        try:
            instance = SystemManager.validate_user_access(
                AssetFuelLog, pk, self.user_companies,
                {"asset__company__in": self.user_companies}
            )
        except AssetFuelLog.DoesNotExist:
            raise ValidationError(f"Asset Fuel Log with id {pk} not found.")
        return AssetFuelLogDetailSerializer(instance).data

    @transaction.atomic
    def create_fuel_log(self):
        try:
            data = self.request.data.copy()

            serializer = AssetFuelLogCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            SystemManager._check_user_company_permission(self.user_companies, instance.asset.company.pk)

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Fuel log created for asset {data['asset']}"
                f" | type={instance.fuel_type} | qty={instance.quantity} {instance.unit}"
                f" | total_cost={instance.total_cost}"
            )
            return AssetFuelLogDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def update_fuel_log(self, pk):
        try:
            try:
                instance = AssetFuelLog.objects.get(pk=pk)
            except AssetFuelLog.DoesNotExist:
                raise ValidationError(f"Asset Fuel Log with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies, instance.asset.company.id)

            old_data = AssetFuelLogDetailSerializer(instance).data

            serializer = AssetFuelLogUpdateSerializer(
                instance, data=self.request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=AssetFuelLogDetailSerializer(updated).data,
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Fuel log {pk} updated for asset {instance.asset.asset_code}.")
            return AssetFuelLogDetailSerializer(updated).data

        except Exception:
            raise

    @transaction.atomic
    def delete_fuel_log(self, pk):
        try:
            try:
                instance = AssetFuelLog.objects.get(pk=pk)
            except AssetFuelLog.DoesNotExist:
                raise ValidationError(f"Asset Fuel Log with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies, instance.asset.company.id)

            instance_data = AssetFuelLogDetailSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data,
            )
            logger.info(f"Fuel log {pk} deleted for asset {instance.asset.asset_code}.")
            instance.delete()

        except Exception:
            raise

    def get_fuel_log_history(self, pk):
        try:
            fuel_log = SystemManager.validate_user_access(
                AssetFuelLog, pk, self.user_companies,
                {"asset__company__in": self.user_companies}
            )
            history_queryset = CRUDLog.objects.for_object(fuel_log).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "fuel_log_id": str(fuel_log.pk),
                    "total_changes": 0,
                    "message": "No history available for this asset fuel log",
                    "history": []
                }

            formatted_history = []

            for log_entry in history_queryset:
                entry = {
                    "id": str(log_entry.id),
                    "timestamp": localtime(log_entry.timestamp).isoformat(),
                    "action": log_entry.action,
                    "action_type": log_entry.get_action_display(),
                    "performed_by": log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }

                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        old_value = change_data.get('old', 'N/A')
                        new_value = change_data.get('new', 'N/A')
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

                if log_entry.action == 'CREATE':
                    entry["summary"] = "Asset Fuel Log created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Fuel Log deleted"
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

            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()

            response_data = {
                "fuel_log_pk": fuel_log.pk,
                "asset_name": fuel_log.asset.name,
                "fuel_date": fuel_log.fuel_date,
                "fuel_type": fuel_log.fuel_type,
                "quantity": fuel_log.quantity,
                "unit": fuel_log.unit,
                "rate_per_unit": fuel_log.rate_per_unit,
                "total_cost": fuel_log.total_cost,
                "slip_no": fuel_log.slip_no,
                "total_changes": history_queryset.count(),
                "history": formatted_history,
            }

            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"

            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"

            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Fuel Log {pk}")
            return response_data

        except AssetFuelLog.DoesNotExist:
            logger.warning(f"Asset Fuel Log with ID {pk} does not exist.")
            raise ValidationError(f"Asset Fuel Log with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Fuel Log history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Fuel Log history: {str(e)}", exc_info=True)
            raise
