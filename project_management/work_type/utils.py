from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError
from django.db.models import Q
from django.utils.timezone import localtime
import logging

from ..models import WorkType
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ..serializers.work_type_serializers import (
    WorkTypeListSerializer,
    WorkTypeDetailSerializer,
    WorkTypeCreateSerializer,
    WorkTypeUpdateSerializer,
)
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.metadata_builder import MetadataBuilder

logger = logging.getLogger(__name__)


class WorkTypeUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def utility_informations(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        if static == "true":
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        
        return builder.build()


    def fetch_work_types(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required.")

            project_code = self.request.query_params.get("project_code")
            search = self.request.query_params.get('search', None)

            queryset = WorkType.objects.filter(
                company__id=company_id,
                project__project_location__in=self.user_locations
            ).select_related('company').order_by('work_type')

            if project_code:
                queryset = queryset.filter(project__project_code = project_code)

            if search:
                queryset = queryset.filter(
                    Q(work_type__icontains=search)|
                    Q(project__project_code=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = WorkTypeListSerializer(page, many=True)
            return paginator.get_paginated_response(serializer.data)

        except Exception:
            raise

    def get_work_type_statistics(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required.")

            project_code = self.request.query_params.get("project_code")

            base = WorkType.objects.filter(
                company__id=company_id,
                project__project_location__in=self.user_locations,
            )
            if project_code:
                base = base.filter(project__project_code=project_code)

            total = base.count()
            with_breakdowns = base.filter(workbreakdown__isnull=False).distinct().count()

            return {
                "total_work_types": total,
                "with_breakdowns": with_breakdowns,
                "without_breakdowns": total - with_breakdowns,
            }
        except Exception:
            raise

    def get_work_type_detail(self, pk):
        try:
            work_type = SystemManager.validate_user_access(WorkType, pk, self.user_companies)
            return WorkTypeDetailSerializer(work_type).data
        except WorkType.DoesNotExist:
            raise ValidationError(f"Work type with ID {pk} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_work_type(self, payload):
        try:
            SystemManager._check_user_company_permission(self.user_companies, self.request.data['company'])
            serializer = WorkTypeCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance,
            )

            return WorkTypeDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def update_work_type(self, work_type, payload):
        try:
            SystemManager._check_user_company_permission(self.user_companies, work_type.company.id)
            previous_data = WorkTypeDetailSerializer(work_type).data

            serializer = WorkTypeUpdateSerializer(work_type, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            changed_data = WorkTypeDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes,
            )

            return True, "Work type updated successfully.", WorkTypeDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def delete_work_type(self, work_type):
        try:
            SystemManager._check_user_company_permission(self.user_companies, work_type.company.id)

            breakdown_count = work_type.workbreakdown_set.count()
            if breakdown_count > 0:
                return False, f"Cannot delete work type. {breakdown_count} work breakdown(s) are using this type."

            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=work_type,
            )

            work_type.delete()
            return True, "Work type deleted successfully."
        except Exception:
            raise

    def get_work_type_history(self, pk):
        try:
            work_type = SystemManager.validate_user_access(WorkType, pk, self.user_companies)

            history_queryset = CRUDLog.objects.for_object(work_type).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "id": str(work_type.pk),
                    "work_type": work_type.work_type,
                    "company_id": work_type.company.pk,
                    "company_reference_id": work_type.company.reference_id,
                    "total_changes": 0,
                    "message": "No history available for this work type",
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
                    entry["summary"] = "Work Type created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Work Type deleted"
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
                "work_type_id": str(work_type.pk),
                "work_type": work_type.work_type,
                "company_id": work_type.company.id,
                "company_reference_id": work_type.company.reference_id,
                "company_name": work_type.company.company_name,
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

        except WorkType.DoesNotExist:
            raise ValidationError(f"Work Type with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Work Type history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Work Type history: {str(e)}", exc_info=True)
            raise
