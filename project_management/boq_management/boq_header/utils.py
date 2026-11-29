from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from snapshot.models import CompanyModelSnapShot
from ..serializers.boq_header_serializer import *
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from django.utils.timezone import localtime
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ...serializers.project_serializers import ProjectListSerializer
from ...serializers.project_work_serializers import ProjectWorksListSerializer

import logging
logger = logging.getLogger(__name__)

class BOQHeaderUtils:
    """Utils for BOQ Header operations"""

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

    def utility_informations(self):
        """
        MetadataBuilder contract: ``?static=true`` -> ``companies`` and
        ``boq_header_statuses``; ``?projects=true`` (``company_id``) and
        ``?project_works=true`` (``project_code``) -> paged blocks.
        """
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
            builder.add_value('boq_header_statuses', [value for value, _ in BOQHeader.BOQHeader_STATUS_CHOICES])
        if builder.wants('projects'):
            builder.add_page('projects',
                             Project.objects.filter(project_type__company__id=builder.require_company(),
                                                    project_location__in=self.user_locations).order_by('project_name'),
                             lambda objs: ProjectListSerializer(objs, many=True).data,
                             ['project_code', 'project_name'])
        if builder.wants('project_works'):
            builder.add_page('project_works',
                             ProjectWorks.objects.filter(project__project_code=builder.require_project(),
                                                         project__project_location__in=self.user_locations)
                             .order_by('project_work_name'),
                             lambda objs: ProjectWorksListSerializer(objs, many=True).data,
                             ['project_work_id', 'project_work_name'])
        return builder.build()

    def fetch_boq_headers(self, project_code=None, filters=None):
        """Fetch boq headers with optional filters"""
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")

            SystemManager._check_user_company_permission(self.user_companies,company_id)
            
            queryset = BOQHeader.objects.select_related(
                'project', 'project__project_type',
                'project_work'
            ).filter(project__project_type__company__id=company_id,
                     project__project_location__in=self.user_locations)
            
            # Filter by project code if specified
            if project_code:
                queryset = queryset.filter(project__project_code=project_code)

            # Apply additional filters
            if filters:
                if filters.get('status'):
                    queryset = queryset.filter(status=filters['status'])
                if filters.get('search'):
                    search_term = filters['search']
                    # Code as well as title. A BOQ's code is the thing people
                    # actually have in front of them — it is what the detail
                    # page shows, what the bulk error report names, and what
                    # every other service refers to it by — and a search that
                    # silently matched none of them made "find BOQH-2609-0004"
                    # look like the BOQ did not exist.
                    queryset = queryset.filter(
                        Q(title__icontains=search_term)
                        | Q(code__icontains=search_term)
                    )
                if filters.get('project_work_id'):
                    queryset = queryset.filter(project_work__project_work_id=filters['project_work_id'])

            queryset = queryset.order_by('-created_at','code')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = BOQHeaderListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        
        except Exception:
            raise

    def get_boq_header_detail(self, pk):
        """Get detailed information about a boq header"""
        try:
            boq_header = SystemManager.validate_user_access(BOQHeader,pk,self.user_companies,{"project__project_type__company__in":self.user_companies})
            serializer = BOQHeaderDetailSerializer(boq_header)
            return serializer.data
        except BOQHeader.DoesNotExist:
            raise ValidationError(f"BOQ Header with ID {pk} not found.")
        except Exception:
            raise
    
    @transaction.atomic
    def preview_boq_header_code(self, payload):
        """Preview the boq header code before creation"""
        try:
            serializer = BOQHeaderCodePreviewSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            preview_code = serializer.get_preview_code()
            return {"boq_header_code_preview":preview_code}
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def create_boq_header(self, payload):
        """Create a new boq header"""
        try:
            if not self.user_company:
                raise ValidationError("Permission Denied: No Company Found")
            SystemManager._check_user_company_permission(self.user_companies,self.user_company.pk)
            serializer = BOQHeaderCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return BOQHeaderDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_boq_heder(self, boq_header, payload):
        """Update an existing boq header"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_header.project.project_type.company.pk)
            previous_data = BOQHeaderDetailSerializer(boq_header).data
            
            serializer = BOQHeaderUpdateSerializer(boq_header, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = BOQHeaderDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "BOQ Header updated successfully.", BOQHeaderDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_boq_header(self, boq_header):
        """Delete a boq header"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_header.project.project_type.company.pk)
            # Check if there are boq line items under this boq header
            boq_header_lineitems_count = boq_header.boq_header_lineitems.count()
            if boq_header_lineitems_count > 0:
                return False, f"Cannot delete BOQ Header. {boq_header_lineitems_count} boq header lineitem(s) are under this boq header."
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=boq_header
            )
            
            boq_header.delete()
            return True, "BOQ Header deleted successfully."
        except Exception:
            raise

    @transaction.atomic
    def change_boq_header_status(self, boq_header: BOQHeader, new_status):
        """Change the status of a BOQ Header"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_header.project.project_type.company.pk)
            if new_status not in dict(BOQHeader.BOQHeader_STATUS_CHOICES):
                return False, f"Invalid status: {new_status}"
            
            previous_data = BOQHeaderDetailSerializer(boq_header).data
            old_status = boq_header.status
            
            boq_header.status = new_status
            boq_header.save()
            
            # Log audit action
            changed_data = BOQHeaderDetailSerializer(boq_header).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=boq_header,
                changes=changes,
                operation=f"Status change from {old_status} to {new_status}"
            )
            
            return True, f"BOQ Header status changed from {old_status} to {new_status}."
        except Exception:
            raise

    def get_boq_header_history(self,pk):
        try:
            boq_header=SystemManager.validate_user_access(BOQHeader,pk,self.user_companies,{"project__project_type__company__in":self.user_companies})
            
            history_queryset = CRUDLog.objects.for_object(boq_header).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "code":str(boq_header.code),
                    "boq_header_status":boq_header.status,
                    "project_name":boq_header.project.project_name,
                    "project_code":boq_header.project.project_code,
                    "project_work_name":boq_header.project_work.project_work_name,
                    "project_work_status":boq_header.project_work.project_work_status,
                    "title":boq_header.title,
                    "total_changes":0,
                    "message":"No history available for this boq header",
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
                    entry["summary"] = "BOQ Header created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "BOQ Header deleted"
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
                "code":str(boq_header.code),
                "boq_header_status":boq_header.status,
                "project_name":boq_header.project.project_name,
                "project_code":boq_header.project.project_code,
                "project_work_name":boq_header.project_work.project_work_name,
                "project_work_status":boq_header.project_work.project_work_status,
                "title":boq_header.title,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for BOQ Header")
            
            return response_data
        
        except BOQHeader.DoesNotExist:
            logger.warning(f"BOQ Header with ID {pk} does not exist.")
            raise ValidationError(f"BOQ Header with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching BOQ Header history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching BOQ Header history: {str(e)}", exc_info=True)
            raise