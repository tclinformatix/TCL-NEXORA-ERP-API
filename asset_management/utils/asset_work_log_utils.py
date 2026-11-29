from system_manager.utils.metadata_builder import MetadataBuilder
import logging
from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError

from audit.mixins import AuditLogMixin
from ..models import AssetWorkLog, Asset,AssetMeterReading,AssetFuelLog,AssetFieldRequirement,AssetField,FieldRequirementLevel
from ..serializers.asset_work_log_serializer import (
    AssetWorkLogDetailSerializer,
    AssetWorkLogListSerializer,
    AssetWorkLogCreateSerializer,
    AssetWorkLogUpdateSerializer,
)
from ..serializers.asset_meter_log_serializer import (AssetMeterReadingListSerializer)
from ..serializers.asset_fuel_log_serializer import (AssetFuelLogListSerializer)
from ..serializers.asset_serializer import AssetListSerializer
from project_management.models import Project
from project_management.serializers.project_serializers import ProjectListSerializer
from cost_center.models import CostCenter
from cost_center.serializers.cost_center_serializers import CostCenterListSerializer
from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer, EmployeeModelSnapshotListSerializer
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager
from audit.models import CRUDLog
from django.db.models import Q, Sum
from django.utils.timezone import localtime
from audit.utils import _format_field_name, _format_change_display

logger = logging.getLogger(__name__)


class AssetWorkLogUtils:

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
        asset_id = builder.param('asset_id')
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
        if builder.wants('assets'):
            builder.add_page('assets', Asset.objects.filter(
                company__id=builder.require_company(), requires_fuel_log=True, requires_meter_log=True, requires_work_log=True,
                current_location__in=self.user_locations).order_by('-created_at'),
                lambda objs: AssetListSerializer(objs, many=True).data, ['asset_code', 'name'])
        if builder.wants('projects'):
            builder.add_page('projects', Project.objects.filter(project_type__company__id=builder.require_company(),
                                project_location__in=self.user_locations).order_by('-created_at'),
                             lambda objs: ProjectListSerializer(objs, many=True).data,
                             ['project_code', 'project_name'], search_param='project_search')
        if builder.wants('cost_centers'):
            builder.add_page('cost_centers', CostCenter.objects.filter(
                cost_center_type__company__id=builder.require_company(),
                cost_center_project__project_location__in=self.user_locations).order_by('cost_center_name'),
                lambda objs: CostCenterListSerializer(objs, many=True).data, ['cost_center_name'],
                search_param='cost_center_search')
        if builder.wants('operators'):
            builder.add_page('operators', EmployeeModelSnapshot.objects.filter(
            company_reference_id=CompanyModelSnapShot.objects.get(id=builder.require_company()).reference_id,
            employee_status='Active',
            working_location_id__in=[loc.reference_id for loc in self.user_locations],
        ).order_by('employee_full_name'),
                             lambda objs: EmployeeModelSnapshotListSerializer(objs, many=True).data, ['employee_id', 'employee_full_name'],
                             search_param='employee_search')
        if asset_id:
            # The chosen asset's own history (document data), not a picker: unpaginated.
            if builder.wants('asset_meter_reading'):
                builder.add_value('asset_meter_reading', self._get_asset_meter_reading(builder.require_company(), asset_id))
            if builder.wants('asset_fuel_log'):
                builder.add_value('asset_fuel_log', self._get_asset_fuel_logs(builder.require_company(), asset_id))
        return builder.build()

    def _get_asset_meter_reading(self,company_id,asset_id):
        try:
            asset_meter_reading = AssetMeterReading.objects.filter(asset__id=asset_id,asset__company__id=company_id,
                                                                   asset__current_location__in=self.user_locations).order_by('-created_at')
            return AssetMeterReadingListSerializer(asset_meter_reading,many=True).data
        except Exception:
            raise

    def _get_asset_fuel_logs(self,company_id,asset_id):
        try:
            asset_fuel_logs = AssetFuelLog.objects.filter(asset__id=asset_id,asset__company__id=company_id,
                                                          asset__current_location__in=self.user_locations).order_by('-created_at')
            return AssetFuelLogListSerializer(asset_fuel_logs,many=True).data
        except Exception:
            raise

    def _get_assets(self,company_id):
        try:
            asset = Asset.objects.filter(
                company__id=company_id,
                requires_fuel_log=True,
                requires_meter_log=True,
                requires_work_log=True,
                current_location__in=self.user_locations
            ).order_by('-created_at')

            return AssetListSerializer(asset, many=True).data
        except Exception:
            raise

    def _get_projects(self, company_id):
        try:
            projects = Project.objects.filter(project_type__company__id=company_id,
                                              project_location__in=self.user_locations).order_by('-created_at')
            return ProjectListSerializer(projects, many=True).data
        except Exception:
            raise

    def _get_cost_centers(self, company_id):
        try:
            cost_centers = CostCenter.objects.filter(cost_center_type__company__id=company_id,
                                                     cost_center_project__project_location__in=self.user_locations).order_by('cost_center_name')
            return CostCenterListSerializer(cost_centers, many=True).data
        except Exception:
            raise
    def fetch_user_location_ids(self):
        return [loc.reference_id for loc in self.user_locations]

    def _get_operators(self, company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            operators = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id,
                                                             employee_status='Active',
                                                             working_location_id__in=self.fetch_user_location_ids()).order_by('employee_full_name')
            return EmployeeModelSnapshotListSerializer(operators, many=True).data
        except Exception:
            raise

    def list_work_logs(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")

            asset_id    = self.request.query_params.get('asset_id')
            project_id  = self.request.query_params.get('project_id')
            operator_id = self.request.query_params.get('operator_id')
            date_from   = self.request.query_params.get('date_from')
            date_to     = self.request.query_params.get('date_to')
            search      = self.request.query_params.get('search')

            qs = AssetWorkLog.objects.filter(asset__company__id=company_id).order_by('-created_at')

            grand_total = qs.aggregate(total_run_hours=Sum('run_hours'))

            if asset_id:
                qs = qs.filter(asset__pk=asset_id)
            if project_id:
                qs = qs.filter(project__pk=project_id)
            if operator_id:
                qs = qs.filter(operator__pk=operator_id)
            if date_from:
                qs = qs.filter(work_date__gte=date_from)
            if date_to:
                qs = qs.filter(work_date__lte=date_to)
            if search:
                qs = qs.filter(
                    Q(asset__name__icontains=search) |
                    Q(asset__asset_code__icontains=search) |
                    Q(project__project_name__icontains=search) |
                    Q(operator__employee_full_name__icontains=search)
                )

            filtered_total = qs.aggregate(filtered_run_hours=Sum('run_hours'))

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = AssetWorkLogListSerializer(page, many=True)
            response = paginator.get_paginated_response(serializer.data)
            response['grand_total_run_hours']    = grand_total['total_run_hours']
            response['filtered_total_run_hours'] = filtered_total['filtered_run_hours']
            return response

        except Exception:
            raise

    def get_work_log(self, pk):
        try:
            instance = SystemManager.validate_user_access(
                AssetWorkLog, pk, self.user_companies,
                {"asset__company__in": self.user_companies}
            )
        except AssetWorkLog.DoesNotExist:
            raise ValidationError(f"Asset Work Log with id {pk} not found.")
        return AssetWorkLogDetailSerializer(instance).data

    @transaction.atomic
    def create_work_log(self):
        try:
            data = self.request.data.copy()

            serializer = AssetWorkLogCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            SystemManager._check_user_company_permission(self.user_companies, instance.asset.company.pk)

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Work log created for asset {data['asset']}"
                f" | date={instance.work_date} | run_hours={instance.run_hours}"
            )
            return AssetWorkLogDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def update_work_log(self, pk):
        try:
            try:
                instance = AssetWorkLog.objects.get(pk=pk)
            except AssetWorkLog.DoesNotExist:
                raise ValidationError(f"Asset Work Log with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies, instance.asset.company.id)

            old_data = AssetWorkLogDetailSerializer(instance).data

            serializer = AssetWorkLogUpdateSerializer(
                instance, data=self.request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=AssetWorkLogDetailSerializer(updated).data,
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Work log {pk} updated for asset {instance.asset.asset_code}.")
            return AssetWorkLogDetailSerializer(updated).data

        except Exception:
            raise

    @transaction.atomic
    def delete_work_log(self, pk):
        try:
            try:
                instance = AssetWorkLog.objects.get(pk=pk)
            except AssetWorkLog.DoesNotExist:
                raise ValidationError(f"Asset Work Log with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies, instance.asset.company.id)

            instance_data = AssetWorkLogDetailSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=instance_data,
            )
            logger.info(f"Work log {pk} deleted for asset {instance.asset.asset_code}.")
            instance.delete()

        except Exception:
            raise

    def get_work_log_history(self, pk):
        try:
            work_log = SystemManager.validate_user_access(
                AssetWorkLog, pk, self.user_companies,
                {"asset__company__in": self.user_companies}
            )
            history_queryset = CRUDLog.objects.for_object(work_log).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "work_log_id": str(work_log.pk),
                    "total_changes": 0,
                    "message": "No history available for this asset work log",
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
                    entry["summary"] = "Asset Work Log created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Work Log deleted"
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
                "work_log_pk":   work_log.pk,
                "asset_name":    work_log.asset.name,
                "asset_code":    work_log.asset.asset_code,
                "work_date":     work_log.work_date,
                "run_hours":     work_log.run_hours,
                "start_time":    work_log.start_time,
                "end_time":      work_log.end_time,
                "start_meter":   work_log.start_meter,
                "end_meter":     work_log.end_meter,
                "total_changes": history_queryset.count(),
                "history":       formatted_history,
            }

            if creation_log:
                response_data["created_at"]        = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"]         = creation_log.user_display_name
                response_data["created_by_type"]    = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"

            if last_modification:
                response_data["last_modified_at"]   = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"]   = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"

            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Work Log {pk}")
            return response_data

        except AssetWorkLog.DoesNotExist:
            logger.warning(f"Asset Work Log with ID {pk} does not exist.")
            raise ValidationError(f"Asset Work Log with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Work Log history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Work Log history: {str(e)}", exc_info=True)
            raise
