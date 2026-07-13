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
from supplier_management.utils.vendor_match_utils import VendorMatchUtils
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

    def test_items_dropdown_separates_items_from_services(self):
        """A "service" is just an Item with is_service=True, so the Items and
        Services pickers must be disjoint views of the same catalogue."""
        utils = VendorUtils(make_request(self.user, company=self.company))
        items = utils.get_items_dropdown({'is_service': False})
        services = utils.get_items_dropdown({'is_service': True})

        item_ids = {str(r['id']) for r in items}
        service_ids = {str(r['id']) for r in services}

        self.assertIn(str(self.item.id), item_ids)
        self.assertNotIn(str(self.service_item.id), item_ids)   # service kept OUT of Items
        self.assertEqual(service_ids, {str(self.service_item.id)})
        self.assertFalse(item_ids & service_ids)                # disjoint

    def test_items_dropdown_accepts_string_false(self):
        """The frontend sends the flag as the query-string 'false'."""
        utils = VendorUtils(make_request(self.user, company=self.company))
        rows = utils.get_items_dropdown({'is_service': 'false'})
        ids = {str(r['id']) for r in rows}
        self.assertNotIn(str(self.service_item.id), ids)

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


class VendorNestedTagSaveTest(TestCase):
    """Pass 2: the vendor form saves scalars + types + capabilities in ONE
    atomic call, and re-saving from the form must not clobber per-capability
    metadata that was set on the detail tab."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="NT01", company_name="Nested Co", company_short_name="NT",
        )
        cls.user = ERPUserModel.objects.create_superuser(username="nestedadmin", password="x")
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.inv_account = Account.objects.create(
            company=cls.company, code="1001", name="Inventory", account_type="ASSET",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        cls.category = ItemCategory.objects.create(
            company=cls.company, code="NT-CAT", name="NT Category", inventory_account=cls.inv_account,
        )
        cls.sub_category = ItemSubCategory.objects.create(category=cls.category, name="NT Sub")
        cls.item_a = Item.objects.create(
            company=cls.company, sku="NT-A", sub_category=cls.sub_category, name="Cement OPC",
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.item_b = Item.objects.create(
            company=cls.company, sku="NT-B", sub_category=cls.sub_category, name="Rebar 12mm",
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.vtype = VendorType.objects.create(
            company=cls.company, code="SUBCONTRACTOR", name="Subcontractor",
        )
        VendorTypeAttribute.objects.create(
            vendor_type=cls.vtype, key="trade", label="Trade",
            data_type=VendorTypeAttribute.DataType.TEXT, is_required=True,
        )

    def setUp(self):
        cache.clear()

    def _utils(self, data=None):
        return VendorUtils(make_request(self.user, company=self.company, data=data))

    def _base_payload(self, name="Nested Vendor"):
        return {
            'vendor_name': name, 'office_address': 'Dhaka', 'bank_name': 'B',
            'branch_name': 'Br', 'account_name': 'A', 'account_no': '1', 'bank_routing_no': '2',
        }

    def test_create_with_types_and_capabilities_in_one_call(self):
        payload = {
            **self._base_payload(),
            'type_assignments': [
                {'vendor_type': 'SUBCONTRACTOR', 'values': {'trade': 'Masonry'}},
            ],
            'capabilities': [
                {'capability_type': 'ITEM', 'item': str(self.item_a.id)},
                {'capability_type': 'ITEM_CATEGORY', 'item_category': str(self.category.id)},
            ],
        }
        data = self._utils(payload).create_vendor(payload)

        vendor = Vendor.objects.get(id=data['id'])
        self.assertEqual(vendor.type_assignments.count(), 1)
        self.assertEqual(vendor.type_assignments.first().values, {'trade': 'Masonry'})
        self.assertEqual(vendor.capabilities.count(), 2)
        # detail payload carries what the capsules need
        self.assertEqual(len(data['capabilities']), 2)
        self.assertEqual(len(data['type_assignments']), 1)

    def test_create_rolls_back_on_bad_attribute_value(self):
        payload = {
            **self._base_payload(name="Rollback Vendor"),
            # 'trade' is required and missing -> schema validation must fail
            'type_assignments': [{'vendor_type': 'SUBCONTRACTOR', 'values': {}}],
            'capabilities': [{'capability_type': 'ITEM', 'item': str(self.item_a.id)}],
        }
        with self.assertRaises(DRFValidationError):
            self._utils(payload).create_vendor(payload)

        # nothing was written — the vendor itself must be gone too
        self.assertFalse(Vendor.objects.filter(supplier_name="Rollback Vendor").exists())
        self.assertEqual(VendorCapability.objects.filter(item=self.item_a).count(), 0)

    def test_update_preserves_capability_metadata(self):
        """The form only sends targets; price/lead time set on the detail tab
        must survive a re-save (proves match-and-sync, not delete-and-recreate)."""
        create_payload = {
            **self._base_payload(name="Metadata Vendor"),
            'capabilities': [{'capability_type': 'ITEM', 'item': str(self.item_a.id)}],
        }
        data = self._utils(create_payload).create_vendor(create_payload)
        vendor = Vendor.objects.get(id=data['id'])

        # detail-tab edit: set metadata on the link
        cap = vendor.capabilities.get()
        cap.price = Decimal('450.000')
        cap.lead_time_days = 7
        cap.is_preferred = True
        cap.save()

        # re-save from the form with the SAME target (no metadata in payload)
        update_payload = {
            'vendor_name': 'Metadata Vendor',
            'capabilities': [{'capability_type': 'ITEM', 'item': str(self.item_a.id)}],
        }
        self._utils(update_payload).update_vendor(vendor, update_payload)

        cap.refresh_from_db()
        self.assertEqual(cap.price, Decimal('450.000'))
        self.assertEqual(cap.lead_time_days, 7)
        self.assertTrue(cap.is_preferred)

    def test_update_adds_and_removes_tags(self):
        create_payload = {
            **self._base_payload(name="Sync Vendor"),
            'capabilities': [{'capability_type': 'ITEM', 'item': str(self.item_a.id)}],
        }
        data = self._utils(create_payload).create_vendor(create_payload)
        vendor = Vendor.objects.get(id=data['id'])

        # swap item_a out for item_b
        update_payload = {
            'capabilities': [{'capability_type': 'ITEM', 'item': str(self.item_b.id)}],
        }
        self._utils(update_payload).update_vendor(vendor, update_payload)

        targets = set(vendor.capabilities.values_list('item_id', flat=True))
        self.assertEqual(targets, {self.item_b.id})

    def test_update_without_key_leaves_tags_untouched(self):
        create_payload = {
            **self._base_payload(name="Untouched Vendor"),
            'capabilities': [{'capability_type': 'ITEM', 'item': str(self.item_a.id)}],
        }
        data = self._utils(create_payload).create_vendor(create_payload)
        vendor = Vendor.objects.get(id=data['id'])

        # payload omits 'capabilities' entirely -> set must survive
        self._utils({'country': 'BD'}).update_vendor(vendor, {'country': 'BD'})
        self.assertEqual(vendor.capabilities.count(), 1)

    def test_items_dropdown_search_and_uom(self):
        rows = self._utils().get_items_dropdown({'search': 'cement'})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['name'], 'Cement OPC')
        self.assertEqual(rows[0]['uom'], self.uom.id)
        self.assertEqual(rows[0]['uom_symbol'], 'pcs')

    def test_items_dropdown_exposes_category_path(self):
        """The picker labels items as "Category > Sub-category > Item name",
        so the dropdown payload must carry both names."""
        rows = self._utils().get_items_dropdown({'search': 'cement'})
        self.assertEqual(rows[0]['category_name'], 'NT Category')
        self.assertEqual(rows[0]['sub_category_name'], 'NT Sub')

    def test_items_dropdown_ordered_by_category_path(self):
        rows = self._utils().get_items_dropdown({})
        paths = [
            (r['category_name'], r['sub_category_name'], r['name']) for r in rows
        ]
        self.assertEqual(paths, sorted(paths))

    def test_items_dropdown_include_ids_keeps_tagged_items_resolvable(self):
        # searching 'cement' would exclude item_b; include_ids must bring it back
        rows = self._utils().get_items_dropdown(
            {'search': 'cement', 'include_ids': [str(self.item_b.id)]}
        )
        ids = {str(r['id']) for r in rows}
        self.assertIn(str(self.item_a.id), ids)
        self.assertIn(str(self.item_b.id), ids)

    def test_capability_serializer_exposes_category_name(self):
        payload = {
            **self._base_payload(name="Capsule Vendor"),
            'capabilities': [{'capability_type': 'ITEM_CATEGORY', 'item_category': str(self.category.id)}],
        }
        data = self._utils(payload).create_vendor(payload)
        cap = data['capabilities'][0]
        self.assertEqual(cap['item_category_name'], 'NT Category')
        self.assertEqual(cap['target_label'], 'NT Category')

    def test_assignment_serializer_exposes_attribute_schema(self):
        payload = {
            **self._base_payload(name="Schema Vendor"),
            'type_assignments': [{'vendor_type': 'SUBCONTRACTOR', 'values': {'trade': 'Masonry'}}],
        }
        data = self._utils(payload).create_vendor(payload)
        assignment = data['type_assignments'][0]
        self.assertEqual(len(assignment['attributes']), 1)
        self.assertEqual(assignment['attributes'][0]['key'], 'trade')
        self.assertEqual(assignment['attributes'][0]['label'], 'Trade')


class VendorCapabilityMatchTest(TestCase):
    """The RFQ supplier picker asks: "who can deliver THESE items?"

    Matching runs on three tiers — exact item, the item's sub-category, and the
    item's category — so a vendor tagged only with a category still counts.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="MT01", company_name="Match Co", company_short_name="MT",
        )
        cls.other_company = CompanyModelSnapShot.objects.create(
            reference_id="MT02", company_name="Other Co", company_short_name="OT",
        )
        cls.user = ERPUserModel.objects.create_superuser(username="matchadmin", password="x")
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.acct = Account.objects.create(
            company=cls.company, code="1001", name="Inventory", account_type="ASSET",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        # Category "Cement" > sub-category "Bagged" > items OPC / PCC
        cls.cat = ItemCategory.objects.create(
            company=cls.company, code="MT-CAT", name="Cement", inventory_account=cls.acct,
        )
        cls.sub = ItemSubCategory.objects.create(category=cls.cat, name="Bagged")
        # A second category tree, to prove matches don't leak across categories
        cls.cat2 = ItemCategory.objects.create(
            company=cls.company, code="MT-CAT2", name="Steel", inventory_account=cls.acct,
        )
        cls.sub2 = ItemSubCategory.objects.create(category=cls.cat2, name="Bars")

        def _item(sku, name, sub, is_service=False):
            return Item.objects.create(
                company=cls.company, sku=sku, sub_category=sub, name=name,
                base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom, is_service=is_service,
            )

        cls.opc = _item("MT-1", "Cement OPC 53", cls.sub)
        cls.pcc = _item("MT-2", "Cement PCC", cls.sub)
        cls.rebar = _item("MT-3", "Rebar 12mm", cls.sub2)
        cls.haulage = _item("MT-4", "Haulage", cls.sub2, is_service=True)

        # Vendors: exact-item / sub-category / category / service / none
        cls.v_exact = make_vendor(cls.company, name="Exact Vendor")
        cls.v_sub = make_vendor(cls.company, name="Subcat Vendor")
        cls.v_cat = make_vendor(cls.company, name="Category Vendor")
        cls.v_service = make_vendor(cls.company, name="Service Vendor")
        cls.v_none = make_vendor(cls.company, name="Untagged Vendor")

        def _cap(vendor, ctype, **targets):
            return VendorCapability.objects.create(
                vendor=vendor, company=cls.company, capability_type=ctype, **targets,
            )

        _cap(cls.v_exact, 'ITEM', item=cls.opc, is_preferred=True)
        _cap(cls.v_sub, 'ITEM_SUBCATEGORY', item_sub_category=cls.sub)
        _cap(cls.v_cat, 'ITEM_CATEGORY', item_category=cls.cat)
        _cap(cls.v_service, 'SERVICE', item=cls.haulage)

        # A vendor in ANOTHER company tagged with the same item must never appear
        cls.v_other = Vendor.objects.create(
            company=cls.other_company, supplier_name="Foreign Vendor", office_address="X",
            bank_name="B", branch_name="B", account_name="A", account_no="1", bank_routing_no="2",
        )
        VendorCapability.objects.create(
            vendor=cls.v_other, company=cls.other_company,
            capability_type='ITEM', item=cls.opc,
        )

    def setUp(self):
        cache.clear()

    def _match(self, item_ids):
        utils = VendorMatchUtils(make_request(self.user, company=self.company))
        return utils.match_vendors_for_items(self.company, [str(i) for i in item_ids])

    def _by_name(self, result):
        return {v['vendor_name']: v for v in result['suppliers']}

    def test_exact_item_capability_matches(self):
        res = self._by_name(self._match([self.opc.id]))
        v = res['Exact Vendor']
        self.assertEqual(v['matched_count'], 1)
        self.assertEqual(v['match_level'], 'full')
        self.assertEqual(v['matched_items'][0]['via'], 'ITEM')
        self.assertTrue(v['is_preferred_any'])

    def test_subcategory_capability_covers_item_in_it(self):
        res = self._by_name(self._match([self.opc.id]))
        v = res['Subcat Vendor']
        self.assertEqual(v['matched_count'], 1)
        self.assertEqual(v['matched_items'][0]['via'], 'SUBCATEGORY')

    def test_category_capability_covers_item_in_it(self):
        """The payoff of category tagging: tagged 'Cement' -> can deliver 'Cement OPC 53'."""
        res = self._by_name(self._match([self.opc.id]))
        v = res['Category Vendor']
        self.assertEqual(v['matched_count'], 1)
        self.assertEqual(v['matched_items'][0]['via'], 'CATEGORY')

    def test_match_does_not_leak_across_categories(self):
        # Rebar is in the Steel tree; the cement-tagged vendors must NOT cover it.
        res = self._by_name(self._match([self.rebar.id]))
        self.assertEqual(res['Category Vendor']['matched_count'], 0)
        self.assertEqual(res['Subcat Vendor']['matched_count'], 0)
        self.assertEqual(res['Exact Vendor']['matched_count'], 0)

    def test_service_capability_matches_service_item(self):
        res = self._by_name(self._match([self.haulage.id]))
        v = res['Service Vendor']
        self.assertEqual(v['matched_count'], 1)
        self.assertEqual(v['matched_items'][0]['via'], 'ITEM')  # SERVICE reuses the item FK

    def test_coverage_full_vs_partial(self):
        # Both cement items: the category vendor covers both; the exact vendor only OPC.
        res = self._by_name(self._match([self.opc.id, self.pcc.id]))
        self.assertEqual(res['Category Vendor']['matched_count'], 2)
        self.assertEqual(res['Category Vendor']['match_level'], 'full')
        self.assertEqual(res['Category Vendor']['coverage_pct'], 100)

        self.assertEqual(res['Exact Vendor']['matched_count'], 1)
        self.assertEqual(res['Exact Vendor']['match_level'], 'partial')
        self.assertEqual(res['Exact Vendor']['coverage_pct'], 50)

    def test_unmatched_vendors_still_returned(self):
        res = self._by_name(self._match([self.opc.id]))
        v = res['Untagged Vendor']
        self.assertEqual(v['matched_count'], 0)
        self.assertEqual(v['match_level'], 'none')
        self.assertEqual(v['matched_items'], [])

    def test_ordering_full_then_partial_then_none(self):
        result = self._match([self.opc.id, self.pcc.id])
        levels = [v['match_level'] for v in result['suppliers']]
        rank = {'full': 0, 'partial': 1, 'none': 2}
        self.assertEqual(levels, sorted(levels, key=lambda l: rank[l]))
        # the full-coverage category vendor must be first
        self.assertEqual(result['suppliers'][0]['vendor_name'], 'Category Vendor')

    def test_company_scoping(self):
        names = {v['vendor_name'] for v in self._match([self.opc.id])['suppliers']}
        self.assertNotIn('Foreign Vendor', names)

    def test_strongest_via_wins_when_multiple_capabilities_hit(self):
        """Tagging both the exact item AND its category should report the exact match."""
        VendorCapability.objects.create(
            vendor=self.v_cat, company=self.company,
            capability_type='ITEM', item=self.opc,
        )
        res = self._by_name(self._match([self.opc.id]))
        self.assertEqual(res['Category Vendor']['matched_items'][0]['via'], 'ITEM')

    def test_no_items_returns_all_vendors_unmatched(self):
        result = self._match([])
        self.assertEqual(result['items'], [])
        self.assertTrue(all(v['match_level'] == 'none' for v in result['suppliers']))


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
