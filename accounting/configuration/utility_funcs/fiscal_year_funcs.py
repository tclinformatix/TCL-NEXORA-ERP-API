from authentication.user_handler import UserHandler
from rest_framework.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError,transaction
import logging


from ...models import FiscalYear
from ...serializers import FiscalYearSerializer
from audit.models import CRUDLog
from audit.mixins import AuditLogMixin
from snapshot.serializers import CompanyModelSnapshotSerializer
from snapshot.models import CompanyModelSnapShot
from audit.utils import _format_field_name,_format_change_display
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination

logger = logging.getLogger(__name__)

class FiscalYearUtils:
    
    def __init__(self, request):
        self.request = request
        self.user_access_service_utils = UserAccessServiceUtils(request)

    def _require_company_access(self, company_id):
        """Only a company the user may see: company_id comes straight from the query string."""
        allowed = {str(c.id) for c in (self.user_access_service_utils.get_user_company()[1] or [])}
        if str(company_id) not in allowed:
            raise PermissionDenied("You do not have access to this company.")

    queryset = FiscalYear.objects.all().select_related('company')
    audit_logger = AuditLogMixin()

    def utility_informations(self):
        informations={}
        try:
            companies=self.user_access_service_utils.get_user_company()[1]
            informations['companies']=CompanyModelSnapshotSerializer(companies,many=True).data
            return informations
        except Exception as e:
            logger.error(f"Unexpected Error Occured: {str(e)}",exc_info=True)

    def get_all_fiscal_years(self,company_id):
        try:
            self._require_company_access(company_id)
            queryset = self.queryset.filter(company__id=company_id)
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer=FiscalYearSerializer(page,many=True,context={'request':self.request})
            data = paginator.get_paginated_response(serializer.data)
            return data
        except DatabaseError as e:
            logger.error(f"Database error fetching fiscal years: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching fiscal years: {str(e)}", exc_info=True)
            raise

    def create_fiscal_year(self):
        try:
            serializer = FiscalYearSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance=serializer.save()
            logger.info(f"Fiscal Year created with ID: {instance.id}")
            
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance,
            )
            return serializer.data
        except ValidationError as e:
            logger.warning(f"Validation error creating fiscal year: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error creating fiscal year: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error creating fiscal year: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error creating fiscal year: {str(e)}", exc_info=True)
            raise

    def update_fiscal_year(self, pk):
        try:
            instance = self.queryset.get(pk=pk)
            old_data=FiscalYearSerializer(instance).data
            
            serializer = FiscalYearSerializer(instance, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated_instance = serializer.save()
            new_data=FiscalYearSerializer(updated_instance).data
            
            logger.info(f"Fiscal Year updated with ID: {updated_instance.id}")
            
            changes=self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes,
            )
            return serializer.data
        except FiscalYear.DoesNotExist:
            logger.warning(f"Fiscal Year with ID {pk} does not exist.")
            raise ValidationError(f"Fiscal Year with ID {pk} does not exist.")
        except ValidationError as e:
            logger.warning(f"Validation error updating fiscal year: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error updating fiscal year: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error updating fiscal year: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error updating fiscal year: {str(e)}", exc_info=True)
            raise

    def delete_fiscal_year(self,pk):
        with transaction.atomic():
            try:
                instance = self.queryset.get(pk=pk)
                self.audit_logger.log_action(
                    request=self.request,
                    action='DELETE',
                    instance=instance,
                    changes=FiscalYearSerializer(instance).data,
                )
                instance.delete()
                logger.info(f"Fiscal Year deleted with ID: {pk}")
            except FiscalYear.DoesNotExist:
                logger.warning(f"Fiscal Year with ID {pk} does not exist.")
                raise ValidationError(f"Fiscal Year with ID {pk} does not exist.")
            except DatabaseError as e:
                logger.error(f"Database error deleting fiscal year: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting fiscal year: {str(e)}", exc_info=True)
                raise

    def get_fiscal_year_history(self,pk):
        try:
            fiscal_year=FiscalYear.objects.get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(fiscal_year).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(fiscal_year.pk),
                    "start_date":fiscal_year.start_date,
                    "end_date":fiscal_year.end_date,
                    "total_changes":0,
                    "message":"No history available for this fiscal year",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":log_entry.timestamp.isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()} fiscal year ({fiscal_year.start_date} - {fiscal_year.end_date})",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        old_value=change_data.get('old','N/A')
                        new_value=change_data.get('new','N/A')
                        
                        # Create human-readable field display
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
                    entry["summary"] = "Fiscal Year created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Fiscal Year deleted"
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
                "fiscal_year_id": str(fiscal_year.pk),
                "fiscal_year_start_date": fiscal_year.start_date,
                "fiscal_year_end_date": fiscal_year.end_date,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = creation_log.timestamp.isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = last_modification.timestamp.isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Fiscal Year ({fiscal_year.start_date} - {fiscal_year.end_date})")
            
            return response_data
        
        except FiscalYear.DoesNotExist:
            logger.warning(f"Fiscal Year with ID {pk} does not exist.")
            raise ValidationError(f"Fiscal Year with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching fiscal year history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching fiscal year history: {str(e)}", exc_info=True)
            raise
