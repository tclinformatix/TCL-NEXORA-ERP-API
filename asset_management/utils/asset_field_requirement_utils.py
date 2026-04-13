import logging
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from ..models import AssetFieldRequirement,AssetCategory,AssetSubCategory
from ..serializers.asset_field_requirement_serializer import AssetFieldRequirementSerializer
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils


logger = logging.getLogger(__name__)

class AssetFieldRequirementUtils:
    """
    Business logic for AssetFieldRequirement CRUD + schema generation.

    The schema endpoint (/schema/) returns the full field visibility map for a
    category/sub-category pair — used by the frontend to render the dynamic
    asset form.
    """

    def __init__(self, request):
        self.request      = request
        self.audit_logger = AuditLogMixin()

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
    
    def _get_category(self, category_id, company):
        try:
            return AssetCategory.objects.get(pk=category_id, company=company)
        except AssetCategory.DoesNotExist:
            raise ValidationError(f"Asset category with id {category_id} not found.")
    
    def _get_sub_category(self, sub_category_id, company):
        try:
            return AssetSubCategory.objects.select_related("category").get(
                pk=sub_category_id, category__company=company
            )
        except AssetSubCategory.DoesNotExist:
            raise ValidationError(f"Asset sub-category with id {sub_category_id} not found.")
    
    def _get_queryset(self, company):
        return AssetFieldRequirement.objects.filter(
            # Either linked to a category that belongs to the company,
            # or linked to a sub-category whose category belongs to the company.
            **{}
        ).filter(
            # Build OR via Q objects
            *[],
        ).filter(
            # Simple approach: get all, then filter by company scope
            category__company=company
        ) | AssetFieldRequirement.objects.filter(
            sub_category__category__company=company
        )
    
    def list_requirements(self):
        """
        Returns all field requirements for the user's company.
        Optional query params: category, sub_category
        """
        company = self._get_user_company()
        # Fetch from both scope paths, deduplicated
        cat_qs  = AssetFieldRequirement.objects.filter(category__company=company)
        sub_qs  = AssetFieldRequirement.objects.filter(sub_category__category__company=company)
        qs      = (cat_qs | sub_qs).distinct().select_related("category", "sub_category")

        cat_id     = self.request.query_params.get("category")
        sub_cat_id = self.request.query_params.get("sub_category")
        if cat_id:
            qs = qs.filter(category_id=cat_id)
        if sub_cat_id:
            qs = qs.filter(sub_category_id=sub_cat_id)

        return AssetFieldRequirementSerializer(qs, many=True).data

    def get_requirement(self, pk):
        company = self._get_user_company()
        try:
            instance = AssetFieldRequirement.objects.select_related(
                "category", "sub_category"
            ).get(pk=pk)
        except AssetFieldRequirement.DoesNotExist:
            raise ValidationError(f"Field requirement with id {pk} not found.")

        # Scope check
        if instance.category and instance.category.company_id != company.id:
            raise ValidationError(f"Field requirement with id {pk} not found.")
        if instance.sub_category and instance.sub_category.category.company_id != company.id:
            raise ValidationError(f"Field requirement with id {pk} not found.")

        return AssetFieldRequirementSerializer(instance).data
    
    def create_requirement(self):
        with transaction.atomic():
            company     = self._get_user_company()
            data        = self.request.data.copy()
            # URL-injected category takes precedence over body
            cat_id      = getattr(self.request, "_category_pk", None) or data.get("category")
            sub_cat_id  = data.get("sub_category")
            if cat_id:
                data["category"] = cat_id

            if not cat_id and not sub_cat_id:
                raise ValidationError("Either category or sub_category must be provided.")
            if cat_id:
                self._get_category(cat_id, company)
            if sub_cat_id:
                self._get_sub_category(sub_cat_id, company)

            serializer = AssetFieldRequirementSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(
                f"FieldRequirement created: "
                f"cat={cat_id} sub_cat={sub_cat_id} "
                f"field={instance.field_name} req={instance.requirement}"
            )
            return AssetFieldRequirementSerializer(instance).data
    
    def update_requirement(self, pk):
        with transaction.atomic():
            company = self._get_user_company()
            try:
                instance = AssetFieldRequirement.objects.select_related(
                    "category", "sub_category"
                ).get(pk=pk)
            except AssetFieldRequirement.DoesNotExist:
                raise ValidationError(f"Field requirement with id {pk} not found.")

            data = self.request.data.copy()
            # Only allow updating the requirement level — scope (category/sub_category/field_name) is immutable
            allowed = {"requirement": data.get("requirement")}
            if not allowed["requirement"]:
                raise ValidationError("Only 'requirement' field can be updated.")

            old_data   = AssetFieldRequirementSerializer(instance).data
            serializer = AssetFieldRequirementSerializer(instance, data=allowed, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetFieldRequirementSerializer(updated).data
            )
            self.audit_logger.log_action(request=self.request, action="UPDATE", instance=updated, changes=changes)
            logger.info(f"FieldRequirement {pk} updated to {updated.requirement}.")
            return AssetFieldRequirementSerializer(updated).data
    
    def bulk_set_requirements(self):
        """
        Upsert multiple field requirements for a category (and optional sub_category) in one call.

        Expected body:
            {
                "category":    <int>,          # required
                "sub_category": <int|null>,    # optional
                "requirements": [
                    {"field_name": "serial_no",   "requirement": "REQUIRED"},
                    {"field_name": "purchase_cost","requirement": "OPTIONAL"},
                    ...
                ]
            }

        Returns list of created/updated requirement objects.
        """
        with transaction.atomic():
            company     = self._get_user_company()
            data        = self.request.data
            # URL-injected category takes precedence over body
            cat_id      = getattr(self.request, "_category_pk", None) or data.get("category")
            sub_cat_id  = data.get("sub_category")
            requirements = data.get("requirements", [])

            if not cat_id:
                raise ValidationError("category is required.")
            if not isinstance(requirements, list) or len(requirements) == 0:
                raise ValidationError("requirements must be a non-empty list of {field_name, requirement} objects.")

            # Verify ownership
            self._get_category(cat_id, company)
            if sub_cat_id:
                self._get_sub_category(sub_cat_id, company)

            results = []
            for item in requirements:
                field_name  = item.get("field_name")
                requirement = item.get("requirement")
                if not field_name or not requirement:
                    raise ValidationError("Each item must have 'field_name' and 'requirement'.")

                # Upsert: update existing or create new
                lookup = {"field_name": field_name}
                if sub_cat_id:
                    lookup["sub_category_id"] = sub_cat_id
                    lookup["category"]        = None
                else:
                    lookup["category_id"]  = cat_id
                    lookup["sub_category"] = None

                instance, created = AssetFieldRequirement.objects.update_or_create(
                    **lookup,
                    defaults={"requirement": requirement},
                )
                action = "CREATE" if created else "UPDATE"
                self.audit_logger.log_action(request=self.request, action=action, instance=instance)
                results.append(AssetFieldRequirementSerializer(instance).data)

            logger.info(
                f"bulk_set_requirements: {len(results)} fields set for category={cat_id} sub_category={sub_cat_id}"
            )
            return results
    
    def delete_requirement(self, pk):
        with transaction.atomic():
            company = self._get_user_company()
            try:
                instance = AssetFieldRequirement.objects.get(pk=pk)
            except AssetFieldRequirement.DoesNotExist:
                raise ValidationError(f"Field requirement with id {pk} not found.")

            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=AssetFieldRequirementSerializer(instance).data
            )
            instance.delete()
            logger.info(f"FieldRequirement {pk} deleted.")
    
    def get_schema(self):
        """
        Returns the complete field schema for a category + optional sub-category.
        Query params: category_id (required), sub_category_id (optional)

        Response shape:
        {
            "category_id": 5,
            "sub_category_id": 12,
            "schema": {
                "brand":           "OPTIONAL",
                "serial_no":       "REQUIRED",
                "registration_no": "REQUIRED",
                "land_area":       "HIDDEN",
                ...
            }
        }
        """
        company     = self._get_user_company()
        cat_id      = self.request.query_params.get("category_id")
        sub_cat_id  = self.request.query_params.get("sub_category_id")

        if not cat_id:
            raise ValidationError("category_id query param is required.")

        category     = self._get_category(cat_id, company)
        sub_category = None
        if sub_cat_id:
            sub_category = self._get_sub_category(sub_cat_id, company)
            # Sanity check: sub-category must belong to the provided category
            if sub_category.category_id != category.id:
                raise ValidationError(
                    "The sub-category does not belong to the provided category."
                )

        schema = AssetFieldRequirement.get_schema_for(category, sub_category)

        return {
            "category_id":     category.id,
            "sub_category_id": sub_category.id if sub_category else None,
            "schema":          schema,
        }