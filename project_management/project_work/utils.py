from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from decimal import Decimal

from ..models import ProjectType, Project, ProjectWorks
from snapshot.models import CompanyModelSnapShot
from ..serializers.project_work_serializers import *
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from django.utils.timezone import localtime
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
import logging
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder

logger = logging.getLogger(__name__)


class ProjectWorkUtils:
    """Utils for Project operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_information(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        project_work = self.request.query_params.get("project_work","false")

        if static == "true":
            builder.add_choices('project_work_status',ProjectWorks.PROJECT_WORK_STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if project_work == "true":
            builder.add_project_works()
        return builder.build()
    
    def fetch_project_works(self, project_code=None, filters=None):
        """Fetch project works with optional filters"""
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            SystemManager._check_user_company_permission(self.user_companies,company_id)

            queryset = ProjectWorks.objects.select_related(
                'project', 'project__project_type',
                'parent_work'
            ).prefetch_related('sub_works').filter(project__project_location__in=self.user_locations)
            
            # Filter by project if specified
            if project_code:
                queryset = queryset.filter(project__project_type__company__id=company_id,project__project_code=project_code)
            else:
                # Filter by company
                queryset = queryset.filter(project__project_type__company__id=company_id)
            
            # Apply additional filters
            if filters:
                if filters.get('status'):
                    queryset = queryset.filter(project_work_status=filters['status'])
                if filters.get('parent_work'):
                    queryset = queryset.filter(parent_work__project_work_id=filters['parent_work'])
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(
                        Q(project_work_name__icontains=search_term) |
                        Q(project__project_code__icontains=search_term)
                    )
            
            queryset = queryset.order_by('-created_at')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = ProjectWorksListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        
        except Exception:
            raise

    def get_project_work_detail(self, work_id):
        """Get detailed information about a project work"""
        try:
            work = SystemManager.validate_user_access(ProjectWorks,work_id,self.user_companies,{"project__project_type__company__in":self.user_companies})
            serializer = ProjectWorksDetailSerializer(work)
            return serializer.data
        except ProjectWorks.DoesNotExist:
            raise ValidationError(f"Project work with ID {work_id} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_project_work(self, payload):
        """Create a new project work"""
        try:
            if not self.user_company:
                raise ValidationError("Permission Denied: No Company Found")
            SystemManager._check_user_company_permission(self.user_companies,self.user_company.pk)
            serializer = ProjectWorksCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return ProjectWorksDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_project_work(self, work, payload):
        """Update an existing project work"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,work.project.project_type.company.pk)   
            previous_data = ProjectWorksDetailSerializer(work).data
            serializer = ProjectWorksUpdateSerializer(work, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = ProjectWorksDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "Project work updated successfully.", ProjectWorksDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_project_work(self, work):
        """Delete a project work"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,work.project.project_type.company.pk) 
            # Check if there are sub-works under this work
            sub_works_count = work.sub_works.count()
            if sub_works_count > 0:
                return False, f"Cannot delete work. {sub_works_count} sub-work(s) are under this work."
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=work
            )
            
            work.delete()
            return True, "Project work deleted successfully."
        except Exception:
            raise

    @transaction.atomic
    def change_work_status(self, work, new_status):
        """Change the status of a project work"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,work.project.project_type.company.pk)
            if new_status not in dict(ProjectWorks.PROJECT_WORK_STATUS_CHOICES):
                return False, f"Invalid status: {new_status}"
            
            previous_data = ProjectWorksDetailSerializer(work).data
            old_status = work.project_work_status
            
            work.project_work_status = new_status
            work.save()
            
            # Log audit action
            changed_data = ProjectWorksDetailSerializer(work).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=work,
                changes=changes,
                operation=f"Status change from {old_status} to {new_status}"
            )
            
            return True, f"Work status changed from {old_status} to {new_status}."
        except Exception:
            raise

    def _get_project_works_history(self,pk):
        try:
            project_works=SystemManager.validate_user_access(ProjectWorks,pk,self.user_companies,{"project__project_type__company__in":self.user_companies})
            if not project_works:
                raise ProjectWorks.DoesNotExist(f"Project Works with ID {pk} does not exist.")

            history_queryset = CRUDLog.objects.for_object(project_works).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "project_work_id":str(project_works.project_work_id),
                    "project_name":project_works.project.project_name,
                    "project_code":project_works.project.project_code,
                    "project_work_name":project_works.project_work_name,
                    "project_work_status":project_works.project_work_status,
                    "total_changes":0,
                    "message":"No history available for this project works",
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
                    entry["summary"] = "Project Works created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Project Works deleted"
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
                "project_work_id":str(project_works.project_work_id),
                "project_name":project_works.project.project_name,
                "project_code":project_works.project.project_code,
                "project_work_name":project_works.project_work_name,
                "project_work_status":project_works.project_work_status,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Project Works")
            
            return response_data
        
        except ProjectWorks.DoesNotExist:
            logger.warning(f"Project Works with ID {pk} does not exist.")
            raise ValidationError(f"Project Works with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Project Works history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Project Works history: {str(e)}", exc_info=True)
            raise