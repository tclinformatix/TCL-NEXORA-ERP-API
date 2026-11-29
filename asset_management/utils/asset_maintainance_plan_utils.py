from system_manager.utils.metadata_builder import MetadataBuilder
import logging
from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError

from audit.mixins import AuditLogMixin
from ..models import AssetMaintenancePlan, Asset,AssetMaintenancePlanStatus
from ..serializers.asset_maintainance_plan_serializer import (
    AssetMaintenancePlanDetailSerializer,
    AssetMaintenancePlanListSerializer,
    AssetMaintenancePlanCreateSerializer,
    AssetMaintenancePlanUpdateSerializer,
)
from ..serializers.asset_serializer import AssetListSerializer
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager
from audit.models import CRUDLog
from django.db.models import Q
from django.utils.timezone import localtime
from audit.utils import _format_field_name, _format_change_display

logger = logging.getLogger(__name__)


class AssetMaintenancePlanUtils:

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
            builder.add_choices('asset_maintainance_plan_status', AssetMaintenancePlanStatus.choices)
            builder.add_companies(self.user_companies)
        if builder.wants('assets'):
            builder.add_page('assets', Asset.objects.filter(
                company__id=builder.require_company(),
                current_location__in=self.user_locations).order_by('-created_at'),
                lambda objs: AssetListSerializer(objs, many=True).data, ['asset_code', 'name'])
        return builder.build()

    def _get_assets(self, company_id):
        try:
            assets = Asset.objects.filter(company__id=company_id,
                                          current_location__in=self.user_locations).order_by('-created_at')
            return AssetListSerializer(assets, many=True).data
        except Exception:
            raise

    def list_maintenance_plans(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")

            asset_id  = self.request.query_params.get('asset_id')
            active    = self.request.query_params.get('active')
            status_   = self.request.query_params.get('status')
            search    = self.request.query_params.get('search')

            qs = AssetMaintenancePlan.objects.filter(asset__company__id=company_id).order_by('name')

            if asset_id:
                qs = qs.filter(asset__pk=asset_id)
            if active is not None:
                qs = qs.filter(active=active.lower() == 'true')
            if status_:
                qs = qs.filter(status=status_)
            if search:
                qs = qs.filter(
                    Q(name__icontains=search) |
                    Q(asset__name__icontains=search) |
                    Q(asset__asset_code__icontains=search)|
                    Q(status__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            changed = []
            for instance in page:
                old = instance.status
                instance.refresh_status(save=False)
                if instance.status != old:
                    changed.append(instance)
            if changed:
                AssetMaintenancePlan.objects.bulk_update(changed, ["status", "updated_at"])
            serializer = AssetMaintenancePlanListSerializer(page, many=True)
            return paginator.get_paginated_response(serializer.data)

        except Exception:
            raise

    def get_maintenance_plan(self, pk):
        try:
            instance = SystemManager.validate_user_access(
                AssetMaintenancePlan, pk, self.user_companies,
                {"asset__company__in": self.user_companies}
            )
            instance.refresh_status()
        except AssetMaintenancePlan.DoesNotExist:
            raise ValidationError(f"Maintenance Plan with id {pk} not found.")
        return AssetMaintenancePlanDetailSerializer(instance).data

    @transaction.atomic
    def create_maintenance_plan(self):
        try:
            data = self.request.data.copy()

            if not data.get("interval_days") and not data.get("interval_hours"):
                raise ValidationError(
                    "At least one of interval_days or interval_hours must be provided."
                )

            serializer = AssetMaintenancePlanCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            SystemManager._check_user_company_permission(self.user_companies, instance.asset.company.pk)

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Maintenance plan '{instance.name}' created for asset {instance.asset.asset_code}."
            )
            return AssetMaintenancePlanDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def update_maintenance_plan(self, pk):
        try:
            try:
                instance = AssetMaintenancePlan.objects.get(pk=pk)
            except AssetMaintenancePlan.DoesNotExist:
                raise ValidationError(f"Maintenance Plan with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies, instance.asset.company.id)

            old_data = AssetMaintenancePlanDetailSerializer(instance).data

            serializer = AssetMaintenancePlanUpdateSerializer(
                instance, data=self.request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=AssetMaintenancePlanDetailSerializer(updated).data,
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Maintenance plan {pk} updated for asset {instance.asset.asset_code}.")
            return AssetMaintenancePlanDetailSerializer(updated).data

        except Exception:
            raise

    @transaction.atomic
    def delete_maintenance_plan(self, pk):
        try:
            try:
                instance = AssetMaintenancePlan.objects.get(pk=pk)
            except AssetMaintenancePlan.DoesNotExist:
                raise ValidationError(f"Maintenance Plan with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies, instance.asset.company.id)

            active_work_orders = instance.work_orders.filter(
                status__in=["open", "in_progress"]
            )
            if active_work_orders.exists():
                raise ValidationError(
                    "Cannot delete this plan — it has active work orders. "
                    "Complete or cancel them first."
                )

            instance_data = AssetMaintenancePlanDetailSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data,
            )
            logger.info(f"Maintenance plan {pk} deleted for asset {instance.asset.asset_code}.")
            instance.delete()

        except Exception:
            raise

    def get_maintenance_plan_history(self, pk):
        try:
            plan = SystemManager.validate_user_access(
                AssetMaintenancePlan, pk, self.user_companies,
                {"asset__company__in": self.user_companies}
            )
            history_queryset = CRUDLog.objects.for_object(plan).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "plan_id": str(plan.pk),
                    "total_changes": 0,
                    "message": "No history available for this maintenance plan",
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
                    entry["summary"] = "Maintenance Plan created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Maintenance Plan deleted"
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

            creation_log      = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()

            response_data = {
                "plan_pk":                plan.pk,
                "plan_name":              plan.name,
                "asset_name":             plan.asset.name,
                "asset_code":             plan.asset.asset_code,
                "interval_days":          plan.interval_days,
                "interval_hours":         plan.interval_hours,
                "last_service_date":      plan.last_service_date,
                "last_service_hour_meter": plan.last_service_hour_meter,
                "active":                 plan.active,
                "next_due_date":          plan.next_due_date,
                "next_due_hours":         plan.next_due_hours,
                "total_changes":          history_queryset.count(),
                "history":                formatted_history,
            }

            if creation_log:
                response_data["created_at"]      = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"]      = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"

            if last_modification:
                response_data["last_modified_at"]      = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"]      = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"

            logger.info(f"Retrieved {len(formatted_history)} history records for Maintenance Plan {pk}")
            return response_data

        except AssetMaintenancePlan.DoesNotExist:
            logger.warning(f"Maintenance Plan with ID {pk} does not exist.")
            raise ValidationError(f"Maintenance Plan with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Maintenance Plan history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Maintenance Plan history: {str(e)}", exc_info=True)
            raise
