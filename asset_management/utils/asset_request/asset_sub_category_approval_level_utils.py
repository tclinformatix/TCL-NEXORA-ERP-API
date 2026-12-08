from system_manager.utils.metadata_builder import MetadataBuilder
import logging
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from ...models import AssetSubCategoryApprovalLevel, AssetSubCategory, AssetCategory
from ...serializers.asset_request.asset_sub_category_approval_level_serializer import (
    AssetSubCategoryApprovalLevelListSerializer,
    AssetSubCategoryApprovalLevelDetailSerializer,
    AssetSubCategoryApprovalLevelCreateSerializer,
    AssetSubCategoryApprovalLevelUpdateSerializer,
)
from snapshot.serializers import (CompanyModelSnapshotListSerializer)
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError 
from snapshot.models import EmployeeModelSnapshot,CompanyModelSnapShot
from snapshot.serializers import EmployeeModelSnapshotListSerializer

logger = logging.getLogger(__name__)

MODEL_NAME = 'Asset Sub-Category Approval Level'

class AssetSubCategoryApprovalLevelUtils:

    def __init__(self, request):
        self.request      = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = UserAccessServiceUtils(self.request).get_user_company()[1]

    def utils(self):
        builder = MetadataBuilder(self.request)
        category_id = builder.param('category_id')
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
        if builder.wants('employees'):
            # Approvers: any employee of the company (not only active / in the user's locations).
            builder.add_page('employees', EmployeeModelSnapshot.objects.filter(
                company_reference_id=CompanyModelSnapShot.objects.get(id=builder.require_company()).reference_id,
            ).order_by('employee_full_name'),
                lambda objs: EmployeeModelSnapshotListSerializer(objs, many=True).data,
                ['employee_id', 'employee_full_name'], search_param='employee_search')
        if builder.wants('categories'):
            builder.add_page('categories', AssetCategory.objects.filter(
                company__id=builder.require_company()).order_by('-created_at'),
                lambda objs: [{'pk': c.pk, 'name': c.name} for c in objs], ['name', 'code_prefix'])
        if builder.wants('sub_categories') and category_id:
            builder.add_page('sub_categories', AssetSubCategory.objects.filter(
                category__id=category_id, category__company__id=builder.require_company()).order_by('name'),
                lambda objs: [{'pk': s.pk, 'name': s.name} for s in objs], ['name'])
        return builder.build()

    def _get_employees(self,company_id):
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

    def list_approval_levels(self):
        try:
            company_id = self.request.query_params.get('company_id')
            category_id = self.request.query_params.get('category_id')
            sub_category_id = self.request.query_params.get('sub_category_id')
            search = self.request.query_params.get('search')

            if not company_id:
                raise ValidationError("Company ID is required")
            if not category_id:
                raise ValidationError("Category ID is required.")
            if not sub_category_id:
                raise ValidationError("Sub Category ID is required.")

            sub_category = AssetSubCategory.objects.select_related('category__company').get(category__company__id=company_id,category__pk=category_id,pk=sub_category_id)
            SystemManager._check_user_company_permission(self.user_companies, sub_category.category.company.pk)

            qs = AssetSubCategoryApprovalLevel.objects.filter(
                sub_category=sub_category
            ).prefetch_related('signatories').order_by('level_number')

            if search:
                qs = qs.filter(name__icontains=search)

            paginator = Pagination()
            page      = paginator.paginate_queryset(qs, self.request)
            serializer = AssetSubCategoryApprovalLevelListSerializer(page, many=True)
            return paginator.get_paginated_response(serializer.data)

        except AssetSubCategory.DoesNotExist:
            raise ValidationError(f"Sub Category with id {sub_category_id} not found.")
        except Exception:
            raise

    def get_approval_level(self,pk):
        try:
            try:
                instance = SystemManager.validate_user_access(AssetSubCategoryApprovalLevel,pk,self.user_companies,{"sub_category__category__company__in":self.user_companies})
            except AssetSubCategoryApprovalLevel.DoesNotExist:
                raise ValidationError(f"Asset Sub Category Approval Level with id {pk} not found.")
            
            return AssetSubCategoryApprovalLevelDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def create_approval_level(self):
        try:
            sub_category_id = self.request.data.get('sub_category')
            if not sub_category_id:
                raise ValidationError("Sub Category ID is required.")
            
            sub_category = AssetSubCategory.objects.select_related('category__company').get(pk=sub_category_id)
            SystemManager._check_user_company_permission(self.user_companies, sub_category.category.company.pk)

            serializer = AssetSubCategoryApprovalLevelCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
            logger.info(f"{MODEL_NAME} level {instance.level_number} created for sub-category {sub_category.name}.")
            return AssetSubCategoryApprovalLevelDetailSerializer(instance).data

        except AssetSubCategory.DoesNotExist:
            raise ValidationError(f"Sub-category with id {sub_category_id} not found.")
        except Exception:
            raise

    
    @transaction.atomic
    def update_approval_level(self, pk):
        try:
            try:
                instance = AssetSubCategoryApprovalLevel.objects.select_related('sub_category__category__company').get(id=pk)
            except AssetSubCategoryApprovalLevel.DoesNotExist:
                raise ValidationError(f"Asset Sub Category Approval Level with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.sub_category.category.company.id)

            old_data   = AssetSubCategoryApprovalLevelDetailSerializer(instance).data
            serializer = AssetSubCategoryApprovalLevelUpdateSerializer(instance, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=AssetSubCategoryApprovalLevelDetailSerializer(updated).data
            )
            self.audit_logger.log_action(request=self.request, action='UPDATE', instance=updated, changes=changes)
            logger.info(f"{MODEL_NAME} {pk} updated.")
            return AssetSubCategoryApprovalLevelDetailSerializer(updated).data

        except Exception:
            raise

    @transaction.atomic
    def delete_approval_level(self, pk):
        try:
            try:
                instance = AssetSubCategoryApprovalLevel.objects.select_related('sub_category__category__company').get(id=pk)
            except AssetSubCategoryApprovalLevel.DoesNotExist:
                raise ValidationError(f"Asset Sub Category Approval Level with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.sub_category.category.company.id)
            
            # block deletion if higher levels exist — would break sequence
            higher_exists = AssetSubCategoryApprovalLevel.objects.filter(
                sub_category=instance.sub_category,
                level_number__gt=instance.level_number
            ).exists()
            if higher_exists:
                raise ValidationError(
                    "Cannot delete this level — higher levels exist. Delete them first to maintain sequence."
                )

            self.audit_logger.log_action(
                request=self.request, action='DELETE', instance=instance,
                changes=AssetSubCategoryApprovalLevelDetailSerializer(instance).data
            )
            instance.delete()
            logger.info(f"{MODEL_NAME} {pk} deleted.")

        except Exception:
            raise

    def get_asset_sub_category_approval_history(self,pk):
        try:
            asset_sub_category_approval = SystemManager.validate_user_access(AssetSubCategoryApprovalLevel,pk,self.user_companies,{"sub_category__category__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(asset_sub_category_approval).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_sub_category_approval_id":str(asset_sub_category_approval.pk),
                    "total_changes":0,
                    "message":"No history available for this asset sub category approval level",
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
                    entry["summary"] = "Asset Sub Category Approval Level created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Sub Category Approval Level deleted"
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
                "asset_sub_category_approval_id":str(asset_sub_category_approval.pk),
                "asset_sub_category_name":asset_sub_category_approval.sub_category.name,
                "level_number":asset_sub_category_approval.level_number,
                "name":asset_sub_category_approval.name,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Sub Category Approval Level")
            
            return response_data
        
        except AssetCategory.DoesNotExist:
            logger.warning(f"Asset Sub Category Approval Level with ID {pk} does not exist.")
            raise ValidationError(f"Asset Sub Category Approval Level with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Sub Category Approval Level history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Sub Category Approval Level history: {str(e)}", exc_info=True)
            raise
