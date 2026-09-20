"""
Tests for the item-master enrichment (phase 1):
  * UoM conversion CRUD + convert_qty helper
  * Item ↔ Supplier links (add/update/set-preferred/remove + preferred uniqueness)
  * Rich item attributes round-trip
  * Batch / Serial masters guarded by item tracking flags
  * Live low-stock / reorder wired to WarehouseStockBalance
  * DB-level uniqueness backing the serializer checks
"""
from decimal import Decimal

from rest_framework import status
from rest_framework.test import APIRequestFactory
from django.urls import reverse

from supplier_management.models import Supplier
from inventory_management.models import (
    UnitOfMeasure, UoMConversion, Item, ItemSupplier, Batch, SerialNumber,
)
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.stock_management.models import WarehouseStockBalance, StockStatus
from inventory_management.manage_inventory.utils.inventory_utils import InventoryUtils

from .test_item_operations import ItemOperationsTestCase


class ItemMasterEnrichmentTestCase(ItemOperationsTestCase):
    """Builds on the item-operations fixtures (companies, uoms, items, mocks)."""

    def setUp(self):
        super().setUp()

        # A supplier in company_01 for item-supplier link tests.
        self.supplier_01 = Supplier.objects.create(
            company=self.company_01,
            supplier_name="Acme Steel Supply",
            office_address="1 Industrial Rd",
            bank_name="Test Bank",
            branch_name="Main",
            account_name="Acme Steel",
            account_no="0001",
            bank_routing_no="000123",
        )
        self.supplier_02 = Supplier.objects.create(
            company=self.company_01,
            supplier_name="Beta Metals",
            office_address="2 Industrial Rd",
            bank_name="Test Bank",
            branch_name="Main",
            account_name="Beta Metals",
            account_no="0002",
            bank_routing_no="000124",
        )

        # A warehouse + stock balances for low-stock tests.
        self.warehouse = Warehouse.objects.create(code="WH-01", name="Central Store")

    # ====================================================================
    # UOM CONVERSION
    # ====================================================================

    def test_create_uom_conversion_success(self):
        url = reverse('inventory_management:uom-conversion-create-conversion')
        data = {
            'company': str(self.company_01.id),
            'from_uom': str(self.uom_kg.id),
            'to_uom': str(self.uom_piece.id),
            'factor': '40',
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(str(response.data['factor'])), Decimal('40'))

    def test_create_uom_conversion_same_unit_rejected(self):
        url = reverse('inventory_management:uom-conversion-create-conversion')
        data = {'company': str(self.company_01.id), 'from_uom': str(self.uom_kg.id),
                'to_uom': str(self.uom_kg.id), 'factor': '1'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_uom_conversion_zero_factor_rejected(self):
        url = reverse('inventory_management:uom-conversion-create-conversion')
        data = {'company': str(self.company_01.id), 'from_uom': str(self.uom_kg.id),
                'to_uom': str(self.uom_piece.id), 'factor': '0'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_uom_conversion_duplicate_rejected(self):
        UoMConversion.objects.create(
            company=self.company_01, from_uom=self.uom_kg, to_uom=self.uom_piece, factor=Decimal('40'),
        )
        url = reverse('inventory_management:uom-conversion-create-conversion')
        data = {'company': str(self.company_01.id), 'from_uom': str(self.uom_kg.id),
                'to_uom': str(self.uom_piece.id), 'factor': '50'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_convert_qty_direct_and_inverse(self):
        UoMConversion.objects.create(
            company=self.company_01, from_uom=self.uom_kg, to_uom=self.uom_piece, factor=Decimal('40'),
        )
        utils = InventoryUtils(APIRequestFactory().get('/'))

        # direct: 2 kg -> 80 pieces
        self.assertEqual(utils.convert_qty(self.uom_kg, self.uom_piece, 2), Decimal('80'))
        # inverse: 80 pieces -> 2 kg
        self.assertEqual(utils.convert_qty(self.uom_piece, self.uom_kg, 80), Decimal('2'))
        # same unit -> unchanged
        self.assertEqual(utils.convert_qty(self.uom_kg, self.uom_kg, 5), Decimal('5'))

    def test_convert_qty_missing_conversion_raises(self):
        from django.core.exceptions import ValidationError
        utils = InventoryUtils(APIRequestFactory().get('/'))
        with self.assertRaises(ValidationError):
            utils.convert_qty(self.uom_kg, self.uom_liter, 1)

    # ====================================================================
    # ITEM SUPPLIER
    # ====================================================================

    def test_add_supplier_to_item(self):
        url = reverse('inventory_management:item-add-supplier', kwargs={'pk': self.item_steel_rod.id})
        data = {'supplier': str(self.supplier_01.id), 'last_purchase_price': '12.50', 'is_preferred': True}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data['is_preferred'])

    def test_add_duplicate_supplier_rejected(self):
        ItemSupplier.objects.create(item=self.item_steel_rod, supplier=self.supplier_01)
        url = reverse('inventory_management:item-add-supplier', kwargs={'pk': self.item_steel_rod.id})
        data = {'supplier': str(self.supplier_01.id)}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_set_preferred_supplier_demotes_others(self):
        link1 = ItemSupplier.objects.create(item=self.item_steel_rod, supplier=self.supplier_01, is_preferred=True)
        link2 = ItemSupplier.objects.create(item=self.item_steel_rod, supplier=self.supplier_02, is_preferred=False)

        url = reverse('inventory_management:item-set-preferred-supplier', kwargs={'pk': self.item_steel_rod.id})
        response = self.client.post(url, {'link_id': str(link2.id)}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        link1.refresh_from_db()
        link2.refresh_from_db()
        self.assertFalse(link1.is_preferred)
        self.assertTrue(link2.is_preferred)

    def test_add_preferred_supplier_demotes_existing_preferred(self):
        ItemSupplier.objects.create(item=self.item_steel_rod, supplier=self.supplier_01, is_preferred=True)
        url = reverse('inventory_management:item-add-supplier', kwargs={'pk': self.item_steel_rod.id})
        data = {'supplier': str(self.supplier_02.id), 'is_preferred': True}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ItemSupplier.objects.filter(item=self.item_steel_rod, is_preferred=True).count(), 1)

    def test_remove_supplier(self):
        link = ItemSupplier.objects.create(item=self.item_steel_rod, supplier=self.supplier_01)
        url = reverse('inventory_management:item-remove-supplier', kwargs={'pk': self.item_steel_rod.id})
        response = self.client.delete(url, {'link_id': str(link.id)}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(ItemSupplier.objects.filter(id=link.id).exists())

    # ====================================================================
    # RICH ITEM ATTRIBUTES
    # ====================================================================

    def test_create_item_with_rich_attributes(self):
        url = reverse('inventory_management:item-create-item')
        data = {
            'company': str(self.company_01.id),
            'sub_category': str(self.subcat_cement.id),
            'name': 'Rich Item',
            'base_uom': str(self.uom_kg.id),
            'purchase_uom': str(self.uom_kg.id),
            'sale_uom': str(self.uom_kg.id),
            'is_stock_item': True,
            'barcode': '8901234567890',
            'brand': 'TCL',
            'manufacturer': 'TCL Works',
            'hs_code': '7214.20',
            'image_url': 'https://example.com/rich.png',
            'description': 'A richly described item',
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        item = Item.objects.get(id=response.data['id'])  # SKU is auto-generated
        self.assertEqual(item.barcode, '8901234567890')
        self.assertEqual(item.brand, 'TCL')
        self.assertEqual(item.hs_code, '7214.20')

    def test_clone_copies_rich_attributes(self):
        self.item_steel_rod.brand = 'TCL'
        self.item_steel_rod.hs_code = '7214.20'
        self.item_steel_rod.save()

        url = reverse('inventory_management:item-clone-item', kwargs={'pk': self.item_steel_rod.id})
        response = self.client.post(url, {}, format='json')  # SKU auto-generated on clone
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        clone = Item.objects.get(id=response.data['data']['id'])
        self.assertEqual(clone.brand, 'TCL')
        self.assertEqual(clone.hs_code, '7214.20')

    # ====================================================================
    # BATCH / SERIAL
    # ====================================================================

    def test_create_batch_requires_tracking_flag(self):
        url = reverse('inventory_management:batch-create-batch')
        # item_steel_rod is not batch-tracked
        data = {'item': str(self.item_steel_rod.id), 'batch_number': 'B-001'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_batch_success_when_tracked(self):
        self.item_steel_rod.is_batch_tracked = True
        self.item_steel_rod.save()
        url = reverse('inventory_management:batch-create-batch')
        data = {'item': str(self.item_steel_rod.id), 'batch_number': 'B-001'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(Batch.objects.filter(item=self.item_steel_rod, batch_number='B-001').exists())

    def test_duplicate_batch_number_rejected(self):
        self.item_steel_rod.is_batch_tracked = True
        self.item_steel_rod.save()
        Batch.objects.create(company=self.company_01, item=self.item_steel_rod, batch_number='B-001')
        url = reverse('inventory_management:batch-create-batch')
        data = {'item': str(self.item_steel_rod.id), 'batch_number': 'B-001'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_serial_requires_tracking_flag(self):
        url = reverse('inventory_management:serial-create-serial')
        data = {'item': str(self.item_steel_rod.id), 'serial_no': 'SN-001'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_serial_success_when_tracked(self):
        self.item_steel_rod.is_serial_tracked = True
        self.item_steel_rod.save()
        url = reverse('inventory_management:serial-create-serial')
        data = {'item': str(self.item_steel_rod.id), 'serial_no': 'SN-001'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(SerialNumber.objects.filter(item=self.item_steel_rod, serial_no='SN-001').exists())

    # ====================================================================
    # LIVE LOW-STOCK / REORDER
    # ====================================================================

    def _seed_balance(self, item, qty, status_=StockStatus.AVAILABLE):
        return WarehouseStockBalance.objects.create(
            company=self.company_01, item=item, warehouse=self.warehouse,
            stock_status=status_, quantity=Decimal(str(qty)),
            total_value=0, average_unit_cost=0,
        )

    def test_low_stock_lists_items_below_min(self):
        # item_steel_rod has min_stock_level=100; seed 30 AVAILABLE -> below.
        self._seed_balance(self.item_steel_rod, 30)
        # item_cement has min_stock_level=50; seed 500 AVAILABLE -> above.
        self._seed_balance(self.item_cement, 500)

        url = reverse('inventory_management:item-analytics-low-stock-items')
        response = self.client.get(url, {'company_id': str(self.company_01.id)})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        skus = {row['sku'] for row in response.data}
        self.assertIn('STEEL-001', skus)
        self.assertNotIn('CEMENT-001', skus)

        steel = next(r for r in response.data if r['sku'] == 'STEEL-001')
        self.assertEqual(Decimal(str(steel['available_qty'])), Decimal('30'))
        self.assertEqual(Decimal(str(steel['shortfall'])), Decimal('70'))

    def test_low_stock_ignores_quarantine_quantity(self):
        # Only QUARANTINE stock exists -> available is 0 -> item is low.
        self._seed_balance(self.item_steel_rod, 999, StockStatus.QUARANTINE)
        url = reverse('inventory_management:item-analytics-low-stock-items')
        response = self.client.get(url, {'company_id': str(self.company_01.id)})
        skus = {row['sku'] for row in response.data}
        self.assertIn('STEEL-001', skus)

    def test_reorder_suggestions_have_positive_qty(self):
        self._seed_balance(self.item_steel_rod, 30)
        url = reverse('inventory_management:item-analytics-reorder-suggestions')
        response = self.client.get(url, {'company_id': str(self.company_01.id)})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        for row in response.data:
            self.assertGreater(Decimal(str(row['suggested_order_qty'])), Decimal('0'))

    # ====================================================================
    # UOM CONVERSION — FORMULA MODE (safe algebraic engine)
    # ====================================================================

    def test_create_formula_conversion(self):
        url = reverse('inventory_management:uom-conversion-create-conversion')
        data = {
            'company': str(self.company_01.id),
            'from_uom': str(self.uom_kg.id),
            'to_uom': str(self.uom_piece.id),
            'conversion_type': 'FORMULA',
            'formula': 'x * 12',
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['conversion_type'], 'FORMULA')

    def test_formula_conversion_evaluates(self):
        UoMConversion.objects.create(
            company=self.company_01, from_uom=self.uom_kg, to_uom=self.uom_piece,
            conversion_type='FORMULA', formula='x * 12',
        )
        utils = InventoryUtils(APIRequestFactory().get('/'))
        self.assertEqual(utils.convert_qty(self.uom_kg, self.uom_piece, 2), Decimal('24'))

    def test_formula_conversion_with_item_attribute(self):
        # weight->volume by density: liters = kg / density(kg per L). Use item_weight as density.
        self.item_steel_rod.weight = Decimal('0.92')
        self.item_steel_rod.save()
        UoMConversion.objects.create(
            company=self.company_01, from_uom=self.uom_kg, to_uom=self.uom_liter,
            conversion_type='FORMULA', formula='x / item_weight',
        )
        utils = InventoryUtils(APIRequestFactory().get('/'))
        result = utils.convert_qty(self.uom_kg, self.uom_liter, Decimal('92'), item=self.item_steel_rod)
        self.assertEqual(result, Decimal('100'))

    def test_formula_missing_item_attribute_raises(self):
        from django.core.exceptions import ValidationError
        # item_steel_rod has no weight set
        self.item_steel_rod.weight = None
        self.item_steel_rod.save()
        UoMConversion.objects.create(
            company=self.company_01, from_uom=self.uom_kg, to_uom=self.uom_liter,
            conversion_type='FORMULA', formula='x / item_weight',
        )
        utils = InventoryUtils(APIRequestFactory().get('/'))
        with self.assertRaises(ValidationError):
            utils.convert_qty(self.uom_kg, self.uom_liter, 10, item=self.item_steel_rod)

    def test_formula_inverse_path(self):
        UoMConversion.objects.create(
            company=self.company_01, from_uom=self.uom_kg, to_uom=self.uom_liter,
            conversion_type='FORMULA', formula='x / 0.92', inverse_formula='x * 0.92',
        )
        utils = InventoryUtils(APIRequestFactory().get('/'))
        # liter -> kg uses inverse_formula (reverse direction)
        self.assertEqual(utils.convert_qty(self.uom_liter, self.uom_kg, 100), Decimal('92.00'))

    def test_formula_inverse_missing_raises(self):
        from django.core.exceptions import ValidationError
        UoMConversion.objects.create(
            company=self.company_01, from_uom=self.uom_kg, to_uom=self.uom_liter,
            conversion_type='FORMULA', formula='x / 0.92',  # no inverse_formula
        )
        utils = InventoryUtils(APIRequestFactory().get('/'))
        with self.assertRaises(ValidationError):
            utils.convert_qty(self.uom_liter, self.uom_kg, 100)

    def test_malicious_formula_rejected_at_create(self):
        url = reverse('inventory_management:uom-conversion-create-conversion')
        for bad in ['__import__("os").system("x")', 'x.__class__', 'x + "abc"', 'open("f")']:
            data = {
                'company': str(self.company_01.id),
                'from_uom': str(self.uom_kg.id),
                'to_uom': str(self.uom_piece.id),
                'conversion_type': 'FORMULA',
                'formula': bad,
            }
            response = self.client.post(url, data, format='json')
            self.assertEqual(
                response.status_code, status.HTTP_400_BAD_REQUEST,
                msg=f"formula should have been rejected: {bad}",
            )

    def test_formula_required_when_type_formula(self):
        url = reverse('inventory_management:uom-conversion-create-conversion')
        data = {
            'company': str(self.company_01.id),
            'from_uom': str(self.uom_kg.id),
            'to_uom': str(self.uom_piece.id),
            'conversion_type': 'FORMULA',
            # no formula
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_factor_mode_still_exact(self):
        # Default conversion_type FACTOR keeps exact division on inverse.
        UoMConversion.objects.create(
            company=self.company_01, from_uom=self.uom_kg, to_uom=self.uom_piece, factor=Decimal('3'),
        )
        utils = InventoryUtils(APIRequestFactory().get('/'))
        self.assertEqual(utils.convert_qty(self.uom_kg, self.uom_piece, 5), Decimal('15'))
        self.assertEqual(utils.convert_qty(self.uom_piece, self.uom_kg, 15), Decimal('5'))
