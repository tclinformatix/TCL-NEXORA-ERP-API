import logging
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from ..models import AssetCategory,DepreciationMethod,AssetField,FieldRequirementLevel,AssetFieldRequirement
from ..serializers.asset_category_serializer import (AssetCategoryDetailsSerializer,
                                                     AssetCategoryListSerializer,AssetCategoryCreateUpdateSerializer)
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError 
from django.db.models import Q, CharField
from django.db.models.functions import Cast

logger=logging.getLogger(__name__)


class AssetCategoryUtils:
    """Business logic for asset category CRUD."""
    
    def __init__(self,request):
        self.request=request
        self.audit_logger=AuditLogMixin()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
        
    def _get_user_company(self) -> CompanyModelSnapShot:
        """Get the user's company from request"""
        try:
            company = self.user_access_service_utils.get_user_company[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise
    
    def utility_informations(self):
        try:
            informations = {}
            all_companies = self.user_access_service_utils.get_user_company()[1]

            informations['companies'] = CompanyModelSnapshotListSerializer(all_companies,many=True).data
            informations['asset_field_choices'] = dict(AssetField.choices)
            informations['asset_field_requirement_level'] = dict(FieldRequirementLevel.choices)
            informations['asset_depreciation_method'] = dict(DepreciationMethod.choices)
            return informations

        except Exception as e:
            logger.error(f"Error getting Utility Informations from Asset Category Utils: {str(e)}",exc_info=True)
            raise
    
    def list_categories(self):
        company_id = self.request.query_params.get('company_id')
        search = self.request.query_params.get('search')
        if not company_id:
            raise ValidationError("Company ID is required")
        user_companies = self.user_access_service_utils.get_user_company()[1]
        SystemManager._check_user_company_permission(user_companies,company_id)
        
        qs = AssetCategory.objects.filter(company__id=company_id).order_by('-created_at')
        if search:
            qs = qs.annotate(
                life_str=Cast('default_useful_life_months', CharField()),
                residual_str=Cast('default_residual_value', CharField()),
                rate_str=Cast('depreciation_rate_annual', CharField()),
            ).filter(
                Q(name__icontains=search) |
                Q(code_prefix__icontains=search) |
                Q(description__icontains=search) |
                Q(life_str__icontains=search) |
                Q(residual_str__icontains=search) |
                Q(rate_str__icontains=search)
            )
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = AssetCategoryListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data

    def get_category(self, pk):
        try:
            user_companies = self.user_access_service_utils.get_user_company()[1]
            instance = AssetCategory.objects.select_related('company').filter(id=pk,company__in=user_companies).first()
            if not instance:
                raise ValidationError("You do not have access to view this.")
        except AssetCategory.DoesNotExist:
            raise ValidationError(f"Asset category with id {pk} not found.")

        user_companies = self.user_access_service_utils.get_user_company()[1]
        SystemManager._check_user_company_permission(user_companies,instance.company.id)

        return AssetCategoryDetailsSerializer(instance).data

    def create_category(self):
        with transaction.atomic():
            data    = self.request.data.copy()
            data.pop("code_prefix", None)

            user_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_companies,data['company'])

            serializer = AssetCategoryCreateUpdateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(f"AssetCategory '{instance.name}' created for company {data['company']}")
            return AssetCategoryDetailsSerializer(instance).data

    def update_category(self, pk):
        with transaction.atomic():
            try:
                instance = AssetCategory.objects.select_related('company').get(id=pk)
            except AssetCategory.DoesNotExist:
                raise ValidationError(f"Asset category with id {pk} not found.")
            
            user_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_companies,instance.company.id)

            data = self.request.data.copy()
            data.pop("code_prefix", None)
            data.pop("company",     None)

            old_data   = AssetCategoryDetailsSerializer(instance).data
            serializer = AssetCategoryCreateUpdateSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetCategoryDetailsSerializer(updated).data
            )
            self.audit_logger.log_action(request=self.request, action="UPDATE", instance=updated, changes=changes)
            logger.info(f"AssetCategory {pk} updated.")
            return AssetCategoryDetailsSerializer(updated).data

    def delete_category(self, pk):
        with transaction.atomic():
            try:
                instance = AssetCategory.objects.select_related('company').get(id=pk)
            except AssetCategory.DoesNotExist:
                raise ValidationError(f"Asset category with id {pk} not found.")
            
            user_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_companies,instance.company.id)

            if instance.assets.exists():
                raise ValidationError("Cannot delete this category — it has assets assigned to it.")

            if instance.sub_categories.exists():
                raise ValidationError("Cannot delete this category — it has sub-categories. Remove them first.")

            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=AssetCategoryDetailsSerializer(instance).data
            )
            instance.delete()
            logger.info(f"AssetCategory {pk} deleted.")

    def get_asset_category_history(self,pk):
        try:
            asset_category=AssetCategory.objects.get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(asset_category).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_category_id":str(asset_category.pk),
                    "total_changes":0,
                    "message":"No history available for this asset category",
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
                    entry["summary"] = "Asset Category created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Category deleted"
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
                "asset_category_id":asset_category.pk,
                "asset_category_name":asset_category.name,
                "asset_category_code_prefix":asset_category.code_prefix,
                "asset_category_description":asset_category.description,
                "asset_category_default_useful_life_months":asset_category.default_useful_life_months,
                "asset_category_default_residual_value":asset_category.default_residual_value,
                "asset_category_depreciation_method":asset_category.depreciation_method,
                "asset_category_depreciation_rate_annual":asset_category.depreciation_rate_annual,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Category")
            
            return response_data
        
        except AssetCategory.DoesNotExist:
            logger.warning(f"Asset Category with ID {pk} does not exist.")
            raise ValidationError(f"Asset Category with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Category history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Category history: {str(e)}", exc_info=True)
            raise

    def get_asset_field_requirement_history(self,pk):
        try:
            asset_field_requirement=AssetFieldRequirement.objects.get(pk=pk)
            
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
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
            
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

