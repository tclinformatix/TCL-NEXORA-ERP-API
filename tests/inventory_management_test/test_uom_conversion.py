"""
UoM conversion in transactions — resolver tests
===============================================
Validates that movement lines entered in a non-base unit are converted to the
item's base UoM (the only unit the stock ledger/balance store), reusing the
existing `UoMConversion` master. Covers:
  - forward FACTOR conversion (cartons -> pieces)
  - reverse conversion (apply_inverse when only base->entered is defined)
  - same-UoM and no-UoM are pass-through (backward compatible)
  - a missing conversion is rejected
  - `resolve_line_quantity` payload helper returns (base, entered, uom)
"""

from decimal import Decimal

from django.test import TestCase
from django.core.exceptions import ValidationError

from inventory_management.models import (
    UnitOfMeasure, UoMConversion, ConversionType,
    ItemCategory, ItemSubCategory, Item,
)
from inventory_management.stock_management.utils.uom_resolver import (
    to_base_quantity, resolve_line_quantity,
)
from snapshot.models import CompanyModelSnapShot


class UoMConversionResolverTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="UOM1", company_name="UoM Test Co", company_short_name="UOM",
        )
        cls.piece = UnitOfMeasure.objects.create(company=cls.company, name="Piece", symbol="pcs")
        cls.carton = UnitOfMeasure.objects.create(company=cls.company, name="Carton", symbol="ctn")
        cls.kg = UnitOfMeasure.objects.create(company=cls.company, name="Kilogram", symbol="kg")

        cls.category = ItemCategory.objects.create(
            company=cls.company, code="UOM-CAT", name="UoM Cat",
        )
        cls.sub_category = ItemSubCategory.objects.create(category=cls.category, name="UoM Sub")
        # Base unit is pieces.
        cls.item = Item.objects.create(
            company=cls.company, sku="UOM-SKU", sub_category=cls.sub_category,
            name="UoM Item", base_uom=cls.piece, purchase_uom=cls.carton, sale_uom=cls.piece,
        )
        # 1 carton = 12 pieces (forward: carton -> piece).
        UoMConversion.objects.create(
            company=cls.company, from_uom=cls.carton, to_uom=cls.piece,
            conversion_type=ConversionType.FACTOR, factor=Decimal('12'),
        )

    def test_forward_factor_conversion(self):
        """2 cartons -> 24 pieces via the direct conversion."""
        self.assertEqual(to_base_quantity(self.item, Decimal('2'), self.carton), Decimal('24'))

    def test_same_uom_is_passthrough(self):
        """Entered already in base UoM returns unchanged."""
        self.assertEqual(to_base_quantity(self.item, Decimal('5'), self.piece), Decimal('5'))

    def test_none_uom_is_passthrough(self):
        self.assertEqual(to_base_quantity(self.item, Decimal('7'), None), Decimal('7'))

    def test_reverse_conversion_via_inverse(self):
        """Only base->entered defined (piece->box); entered box resolves via apply_inverse."""
        box = UnitOfMeasure.objects.create(company=self.company, name="Box", symbol="box")
        # 1 piece = 0.25 box  => 1 box = 4 pieces (resolved by inverting the factor).
        UoMConversion.objects.create(
            company=self.company, from_uom=self.piece, to_uom=box,
            conversion_type=ConversionType.FACTOR, factor=Decimal('0.25'),
        )
        self.assertEqual(to_base_quantity(self.item, Decimal('3'), box), Decimal('12'))

    def test_missing_conversion_rejected(self):
        """No conversion between kg and the base unit -> ValidationError."""
        with self.assertRaises(ValidationError):
            to_base_quantity(self.item, Decimal('1'), self.kg)

    def test_resolve_line_quantity_with_entered_uom(self):
        base, entered, uom = resolve_line_quantity(
            self.item, {'entered_quantity': '2', 'entered_uom_id': str(self.carton.pk)},
        )
        self.assertEqual(base, Decimal('24'))
        self.assertEqual(entered, Decimal('2'))
        self.assertEqual(uom, self.carton)

    def test_resolve_line_quantity_base_only(self):
        """No entered_uom -> quantity is taken as the base value, entered_* null."""
        base, entered, uom = resolve_line_quantity(self.item, {'quantity': '15'})
        self.assertEqual(base, Decimal('15'))
        self.assertIsNone(entered)
        self.assertIsNone(uom)
