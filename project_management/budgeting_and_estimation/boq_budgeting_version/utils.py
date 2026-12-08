from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from snapshot.models import CompanyModelSnapShot
from ..serializers.boq_budgeting_version_serializer import *
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from django.utils.timezone import localtime
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
import logging
logger = logging.getLogger(__name__)


class BOQBudgetVersionUtils:
    """Utils for BOQ Budget Version operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_user_company(self):
        """Get the user's company from request"""
        try:
            company = self.user_access_service_utils.get_user_company()[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise
    
    def fetch_boq_budget_version(self, budget_header = None, filters=None):
        """Fetch boq budget versions with optional filters"""
        try:
            queryset = BOQBudgetVersion.objects.select_related('budget_header','created_by').all().order_by('-pk')
            companies = self.user_access_service_utils.get_user_company()[1]
            queryset = queryset.filter(budget_header__boq_header_line__boq_header__project__project_type__company__in=companies)
            if budget_header:
                queryset = queryset.filter(budget_header=budget_header)
                 
            # Apply additional filters
            if filters:
                if filters.get('version'):
                    queryset = queryset.filter(version_no=filters['version'])
            
            queryset = queryset.order_by('created_at')
            serializer = BOQBudgetVersionListSerializer(queryset, many=True)
            return serializer.data
        except Exception:
            raise

    def get_boq_budget_version_detail(self, pk):
        """Get detailed information about a boq budget version"""
        try:
            boq_budget_version = BOQBudgetVersion.objects.select_related(
                'budget_header'
            ).get(pk=pk)
            
            serializer = BOQBudgetVersionDetailSerializer(boq_budget_version)
            return serializer.data
        except BOQBudgetVersion.DoesNotExist:
            raise ValidationError(f"BOQ Budget Version with ID {pk} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_boq_budget_version(self, payload):
        """Create a new boq budget version"""
        try:
            serializer = BOQBudgetVersionCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return BOQBudgetVersionDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_boq_budget_version(self, boq_budget_version,payload):
        """Update an existing boq budgeting header"""
        try:
            previous_data = BOQBudgetVersionDetailSerializer(boq_budget_version).data
            
            serializer = BOQBudgetVersionUpdateSerializer(boq_budget_version, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = BOQBudgetVersionDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "BOQ Budget Version updated successfully.", BOQBudgetVersionDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_boq_budget_version(self, boq_budget_version: BOQBudgetVersion):
        """Delete a boq budget version"""
        try:
            
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=boq_budget_version
            )
            boq_budget_version.delete()
            return True, "BOQ Budget Version deleted successfully."
        except Exception:
            raise


    def get_boq_budget_version_history(self,pk):
        try:
            boq_budget_version=BOQBudgetVersion.objects.select_related('budget_header','created_by').get(pk=pk)
            history_queryset = CRUDLog.objects.for_object(boq_budget_version).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":boq_budget_version.pk,
                    "boq_budgeting_header_title":boq_budget_version.budget_header.title,
                    "version_number":boq_budget_version.version_no,
                    "created_by":boq_budget_version.created_by.employee_full_name,
                    "total_changes":0,
                    "message":"No history available for this boq budgeting header",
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
                    entry["summary"] = "BOQ Budget Version created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "BOQ Budget Version deleted"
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
                "id":boq_budget_version.pk,
                "boq_budgeting_header_title":boq_budget_version.budget_header.title,
                "version_number":boq_budget_version.version_no,
                "created_by":boq_budget_version.created_by.employee_full_name,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for BOQ Budget Version")
            
            return response_data
        
        except BOQBudgetVersion.DoesNotExist:
            logger.warning(f"BOQ Budget Version with ID {pk} does not exist.")
            raise ValidationError(f"BOQ Budget Version with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching BOQ Budget Version history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching BOQ Budget Version history: {str(e)}", exc_info=True)
            raise