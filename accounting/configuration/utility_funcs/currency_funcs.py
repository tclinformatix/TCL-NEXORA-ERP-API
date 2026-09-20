from authentication.user_handler import UserHandler
from rest_framework.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError,transaction
import logging


from ...models import Currency
from ...serializers import CurrencySerializer
from audit.models import CRUDLog
from audit.mixins import AuditLogMixin
from snapshot.serializers import CompanyModelSnapshotSerializer
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination

logger = logging.getLogger(__name__)

class CurrencyUtils:
    def __init__(self, request):
        self.request = request
        self.user_access_service_utils = UserAccessServiceUtils(request)

    def _require_company_access(self, company_id):
        """Only a company the user may see: company_id comes straight from the query string."""
        allowed = {str(c.id) for c in (self.user_access_service_utils.get_user_company()[1] or [])}
        if str(company_id) not in allowed:
            raise PermissionDenied("You do not have access to this company.")

    queryset = Currency.objects.all().select_related('company')
    audit_logger = AuditLogMixin()
    
    def utility_informations(self):
        informations={}
        try:
            companies= self.user_access_service_utils.get_user_company()[1]
            informations['companies']=CompanyModelSnapshotSerializer(companies,many=True).data
            return informations
        except Exception as e:
            logger.error(f"Unexpected Error Occured: {str(e)}",exc_info=True)


    def get_all_currencies(self):
        try:
            company_id = self.request.query_params.get('company_id',None)
            if not company_id:
                raise ValidationError("Company ID is required")
            self._require_company_access(company_id)
            queryset = self.queryset.filter(company__id = company_id)

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer=CurrencySerializer(page,many=True,context={'request':self.request})
            data = paginator.get_paginated_response(serializer.data)
            return data
        except DatabaseError as e:
            logger.error(f"Database error fetching currencies: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching currencies: {str(e)}", exc_info=True)
            raise

    def create_currency(self, request):
        try:
            serializer = CurrencySerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            instance=serializer.save()
            logger.info(f"Currency created with ID: {instance.id}")
            
            self.audit_logger.log_action(
                request=request,
                action='CREATE',
                instance=instance,
            )
            return serializer.data
        except ValidationError as e:
            logger.warning(f"Validation error creating currency: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error creating currency: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error creating currency: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error creating currency: {str(e)}", exc_info=True)
            raise
    
    def update_currency(self, request, pk):
        try:
            instance = self.queryset.get(pk=pk)
            old_data=CurrencySerializer(instance).data
            
            serializer = CurrencySerializer(instance, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated_instance = serializer.save()
            new_data=CurrencySerializer(updated_instance).data
            
            logger.info(f"Currency updated with ID: {updated_instance.id}")
            
            changes=self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            
            self.audit_logger.log_action(
                request=request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes,
            )
            return serializer.data
        except Currency.DoesNotExist:
            logger.warning(f"Currency with ID {pk} does not exist.")
            raise ValidationError(f"Currency with ID {pk} does not exist.")
        except ValidationError as e:
            logger.warning(f"Validation error updating currency: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error updating currency: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error updating currency: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error updating currency: {str(e)}", exc_info=True)
            raise
    
    def delete_currency(self, request, pk):
        with transaction.atomic():
            try:
                instance = self.queryset.get(pk=pk)
                self.audit_logger.log_action(
                    request=request,
                    action='DELETE',
                    instance=instance,
                    changes=CurrencySerializer(instance).data,
                )
                instance.delete()
                logger.info(f"Currency deleted with ID: {pk}")
            except Currency.DoesNotExist:
                logger.warning(f"Currency with ID {pk} does not exist.")
                raise ValidationError(f"Currency with ID {pk} does not exist.")
            except DatabaseError as e:
                logger.error(f"Database error deleting currency: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting currency: {str(e)}", exc_info=True)
                raise
    
    def get_currency_history(self,request,pk):
        try:
            currency=Currency.objects.get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(currency).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(currency.pk),
                    "code":currency.code,
                    "name":currency.name,
                    "total_changes":0,
                    "message":"No history available for this currency",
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
                    "description": log_entry.operation or f"{log_entry.get_action_display()} currency {currency.code}",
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
                    entry["summary"] = "Currency created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Currency deleted"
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
                "currency_id": str(currency.pk),
                "currency_code": currency.code,
                "currency_name": currency.name,
                "currency_symbol": currency.symbol,
                "currency_precision": currency.precision,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Currency {currency.code}")
            
            return response_data
        
        except Currency.DoesNotExist:
            logger.warning(f"Currency with ID {pk} does not exist.")
            raise ValidationError(f"Currency with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching currency history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching currency history: {str(e)}", exc_info=True)
            raise

def _format_field_name(field_name):
    """
    Convert field name to human-readable format
    
    Examples:
        'currency_code' -> 'Currency Code'
        'is_active' -> 'Is Active'
        'precision' -> 'Precision'
    """
    return field_name.replace('_', ' ').title()


def _format_change_display(field_name, old_value, new_value):
    """
    Create human-readable change description
    
    Examples:
        field='precision', old=2, new=3 -> "Changed precision from 2 to 3"
        field='is_active', old=True, new=False -> "Changed is active from True to False"
    """
    readable_field = _format_field_name(field_name)
    
    # Handle special cases
    if old_value == 'N/A':
        return f"Set {readable_field} to {new_value}"
    elif new_value == 'N/A':
        return f"Removed {readable_field} (was {old_value})"
    elif str(old_value) == str(new_value):
        return f"No change to {readable_field}"
    else:
        return f"Changed {readable_field} from {old_value} to {new_value}"