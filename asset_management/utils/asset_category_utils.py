import logging
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from ..models import AssetCategory
from ..serializers import AssetCategorySerializer,AssetCategoryListSerializer
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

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
    
    def _get_queryset(self,company):
        return AssetCategory.objects.filter(company=company)
    
    def list_categories(self):
        company = self._get_user_company()
        qs = self._get_queryset(company)
        return AssetCategoryListSerializer(qs, many=True).data

    def get_category(self, pk):
        company = self._get_user_company()
        try:
            instance = self._get_queryset(company).get(pk=pk)
        except AssetCategory.DoesNotExist:
            raise ValidationError(f"Asset category with id {pk} not found.")
        return AssetCategorySerializer(instance).data

    def create_category(self):
        with transaction.atomic():
            company = self._get_user_company()
            data    = self.request.data.copy()
            
            # FIX #4: never pass code_prefix — model.save() generates it
            data.pop("code_prefix", None)
            data["company"] = company.id

            serializer = AssetCategorySerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(f"AssetCategory '{instance.name}' created for company {company.id}")
            return AssetCategorySerializer(instance).data

    def update_category(self, pk):
        with transaction.atomic():
            company = self._get_user_company()
            try:
                instance = self._get_queryset(company).get(pk=pk)
            except AssetCategory.DoesNotExist:
                raise ValidationError(f"Asset category with id {pk} not found.")

            data = self.request.data.copy()
            
            # code_prefix is auto-generated — strip before passing to serializer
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
            company = self._get_user_company()
            try:
                instance = self._get_queryset(company).get(pk=pk)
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

