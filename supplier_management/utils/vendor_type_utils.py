from django.core.exceptions import ValidationError
from django.db import transaction

from ..models import VendorType, VendorTypeAttribute
from snapshot.models import CompanyModelSnapShot
from ..serializers.vendor_type_serializers import (
    VendorTypeListSerializer,
    VendorTypeDetailSerializer,
    VendorTypeCreateSerializer,
    VendorTypeUpdateSerializer,
    VendorTypeAttributeSerializer,
)
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination

import logging

logger = logging.getLogger(__name__)


# Seeded per company on first access so every company gets a sensible starter
# set. `is_system=True` types cannot be deleted.
SYSTEM_VENDOR_TYPES = [
    (VendorType.MATERIAL_SUPPLIER, 'Material Supplier'),
    (VendorType.SUBCONTRACTOR, 'Subcontractor'),
    (VendorType.TRANSPORTER, 'Transporter'),
    (VendorType.SERVICE_PROVIDER, 'Service Provider'),
]


class VendorTypeUtils:
    """CRUD for vendor types and their dynamic attribute schema."""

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

    @transaction.atomic
    def ensure_system_types(self, company):
        """Lazily provision the system vendor types for a company."""
        for code, name in SYSTEM_VENDOR_TYPES:
            VendorType.objects.get_or_create(
                company=company, code=code,
                defaults={'name': name, 'is_system': True, 'is_active': True},
            )

    # ------------------------------------------------------------------ read

    def fetch_types(self, filters=None):
        company = self._get_user_company()
        self.ensure_system_types(company)
        qs = VendorType.objects.filter(company=company).select_related('company')
        filters = filters or {}
        if filters.get('is_active') is not None:
            val = filters['is_active']
            if isinstance(val, str):
                val = val.lower() in ('true', '1', 'yes')
            qs = qs.filter(is_active=val)
        if filters.get('search'):
            qs = qs.filter(name__icontains=filters['search'])
        qs = qs.order_by('name')

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = VendorTypeListSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    def get_type_dropdown(self):
        company = self._get_user_company()
        self.ensure_system_types(company)
        rows = VendorType.objects.filter(company=company, is_active=True).values(
            'id', 'code', 'name'
        ).order_by('name')
        return list(rows)

    def get_type_detail(self, type_id):
        company = self._get_user_company()
        try:
            vendor_type = VendorType.objects.prefetch_related('attributes').get(id=type_id, company=company)
        except VendorType.DoesNotExist:
            raise ValidationError("Vendor type not found.")
        return VendorTypeDetailSerializer(vendor_type).data

    # ----------------------------------------------------------------- writes

    @transaction.atomic
    def create_type(self, payload):
        company = self._get_user_company()
        serializer = VendorTypeCreateSerializer(data=payload, context={'company': company})
        serializer.is_valid(raise_exception=True)
        instance = VendorType.objects.create(company=company, is_system=False, **serializer.validated_data)
        self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
        return VendorTypeDetailSerializer(instance).data

    @transaction.atomic
    def update_type(self, type_id, payload):
        company = self._get_user_company()
        try:
            vendor_type = VendorType.objects.get(id=type_id, company=company)
        except VendorType.DoesNotExist:
            raise ValidationError("Vendor type not found.")
        serializer = VendorTypeUpdateSerializer(vendor_type, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self.audit_logger.log_action(request=self.request, action='UPDATE', instance=instance)
        return VendorTypeDetailSerializer(instance).data

    @transaction.atomic
    def delete_type(self, type_id):
        company = self._get_user_company()
        try:
            vendor_type = VendorType.objects.get(id=type_id, company=company)
        except VendorType.DoesNotExist:
            raise ValidationError("Vendor type not found.")
        if vendor_type.is_system:
            raise ValidationError("System vendor types cannot be deleted. Deactivate it instead.")
        self.audit_logger.log_action(request=self.request, action='DELETE', instance=vendor_type)
        vendor_type.delete()
        return True, "Vendor type deleted."

    # --------------------------------------------------------------- attributes

    @transaction.atomic
    def upsert_attribute(self, type_id, payload, attribute_id=None):
        company = self._get_user_company()
        try:
            vendor_type = VendorType.objects.get(id=type_id, company=company)
        except VendorType.DoesNotExist:
            raise ValidationError("Vendor type not found.")

        data = dict(payload)
        data['vendor_type'] = vendor_type.id
        if attribute_id:
            try:
                attribute = VendorTypeAttribute.objects.get(id=attribute_id, vendor_type=vendor_type)
            except VendorTypeAttribute.DoesNotExist:
                raise ValidationError("Attribute not found on this vendor type.")
            serializer = VendorTypeAttributeSerializer(attribute, data=data, partial=True)
        else:
            serializer = VendorTypeAttributeSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self.audit_logger.log_action(
            request=self.request, action='UPDATE' if attribute_id else 'CREATE', instance=instance,
        )
        return VendorTypeAttributeSerializer(instance).data

    @transaction.atomic
    def delete_attribute(self, type_id, attribute_id):
        company = self._get_user_company()
        try:
            attribute = VendorTypeAttribute.objects.get(
                id=attribute_id, vendor_type__id=type_id, vendor_type__company=company,
            )
        except VendorTypeAttribute.DoesNotExist:
            raise ValidationError("Attribute not found on this vendor type.")
        self.audit_logger.log_action(request=self.request, action='DELETE', instance=attribute)
        attribute.delete()
        return True, "Attribute deleted."
