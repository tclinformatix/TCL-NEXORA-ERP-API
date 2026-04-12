import logging
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from ..models import AssetCategory,DepreciationMethod
from ..serializers import AssetCategorySerializer,AssetCategoryListSerializer
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination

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
            informations['asset_depreciation_method'] = dict(DepreciationMethod.choices)
            return informations

        except Exception as e:
            logger.error(f"Error getting Utility Informations from BOQ Header Utils: {str(e)}",exc_info=True)
            raise
    
    def list_categories(self):
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        user_companies = self.user_access_service_utils.get_user_company()[1]
        SystemManager._check_user_company_permission(user_companies,company_id)
        
        qs = AssetCategory.objects.filter(company__id=company_id).order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = AssetCategoryListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data

    def get_category(self, pk):
        try:
            instance = AssetCategory.objects.get(id=pk)
        except AssetCategory.DoesNotExist:
            raise ValidationError(f"Asset category with id {pk} not found.")
        return AssetCategorySerializer(instance).data

    def create_category(self):
        with transaction.atomic():
            data    = self.request.data.copy()
            data.pop("code_prefix", None)

            serializer = AssetCategorySerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(f"AssetCategory '{instance.name}' created for company {data['company']}")
            return AssetCategorySerializer(instance).data

    def update_category(self, pk):
        with transaction.atomic():
            try:
                instance = AssetCategory.objects.get(id=pk)
            except AssetCategory.DoesNotExist:
                raise ValidationError(f"Asset category with id {pk} not found.")

            data = self.request.data.copy()
            data.pop("code_prefix", None)
            data.pop("company",     None)

            old_data   = AssetCategorySerializer(instance).data
            serializer = AssetCategorySerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetCategorySerializer(updated).data
            )
            self.audit_logger.log_action(request=self.request, action="UPDATE", instance=updated, changes=changes)
            logger.info(f"AssetCategory {pk} updated.")
            return AssetCategorySerializer(updated).data

    def delete_category(self, pk):
        with transaction.atomic():
            try:
                instance = AssetCategory.objects.get(id=pk)
            except AssetCategory.DoesNotExist:
                raise ValidationError(f"Asset category with id {pk} not found.")

            if instance.assets.exists():
                raise ValidationError("Cannot delete this category — it has assets assigned to it.")

            if instance.sub_categories.exists():
                raise ValidationError("Cannot delete this category — it has sub-categories. Remove them first.")

            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=AssetCategorySerializer(instance).data
            )
            instance.delete()
            logger.info(f"AssetCategory {pk} deleted.")

