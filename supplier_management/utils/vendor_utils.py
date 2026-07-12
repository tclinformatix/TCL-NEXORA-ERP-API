from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from ..models import Vendor, VendorType, VendorTypeAssignment
from snapshot.models import CompanyModelSnapShot
from ..serializers.vendor_serializers import (
    VendorListSerializer,
    VendorDetailSerializer,
    VendorCreateSerializer,
    VendorUpdateSerializer,
)
from ..serializers.vendor_type_serializers import (
    VendorTypeAssignmentSerializer,
    validate_values_against_schema,
)
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination

import logging

logger = logging.getLogger(__name__)


class VendorUtils:
    """Business logic for Vendor CRUD + type assignments. Company-scoped."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_user_company(self):
        try:
            return self.user_access_service_utils.get_scoped_company()
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")

    # ------------------------------------------------------------------ read

    def _base_queryset(self, company):
        return Vendor.objects.filter(company=company).select_related('company')

    def fetch_vendors(self, filters=None):
        """Paginated vendor list (honors `Pagination` query params)."""
        company = self._get_user_company()
        qs = self._base_queryset(company).prefetch_related('vendor_types')

        filters = filters or {}
        if filters.get('search'):
            term = filters['search']
            qs = qs.filter(
                Q(supplier_name__icontains=term) |
                Q(vendor_code__icontains=term) |
                Q(contact_no__icontains=term) |
                Q(email__icontains=term) |
                Q(representative__icontains=term)
            )
        if filters.get('country'):
            qs = qs.filter(country__icontains=filters['country'])
        if filters.get('is_foreign') is not None:
            val = filters['is_foreign']
            if isinstance(val, str):
                val = val.lower() in ('true', '1', 'yes')
            qs = qs.filter(is_a_foreign_supplier=val)
        if filters.get('is_active') is not None:
            val = filters['is_active']
            if isinstance(val, str):
                val = val.lower() in ('true', '1', 'yes')
            qs = qs.filter(is_active=val)
        if filters.get('type_code'):
            qs = qs.filter(vendor_types__code=filters['type_code'])

        qs = qs.order_by('-created_at').distinct()

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = VendorListSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    def get_vendor_detail(self, vendor_id):
        company = self._get_user_company()
        try:
            vendor = self._base_queryset(company).prefetch_related(
                'type_assignments__vendor_type',
                'capabilities__item',
                'capabilities__uom',
            ).get(id=vendor_id)
        except Vendor.DoesNotExist:
            raise ValidationError(f"Vendor with ID {vendor_id} not found.")
        return VendorDetailSerializer(vendor).data

    def get_vendor_dropdown(self):
        company = self._get_user_company()
        rows = Vendor.objects.filter(company=company, is_active=True).values(
            'id', 'supplier_name'
        ).order_by('supplier_name')
        return [
            {'id': r['id'], 'vendor_name': r['supplier_name'], 'supplier_name': r['supplier_name']}
            for r in rows
        ]

    # ----------------------------------------------------------------- writes

    @transaction.atomic
    def create_vendor(self, payload):
        company = self._get_user_company()
        serializer = VendorCreateSerializer(data=payload, context={'company': company})
        serializer.is_valid(raise_exception=True)
        instance = Vendor.objects.create(company=company, **serializer.validated_data)
        self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
        return VendorDetailSerializer(instance).data

    @transaction.atomic
    def update_vendor(self, vendor, payload):
        previous = VendorDetailSerializer(vendor).data
        serializer = VendorUpdateSerializer(
            vendor, data=payload, partial=True, context={'company': vendor.company}
        )
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        changes = self.audit_logger._get_changes(
            new_data=VendorDetailSerializer(instance).data, old_data=previous
        )
        self.audit_logger.log_action(request=self.request, action='UPDATE', instance=instance, changes=changes)
        return VendorDetailSerializer(instance).data

    @transaction.atomic
    def delete_vendor(self, vendor):
        """Hard delete. PROTECT FKs from downstream tables raise ProtectedError
        (surfaced as 400 by the view). Use `is_active=False` to deactivate
        instead of deleting a referenced vendor."""
        self.audit_logger.log_action(request=self.request, action='DELETE', instance=vendor)
        vendor.delete()
        return True, "Vendor deleted successfully."

    # ------------------------------------------------------- type assignments

    def _get_vendor(self, company, vendor_id):
        try:
            return self._base_queryset(company).get(id=vendor_id)
        except Vendor.DoesNotExist:
            raise ValidationError(f"Vendor with ID {vendor_id} not found.")

    @transaction.atomic
    def assign_type(self, vendor_id, payload):
        """Assign (or update) a vendor type + its dynamic values on a vendor."""
        company = self._get_user_company()
        vendor = self._get_vendor(company, vendor_id)

        type_ref = payload.get('vendor_type')
        if not type_ref:
            raise ValidationError("vendor_type is required.")
        try:
            vendor_type = VendorType.objects.get(id=type_ref, company=company)
        except (VendorType.DoesNotExist, ValueError, TypeError):
            vendor_type = VendorType.objects.filter(code=type_ref, company=company).first()
            if not vendor_type:
                raise ValidationError("vendor_type not found for this company.")

        cleaned_values = validate_values_against_schema(vendor_type, payload.get('values'))

        assignment, created = VendorTypeAssignment.objects.update_or_create(
            vendor=vendor, vendor_type=vendor_type,
            defaults={'company': company, 'values': cleaned_values},
        )
        self.audit_logger.log_action(
            request=self.request, action='CREATE' if created else 'UPDATE', instance=assignment,
        )
        return VendorTypeAssignmentSerializer(assignment).data

    @transaction.atomic
    def remove_type(self, vendor_id, assignment_id):
        company = self._get_user_company()
        vendor = self._get_vendor(company, vendor_id)
        try:
            assignment = VendorTypeAssignment.objects.get(id=assignment_id, vendor=vendor)
        except VendorTypeAssignment.DoesNotExist:
            raise ValidationError("Type assignment not found for this vendor.")
        self.audit_logger.log_action(request=self.request, action='DELETE', instance=assignment)
        assignment.delete()
        return True, "Vendor type unassigned."

    # ------------------------------------------- cross-module lookups (ORM only)

    def get_items_dropdown(self, filters=None):
        """Company-scoped item catalogue for capability tagging. Direct ORM
        import (never a cross-module REST call)."""
        from inventory_management.models import Item
        company = self._get_user_company()
        qs = Item.objects.filter(company=company).select_related('sub_category')
        filters = filters or {}
        if filters.get('is_service') is not None:
            val = filters['is_service']
            if isinstance(val, str):
                val = val.lower() in ('true', '1', 'yes')
            qs = qs.filter(is_service=val)
        if filters.get('search'):
            term = filters['search']
            qs = qs.filter(Q(name__icontains=term) | Q(sku__icontains=term))
        rows = qs.values('id', 'sku', 'name', 'is_service').order_by('name')[:200]
        return list(rows)

    def get_categories_dropdown(self):
        """Company-scoped item categories + sub-categories for capability tagging."""
        from inventory_management.models import ItemCategory, ItemSubCategory
        company = self._get_user_company()
        categories = list(
            ItemCategory.objects.filter(company=company).values('id', 'name').order_by('name')
        )
        sub_categories = list(
            ItemSubCategory.objects.filter(category__company=company)
            .values('id', 'name', 'category_id').order_by('name')
        )
        return {'categories': categories, 'sub_categories': sub_categories}
