from django.db import DatabaseError, IntegrityError,transaction
import logging

from django.forms import ValidationError

from accounting.models import FxRate
from audit.mixins import AuditLogMixin
from ...serializers import FxRateSerializer
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from rest_framework.exceptions import ValidationError
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination

logger=logging.getLogger(__name__)
class FxRateUtils:
    def __init__(self,request):
        self.request=request
        self.user_access_service_utils = UserAccessServiceUtils(request)

    queryset=FxRate.objects.all().select_related('company')
    audit_logger=AuditLogMixin()
    
    def create_fxrate(self):
        try:
            data=self.request.data
            serializer=FxRateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance=serializer.save()
            logger.info(f"FxRate created with ID {instance.id}")
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            return serializer.data
        except ValidationError as e:
            logger.warning(f"Validation error creating FxRate: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error creating FxRate: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error creating FxRate: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error creating FxRate: {str(e)}", exc_info=True)
            raise
    
    def update_fx_rate(self,pk):
        try:
            instance=self.queryset.get(pk=pk)
            old_data=FxRateSerializer(instance).data
            
            serializer=FxRateSerializer(instance,data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            updated_instance=serializer.save()
            new_data=FxRateSerializer(updated_instance).data
            
            logger.info(f"FxRate updated with ID: {updated_instance.id}")
            
            changes=self.audit_logger._get_changes(old_data=old_data,new_data=new_data)
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes
            )
            return serializer.data
        except FxRate.DoesNotExist:
            logger.warning(f"FxRate with ID {pk} does not exist.")
            raise ValidationError(f"FxRate with ID {pk} does not exist.")
        except ValidationError as e:
            logger.warning(f"Validation error updating FxRate: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error updating FxRate: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error updating FxRate: {str(e)}", exc_info=True)
            raise    
        except Exception as e:
            logger.error(f"Unexpected error updating FxRate: {str(e)}", exc_info=True)
            raise
    
    def delete_fxRate(self, request, pk):
        with transaction.atomic():
            try:
                instance = self.queryset.get(pk=pk)
                self.audit_logger.log_action(
                    request=request,
                    action='DELETE',
                    instance=instance,
                    changes=FxRateSerializer(instance).data,
                )
                instance.delete()
                logger.info(f"FxRate deleted with ID: {pk}")
            except FxRate.DoesNotExist:
                logger.warning(f"FxRate with ID {pk} does not exist.")
                raise ValidationError(f"FxRate with ID {pk} does not exist.")
            except DatabaseError as e:
                logger.error(f"Database error deleting FxRate: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting FxRate: {str(e)}", exc_info=True)
                raise
    
    def get_fxRates(self):
        try:            
            company_id = self.request.query_params.get('company_id',None)
            if not company_id:
                raise ValidationError("Company ID is required")

            queryset = self.queryset.filter(company__id=company_id)

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer=FxRateSerializer(page,many=True,context={'request':self.request})
            data = paginator.get_paginated_response(serializer.data)
            return data
        except DatabaseError as e:
            logger.error(f"Database error fetching FxRates: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching FxRates: {str(e)}", exc_info=True)
            raise
    
    def get_particular_fxRates(self,obj):
        try:
            instance_data=FxRateSerializer(obj).data
            return instance_data
        except Exception as e:
            logger.error(f"Error fetching FxRate {obj}",exc_info=True)
            
    def get_fx_rate_history(self,pk):
        try:
            fx_rate=FxRate.objects.select_related('company','from_currency','to_currency').get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(fx_rate).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(fx_rate.pk),
                    "company_id":fx_rate.company.pk,
                    "company_name":fx_rate.company.company_name,
                    "from_currency":fx_rate.from_currency.name,
                    "to_currency":fx_rate.to_currency.name,
                    "rate":fx_rate.rate,
                    "total_changes":0,
                    "message":"No history available for this Fx Rate",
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
                    "description": log_entry.operation or f"{log_entry.get_action_display()} Fx Rate for the company- {fx_rate.company.company_name}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():

                        if isinstance(change_data, dict):
                            old_value = change_data.get('old', 'N/A')
                            new_value = change_data.get('new', 'N/A')
                        else:
                            old_value = 'N/A'
                            new_value = change_data
                        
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
                    entry["summary"] = "Fx Rate created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Fx Rate deleted"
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
                "id":str(fx_rate.pk),
                "company_id":fx_rate.company.pk,
                "company_name":fx_rate.company.company_name,
                "from_currency":fx_rate.from_currency.name,
                "to_currency":fx_rate.to_currency.name,
                "rate":fx_rate.rate,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Fx Rate for the company - {fx_rate.company.company_name}")
            
            return response_data
        
        except FxRate.DoesNotExist:
            logger.warning(f"Fx Rate with ID {pk} does not exist.")
            raise ValidationError(f"Fx Rate with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching fx rate history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching fx rate history: {str(e)}", exc_info=True)
            raise
    