import logging
from django.core.exceptions import ValidationError
from django.db import transaction
from audit.mixins import AuditLogMixin
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from ..models import AssetSubCategory,AssetCategory,AssetField,FieldRequirementLevel
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ..serializer import *

logger=logging.getLogger(__name__)

class AssetSubCategoryUtils:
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
            return informations

        except Exception as e:
            logger.error(f"Error getting Utility Informations from BOQ Header Utils: {str(e)}",exc_info=True)
            raise
    
    def _get_category(self,category_id,company):
        try:
            return AssetCategory.objects.get(pk=category_id,company=company)
        except AssetCategory.DoesNotExist:
            raise ValidationError(f"Asset category with id {category_id} not found for this company.")
    
    def _get_queryset(self,company):
        return AssetSubCategory.objects.filter(category__company=company).select_related("category")

    def list_sub_categories(self,category_pk):
        company_id = self.request.query_params.get('company_id')
        search = self.request.query_params.get('search')
        if not company_id:
            raise ValidationError("Company ID is required")
        user_companies = self.user_access_service_utils.get_user_company()[1]
        SystemManager._check_user_company_permission(user_companies,company_id)
        
        qs = AssetSubCategory.objects.get(category__id=category_pk).order_by('-created_at')

        
        return AssetSubCategoryListSerializer(qs, many=True).data
    
    def get_sub_category(self, pk):
        company = self._get_user_company()
        try:
            instance = self._get_queryset(company).get(pk=pk)
        except AssetSubCategory.DoesNotExist:
            raise ValidationError(f"Asset sub-category with id {pk} not found.")
        return AssetSubCategorySerializer(instance).data
    
    def create_sub_category(self):
        with transaction.atomic():
            company     = self._get_user_company()
            data        = self.request.data.copy()
            # Priority: URL param (category_pk injected by view) > body
            category_id = getattr(self.request, "_category_pk", None) or data.get("category")
            if not category_id:
                raise ValidationError("category is required.")
            data["category"] = category_id  # ensure serializer gets it

            # Verify category belongs to user's company
            self._get_category(category_id, company)

            # code_prefix auto-generated — strip it
            data.pop("code_prefix", None)

            serializer = AssetSubCategorySerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(f"AssetSubCategory '{instance.name}' created under category {category_id}")
            return AssetSubCategorySerializer(instance).data
    
    def update_sub_category(self, pk):
        with transaction.atomic():
            company = self._get_user_company()
            try:
                instance = self._get_queryset(company).get(pk=pk)
            except AssetSubCategory.DoesNotExist:
                raise ValidationError(f"Asset sub-category with id {pk} not found.")

            data = self.request.data.copy()
            # Prevent moving sub-category to a different category
            if "category" in data and str(data["category"]) != str(instance.category_id):
                raise ValidationError("Sub-category's parent category cannot be changed.")
            
            # code_prefix auto-generated
            data.pop("code_prefix", None)
            data.pop("category",    None)

            old_data   = AssetSubCategorySerializer(instance).data
            serializer = AssetSubCategorySerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetSubCategorySerializer(updated).data
            )
            self.audit_logger.log_action(request=self.request, action="UPDATE", instance=updated, changes=changes)
            logger.info(f"AssetSubCategory {pk} updated.")
            return AssetSubCategorySerializer(updated).data
    
    def delete_sub_category(self, pk):
        with transaction.atomic():
            company = self._get_user_company()
            try:
                instance = self._get_queryset(company).get(pk=pk)
            except AssetSubCategory.DoesNotExist:
                raise ValidationError(f"Asset sub-category with id {pk} not found.")

            if instance.assets.exists():
                raise ValidationError("Cannot delete — assets are using this sub-category.")

            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=AssetSubCategorySerializer(instance).data
            )
            instance.delete()
            logger.info(f"AssetSubCategory {pk} deleted.")