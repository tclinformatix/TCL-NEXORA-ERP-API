import logging
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from audit.mixins import AuditLogMixin
from ...models import (
    AssetReturnRequest,
    AssetAssignment,
    ReturnStatus
)
from ...serializers.asset_return_request_serializer import (AssetReturnRequestListSerializer,AssetReturnRequestDetailsSerializer,
                                                           AssetReturnRequestCreateSerializer,AssetReturnRequestUpdateSerializer)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from django.utils.dateparse import parse_date
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError 

logger = logging.getLogger(__name__)


class AssetReturnRequestUtils:

    def __init__(self, request):
        self.request      = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def fetch_list(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            
            assignment_id = self.request.query_params.get('assignment_id')
            category_id = self.request.query_params.get('category_id')
            sub_category_id = self.request.query_params.get('sub_category_id')
            status_ = self.request.query_params.get('status')
            search = self.request.query_params.get('search')
            
            SystemManager._check_user_company_permission(self.user_companies,company_id)

            qs = AssetReturnRequest.objects.filter(assignment__asset__company__id=company_id).order_by('-created_at')

            if assignment_id:
                qs = qs.filter(assignment__id=assignment_id)
            if category_id:
                qs = qs.filter(assignment__asset__category__id=category_id)
            if sub_category_id:
                qs = qs.filter(assignment__asset__sub_category__id=sub_category_id)
            if status_:
                qs = qs.filter(status=status_)
            if search:
                qs = qs.filter(
                    Q(assignment__asset__name__icontains=search)|
                    Q(assignment__asset__code__icontains=search)|
                    Q(assignment__asset__category__name__icontains=search)|
                    Q(assignment__asset__sub_category__icontains=search)|
                    Q(status__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = AssetReturnRequestListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data

        except Exception:
            raise

    def create_request(self):
        try:
            data = self.request.data.copy()

            assignment_id = data['assignment']
            assignment = AssetAssignment.objects.select_related('asset__company').get(id=assignment_id)
            SystemManager._check_user_company_permission(self.user_companies,assignment.asset.company.pk)

            serializer = AssetReturnRequestCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(f"AssetReturnRequest with pk'{instance.pk}' created for company {assignment.asset.company.pk}")
            return AssetReturnRequestDetailsSerializer(instance).data
        
        except Exception:
            raise

    def update_request(self,pk):
        try:
            try:
                instance = AssetReturnRequest.objects.select_related('assignment__asset__company').get(id=pk)
            except AssetReturnRequest.DoesNotExist:
                raise ValidationError(f"Asset Return Request with id {pk} not found.")
            
            data = self.request.data.copy()
            SystemManager._check_user_company_permission(self.user_companies,instance.assignment.asset.company.pk)
            
            old_data   = AssetReturnRequestDetailsSerializer(instance).data
            serializer = AssetReturnRequestUpdateSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetReturnRequestDetailsSerializer(updated).data
            )
            self.audit_logger.log_action(request=self.request, action="UPDATE", instance=updated, changes=changes)
            logger.info(f"AssetReturnRequest with pk: {pk} updated.")
            return AssetReturnRequestDetailsSerializer(updated).data
            
        except Exception:
            raise

    def delete_request(self,pk):
        try:
            try:
                instance = AssetReturnRequest.objects.select_related('assignment__asset__company').get(id=pk)
            except AssetReturnRequest.DoesNotExist:
                raise ValidationError(f"Asset Return Request with id {pk} not found.")
            
            SystemManager._check_user_company_permission(self.user_companies,instance.assignment.asset.company.pk)

            if instance.status not in [ReturnStatus.REQUESTED]:
                raise ValidationError(f"Request status cannot be delete now. Current status: {instance.get_status_display()}")
            
            instance.delete()
        except Exception:
            raise

    def get_asset_return_request_history(self,pk):
        try:
            asset_return_request = SystemManager.validate_user_access(AssetReturnRequest,pk,self.user_companies)
            history_queryset = CRUDLog.objects.for_object(asset_return_request).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_return_request_id":str(asset_return_request.pk),
                    "total_changes":0,
                    "message":"No history available for this asset return request",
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
                    entry["summary"] = "Asset Return Request created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Return Request deleted"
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
                "asset_return_request_id":asset_return_request.pk,
                "assignment_id":asset_return_request.assignment.pk,
                "reason":asset_return_request.reason,
                "condition":asset_return_request.condition,
                "status":asset_return_request.get_status_display(),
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Return Request")
            
            return response_data
        
        except AssetReturnRequest.DoesNotExist:
            logger.warning(f"Asset Return Request with ID {pk} does not exist.")
            raise ValidationError(f"Asset Return Request with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Return Request history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Return Request history: {str(e)}", exc_info=True)
            raise