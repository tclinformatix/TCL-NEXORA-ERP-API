from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError
from django.db.models import Q
from django.utils.timezone import localtime

from ..models import Project, ProjectSignatoryLayer
from ..serializers.project_signatory_layer_serializers import *
from snapshot.models import EmployeeModelSnapshot
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer
import logging
logger = logging.getLogger(__name__)

MODEL_NAME = 'Project Signatory Layer'


class ProjectSignatoryLayerUtils:
    """Utils for Project Signatory Layer operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        project = self.request.query_params.get("project","false")

        if static == "true":
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if employee == "true":
            builder.add_employees()
        if project == "true":
            builder.add_projects()

        return builder.build()

    def _check_project_permission(self, project: Project):
        user_companies = self.user_access_service_utils.get_user_company()[1]
        company = project.project_type.company if project.project_type else None
        if company:
            SystemManager._check_user_company_permission(user_companies, company.pk)

    def fetch_project_signatory_layers(self, project_pk, filters=None):
        """Fetch all layers for a specific project"""
        try:
            project = Project.objects.select_related('project_type__company').get(pk=project_pk)
            self._check_project_permission(project)

            queryset = ProjectSignatoryLayer.objects.select_related('project').prefetch_related('signatories').filter(
                project=project
            )
            if filters:
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(Q(name__icontains=search_term))

            queryset = queryset.order_by('layer_number')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = ProjectSignatoryLayerListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Project.DoesNotExist:
            raise ValidationError(f"Project with key: {project_pk} not found.")
        except Exception:
            raise

    def get_project_signatory_layer_detail(self, pk):
        """Get detailed information about a layer"""
        try:
            layer = ProjectSignatoryLayer.objects.select_related(
                'project', 'project__project_type__company'
            ).prefetch_related('signatories').get(pk=pk)

            serializer = ProjectSignatoryLayerDetailsSerializer(layer)
            return serializer.data
        except ProjectSignatoryLayer.DoesNotExist:
            raise ValidationError(f"{MODEL_NAME} with key: {pk} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_project_signatory_layer(self, payload):
        """Create a new layer for a project"""
        try:
            project = Project.objects.get(pk=payload.get('project'))
            self._check_project_permission(project)
            payload['project'] = project.pk

            highest = ProjectSignatoryLayer.objects.filter(project=project).order_by('-layer_number').first()
            payload['layer_number'] = (highest.layer_number + 1) if highest else 1

            serializer = ProjectSignatoryLayerCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            signatories = payload.get('signatories', [])
            if not signatories:
                raise ValidationError("Atleast one signatory is required")
            if signatories:
                employees = EmployeeModelSnapshot.objects.filter(pk__in=signatories)
                instance.add_signatories(*employees)

            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )

            return ProjectSignatoryLayerDetailsSerializer(instance).data
        except Project.DoesNotExist:
            raise ValidationError(f"Project with key: {payload.get('project')} not found.")
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_project_signatory_layer(self, layer, payload):
        """Update an existing layer"""
        try:
            self._check_project_permission(layer.project)
            previous_data = ProjectSignatoryLayerDetailsSerializer(layer).data

            serializer = ProjectSignatoryLayerUpdateSerializer(layer, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            if 'signatories' in payload:
                employees = EmployeeModelSnapshot.objects.filter(pk__in=payload['signatories'])
                instance.set_signatories(employees)

            changed_data = ProjectSignatoryLayerDetailsSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )

            return True, f"{MODEL_NAME} updated successfully.", ProjectSignatoryLayerDetailsSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_project_signatory_layer(self, layer):
        """Delete a layer"""
        try:
            self._check_project_permission(layer.project)
            higher_exists = ProjectSignatoryLayer.objects.filter(
                project=layer.project,
                layer_number__gt=layer.layer_number
            ).exists()
            if higher_exists:
                raise ValidationError(
                    "Cannot delete this level — higher levels exist. Delete them first to maintain sequence."
                )

            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=layer
            )

            layer.delete()
            return True, f"{MODEL_NAME} deleted successfully."
        except Exception:
            raise

    @transaction.atomic
    def add_signatories_to_layer(self, layer, employee_pks):
        """Add signatories to a layer"""
        try:
            self._check_project_permission(layer.project)
            employees = EmployeeModelSnapshot.objects.filter(pk__in=employee_pks)

            if employees.count() != len(employee_pks):
                raise ValidationError("One or more employees not found.")

            layer.add_signatories(*employees)

            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=layer,
                changes={'signatories': {'old': 'N/A', 'new': f'Added {len(employee_pks)} signatory(ies)'}}
            )

            return True, "Signatories added successfully.", ProjectSignatoryLayerDetailsSerializer(layer).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def remove_signatories_from_layer(self, layer, employee_pks):
        try:
            self._check_project_permission(layer.project)
            layer.signatories.remove(*employee_pks)

            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=layer,
                changes={'signatories': {'old': 'N/A', 'new': f'Removed {len(employee_pks)} signatory(ies)'}}
            )

            return True, "Signatories removed successfully.", ProjectSignatoryLayerDetailsSerializer(layer).data
        except Exception:
            raise

    def get_project_signatory_layer_history(self, pk):
        try:
            layer = ProjectSignatoryLayer.objects.get(pk=pk)

            history_queryset = CRUDLog.objects.for_object(layer).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "pk": layer.pk,
                    "project_name": layer.project.project_name,
                    "layer_number": layer.layer_number,
                    "name": layer.name,
                    "total_changes": 0,
                    "message": f"No history available for this {MODEL_NAME}",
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
                    entry["summary"] = f"{MODEL_NAME} created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = f"{MODEL_NAME} deleted"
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
                "pk": layer.pk,
                "project_name": layer.project.project_name,
                "layer_number": layer.layer_number,
                "name": layer.name,
                "total_changes": history_queryset.count(),
                "history": formatted_history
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

            logger.info(f"Retrieved {len(formatted_history)} history records for {MODEL_NAME}")

            return response_data

        except ProjectSignatoryLayer.DoesNotExist:
            logger.warning(f"{MODEL_NAME} with ID {pk} does not exist.")
            raise ValidationError(f"{MODEL_NAME} with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching {MODEL_NAME} history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching {MODEL_NAME} history: {str(e)}", exc_info=True)
            raise
