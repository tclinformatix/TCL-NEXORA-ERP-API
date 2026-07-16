import logging
from django.core.exceptions import ValidationError
from django.db import transaction
from audit.mixins import AuditLogMixin
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from ..models import AssetSubCategory,AssetCategory,AssetField,FieldRequirementLevel,AssetFieldRequirement,Asset
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ..serializers.asset_sub_category_serializer import (AssetSubCategoryListSerializer,
                                                         AssetSubCategoryCreateSerializer,
                                                         AssetSubCategoryUpdateSerializer,
                                                         AssetSubCategoryDetailSerializer)
from ..serializers.asset_serializer import AssetListSerializer
from ..serializers.asset_category_serializer import (AssetCategoryListSerializer)
from django.db.models import Q
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError 
from django.utils.dateparse import parse_date

logger=logging.getLogger(__name__)

class AssetSubCategoryUtils:
    """Business logic for asset category CRUD."""
    
    def __init__(self,request):
        self.request=request
        self.audit_logger=AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]
        
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_informations(self):
        try:
            informations = {}
            company_id = self.request.query_params.get('company_id')

            informations['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            informations['asset_field_choices'] = dict(AssetField.choices)
            informations['asset_field_requirement_level'] = dict(FieldRequirementLevel.choices)
            if company_id:
                informations['categories'] = self._get_categories(company_id)
            return informations

        except Exception as e:
            logger.error(f"Error getting Utility Informations from Asset Sub Category Utils: {str(e)}",exc_info=True)
            raise
    
    def _get_categories(self,company_id):
        try:
            categories = AssetCategory.objects.filter(company__id=company_id).order_by('-created_at')
            return AssetCategoryListSerializer(categories,many=True).data
        except Exception:
            raise
    
    def _get_category(self,category_id,company_id):
        try:
            return AssetCategory.objects.get(pk=category_id,company__id=company_id)
        except AssetCategory.DoesNotExist:
            raise ValidationError(f"Asset category with id {category_id} not found for this company.")
    
    def _get_queryset(self,company):
        return AssetSubCategory.objects.filter(category__company=company).select_related("category")
    
    def list_sub_categories(self):
        company_id = self.request.query_params.get('company_id')
        search = self.request.query_params.get('search')
        category_id = self.request.query_params.get('category_id')

        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies,company_id)
        
        qs = AssetSubCategory.objects.filter(category__company__id=company_id).order_by('-created_at')
        if category_id:
            qs = qs.filter(category__id=category_id)
        if search:
            qs = qs.filter(
                Q(category__name__icontains=search) |
                Q(name__icontains=search) |
                Q(code_prefix__icontains=search) |
                Q(description__icontains=search))
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = AssetSubCategoryListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data
    
    def list_assets(self,sub_category_pk):

        company_pk = self.request.query_params.get('company_id')
        if not company_pk:
            raise ValidationError("Company ID is required")
        
        status = self.request.query_params.get("status")
        search = self.request.query_params.get('search')
        current_location_id = self.request.query_params.get('current_location_id')
        project_code = self.request.query_params.get('project_code')
        custodian_employee_id = self.request.query_params.get('custodian_employee_id')
        purchase_start_date = self.request.query_params.get('purchase_start_date')
        purchase_end_date = self.request.query_params.get('purchase_end_date')

        SystemManager._check_user_company_permission(self.user_companies,company_pk)

        qs = Asset.objects.filter(company__id=company_pk,sub_category__pk=sub_category_pk).order_by('-created_at')

        if status:
            qs = qs.filter(status=status)
        if current_location_id:
            qs = qs.filter(current_location__id=current_location_id)
        if project_code:
            qs = qs.filter(project__project_code=project_code)
        if custodian_employee_id:
            qs = qs.filter(custodian__employee_id=custodian_employee_id)
        if purchase_start_date:
            start_date = parse_date(purchase_start_date)
            if not start_date:
                raise ValidationError("Invalid purchase_start_date")
            qs = qs.filter(purchase_date__gte=purchase_start_date)
        if purchase_end_date:
            end_date = parse_date(purchase_end_date)
            if not end_date:
                raise ValidationError("Invalid purchase_end_date")
            qs = qs.filter(purchase_date__lte=purchase_end_date)
        if search:
            qs = qs.filter(Q(status__icontains=search)|
                           Q(category__name__icontains=search)|
                           Q(sub_category__name__icontains=search)|
                           Q(asset_code__icontains=search)|
                           Q(name__icontains=search)|
                           Q(current_location__location_name__icontains=search)|
                           Q(project__project_code__icontains=search)|
                           Q(custodian__employee_full_name__icontains=search))
            
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = AssetListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data
    
    def get_sub_category(self, pk):
        try:
            instance = SystemManager.validate_user_access(AssetSubCategory,pk,self.user_companies,filter_kwargs={"category__company__in": self.user_companies})
        except AssetSubCategory.DoesNotExist:
            raise ValidationError(f"Asset sub-category with id {pk} not found.")

        return AssetSubCategoryDetailSerializer(instance).data
    
    def create_sub_category(self):
        with transaction.atomic():
            company_id = self.request.data.get('company_id')
            if not company_id:
                raise ValidationError("Company Id is required")
            SystemManager._check_user_company_permission(self.user_companies,company_id)

            serializer = AssetSubCategoryCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(f"AssetSubCategory '{instance.name}' created under category {self.request.data['category']}")
            return AssetSubCategoryDetailSerializer(instance).data
    
    def update_sub_category(self, pk):
        with transaction.atomic():
            try:
                instance = AssetSubCategory.objects.select_related('category','category__company').get(pk=pk)
            except AssetSubCategory.DoesNotExist:
                raise ValidationError(f"Asset sub-category with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.category.company.pk)

            old_data   = AssetSubCategoryDetailSerializer(instance).data
            serializer = AssetSubCategoryUpdateSerializer(instance, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetSubCategoryDetailSerializer(updated).data
            )
            self.audit_logger.log_action(request=self.request, action="UPDATE", instance=updated, changes=changes)
            logger.info(f"AssetSubCategory {pk} updated.")
            return AssetSubCategoryDetailSerializer(updated).data
    
    def delete_sub_category(self, pk):
        with transaction.atomic():
            try:
                instance = AssetSubCategory.objects.select_related('category','category__company').get(pk=pk)
            except AssetSubCategory.DoesNotExist:
                raise ValidationError(f"Asset sub-category with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.category.company.pk)

            if instance.assets.exists():
                raise ValidationError("Cannot delete — assets are using this sub-category.")

            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=AssetSubCategoryDetailSerializer(instance).data
            )
            instance.delete()
            logger.info(f"AssetSubCategory {pk} deleted.")

    def get_asset_sub_category_history(self,pk):
        try:
            asset_sub_category = SystemManager.validate_user_access(AssetSubCategory,pk,self.user_companies,filter_kwargs={"category__company__in": self.user_companies})            
            history_queryset = CRUDLog.objects.for_object(asset_sub_category).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_sub_category_id":str(asset_sub_category.pk),
                    "total_changes":0,
                    "message":"No history available for this asset sub-category",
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
                    entry["summary"] = "Asset Sub-Category created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Sub-Category deleted"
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
                "asset_subcategory_id":asset_sub_category.id,
                "asset_subcategory_name":asset_sub_category.name,
                "asset_subcategory_code_prefix":asset_sub_category.code_prefix,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Sub-Category")
            
            return response_data
        
        except AssetCategory.DoesNotExist:
            logger.warning(f"Asset Sub-Category with ID {pk} does not exist.")
            raise ValidationError(f"Asset Sub-Category with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Sub-Category history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Sub-Category history: {str(e)}", exc_info=True)
            raise
    
    def get_asset_field_requirement_history(self,pk):
        try:
            asset_field_requirement = SystemManager.validate_user_access(AssetFieldRequirement,pk,self.user_companies,filter_kwargs={"category__company__in": self.user_companies})
            
            history_queryset = CRUDLog.objects.for_object(asset_field_requirement).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_field_requirement_id":str(asset_field_requirement.pk),
                    "total_changes":0,
                    "message":"No history available for this asset field requirement",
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
                    entry["summary"] = "Asset Field Requirement created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Field Requirement deleted"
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
                "asset_field_requirement_id": asset_field_requirement.pk,
                "category":asset_field_requirement.category.name if asset_field_requirement.category else None,
                "sub_category":asset_field_requirement.sub_category.name if asset_field_requirement.sub_category else None,
                "field_name":asset_field_requirement.field_name,
                "requirement":asset_field_requirement.requirement,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Field Requirement")
            
            return response_data
        
        except AssetFieldRequirement.DoesNotExist:
            logger.warning(f"Asset Field Requirement with ID {pk} does not exist.")
            raise ValidationError(f"Asset Field Requirement with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Field Requirement history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Field Requirement history: {str(e)}", exc_info=True)
            raise