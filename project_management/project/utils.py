from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from ..models import Project,ProjectType
from ..serializers.project_type_serializers import ProjectTypeListSerializer
from snapshot.models import CompanyModelSnapShot,LocationModelSnapshot, EmployeeModelSnapshot
from snapshot.serializers import CompanyModelSnapshotListSerializer, LocationModelSnapshotListSerializer, EmployeeModelSnapshotListSerializer
from ..serializers.project_serializers import *
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from django.utils.timezone import localtime
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
import logging
logger = logging.getLogger(__name__)

class ProjectUtils:
    """Utils for Project operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_project_types(self,company_id):
        project_types = ProjectType.objects.filter(company__id=company_id).order_by('type_name')
        return ProjectTypeListSerializer(project_types,many=True).data

    def _get_locations(self,company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            locations = LocationModelSnapshot.objects.filter(company_reference_id=company.reference_id)
            return LocationModelSnapshotListSerializer(locations,many=True).data
        except Exception:
            raise
    
    def _get_employees(self,company_id,location_id):
        try:
            location = LocationModelSnapshot.objects.get(id=location_id)
            company = CompanyModelSnapShot.objects.get(id=company_id)
            employees = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id,working_location_id=location.reference_id)
            return EmployeeModelSnapshotListSerializer(employees,many=True).data
        except Exception:
            raise

    def search_employees(self):
        """
        Company-scoped, typo-tolerant, on-demand employee search for the
        project Manager picker (not tied to a location, so the assigned
        manager is always reachable). Mirrors the requisition employee search:
            - no `search`  → first ~25 active employees by name
            - multi-token  → AND of icontains across name / employee_id
            - single token → icontains OR trigram word-similarity on name
        Results are always capped.
        """
        try:
            from django.contrib.postgres.search import TrigramWordSimilarity

            _FUZZY_THRESHOLD = 0.3
            _RESULT_LIMIT = 30
            _DEFAULT_LIMIT = 25

            company_id = self.request.query_params.get('company_id')
            if not company_id:
                return []
            search = (self.request.query_params.get('search') or '').strip()

            company = CompanyModelSnapShot.objects.get(id=company_id)
            qs = EmployeeModelSnapshot.objects.filter(
                company_reference_id=company.reference_id,
                health='active',
            )

            if not search:
                qs = qs.order_by('employee_full_name')[:_DEFAULT_LIMIT]
            else:
                tokens = search.split()
                if len(tokens) > 1:
                    for token in tokens:
                        qs = qs.filter(
                            Q(employee_full_name__icontains=token) |
                            Q(employee_id__icontains=token)
                        )
                    qs = qs.order_by('employee_full_name')[:_RESULT_LIMIT]
                else:
                    token = tokens[0]
                    qs = qs.annotate(
                        _name_sim=TrigramWordSimilarity(token, 'employee_full_name'),
                    ).filter(
                        Q(employee_full_name__icontains=token) |
                        Q(employee_id__icontains=token) |
                        Q(_name_sim__gte=_FUZZY_THRESHOLD)
                    ).order_by('-_name_sim', 'employee_full_name')[:_RESULT_LIMIT]

            return list(qs.values(
                'employee_id',
                'employee_full_name',
                'employee_designation_title',
                'employee_department_name',
            ))
        except Exception:
            raise

    def utility_informations(self):
        try:
            informations = {}
            informations['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            informations['project_types'] = []
            informations['location'] = []
            informations['employees'] = []

            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            project_code = self.request.query_params.get('project_code')

            if company_id:
                informations['project_types'] = self._get_project_types(company_id)
                informations['location'] = self._get_locations(company_id)
                informations['projects'] = list(Project.objects.filter(project_type__company__id=company_id).values('project_code','project_name'))
                if project_code:
                    informations['project_works'] = list(ProjectWorks.objects.filter(project__project_type__company__id=company_id,
                                                                                    project__project_code=project_code).values('project_work_id','project_work_name'))
            
            if location_id:
                informations['employees'] = self._get_employees(company_id,location_id)


            return informations

        except Exception as e:
            logger.error(f"Error getting Utility Informations from Project Type Utils: {str(e)}",exc_info=True)
            raise
    
    def fetch_projects(self, filters=None):
        """Fetch all projects with optional filters"""
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            SystemManager._check_user_company_permission(self.user_companies,company_id)
            queryset = Project.objects.filter(
                project_type__company__id=company_id
            )
            
            # Apply filters if provided
            if filters:
                if filters.get('project_type'):
                    queryset = queryset.filter(project_type__id=filters['project_type'])
                if filters.get('location'):
                    queryset = queryset.filter(project_location__id=filters['location'])
                if filters.get('manager'):
                    queryset = queryset.filter(manager__employee_id=filters['manager'])
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(
                        Q(project_name__icontains=search_term) |
                        Q(project_code__icontains=search_term) |
                        Q(short_name__icontains=search_term)
                    )
            queryset = queryset.order_by('-created_at')

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = ProjectListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        
        except Exception:
            raise

    def get_project_detail(self, project_code):
        """Get detailed information about a project"""
        try:
            project = Project.objects.select_related(
                'project_type', 'project_type__company',
                'project_location', 'manager'
            ).prefetch_related('works').filter(project_code=project_code,project_type__company__in=self.user_companies).first()
            if not project:
                raise ValidationError("You do not have access to view this.")
            serializer = ProjectDetailSerializer(project)
            return serializer.data
        except Project.DoesNotExist:
            raise ValidationError(f"Project with code {project_code} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_project(self, payload):
        """Create a new project"""
        try:
            if not self.user_company:
                raise ValidationError("Permission Denied: No Company Found")
            SystemManager._check_user_company_permission(self.user_companies,self.user_company.pk)
            serializer = ProjectCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return ProjectDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_project(self, project, payload):
        """Update an existing project"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,project.project_type.company.id)
            previous_data = ProjectDetailSerializer(project).data
            serializer = ProjectUpdateSerializer(project, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = ProjectDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "Project updated successfully.", ProjectDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_project(self, project):
        """Delete a project"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,project.project_type.company.id)
            # Check if there are works under this project
            works_count = project.works.count()
            if works_count > 0:
                return False, f"Cannot delete project. {works_count} work(s) are associated with this project."
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=project
            )
            
            project.delete()
            return True, "Project deleted successfully."
        except Exception:
            raise

    def get_project_statistics(self, project_code):
        """Get statistics for a specific project"""
        try:
            project = Project.objects.filter(project_code=project_code,project_type__company__in=self.user_companies).first()
            if not project:
                raise ValidationError("Permission Denied")
            
            works = project.works.all()
            total_works = works.count()
            
            status_breakdown = {}
            for status, _ in ProjectWorks.PROJECT_WORK_STATUS_CHOICES:
                count = works.filter(project_work_status=status).count()
                status_breakdown[status] = count
            
            # Calculate completion percentage
            completed_count = status_breakdown.get('completed', 0) + status_breakdown.get('closed', 0)
            completion_percentage = (completed_count / total_works * 100) if total_works > 0 else 0
            
            return {
                'project_code': project_code,
                'project_name': project.project_name,
                'total_works': total_works,
                'status_breakdown': status_breakdown,
                'completion_percentage': round(completion_percentage, 2),
                'project_value': str(project.project_value)
            }
        except Project.DoesNotExist:
            raise ValidationError(f"Project with code {project_code} not found.")
        except Exception:
            raise

    def get_project_history(self,pk):
        try:
            project=SystemManager.validate_user_access(Project,pk,self.user_companies,{"project_type__company__in":self.user_companies})
            
            history_queryset = CRUDLog.objects.for_object(project).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "project_code":str(project.project_code),
                    "project_type":str(project.project_type.type_name) if project.project_type else "",
                    "project_location":str(project.project_location.location_name) if project.project_location else "",
                    "project_name": str(project.project_name),
                    "project_manager":str(project.manager.employee_full_name) if project.manager else "",
                    "project_short_name":str(project.short_name) if project.short_name else "",
                    "project_value":str(project.project_value) if project.project_value else "",
                    "total_changes":0,
                    "message":"No history available for this project",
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
                    entry["summary"] = "Project created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Project deleted"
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
                "project_code":str(project.project_code),
                "project_type":str(project.project_type.type_name) if project.project_type else "",
                "project_location":str(project.project_location.location_name) if project.project_location else "",
                "project_name": str(project.project_name),
                "project_manager":str(project.manager.employee_full_name) if project.manager else "",
                "project_short_name":str(project.short_name) if project.short_name else "",
                "project_value":str(project.project_value) if project.project_value else "",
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Project")
            
            return response_data
        
        except Project.DoesNotExist:
            logger.warning(f"Project with ID {pk} does not exist.")
            raise ValidationError(f"Project with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Project history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Project history: {str(e)}", exc_info=True)
            raise