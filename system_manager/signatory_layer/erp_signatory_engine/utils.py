from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from snapshot.models import CompanyModelSnapShot,LocationModelSnapshot
from snapshot.serializers import CompanyModelSnapshotSerializer
from ...serializers.signatory_layer.erp_signatory_engine_serializer import *
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from ..models import ERPSignatoryEngine
from django.contrib.contenttypes.models import ContentType
from django.utils.timezone import localtime
from system_manager.utils.system_manager_utils import SystemManager
from django.db.models import Q
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination
import logging
logger = logging.getLogger(__name__)

MODEL_NAME = 'ERP Signatory Engine'

class ERPSignatoryEngineUtils:
    """Utils for ERP Signatory Enginer"""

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


    def _get_user_data(self):
        """Get the user's company from request"""
        try:
            informations = {}
            user_data = self.user_handler.prepare_user_data(user=self.request.user)
            company = user_data.get('user_company')
            location = user_data.get('user_location')
            if not company:
                raise ValidationError("User company not found.")
            informations['company'] = company
            informations['location'] = location
            return informations
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def utils(self):
        try:
            information = {}

            contents = []
            for content in ContentType.objects.all():
                model_class = content.model_class()

                contents.append({
                    'id': content.id,
                    'model_name': content.model,  # lowercase name
                    'display_name': (
                        model_class._meta.verbose_name.title()
                        if model_class else content.model.replace('_', ' ').title()
                    )
                })

            all_companies = self.user_access_service_utils.get_user_company()[1]
            companies = CompanyModelSnapshotSerializer(
                all_companies,
                many=True
            ).data

            information['contents'] = contents
            information['companies'] = companies

            return information

        except Exception as e:
            logger.error(
                f"Error getting Utility Informations from ERP Signatory Engine Utils: {str(e)}",
                exc_info=True
            )
            raise
    
    def fetch_erp_signatory_engine(self, filters=None):
        """Fetch all erp signatory engine with filtering """
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")

            location_id = self.request.query_params.get('location_id',None)
            
            user_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_companies,company_id)
            
            queryset = ERPSignatoryEngine.objects.select_related('company','location').filter(
                company__id=company_id
            )
            if location_id:
                user_locations = self.user_access_service_utils.get_user_location()[1]
                SystemManager._check_user_company_permission(user_locations,location_id)
                queryset = queryset.filter(location__id=location_id)
            
            # Apply filters if provided
            if filters:
                if filters.get('task_content_type'):
                    queryset = queryset.filter(Q(task_content_type__id=filters.get('task_content_type')))
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(
                        Q(name__icontains=search_term) 
                    )
            
            queryset = queryset.order_by('-created_at')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = ERPSignatoryEngineListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    def get_erp_signatory_engine_detail(self, pk):
        """Get detailed information about an erp signatory engine"""
        try:
            erp_signatory_engine = ERPSignatoryEngine.objects.select_related(
                'company','location'
            ).get(pk=pk)
            
            serializer = ERPSignatoryEngineDetailsSerializer(erp_signatory_engine)
            return serializer.data
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError(f"ERP Signatory Enginer with key: {pk} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_erp_signatory_engine(self, payload):
        """Create a new erp signatory enginer"""
        try:
            serializer = ERPSignatoryEngineCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return ERPSignatoryEngineDetailsSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_erp_signatory_engine(self, erp_signatory_engine, payload):
        """Update an existing erp signatory engine"""
        try:
            previous_data = ERPSignatoryEngineDetailsSerializer(erp_signatory_engine).data
            
            serializer = ERPSignatoryEngineUpdateSerializer(erp_signatory_engine, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = ERPSignatoryEngineDetailsSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "ERP signatory engine updated successfully.", ERPSignatoryEngineDetailsSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_erp_signatory_engine(self, erp_signatory_engine):
        """Delete a erp signatory engine"""
        try:
            
            engine_count = erp_signatory_engine.layers.count()
            if engine_count > 0:
                return False, f"Cannot delete erp signatory engine. {engine_count} signatory(s) are associated with this engine."
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=erp_signatory_engine
            )
            
            erp_signatory_engine.delete()
            return True, "ERP signatory Engine deleted successfully."
        except Exception:
            raise

    def get_erp_signatory_engine_history(self,pk):
        try:
            erp_signatory_engine=ERPSignatoryEngine.objects.get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(erp_signatory_engine).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "pk":erp_signatory_engine.pk,
                    "company_name":erp_signatory_engine.company.company_name,
                    "location_name":erp_signatory_engine.location.location_name if erp_signatory_engine.location else "",
                    "name":erp_signatory_engine.name,
                    "description":erp_signatory_engine.description,
                    "total_changes":0,
                    "message":f"No history available for this {MODEL_NAME}",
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
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "pk":erp_signatory_engine.pk,
                "company_name":erp_signatory_engine.company.company_name,
                "location_name":erp_signatory_engine.location.location_name if erp_signatory_engine.location else "",
                "name":erp_signatory_engine.name,
                "description":erp_signatory_engine.description,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for {MODEL_NAME}")
            
            return response_data
        
        except ERPSignatoryEngine.DoesNotExist:
            logger.warning(f"{MODEL_NAME} with ID {pk} does not exist.")
            raise ValidationError(f"{MODEL_NAME} with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching {MODEL_NAME} history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching {MODEL_NAME} history: {str(e)}", exc_info=True)
            raise