from django.core.exceptions import ValidationError
from django.db import transaction

from ..models import ProjectType
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ..serializers.project_type_serializers import *
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from audit.mixins import AuditLogMixin
from django.utils.timezone import localtime
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from django.db.models import Q
from system_manager.utils.metadata_builder import MetadataBuilder

import logging
logger = logging.getLogger(__name__)


class ProjectTypeUtils:
    """Utils for Project operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def utility_informations(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        if static == "true":
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        return builder.build()

    def fetch_project_types(self, company=None):
        """Fetch all project types for a company"""
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            
            search = self.request.query_params.get('search',None)
            
            SystemManager._check_user_company_permission(self.user_companies,company_id)
            
            # Not scoped by location: a type has none until a project uses it.
            queryset = ProjectType.objects.filter(
                company__id=company_id
            ).select_related('company').order_by('type_name','-created_at')

            if search:
                queryset = queryset.filter(
                    Q(company__company_name__icontains=search)|
                    Q(type_name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = ProjectTypeListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        
        except Exception:
            raise

    def get_project_type_detail(self, project_type_id):
        """Get detailed information about a project type"""
        try:
            project_type = SystemManager.validate_user_access(ProjectType,project_type_id,self.user_companies)
            serializer = ProjectTypeDetailSerializer(project_type)
            return serializer.data
        except ProjectType.DoesNotExist:
            raise ValidationError(f"Project type with ID {project_type_id} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_project_type(self, payload):
        """Create a new project type"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,self.request.data['company'])
            serializer = ProjectTypeCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return ProjectTypeDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_project_type(self, project_type, payload):
        """Update an existing project type"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,project_type.company.id)
            previous_data = ProjectTypeDetailSerializer(project_type).data
            
            serializer = ProjectTypeUpdateSerializer(project_type, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = ProjectTypeDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "Project type updated successfully.", ProjectTypeDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_project_type(self, project_type):
        """Delete a project type (soft delete or archive)"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,project_type.company.id)

            # Check if there are projects using this type
            project_count = project_type.project_set.count()
            if project_count > 0:
                return False, f"Cannot delete project type. {project_count} project(s) are using this type."
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=project_type
            )
            
            project_type.delete()
            return True, "Project type deleted successfully."
        except Exception:
            raise

    def get_project_type_history(self,pk):
        try:
            project_type=SystemManager.validate_user_access(ProjectType,pk,self.user_companies)
            
            history_queryset = CRUDLog.objects.for_object(project_type).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(project_type.pk),
                    "type_name":project_type.type_name,
                    "company_id": project_type.company.pk,
                    "company_reference_id":project_type.company.reference_id,
                    "total_changes":0,
                    "message":"No history available for this project type",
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
                    entry["summary"] = "Project Type created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Project Type deleted"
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
                "project_type_id": str(project_type.pk),
                "type_name": project_type.type_name,
                "company_id": project_type.company.id,
                "company_reference_id":project_type.company.reference_id,
                "company_name":project_type.company.company_name,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Project Type")
            
            return response_data
        
        except ProjectType.DoesNotExist:
            logger.warning(f"Project Type with ID {pk} does not exist.")
            raise ValidationError(f"Project Type with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Project Type history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Project Type history: {str(e)}", exc_info=True)
            raise