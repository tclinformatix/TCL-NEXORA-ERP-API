from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from ..models import Vendor, VendorType, VendorTypeAssignment, VendorCapability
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
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging

logger = logging.getLogger(__name__)


def _looks_like_uuid(value):
    try:
        UUID(str(value))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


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
        if filters.get('is_local_shop') is not None:
            val = filters['is_local_shop']
            if isinstance(val, str):
                val = val.lower() in ('true', '1', 'yes')
            qs = qs.filter(is_local_shop=val)

        qs = qs.order_by('-created_at').distinct()

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = VendorListSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    def get_vendor_detail(self, vendor_id):
        company = self._get_user_company()
        try:
            vendor = self._base_queryset(company).prefetch_related(
                'type_assignments__vendor_type__attributes',
                'capabilities__item',
                'capabilities__item_category',
                'capabilities__item_sub_category',
                'capabilities__uom',
            ).get(id=vendor_id)
        except Vendor.DoesNotExist:
            raise ValidationError(f"Vendor with ID {vendor_id} not found.")
        return VendorDetailSerializer(vendor).data

    def get_vendor_dropdown(self):
        company = self._get_user_company()
        rows = Vendor.objects.filter(company=company, is_active=True).values(
            'id', 'supplier_name', 'is_local_shop'
        ).order_by('supplier_name')
        return [
            {
                'id': r['id'],
                'vendor_name': r['supplier_name'],
                'supplier_name': r['supplier_name'],
                'is_local_shop': r['is_local_shop'],
            }
            for r in rows
        ]

    # --------------------------------------------------------- quick-create

    @transaction.atomic
    def quick_create_local_shop(self, payload):
        """Add (or reuse) a lightweight "local shop" vendor from a purchase form.

        The buyer types a shop name; nothing else is demanded. A case-insensitive
        name match inside the company returns the existing vendor instead of
        creating a near-duplicate, so typing "Rahim Hardware" on a second
        purchase lands on the same party and the same sub-ledger.
        """
        company = self._get_user_company()
        name = (payload.get('vendor_name') or payload.get('supplier_name') or '').strip()
        if not name:
            raise ValidationError("Shop name is required.")

        existing = Vendor.objects.filter(
            company=company, supplier_name__iexact=name,
        ).order_by('created_at').first()
        if existing is not None:
            data = VendorDetailSerializer(existing).data
            data['reused'] = True
            return data

        instance = Vendor.objects.create(
            company=company,
            supplier_name=name,
            contact_no=(payload.get('contact_no') or '').strip() or None,
            office_address=(payload.get('office_address') or payload.get('address') or '').strip(),
            is_local_shop=True,
        )
        self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
        data = VendorDetailSerializer(instance).data
        data['reused'] = False
        return data

    # ----------------------------------------------------------------- writes

    @transaction.atomic
    def create_vendor(self, payload):
        company = self._get_user_company()
        serializer = VendorCreateSerializer(data=payload, context={'company': company})
        serializer.is_valid(raise_exception=True)

        data = dict(serializer.validated_data)
        # Nested tags are declared write-only on the serializer but are not model
        # fields (they collide with the reverse accessors), so pop them out.
        type_rows = data.pop('type_assignments', None)
        capability_rows = data.pop('capabilities', None)

        instance = Vendor.objects.create(company=company, **data)

        # Inside the same atomic block: an invalid attribute value or capability
        # target rolls the whole vendor back rather than leaving a half-tagged row.
        if type_rows is not None:
            self._sync_type_assignments(instance, company, type_rows)
        if capability_rows is not None:
            self._sync_capabilities(instance, company, capability_rows)

        self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
        return VendorDetailSerializer(instance).data

    @transaction.atomic
    def update_vendor(self, vendor, payload):
        previous = VendorDetailSerializer(vendor).data
        serializer = VendorUpdateSerializer(
            vendor, data=payload, partial=True, context={'company': vendor.company}
        )
        serializer.is_valid(raise_exception=True)

        type_rows = serializer.validated_data.pop('type_assignments', None)
        capability_rows = serializer.validated_data.pop('capabilities', None)

        instance = serializer.save()

        # Omitting a key leaves that set untouched; sending it syncs the set.
        if type_rows is not None:
            self._sync_type_assignments(instance, instance.company, type_rows)
        if capability_rows is not None:
            self._sync_capabilities(instance, instance.company, capability_rows)

        instance.refresh_from_db()
        changes = self.audit_logger._get_changes(
            new_data=VendorDetailSerializer(instance).data, old_data=previous
        )
        self.audit_logger.log_action(request=self.request, action='UPDATE', instance=instance, changes=changes)
        return VendorDetailSerializer(instance).data

    # ------------------------------------------------------------ tag syncers

    def _resolve_vendor_type(self, company, ref):
        """Resolve a vendor type by UUID or by code, company-scoped."""
        if not ref:
            raise ValidationError("vendor_type is required for each type assignment.")
        vendor_type = VendorType.objects.filter(id=ref, company=company).first() \
            if _looks_like_uuid(ref) else None
        if vendor_type is None:
            vendor_type = VendorType.objects.filter(code=ref, company=company).first()
        if vendor_type is None:
            raise ValidationError(f"Vendor type '{ref}' not found for this company.")
        return vendor_type

    def _sync_type_assignments(self, vendor, company, rows):
        """Match-and-sync the vendor's type assignments against `rows`.

        Matched by vendor_type: existing rows have their `values` refreshed,
        new ones are created, omitted ones are deleted.
        """
        desired = {}
        for row in rows or []:
            vendor_type = self._resolve_vendor_type(company, row.get('vendor_type'))
            desired[vendor_type.id] = (
                vendor_type,
                validate_values_against_schema(vendor_type, row.get('values')),
            )

        existing = {a.vendor_type_id: a for a in vendor.type_assignments.all()}

        for type_id, (vendor_type, values) in desired.items():
            VendorTypeAssignment.objects.update_or_create(
                vendor=vendor, vendor_type=vendor_type,
                defaults={'company': company, 'values': values},
            )
        for type_id, assignment in existing.items():
            if type_id not in desired:
                assignment.delete()

    @staticmethod
    def _capability_key(capability_type, item_id, category_id, sub_category_id, custom_label):
        """Identity of a capability's target. ITEM and SERVICE both hang off
        `item`, and the unique constraint is on (vendor, item), so the item id
        alone identifies the target regardless of which of the two it is."""
        if item_id:
            return ('item', str(item_id))
        if category_id:
            return ('category', str(category_id))
        if sub_category_id:
            return ('sub_category', str(sub_category_id))
        return ('custom', (custom_label or '').strip().lower())

    def _sync_capabilities(self, vendor, company, rows):
        """Match-and-sync the vendor's capability tags against `rows`.

        Rows already present are **left untouched** so per-link metadata edited
        on the detail tab (price / lead time / preferred / uom) survives a later
        re-save from the vendor form, which only sends targets.
        """
        from ..serializers.vendor_capability_serializers import VendorCapabilityWriteSerializer
        from .vendor_capability_utils import VendorCapabilityUtils

        desired = {}
        for row in rows or []:
            serializer = VendorCapabilityWriteSerializer(data=row)
            serializer.is_valid(raise_exception=True)
            validated = serializer.validated_data
            key = self._capability_key(
                validated.get('capability_type'),
                getattr(validated.get('item'), 'id', None),
                getattr(validated.get('item_category'), 'id', None),
                getattr(validated.get('item_sub_category'), 'id', None),
                validated.get('custom_label'),
            )
            desired[key] = (validated, bool(row.get('sync_to_item_supplier')))

        existing = {
            self._capability_key(
                c.capability_type, c.item_id, c.item_category_id,
                c.item_sub_category_id, c.custom_label,
            ): c
            for c in vendor.capabilities.all()
        }

        capability_utils = VendorCapabilityUtils(self.request)
        for key, (validated, sync_flag) in desired.items():
            if key in existing:
                continue  # preserve existing metadata
            capability = VendorCapability.objects.create(
                vendor=vendor, company=company, **validated
            )
            if sync_flag:
                capability_utils._sync_to_item_supplier(capability)

        for key, capability in existing.items():
            if key not in desired:
                capability.delete()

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

        vendor_type = self._resolve_vendor_type(company, payload.get('vendor_type'))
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

    # Page size for the type-to-search item picker. The frontend dropdown runs
    # in `serverSearch` mode, so it always re-queries rather than relying on a
    # fully-loaded catalogue — a small page keeps the payload light.
    ITEM_DROPDOWN_LIMIT = 50

    def get_items_dropdown(self, filters=None):
        """Company-scoped item catalogue for capability tagging, driven by
        server-side search. Direct ORM import (never a cross-module REST call)."""
        from inventory_management.models import Item
        company = self._get_user_company()
        qs = Item.objects.filter(company=company).select_related(
            'base_uom', 'sub_category__category',
        )

        filters = filters or {}
        if filters.get('is_service') is not None:
            val = filters['is_service']
            if isinstance(val, str):
                val = val.lower() in ('true', '1', 'yes')
            qs = qs.filter(is_service=val)
        if filters.get('is_active') is not None:
            val = filters['is_active']
            if isinstance(val, str):
                val = val.lower() in ('true', '1', 'yes')
            qs = qs.filter(is_active=val)
        if filters.get('search'):
            term = filters['search']
            qs = qs.filter(Q(name__icontains=term) | Q(sku__icontains=term))

        # `category_name` / `sub_category_name` let the picker render each item
        # as "Category > Sub-category > Item name". Item -> ItemSubCategory ->
        # ItemCategory (the category is only reachable via the sub-category).
        VALUES = (
            'id', 'sku', 'name', 'is_service', 'base_uom_id', 'base_uom__symbol',
            'sub_category__name', 'sub_category__category__name',
        )
        # Ordered along the same path the label reads, so the list groups naturally.
        ORDERING = ('sub_category__category__name', 'sub_category__name', 'name')

        # Preserve any already-tagged items so the picker can label its existing
        # capsules even when they fall outside the current search page.
        include_ids = filters.get('include_ids') or []
        rows = list(qs.values(*VALUES).order_by(*ORDERING)[:self.ITEM_DROPDOWN_LIMIT])
        if include_ids:
            seen = {str(r['id']) for r in rows}
            extra = (
                Item.objects.filter(company=company, id__in=include_ids)
                .exclude(id__in=[r['id'] for r in rows])
                .values(*VALUES).order_by(*ORDERING)
            )
            rows.extend(r for r in extra if str(r['id']) not in seen)

        return [
            {
                'id': r['id'], 'sku': r['sku'], 'name': r['name'],
                'is_service': r['is_service'],
                'uom': r['base_uom_id'], 'uom_symbol': r['base_uom__symbol'],
                'category_name': r['sub_category__category__name'],
                'sub_category_name': r['sub_category__name'],
            }
            for r in rows
        ]

    def get_categories_dropdown(self, filters=None):
        """Company-scoped item categories + sub-categories for capability tagging."""
        from inventory_management.models import ItemCategory, ItemSubCategory
        company = self._get_user_company()

        cat_qs = ItemCategory.objects.filter(company=company)
        sub_qs = ItemSubCategory.objects.filter(category__company=company)

        search = (filters or {}).get('search')
        if search:
            cat_qs = cat_qs.filter(name__icontains=search)
            sub_qs = sub_qs.filter(name__icontains=search)

        return {
            'categories': list(cat_qs.values('id', 'name').order_by('name')),
            'sub_categories': list(
                sub_qs.values('id', 'name', 'category_id').order_by('name')
            ),
        }
