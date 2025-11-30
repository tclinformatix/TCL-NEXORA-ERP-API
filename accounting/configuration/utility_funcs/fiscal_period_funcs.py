from authentication.user_handler import UserHandler
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError,transaction
import logging
from ...models import FiscalPeriod,FiscalYear
from ...serializers import FiscalPeriodSerializer,FiscalYearSerializer
from audit.models import CRUDLog
from audit.mixins import AuditLogMixin
from audit.utils import _format_field_name,_format_change_display


logger = logging.getLogger(__name__)

class FiscalPeriodUtils:
    
    def __init__(self, request):
        self.request = request

    queryset = FiscalPeriod.objects.all()
    audit_logger = AuditLogMixin()

    def utility_informations(self):
        informations={}
        try:
            fiscal_years = FiscalYear.objects.all().select_related('company')
            informations['fiscal_years']= FiscalYearSerializer(fiscal_years,many=True).data
            return informations
        except Exception as e:
            logger.error(f"Unexpected Error Occured: {str(e)}",exc_info=True)

    def get_user_company(self):
        try:
            user = self.request.user

            if getattr(user, 'is_superuser', False):
                return None  # Superusers have access to all companies

            if UserHandler.is_HRM_USER(user):
                return UserHandler.get_HRM_user_company(user)[0]

            return None  # For other user types, no specific company
        except Exception as e:
            logger.error(f"Error getting user company: {str(e)}", exc_info=True)
            raise

    def get_all_fiscal_periods(self):
        try:
            user_companies = self.get_user_company()[1]
            if user_companies:
                queryset = self.queryset.filter(fiscal_year__company__in=user_companies)
            
            company_id = self.request.query_params.get('company_id',None)
            if company_id:
                queryset = self.queryset.filter(fiscal_year__company__reference_id=company_id)

            serializer = FiscalPeriodSerializer(queryset, many=True)
            return serializer.data
        except DatabaseError as e:
            logger.error(f"Database error fetching fiscal periods: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching fiscal periods: {str(e)}", exc_info=True)
            raise

    def create_fiscal_period(self):
        try:
            serializer = FiscalPeriodSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance=serializer.save()
            logger.info(f"Fiscal Period created with ID: {instance.id}")
            
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance,
            )
            return serializer.data
        except ValidationError as e:
            logger.warning(f"Validation error creating fiscal period: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error creating fiscal period: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error creating fiscal period: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error creating fiscal period: {str(e)}", exc_info=True)
            raise

    def update_fiscal_period(self, pk):
        try:
            instance = self.queryset.get(pk=pk)
            old_data=FiscalPeriodSerializer(instance).data
            
            serializer = FiscalPeriodSerializer(instance, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated_instance = serializer.save()
            new_data=FiscalPeriodSerializer(updated_instance).data
            
            logger.info(f"Fiscal Period updated with ID: {updated_instance.id}")
            
            changes=self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes,
            )
            return serializer.data
        except FiscalPeriod.DoesNotExist:
            logger.warning(f"Fiscal Period with ID {pk} does not exist.")
            raise ValidationError(f"Fiscal Period with ID {pk} does not exist.")
        except ValidationError as e:
            logger.warning(f"Validation error updating fiscal period: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error updating fiscal period: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error updating fiscal period: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error updating fiscal period: {str(e)}", exc_info=True)
            raise

    def delete_fiscal_period(self,pk):
        with transaction.atomic():
            try:
                instance = self.queryset.get(pk=pk)
                self.audit_logger.log_action(
                    request=self.request,
                    action='DELETE',
                    instance=instance,
                    changes=FiscalPeriodSerializer(instance).data,
                )
                instance.delete()
                logger.info(f"Fiscal Period deleted with ID: {pk}")
            except FiscalPeriod.DoesNotExist:
                logger.warning(f"Fiscal Period with ID {pk} does not exist.")
                raise ValidationError(f"Fiscal Period with ID {pk} does not exist.")
            except DatabaseError as e:
                logger.error(f"Database error deleting fiscal period: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting fiscal period: {str(e)}", exc_info=True)
                raise

    def get_fiscal_period_history(self,pk):
        try:
            fiscal_period=FiscalPeriod.objects.select_related('fiscal_year').get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(fiscal_period).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(fiscal_period.pk),
                    "fiscal_year_start_date":fiscal_period.fiscal_year.start_date,
                    "fiscal_year_end_date":fiscal_period.fiscal_year.end_date,
                    "name":fiscal_period.name,
                    "start_date":fiscal_period.start_date,
                    "end_date":fiscal_period.end_date,
                    "status":fiscal_period.status,
                    "total_changes":0,
                    "message":"No history available for this fiscal period",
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
                    "description": log_entry.operation or f"{log_entry.get_action_display()} fiscal period ({fiscal_period.start_date} - {fiscal_period.end_date}) for the fiscal year ({fiscal_period.fiscal_year.start_date} - {fiscal_period.fiscal_year.end_date})",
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
                    entry["summary"] = "Fiscal Period created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Fiscal Period deleted"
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
                "fiscal_period_id": str(fiscal_period.pk),
                "fiscal_period_start_date": fiscal_period.start_date,
                "fiscal_period_end_date": fiscal_period.end_date,
                "fiscal_year_start_date":fiscal_period.fiscal_year.start_date,
                "fiscal_year_end_date":fiscal_period.fiscal_year.end_date,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = creation_log.timestamp.isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = last_modification.timestamp.isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Fiscal Year ({fiscal_period.start_date} - {fiscal_period.end_date}) for the fiscal year ({fiscal_period.fiscal_year.start_date} - {fiscal_period.fiscal_year.end_date})")
            
            return response_data
        
        except FiscalYear.DoesNotExist:
            logger.warning(f"Fiscal Period with ID {pk} does not exist.")
            raise ValidationError(f"Fiscal Period with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching fiscal period history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching fiscal period history: {str(e)}", exc_info=True)
            raise