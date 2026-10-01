"""
The two compact item lookups Nexora AI uses: `item/search` and
`item/<sku>/rate-history`.

Both exist because `BOQBudgetingLine.boq_item` is a hard FK resolved by **exact
SKU**, so something has to turn the words in a BOQ line ("cement", "20mm stone
chips") into one. What these tests pin is the part that is a judgement rather
than a query:

* search returns *candidates* and says when it truncated, so the caller can tell
  "these are all of them" from "these are the first few" -- which decides
  whether it asks a person to choose or asks them to narrow the term;
* rate history returns this company's **own** evidence, each entry labelled with
  where it came from, so a budget rate can be defended in a review meeting
  rather than having been recalled by a language model.
"""
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase

from inventory_management.manage_inventory.utils.inventory_utils import InventoryUtils
from inventory_management.models import (
    Item,
    ItemCategory,
    ItemSubCategory,
    ItemSupplier,
    UnitOfMeasure,
)
from project_management.budgeting_and_estimation.models import (
    BOQBudgetingHeader,
    BOQBudgetingLine,
    BOQBudgetVersion,
)
from project_management.boq_management.models import BOQHeader, BOQHeaderLineItem
from project_management.models import Project, ProjectType, ProjectWorks
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Supplier


class _FakeRequest:
    """These utils only read `query_params` and the acting user."""

    def __init__(self, params):
        self.query_params = params
        self.user = None
        self.data = {}


class AIItemLookupBase(TestCase):
    def setUp(self):
        self.company = CompanyModelSnapShot.objects.create(
            reference_id='1', company_name='Test Co',
        )
        self.other_company = CompanyModelSnapShot.objects.create(
            reference_id='2', company_name='Other Co',
        )
        self.uom = UnitOfMeasure.objects.create(
            company=self.company, symbol='KG', name='Kilogram',
        )
        self.category = ItemCategory.objects.create(
            company=self.company, code='IC-1', name='Materials',
        )
        self.subcategory = ItemSubCategory.objects.create(
            category=self.category, code='IC-1-1', name='Cementitious',
        )

    def _item(self, sku, name, company=None, active=True, **kwargs):
        return Item.objects.create(
            company=company or self.company, sub_category=self.subcategory,
            name=name, sku=sku, base_uom=self.uom, purchase_uom=self.uom,
            sale_uom=self.uom, is_active=active, **kwargs
        )

    def _utils(self, **params):
        request = _FakeRequest({'company_id': str(self.company.pk), **params})
        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ):
            return InventoryUtils(request)


class SearchItemsTests(AIItemLookupBase):
    def test_matches_on_name_and_sku(self):
        self._item('CEM-OPC-425', 'Cement OPC 42.5N')
        self._item('AGG-CH-20', 'Stone chips 20mm')

        by_name = self._utils(q='cement').search_items()
        self.assertEqual([r['sku'] for r in by_name['results']], ['CEM-OPC-425'])

        by_sku = self._utils(q='AGG-CH').search_items()
        self.assertEqual([r['sku'] for r in by_sku['results']], ['AGG-CH-20'])

    def test_returns_the_fields_a_budget_line_needs_and_no_more(self):
        """Every extra field is context window paid for on a metered model."""
        self._item('CEM-OPC-425', 'Cement OPC 42.5N')
        row = self._utils(q='cement').search_items()['results'][0]
        # `id` is what `update-item` takes, so a caller that found an item by
        # name can correct it without a second lookup.
        self.assertEqual(
            set(row), {'id', 'sku', 'name', 'base_uom', 'sub_category', 'is_service'},
        )
        self.assertEqual(row['base_uom'], 'KG')
        self.assertEqual(row['sub_category'], 'Cementitious')

    def test_other_companies_and_inactive_items_are_not_returned(self):
        self._item('CEM-OPC-425', 'Cement OPC 42.5N')
        self._item('CEM-RETIRED', 'Cement old grade', active=False)
        Item.objects.create(
            company=self.other_company, sub_category=self.subcategory,
            name='Cement somewhere else', sku='CEM-OTHER', base_uom=self.uom,
            purchase_uom=self.uom, sale_uom=self.uom,
        )
        found = self._utils(q='cement').search_items()
        self.assertEqual([r['sku'] for r in found['results']], ['CEM-OPC-425'])

    def test_truncation_is_reported_rather_than_silent(self):
        """A caller that cannot tell a complete list from a clipped one will
        present the first few as though they were the only ones."""
        for index in range(5):
            self._item(f'CEM-{index}', f'Cement grade {index}')

        clipped = self._utils(q='cement', limit='2').search_items()
        self.assertEqual(clipped['count'], 2)
        self.assertTrue(clipped['truncated'])

        whole = self._utils(q='cement', limit='50').search_items()
        self.assertEqual(whole['count'], 5)
        self.assertFalse(whole['truncated'])

    def test_company_is_required(self):
        request = _FakeRequest({})
        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ):
            utils = InventoryUtils(request)
        with self.assertRaises(ValidationError):
            utils.search_items()


class RateHistoryTests(AIItemLookupBase):
    def setUp(self):
        super().setUp()
        self.item = self._item('CEM-OPC-425', 'Cement OPC 42.5N')
        self.supplier = Supplier.objects.create(
            company=self.company, vendor_code='V-1', supplier_name='Shah Cement',
        )

    def test_last_purchase_price_is_reported_with_its_supplier(self):
        ItemSupplier.objects.create(
            item=self.item, supplier=self.supplier,
            last_purchase_price=Decimal('11.500'), is_preferred=True,
        )
        history = self._utils().item_rate_history(self.item.sku)

        self.assertEqual(history['sku'], 'CEM-OPC-425')
        self.assertEqual(history['base_uom'], 'KG')
        entry = history['entries'][0]
        self.assertEqual(entry['source'], 'last_purchase_price')
        self.assertEqual(Decimal(entry['rate']), Decimal('11.500'))
        self.assertIn('Shah Cement', entry['label'])
        self.assertTrue(entry['preferred_supplier'])

    def test_preferred_supplier_is_listed_first(self):
        other = Supplier.objects.create(
            company=self.company, vendor_code='V-2', supplier_name='Seven Rings',
        )
        ItemSupplier.objects.create(
            item=self.item, supplier=other,
            last_purchase_price=Decimal('12.000'), is_preferred=False,
        )
        ItemSupplier.objects.create(
            item=self.item, supplier=self.supplier,
            last_purchase_price=Decimal('11.500'), is_preferred=True,
        )
        entries = self._utils().item_rate_history(self.item.sku)['entries']
        self.assertIn('Shah Cement', entries[0]['label'])

    def test_only_approved_budgets_count_as_evidence(self):
        """A draft budget is somebody's working, not a rate this company has
        agreed to. Quoting one back as precedent would launder a guess."""
        project_type = ProjectType.objects.create(
            company=self.company, type_name='Infrastructure',
        )
        project = Project.objects.create(
            project_name='Bridge', short_name='BR', project_type=project_type,
        )
        work = ProjectWorks.objects.create(project=project, project_work_name='Piling')
        boq = BOQHeader.objects.create(
            project=project, project_work=work, title='Piling BOQ',
        )
        line = BOQHeaderLineItem.objects.create(
            boq_header=boq, reference_to_client_BOQ='4.07.05',
            description='RCC pile', unit=self.uom, item_name='RCC pile',
            quantity=Decimal('1'), rate=Decimal('1'), estimated_cost=Decimal('1'),
        )
        employee = EmployeeModelSnapshot.objects.create(
            employee_id='EMP-1', employee_full_name='Alice',
            employee_status='active', company_reference_id='1',
        )

        for status, rate in (('draft', Decimal('99.000')), ('approved', Decimal('13.250'))):
            header = BOQBudgetingHeader.objects.create(
                boq_header_line=line, title=f'{status} budget',
                status=status, created_by=employee,
            )
            version = BOQBudgetVersion.objects.create(
                budget_header=header, version_no=1, created_by=employee,
            )
            BOQBudgetingLine.objects.create(
                boq_budgeting_header=header, version_id=version,
                boq_item=self.item, boq_item_type='raw_material',
                planned_quantity=Decimal('1'), unit=self.uom,
                planned_rate=rate, planned_cost=rate, consumption=Decimal('0'),
            )

        entries = self._utils().item_rate_history(self.item.sku)['entries']
        budget_rates = [Decimal(e['rate']) for e in entries if e['source'] == 'approved_budget']
        self.assertEqual(budget_rates, [Decimal('13.250')])

    def test_no_history_is_an_empty_list_not_an_error(self):
        """'We have never bought this' is a real answer and the caller acts on
        it -- by asking the user for a rate rather than by apologising."""
        history = self._utils().item_rate_history(self.item.sku)
        self.assertEqual(history['entries'], [])

    def test_unknown_sku_is_refused(self):
        with self.assertRaises(ValidationError):
            self._utils().item_rate_history('NOPE')
