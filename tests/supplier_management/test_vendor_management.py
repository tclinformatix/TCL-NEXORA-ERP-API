"""
Vendor Management Tests
=======================
Covers the Supplier -> Vendor redesign at the model / serializer / utils level
(mirroring the service-level strategy of the vendor-bill suite so no live HRM
permission service is needed):

  - SubsidiaryEntity signal still fires for the renamed `Vendor` model
  - Vendor CRUD + pagination + company scoping (VendorUtils)
  - company-scoped name uniqueness (same name across companies OK)
  - dropdown backward-compat (legacy `supplier_name` + new `vendor_name`)
  - VendorType dynamic-attribute schema validation
  - lazy per-company system-type seeding
  - VendorCapability targeting rules (CheckConstraint + serializer) + ItemSupplier sync
"""

from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase
from django.db import IntegrityError, transaction
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError

from snapshot.models import CompanyModelSnapShot
from authentication.models import ERPUserModel
from accounting.subsidiary_ledger_management.models import SubsidiaryEntity, SubsidiaryEntityType
from accounting.models import Account
from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item, ItemSupplier,
)

from supplier_management.models import (
    Vendor, Supplier, VendorType, VendorTypeAttribute, VendorTypeAssignment, VendorCapability,
)
from supplier_management.serializers.vendor_serializers import VendorCreateSerializer
from supplier_management.serializers.vendor_type_serializers import (
    validate_values_against_schema,
)
from supplier_management.serializers.vendor_capability_serializers import (
    VendorCapabilityWriteSerializer,
)
from supplier_management.utils.vendor_utils import VendorUtils
from supplier_management.utils.vendor_type_utils import VendorTypeUtils
from supplier_management.utils.vendor_capability_utils import VendorCapabilityUtils
from supplier_management.utils.supplier_utils import SupplierUtils


def make_request(user, company=None, data=None):
    """Minimal stand-in for a DRF request used by the *Utils classes."""
    return SimpleNamespace(
        user=user,
        query_params={'company_id': str(company.id)} if company else {},
        data=data or {},
        META={},
        build_absolute_uri=lambda *a, **k: 'http://testserver/',
    )


def make_vendor(company, name="Acme", code=None):
    return Vendor.objects.create(
        company=company, supplier_name=name, vendor_code=code, office_address="Dhaka",
        bank_name="Bank", branch_name="Main", account_name="Acc",
        account_no="111", bank_routing_no="999",
    )


class VendorSubsidiaryEntitySignalTest(TestCase):
    """The renamed Vendor model must still auto-register a SubsidiaryEntity."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="VS01", company_name="Signal Co", company_short_name="SC",
        )

    def test_backward_compat_alias(self):
        self.assertIs(Supplier, Vendor)
        self.assertEqual(Vendor.__name__, 'Vendor')

    def test_create_vendor_creates_subsidiary_entity(self):
        vendor = make_vendor(self.company, name="Signal Vendor", code="V-001")
        entity = SubsidiaryEntity.objects.filter(
            company=self.company, object_id=str(vendor.pk),
        ).first()
        self.assertIsNotNone(entity)
        self.assertEqual(entity.entity_type, SubsidiaryEntityType.SUPPLIER)
        self.assertEqual(entity.display_name, "Signal Vendor")
        self.assertEqual(entity.code, "V-001")
        self.assertTrue(entity.is_active)

    def test_update_vendor_updates_subsidiary_display_name(self):
        vendor = make_vendor(self.company, name="Old Name")
        vendor.supplier_name = "New Name"
        vendor.save()
        entity = SubsidiaryEntity.objects.get(object_id=str(vendor.pk))
        self.assertEqual(entity.display_name, "New Name")

    def test_delete_vendor_deactivates_subsidiary_entity(self):
        vendor = make_vendor(self.company, name="To Delete")
        pk = str(vendor.pk)
        vendor.delete()
        entity = SubsidiaryEntity.objects.get(object_id=pk)
        self.assertFalse(entity.is_active)


class VendorUtilsCRUDTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company_a = CompanyModelSnapShot.objects.create(
            reference_id="CA01", company_name="Company A", company_short_name="CA",
        )
        cls.company_b = CompanyModelSnapShot.objects.create(
            reference_id="CB01", company_name="Company B", company_short_name="CB",
        )
        cls.user = ERPUserModel.objects.create_superuser(username="vendoradmin", password="x")

    def setUp(self):
        cache.clear()

    def _utils(self, company, data=None):
        return VendorUtils(make_request(self.user, company=company, data=data))

    def test_create_and_fetch_scoped(self):
        payload = {
            'vendor_name': 'Alpha Traders', 'office_address': 'Dhaka',
            'bank_name': 'B', 'branch_name': 'Br', 'account_name': 'A',
            'account_no': '1', 'bank_routing_no': '2',
        }
        created = self._utils(self.company_a, data=payload).create_vendor(payload)
        self.assertEqual(created['vendor_name'], 'Alpha Traders')
        self.assertEqual(created['supplier_name'], 'Alpha Traders')

        listed = self._utils(self.company_a).fetch_vendors({})
        self.assertEqual(listed['count'], 1)

        # Company B must not see Company A's vendor.
        other = self._utils(self.company_b).fetch_vendors({})
        self.assertEqual(other['count'], 0)

    def test_dropdown_emits_both_keys(self):
        make_vendor(self.company_a, name="DD Vendor")
        rows = self._utils(self.company_a).get_vendor_dropdown()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['supplier_name'], 'DD Vendor')
        self.assertEqual(rows[0]['vendor_name'], 'DD Vendor')

    def test_update_and_detail(self):
        vendor = make_vendor(self.company_a, name="Before")
        utils = self._utils(self.company_a, data={'vendor_name': 'After'})
        updated = utils.update_vendor(vendor, {'vendor_name': 'After'})
        self.assertEqual(updated['vendor_name'], 'After')
        detail = self._utils(self.company_a).get_vendor_detail(vendor.id)
        self.assertEqual(detail['vendor_name'], 'After')
        self.assertIn('type_assignments', detail)
        self.assertIn('capabilities', detail)


class VendorNameUniquenessTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company_a = CompanyModelSnapShot.objects.create(
            reference_id="UA01", company_name="UA", company_short_name="UA",
        )
        cls.company_b = CompanyModelSnapShot.objects.create(
            reference_id="UB01", company_name="UB", company_short_name="UB",
        )

    def test_duplicate_in_same_company_rejected(self):
        make_vendor(self.company_a, name="Dup Co")
        ser = VendorCreateSerializer(
            data={'vendor_name': 'Dup Co', 'office_address': 'x', 'bank_name': 'b',
                  'branch_name': 'b', 'account_name': 'a', 'account_no': '1', 'bank_routing_no': '2'},
            context={'company': self.company_a},
        )
        self.assertFalse(ser.is_valid())
        self.assertIn('vendor_name', ser.errors)

    def test_same_name_different_company_allowed(self):
        make_vendor(self.company_a, name="Shared Co")
        ser = VendorCreateSerializer(
            data={'vendor_name': 'Shared Co', 'office_address': 'x', 'bank_name': 'b',
                  'branch_name': 'b', 'account_name': 'a', 'account_no': '1', 'bank_routing_no': '2'},
            context={'company': self.company_b},
        )
        self.assertTrue(ser.is_valid(), ser.errors)


class VendorTypeSchemaTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="VT01", company_name="VT Co", company_short_name="VT",
        )
        cls.vtype = VendorType.objects.create(
            company=cls.company, code="SUBCONTRACTOR", name="Subcontractor",
        )
        VendorTypeAttribute.objects.create(
            vendor_type=cls.vtype, key="trade", label="Trade",
            data_type=VendorTypeAttribute.DataType.TEXT, is_required=True,
        )
        VendorTypeAttribute.objects.create(
            vendor_type=cls.vtype, key="grade", label="Grade",
            data_type=VendorTypeAttribute.DataType.SELECT, options=["A", "B", "C"],
        )
        VendorTypeAttribute.objects.create(
            vendor_type=cls.vtype, key="crew_size", label="Crew Size",
            data_type=VendorTypeAttribute.DataType.NUMBER,
        )

    def test_valid_values_pass(self):
        cleaned = validate_values_against_schema(
            self.vtype, {'trade': 'Masonry', 'grade': 'A', 'crew_size': '12'}
        )
        self.assertEqual(cleaned['trade'], 'Masonry')
        self.assertEqual(cleaned['grade'], 'A')
        self.assertEqual(cleaned['crew_size'], 12.0)

    def test_missing_required_rejected(self):
        with self.assertRaises(DRFValidationError):
            validate_values_against_schema(self.vtype, {'grade': 'A'})

    def test_bad_select_rejected(self):
        with self.assertRaises(DRFValidationError):
            validate_values_against_schema(self.vtype, {'trade': 'x', 'grade': 'Z'})

    def test_unknown_key_rejected(self):
        with self.assertRaises(DRFValidationError):
            validate_values_against_schema(self.vtype, {'trade': 'x', 'nope': 1})

    def test_multi_type_assignment(self):
        vendor = make_vendor(self.company, name="Multi Vendor")
        supplier_type = VendorType.objects.create(
            company=self.company, code="MATERIAL_SUPPLIER", name="Material Supplier",
        )
        VendorTypeAssignment.objects.create(vendor=vendor, vendor_type=self.vtype, company=self.company, values={'trade': 'x'})
        VendorTypeAssignment.objects.create(vendor=vendor, vendor_type=supplier_type, company=self.company, values={})
        self.assertEqual(vendor.vendor_types.count(), 2)


class LazyTypeSeedingTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="LS01", company_name="LS Co", company_short_name="LS",
        )

    def test_ensure_system_types_seeds_four(self):
        # request is unused by ensure_system_types
        VendorTypeUtils(request=None).ensure_system_types(self.company)
        codes = set(VendorType.objects.filter(company=self.company, is_system=True).values_list('code', flat=True))
        self.assertEqual(codes, {'MATERIAL_SUPPLIER', 'SUBCONTRACTOR', 'TRANSPORTER', 'SERVICE_PROVIDER'})
        # idempotent
        VendorTypeUtils(request=None).ensure_system_types(self.company)
        self.assertEqual(VendorType.objects.filter(company=self.company).count(), 4)


class VendorCapabilityTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="VC01", company_name="VC Co", company_short_name="VC",
        )
        cls.user = ERPUserModel.objects.create_superuser(username="capadmin", password="x")
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.inv_account = Account.objects.create(
            company=cls.company, code="1001", name="Inventory", account_type="ASSET",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        cls.category = ItemCategory.objects.create(
            company=cls.company, code="VC-CAT", name="VC Category", inventory_account=cls.inv_account,
        )
        cls.sub_category = ItemSubCategory.objects.create(category=cls.category, name="VC Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="VC-SKU-01", sub_category=cls.sub_category, name="VC Item",
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.service_item = Item.objects.create(
            company=cls.company, sku="VC-SVC-01", sub_category=cls.sub_category, name="VC Service",
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom, is_service=True,
        )
        cls.vendor = make_vendor(cls.company, name="Cap Vendor")

    def setUp(self):
        cache.clear()

    def test_item_capability_ok(self):
        cap = VendorCapability.objects.create(
            vendor=self.vendor, company=self.company,
            capability_type=VendorCapability.CapabilityType.ITEM, item=self.item,
        )
        self.assertIsNotNone(cap.pk)

    def test_custom_capability_ok(self):
        cap = VendorCapability.objects.create(
            vendor=self.vendor, company=self.company,
            capability_type=VendorCapability.CapabilityType.CUSTOM, custom_label="Site clearing",
        )
        self.assertIsNotNone(cap.pk)

    def test_check_constraint_item_without_target(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                VendorCapability.objects.create(
                    vendor=self.vendor, company=self.company,
                    capability_type=VendorCapability.CapabilityType.ITEM,  # no item
                )

    def test_check_constraint_two_targets(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                VendorCapability.objects.create(
                    vendor=self.vendor, company=self.company,
                    capability_type=VendorCapability.CapabilityType.ITEM,
                    item=self.item, custom_label="also",
                )

    def test_unique_item_per_vendor(self):
        VendorCapability.objects.create(
            vendor=self.vendor, company=self.company,
            capability_type=VendorCapability.CapabilityType.ITEM, item=self.item,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                VendorCapability.objects.create(
                    vendor=self.vendor, company=self.company,
                    capability_type=VendorCapability.CapabilityType.ITEM, item=self.item,
                )

    def test_write_serializer_service_requires_service_item(self):
        ser = VendorCapabilityWriteSerializer(data={
            'capability_type': 'SERVICE', 'item': str(self.item.id),  # not a service
        })
        self.assertFalse(ser.is_valid())
        self.assertIn('item', ser.errors)

    def test_write_serializer_service_ok(self):
        ser = VendorCapabilityWriteSerializer(data={
            'capability_type': 'SERVICE', 'item': str(self.service_item.id),
        })
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_capability_util_item_supplier_sync(self):
        utils = VendorCapabilityUtils(make_request(self.user, company=self.company))
        payload = {
            'capability_type': 'ITEM', 'item': str(self.item.id),
            'is_preferred': True, 'lead_time_days': 5, 'price': '99.500',
            'sync_to_item_supplier': True,
        }
        utils.create_capability(str(self.vendor.id), payload)
        link = ItemSupplier.objects.filter(item=self.item, supplier=self.vendor).first()
        self.assertIsNotNone(link)
        self.assertTrue(link.is_preferred)
        self.assertEqual(link.lead_time_days, 5)
        self.assertEqual(link.last_purchase_price, Decimal('99.500'))


class SupplierDropdownBackCompatTest(TestCase):
    """The legacy SupplierUtils dropdown (consumed by AP/Payment) must keep
    returning `supplier_name` and now also `vendor_name`."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="BC01", company_name="BC Co", company_short_name="BC",
        )
        cls.user = ERPUserModel.objects.create_superuser(username="legacyadmin", password="x")

    def setUp(self):
        cache.clear()

    def test_legacy_dropdown_keys(self):
        make_vendor(self.company, name="Legacy Vendor")
        utils = SupplierUtils(make_request(self.user, company=self.company))
        rows = utils.get_supplier_dropdown()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['supplier_name'], 'Legacy Vendor')
        self.assertEqual(rows[0]['vendor_name'], 'Legacy Vendor')
