from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError
from django.db.models import Q
from django.utils.timezone import localtime
import logging

from ..models import WorkBreakdown, WorkType
from ..serializers.work_breakdown_serializers import (
    WorkBreakdownListSerializer,
    WorkBreakdownDetailSerializer,
    WorkBreakdownCreateSerializer,
    WorkBreakdownUpdateSerializer,
)
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ..models import WorkType
from system_manager.utils.metadata_builder import MetadataBuilder

logger = logging.getLogger(__name__)


class WorkBreakdownUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_information(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        work_type = self.request.query_params.get("work_type","false")
        project = self.request.query_params.get('project',"false")
        work_breakdown = self.request.query_params.get("work_breakdown","false")
        if static == "true":
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if work_type == "true":
            builder.add_work_type()
        if project == "true":
            builder.add_projects()
        if work_breakdown == "true":
            builder.add_work_breakdown()

        return builder.build()

    def fetch_work_breakdowns(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")

            project_code = self.request.query_params.get("project_code")
            work_type_id = self.request.query_params.get("work_type_id")
            parent_id = self.request.query_params.get("parent_id")
            search = self.request.query_params.get("search")

            queryset = WorkBreakdown.objects.filter(
                work_type__company__id=company_id,
                work_type__project__project_location__in=self.user_locations
            ).select_related(
                "work_type",
                "work_type__company",
                "parent",
            ).order_by("name")

            if project_code:
                queryset = queryset.filter(work_type__project__project_code=project_code)

            if work_type_id:
                queryset = queryset.filter(work_type_id=work_type_id)

            # Load only one level
            if parent_id:
                queryset = queryset.filter(parent_id=parent_id)
            else:
                queryset = queryset.filter(parent__isnull=True)

            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search) |
                    Q(code__icontains=search) |
                    Q(work_type__work_type__icontains=search)
                )

            data = []
            for wb in queryset:
                data.append({
                    "id": wb.id,
                    "name": wb.name,
                    "code": wb.code,
                    "work_type": wb.work_type.work_type,
                    "parent_id": wb.parent_id,
                    "has_children": WorkBreakdown.objects.filter(parent=wb).exists(),
                    "project":{
                        "project_name":wb.work_type.project.project_name,
                        "project_code":wb.work_type.project.project_code
                    }
                })

            return data
        except Exception:
            raise

    def get_work_breakdown_statistics(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")

            project_code = self.request.query_params.get("project_code")

            base = WorkBreakdown.objects.filter(
                work_type__company__id=company_id,
                work_type__project__project_location__in=self.user_locations,
            )
            if project_code:
                base = base.filter(work_type__project__project_code=project_code)

            total = base.count()
            root_count = base.filter(parent__isnull=True).count()

            return {
                "total_items": total,
                "root_items": root_count,
                "nested_items": total - root_count,
                "work_types_used": base.values("work_type_id").distinct().count(),
            }
        except Exception:
            raise

    def get_work_breakdown_detail(self, pk):
        try:
            work_breakdown = WorkBreakdown.objects.select_related(
                'work_type', 'work_type__company'
            ).get(id=pk)
            return WorkBreakdownDetailSerializer(work_breakdown).data
        except WorkBreakdown.DoesNotExist:
            raise ValidationError(f"Work breakdown with ID {pk} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_work_breakdown(self, payload):
        try:
            work_type_id = payload.get('work_type')
            if work_type_id:
                work_type = WorkType.objects.select_related('company').get(id=work_type_id)
                SystemManager._check_user_company_permission(self.user_companies, work_type.company.id)

            serializer = WorkBreakdownCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance,
            )

            return WorkBreakdownDetailSerializer(instance).data
        except WorkType.DoesNotExist:
            raise ValidationError("Work type not found.")
        except Exception:
            raise

    @transaction.atomic
    def update_work_breakdown(self, work_breakdown, payload):
        try:
            SystemManager._check_user_company_permission(
                self.user_companies, work_breakdown.work_type.company.id
            )
            previous_data = WorkBreakdownDetailSerializer(work_breakdown).data

            serializer = WorkBreakdownUpdateSerializer(work_breakdown, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            changed_data = WorkBreakdownDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes,
            )

            return True, "Work breakdown updated successfully.", WorkBreakdownDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def delete_work_breakdown(self, work_breakdown):
        try:
            SystemManager._check_user_company_permission(
                self.user_companies, work_breakdown.work_type.company.id
            )

            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=work_breakdown,
            )

            work_breakdown.delete()
            return True, "Work breakdown deleted successfully."
        except Exception:
            raise

    def get_work_breakdown_history(self, pk):
        try:
            work_breakdown = WorkBreakdown.objects.select_related(
                'work_type', 'work_type__company'
            ).get(id=pk)

            history_queryset = CRUDLog.objects.for_object(work_breakdown).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "id": str(work_breakdown.pk),
                    "name": work_breakdown.name,
                    "code": work_breakdown.code,
                    "work_type_id": work_breakdown.work_type.id,
                    "total_changes": 0,
                    "message": "No history available for this work breakdown",
                    "history": [],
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
                    "description": log_entry.operation or log_entry.get_action_display(),
                    "ip_address": log_entry.ip_address or "Unknown",
                }

                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        old_value = change_data.get('old', 'N/A')
                        new_value = change_data.get('new', 'N/A')
                        changes_made.append({
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value),
                        })

                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)

                if log_entry.action == 'CREATE':
                    entry["summary"] = "Work Breakdown created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Work Breakdown deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        entry["summary"] = (
                            f"Updated {changed_fields[0]}"
                            if len(changed_fields) == 1
                            else f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                        )
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()

                formatted_history.append(entry)

            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()

            response_data = {
                "work_breakdown_id": str(work_breakdown.pk),
                "name": work_breakdown.name,
                "code": work_breakdown.code,
                "work_type_id": work_breakdown.work_type.id,
                "work_type": work_breakdown.work_type.work_type,
                "company_id": work_breakdown.work_type.company.id,
                "company_reference_id": work_breakdown.work_type.company.reference_id,
                "company_name": work_breakdown.work_type.company.company_name,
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

            return response_data

        except WorkBreakdown.DoesNotExist:
            raise ValidationError(f"Work Breakdown with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Work Breakdown history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Work Breakdown history: {str(e)}", exc_info=True)
            raise
