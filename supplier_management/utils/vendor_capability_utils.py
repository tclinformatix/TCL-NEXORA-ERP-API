from django.core.exceptions import ValidationError
from django.db import transaction

from ..models import Vendor, VendorCapability
from snapshot.models import CompanyModelSnapShot
from ..serializers.vendor_capability_serializers import (
    VendorCapabilityListSerializer,
    VendorCapabilityWriteSerializer,
)
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

import logging

logger = logging.getLogger(__name__)


class VendorCapabilityUtils:
    """CRUD for vendor capability tags, with an opt-in one-way sync into the
    inventory-side `ItemSupplier` table."""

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

    def _get_vendor(self, company, vendor_id):
        try:
            return Vendor.objects.get(id=vendor_id, company=company)
        except Vendor.DoesNotExist:
            raise ValidationError(f"Vendor with ID {vendor_id} not found.")

    # ------------------------------------------------------------------ read

    def fetch_capabilities(self, vendor_id):
        company = self._get_user_company()
        vendor = self._get_vendor(company, vendor_id)
        qs = vendor.capabilities.select_related(
            'item', 'item_category', 'item_sub_category', 'uom'
        ).order_by('capability_type', 'created_at')
        return VendorCapabilityListSerializer(qs, many=True).data

    # ----------------------------------------------------------------- writes

    def _truthy(self, value):
        if isinstance(value, bool):
            return value
        return str(value).lower() in ('true', '1', 'yes')

    @transaction.atomic
    def create_capability(self, vendor_id, payload):
        company = self._get_user_company()
        vendor = self._get_vendor(company, vendor_id)

        sync_flag = self._truthy(payload.get('sync_to_item_supplier', False))
        serializer = VendorCapabilityWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = VendorCapability.objects.create(
            vendor=vendor, company=company, **serializer.validated_data
        )
        self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)

        if sync_flag:
            self._sync_to_item_supplier(instance)
        return VendorCapabilityListSerializer(instance).data

    @transaction.atomic
    def update_capability(self, vendor_id, capability_id, payload):
        company = self._get_user_company()
        vendor = self._get_vendor(company, vendor_id)
        try:
            instance = VendorCapability.objects.get(id=capability_id, vendor=vendor)
        except VendorCapability.DoesNotExist:
            raise ValidationError("Capability not found for this vendor.")

        sync_flag = self._truthy(payload.get('sync_to_item_supplier', False))
        serializer = VendorCapabilityWriteSerializer(instance, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self.audit_logger.log_action(request=self.request, action='UPDATE', instance=instance)

        if sync_flag:
            self._sync_to_item_supplier(instance)
        return VendorCapabilityListSerializer(instance).data

    @transaction.atomic
    def delete_capability(self, vendor_id, capability_id):
        company = self._get_user_company()
        vendor = self._get_vendor(company, vendor_id)
        try:
            instance = VendorCapability.objects.get(id=capability_id, vendor=vendor)
        except VendorCapability.DoesNotExist:
            raise ValidationError("Capability not found for this vendor.")
        self.audit_logger.log_action(request=self.request, action='DELETE', instance=instance)
        instance.delete()
        return True, "Capability removed."

    # ------------------------------------------------------- ItemSupplier sync

    def _sync_to_item_supplier(self, capability):
        """One-way upsert of an ITEM/SERVICE capability into the inventory-side
        `ItemSupplier` link. No sync-back (avoids loops). Best-effort: logs and
        swallows errors so capability writes never fail on the sync."""
        if capability.capability_type not in (
            VendorCapability.CapabilityType.ITEM, VendorCapability.CapabilityType.SERVICE
        ) or capability.item_id is None:
            return
        try:
            from inventory_management.models import ItemSupplier
            ItemSupplier.objects.update_or_create(
                item=capability.item, supplier=capability.vendor,
                defaults={
                    'is_preferred': capability.is_preferred,
                    'lead_time_days': capability.lead_time_days,
                    'last_purchase_price': capability.price,
                },
            )
        except Exception:
            logger.warning(
                "Failed to sync VendorCapability %s to ItemSupplier", capability.id, exc_info=True
            )
