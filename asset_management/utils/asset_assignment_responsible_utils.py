import logging
from django.core.exceptions import ValidationError
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from ..models import AssetAssignmentResponsible, AssetSubCategory, AssetCategory
from ..serializers.asset_assignment_responsible_serializer import (
    AssetAssignmentResponsibleListSerializer,
    AssetAssignmentResponsibleCreateSerializer,
    AssetAssignmentResponsibleDetailSerializer,
    AssetAssignmentResponsibleUpdateSerializer
)
from django.db import transaction
from django.db.models import Q
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError 
from snapshot.serializers import CompanyModelSnapshotListSerializer
from snapshot.models import EmployeeModelSnapshot,CompanyModelSnapShot
from snapshot.serializers import EmployeeModelSnapshotListSerializer

logger = logging.getLogger(__name__)
MODEL_NAME = 'Asset Assignment Responsible'

class AssetAssignmentResponsibleUtils:

    def __init__(self, request):
        self.request       = request
        self.audit_logger  = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_informations(self):
        try:
            informations = {}
            company_id = self.request.query_params.get("company_id")
            category_id = self.request.query_params.get("category_id")

            informations['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                informations['employees'] = self._get_employee_list(company_id)
                informations['categories'] = self._get_categories(company_id)
                if category_id:
                    informations['sub_categories'] = self._get_sub_categories(company_id,category_id)
            return informations
        except Exception:
            raise

    def _get_employee_list(self,company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            employees = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
            return EmployeeModelSnapshotListSerializer(employees,many=True).data
        except Exception:
            raise

    def _get_categories(self,company_id):
        try:
            data = []
            categories = AssetCategory.objects.filter(company__id=company_id).order_by('-created_at')
            for item in categories:
                data.append({
                    'pk':item.pk,
                    'name':item.name
                })
            return data
        except Exception:
            raise

    def _get_sub_categories(self,company_id,category_id):
        try:
            data = []
            sub_categories = AssetSubCategory.objects.filter(category__id=category_id,category__company__id=company_id)
            for item in sub_categories:
                data.append({
                    'pk':item.pk,
                    'name':item.name
                })
            return data
        except Exception:
            raise
    
    def fetch_asset_assignment_responsible_list(self):
        try:
            company_id = self.request.query_params.get('company_id')
            category_id = self.request.query_params.get('category_id')
            sub_category_id = self.request.query_params.get('sub_category_id')
            search = self.request.query_params.get("search")

            if not company_id:
                raise ValidationError("Company ID is required")
            if not category_id:
                raise ValidationError("Category ID is required")
            if not sub_category_id:
                raise ValidationError("Sub Category ID is required")
            
            try:
                sub_category = AssetSubCategory.objects.select_related('category__company').get(pk=sub_category_id)
            except AssetSubCategory.DoesNotExist:
                raise ValidationError(f"Sub-category with id {sub_category_id} not found.")
            
            SystemManager._check_user_company_permission(self.user_companies, str(sub_category.category.company.id))

            qs = AssetAssignmentResponsible.objects.filter(
                sub_category=sub_category
            ).select_related('sub_category__category', 'employee')

            if search:
                qs = qs.filter(Q(employee__employee_id__icontains=search)|
                               Q(employee__employee_full_name__icontains=search))
                
            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = AssetAssignmentResponsibleListSerializer(page, many=True)
            return paginator.get_paginated_response(serializer.data)
        
        except Exception:
            raise

    def get_asset_assignment_responsible(self,pk):
        try:
            instance = SystemManager.validate_user_access(AssetAssignmentResponsible,pk,self.user_companies,{"sub_category__category__company__in":self.user_companies})
        except AssetAssignmentResponsible.DoesNotExist:
            raise ValidationError(f"No responsible record found for the asset assignment with id {pk}.")

        return AssetAssignmentResponsibleDetailSerializer(instance).data
    
    @transaction.atomic
    def create_assignment_responsible(self):
        try:
            data = self.request.data

            sub_category_id = data.get('sub_category')
            if sub_category_id:
                try:
                    sub_category = AssetSubCategory.objects.select_related('category__company').get(pk=sub_category_id)
                    SystemManager._check_user_company_permission(self.user_companies, str(sub_category.category.company.id))
                except AssetSubCategory.DoesNotExist:
                    raise ValidationError(f"Sub-category with id {sub_category_id} not found.")

            serializer = AssetAssignmentResponsibleCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
            logger.info(f"{MODEL_NAME} created for sub-category {sub_category.name}.")

            return AssetAssignmentResponsibleListSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def update_assignment_responsible(self, pk):
        try:
            try:
                instance = AssetAssignmentResponsible.objects.select_related('sub_category__category__company', 'employee').get(pk=pk)
            except AssetAssignmentResponsible.DoesNotExist:
                raise ValidationError(f"Asset Assignment Responsible with id {pk} not found.")

            SystemManager._check_user_company_permission(self.user_companies, str(instance.sub_category.category.company.id))

            old_data   = AssetAssignmentResponsibleDetailSerializer(instance).data
            serializer = AssetAssignmentResponsibleUpdateSerializer(instance, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save() 

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=AssetAssignmentResponsibleDetailSerializer(updated).data
            )

            self.audit_logger.log_action(request=self.request, action='UPDATE', instance=updated, changes=changes)
            logger.info(f"{MODEL_NAME} {pk} updated.")
            return AssetAssignmentResponsibleDetailSerializer(instance).data
        except Exception:
            raise
    
    @transaction.atomic
    def delete_assignment_responsible(self, pk):
        try:
            try:
                instance = AssetAssignmentResponsible.objects.get(id=pk)
            except AssetAssignmentResponsible.DoesNotExist:
                raise ValidationError(f"Asset Assignment Responsible with id {pk} not found.")

            instance.delete()
            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=AssetAssignmentResponsibleDetailSerializer(instance).data
            )
            logger.info(f"{MODEL_NAME} {pk} deleted.")

        except Exception:
            raise

    def get_asset_assignment_responsible_history(self,pk):
        try:
            asset_assignment_responsible = SystemManager.validate_user_access(AssetAssignmentResponsible,pk,self.user_companies,{"sub_category__category__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(asset_assignment_responsible).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_assignment_responsible_id":str(asset_assignment_responsible.pk),
                    "total_changes":0,
                    "message":"No history available for this asset assignment responsible",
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
                    entry["summary"] = "Asset Assignment Responsible created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Assignment Responsible deleted"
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
                "asset_assignment_responsible_id":str(asset_assignment_responsible.pk),
                "sub_category":asset_assignment_responsible.sub_category.pk,
                "sub_category_name":asset_assignment_responsible.sub_category.name,
                "employee_id":asset_assignment_responsible.employee.employee_id,
                "employee_full_name":asset_assignment_responsible.employee.employee_full_name,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Assignment Responsible")
            
            return response_data
        
        except AssetAssignmentResponsible.DoesNotExist:
            logger.warning(f"Asset Assignment Responsible with ID {pk} does not exist.")
            raise ValidationError(f"Asset Assignment Responsible with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Assignment Responsible history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Assignment Responsible history: {str(e)}", exc_info=True)
            raise

