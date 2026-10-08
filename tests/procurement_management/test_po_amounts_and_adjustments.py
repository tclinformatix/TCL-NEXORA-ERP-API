"""
Purchase Order amounts: arithmetic, backend validation and PO-level adjustments
==============================================================================

Unit
  - every addition / deduction is applied exactly once (line VAT, AIT and discounts inside
    line totals; adjustments only in the grand total; default rates never)
  - adjustment payload parsing, line rules (incl. "only rules touching a changed value"),
    the negative-grand-total rule (legacy data not made worse is allowed)

Write paths (PurchaseOrderUtils / PurchaseOrderLineItemUtils, request plumbing patched)
  - create / update PO: adjustments stored and applied, legacy keys still accepted,
    invalid amounts refused *before* anything is written
  - line create / bulk create / update / delete refused without partial writes
  - submit refuses a negative grand total

Output
  - detail serializer: adjustments, lines_total, totals, deprecated aliases
  - PDF totals rows and Excel summary list each adjustment once and add up to the grand total

Migration 0027
  - "others" + additional discount become adjustment rows with an unchanged grand total
"""

import importlib
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.apps import apps as current_apps
from django.db.migrations.loader import MigrationLoader
from django.db import connection
from django.test import RequestFactory, SimpleTestCase, TestCase

from accounting.models import Account, Currency
from inventory_management.models import Item, ItemCategory, ItemSubCategory, UnitOfMeasure
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderAdjustment, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
)
from procurement.purchase_order.utils.po_amount_rules import (
    POAmountError, grand_total_error, line_amount_errors, parse_adjustments, po_totals,
)
from procurement.purchase_order.utils.purchase_order_line_item_utils import PurchaseOrderLineItemUtils
from procurement.purchase_order.utils.purchase_order_utils import (
    PurchaseOrderUtils, recalculate_po_totals,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Supplier

D = Decimal
TOMORROW = date.today() + timedelta(days=7)


def _line(qty, price, vat='0', ait='0', discount='0', line_no=1):
    return PurchaseOrderLineItems(
        line_no=line_no, ordered_quantity=D(qty), unit_price=D(price),
        value_added_tax_percentage=D(vat), advance_income_tax_percentage=D(ait),
        discount_amount=D(discount),
    )


# ── Pure arithmetic and rules ───────────────────────────────────────────────────


class ArithmeticTests(SimpleTestCase):

    def test_each_addition_and_deduction_is_applied_exactly_once(self):
        lines = [
            _line('21', '400', vat='15', ait='5'),                 # 8,400 + 1,260 − 420 = 9,240
            _line('10', '750', vat='20', ait='10', discount='50'),  # 7,450 + 1,490 − 745 = 8,195 (tax on 7,500 − 50)
        ]
        adjustments = [
            {'name': 'Freight', 'direction': 'ADD', 'amount': D('500')},
            {'name': 'Handling', 'direction': 'ADD', 'amount': D('120.5')},
            {'name': 'Rebate', 'direction': 'DEDUCT', 'amount': D('1000')},
        ]
        t = po_totals(lines, adjustments)

        self.assertEqual(t['subtotal'], D('15900.000'))
        self.assertEqual(t['value_added_tax_amount'], D('2750.000'))
        self.assertEqual(t['advance_income_tax_amount'], D('1165.000'))
        self.assertEqual(t['discount_amount'], D('50.000'))  # line discounts only
        lines_total = D('9240') + D('8195')
        self.assertEqual(t['grand_total'], lines_total + D('620.5') - D('1000'))
        # The same grand total, reached from the gross side: nothing is counted twice.
        self.assertEqual(
            t['grand_total'],
            t['subtotal'] - t['discount_amount'] + t['value_added_tax_amount']
            - t['advance_income_tax_amount'] + D('620.5') - D('1000'),
        )

    def test_header_default_rates_never_reach_the_totals(self):
        po = PurchaseOrder(default_value_added_tax_percentage=D('99'), default_advance_income_tax_percentage=D('50'))
        line = _line('1', '100', vat='15', ait='5')
        line.purchase_order = po
        self.assertEqual(po_totals([line])['grand_total'], D('110.000'))

    def test_half_up_rounding_matches_decimal_at_large_amounts(self):
        # 26,720,781.970 × 15% = 4,008,117.2955 → HALF_UP 4,008,117.296
        t = po_totals([_line('394.72', '67695.536', vat='15')])
        self.assertEqual(t['value_added_tax_amount'], D('4008117.296'))


class AdjustmentParsingTests(SimpleTestCase):

    def test_valid_rows_are_cleaned_and_order_kept(self):
        rows = parse_adjustments([
            {'name': '  Freight ', 'direction': 'add', 'amount': '2000'},
            {'name': 'Rebate', 'direction': 'DEDUCT', 'amount': 50.25},
        ])
        self.assertEqual(rows, [
            {'name': 'Freight', 'direction': 'ADD', 'amount': D('2000'), 'in_item_cost': True},
            {'name': 'Rebate', 'direction': 'DEDUCT', 'amount': D('50.25'), 'in_item_cost': True},
        ])

    def test_every_problem_is_reported(self):
        with self.assertRaises(POAmountError) as ctx:
            parse_adjustments([
                {'name': '', 'direction': 'ADD', 'amount': '1'},
                {'name': 'X', 'direction': 'SIDEWAYS', 'amount': '1'},
                {'name': 'Neg', 'direction': 'ADD', 'amount': '-5'},
                {'name': 'Zero', 'direction': 'DEDUCT', 'amount': '0'},
                {'name': 'Precise', 'direction': 'ADD', 'amount': '1.0001'},
                {'name': 'NaN', 'direction': 'ADD', 'amount': 'abc'},
                'not an object',
            ])
        text = ' '.join(ctx.exception.messages)
        for fragment in ('Adjustment 1: name is required', 'Adjustment 2: direction',
                         'Adjustment 3: amount must be greater than zero',
                         'Adjustment 4: amount must be greater than zero',
                         'Adjustment 5: amount can have at most 3 decimal places',
                         'Adjustment 6: amount must be a number', 'Adjustment 7: must be an object'):
            self.assertIn(fragment, text)

    def test_not_a_list_and_too_many(self):
        with self.assertRaises(POAmountError):
            parse_adjustments({'name': 'x'})
        with self.assertRaises(POAmountError):
            parse_adjustments([{'name': f'A{i}', 'direction': 'ADD', 'amount': '1'} for i in range(51)])


class LineRuleTests(SimpleTestCase):

    def test_discount_cannot_exceed_gross(self):
        errors = line_amount_errors(_line('2', '10', discount='20.001'), label='Line 1')
        self.assertTrue(any('cannot exceed' in e for e in errors), errors)
        self.assertEqual(line_amount_errors(_line('2', '10', discount='20')), [])

    def test_rates_must_be_percentages(self):
        errors = line_amount_errors(_line('1', '1', vat='100.001', ait='-1'))
        self.assertEqual(len(errors), 2)

    def test_only_rules_touching_a_changed_value_run(self):
        legacy = _line('0', '112')  # migrated line with a zero quantity
        self.assertEqual(line_amount_errors(legacy, changed=set()), [])
        self.assertEqual(line_amount_errors(legacy, changed={'value_added_tax_percentage'}), [])
        self.assertTrue(line_amount_errors(legacy, changed={'ordered_quantity'}))

    def test_negative_grand_total_only_refused_when_made_worse(self):
        self.assertIsNone(grand_total_error(D('0')))
        self.assertIsNotNone(grand_total_error(D('-0.001')))
        self.assertIsNone(grand_total_error(D('-5'), current=D('-10')))   # improves
        self.assertIsNone(grand_total_error(D('-10'), current=D('-10')))  # unchanged
        self.assertIsNotNone(grand_total_error(D('-11'), current=D('-10')))


# ── Write paths ─────────────────────────────────────────────────────────────────


class POWritePathBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="ADJ99", company_name="Adjustment Co", company_short_name="ADJ",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="ADJUSR01", company_reference_id="ADJ99",
            employee_full_name="Adj Test User", employee_status="active",
        )
        cls.currency = Currency.objects.create(company=cls.company, code="BDT", name="Taka", symbol="BDT")
        cls.supplier = Supplier.objects.create(
            company=cls.company, supplier_name="Adj Supplier", office_address="Dhaka",
            bank_name="Bank", branch_name="Main", account_name="Acc", account_no="1", bank_routing_no="9",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        inventory = Account.objects.create(
            company=cls.company, code="1001", name="Inventory", account_type="ASSET",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        category = ItemCategory.objects.create(
            company=cls.company, code="ADJ-CAT", name="Adj Category", inventory_account=inventory,
        )
        sub = ItemSubCategory.objects.create(category=category, name="Adj Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="ADJ-SKU-01", sub_category=sub, name="Adj Item",
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )

    def setUp(self):
        request = RequestFactory().post('/')
        request.user = None
        self.request = request
        patches = [
            patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
                  return_value=(self.company, [self.company])),
            patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_location',
                  return_value=(None, [])),
            patch('system_manager.utils.system_manager_utils.SystemManager._check_user_company_permission',
                  return_value=None),
            patch.object(PurchaseOrderUtils, '_get_employee_snapshot', return_value=self.employee),
            patch.object(PurchaseOrderLineItemUtils, '_get_employee_snapshot', return_value=self.employee),
            patch('audit.mixins.AuditLogMixin.log_action', return_value=None),
            patch('procurement.transaction_log.utils.transaction_log_utils.TransactionLogUtils.log', return_value=None),
            # The response serializer's signatory lookups call other services.
            patch('procurement.purchase_order.serializers.purchase_order_serializers.PODetailSerializer.get_signatory_details', return_value={}),
            patch('procurement.purchase_order.serializers.purchase_order_serializers.PODetailSerializer.get_signatory_history', return_value={}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    # helpers

    def po_utils(self):
        return PurchaseOrderUtils(self.request)

    def line_utils(self):
        return PurchaseOrderLineItemUtils(self.request)

    def create_payload(self, lines, **extra):
        payload = {
            'company_id': str(self.company.pk),
            'po_creation_type': 'direct',
            'supplier_id': str(self.supplier.pk),
            'purchase_currency_id': self.currency.pk,
            'exchange_currency_id': self.currency.pk,
            'expected_delivery_date': TOMORROW.isoformat(),
            'delivery_address': 'Dhaka',
            'default_value_added_tax_percentage': '15.000',
            'default_advance_income_tax_percentage': '5.000',
            'line_items': [
                {'item_id': self.item.pk, 'order_unit_id': self.uom.pk, **line} for line in lines
            ],
        }
        payload.update(extra)
        return payload

    def make_po(self, lines=(('10', '100', '15', '5', '0'),), adjustments=()):
        po = PurchaseOrder(
            company=self.company, supplier=self.supplier,
            purchase_currency=self.currency, exchange_currency=self.currency,
            exchange_rate=D('1'), purchaser=self.employee, created_by=self.employee,
            expected_delivery_date=TOMORROW, delivery_address='Addr',
            status=PurchaseOrderStatusChoices.DRAFT,
        )
        po.save()
        for idx, (qty, price, vat, ait, disc) in enumerate(lines, start=1):
            PurchaseOrderLineItems.objects.create(
                purchase_order=po, line_no=idx, item=self.item, order_unit=self.uom,
                ordered_quantity=D(qty), unit_price=D(price), value_added_tax_percentage=D(vat),
                advance_income_tax_percentage=D(ait), discount_amount=D(disc), created_by=self.employee,
            )
        for idx, (name, direction, amount) in enumerate(adjustments, start=1):
            PurchaseOrderAdjustment.objects.create(
                purchase_order=po, sequence=idx, name=name, direction=direction, amount=D(amount),
            )
        recalculate_po_totals(po)
        po.refresh_from_db()
        return po


class CreatePOTests(POWritePathBase):

    def test_adjustments_are_stored_and_applied_once(self):
        response = self.po_utils().create_po(self.create_payload(
            [{'ordered_quantity': '10', 'unit_price': '100', 'value_added_tax_percentage': '15',
              'advance_income_tax_percentage': '5', 'discount_amount': '20'}],
            adjustments=[
                {'name': 'Freight', 'direction': 'ADD', 'amount': '300'},
                {'name': 'Early payment', 'direction': 'DEDUCT', 'amount': '80.5'},
            ],
        ))
        self.assertEqual(response.status_code, 201, response.data)
        po = PurchaseOrder.objects.get(pk=response.data['data']['id'])
        # (1,000 − 20) + 15% − 5% = 980 + 147 − 49 = 1,078 ; + 300 − 80.5
        self.assertEqual(po.grand_total, D('1297.500'))
        self.assertEqual(po.discount_amount, D('20.000'))
        self.assertEqual(po.default_value_added_tax_percentage, D('15.000'))
        self.assertEqual(
            list(po.adjustments.values_list('sequence', 'name', 'direction', 'amount')),
            [(1, 'Freight', 'ADD', D('300.000')), (2, 'Early payment', 'DEDUCT', D('80.500'))],
        )
        data = response.data['data']
        self.assertEqual(data['lines_total'], '1078.000')
        self.assertEqual(data['adjustments_added_total'], '300.000')
        self.assertEqual(data['adjustments_deducted_total'], '80.500')
        self.assertEqual(data['grand_total'], '1297.500')
        # Display breakdown: taxable 980, + VAT 147 = 1,127 after VAT; net payable = grand total.
        self.assertEqual(data['taxable_amount'], '980.000')
        self.assertEqual(data['subtotal_after_vat'], '1127.000')
        self.assertEqual(data['net_payable'], '1297.500')
        self.assertEqual(data['value_added_tax_amount'], '147.000')
        # Deprecated aliases keep an old client's arithmetic right.
        self.assertEqual(data['value_added_tax_percentage'], '15.000')
        self.assertEqual(
            D(data['lines_total']) + D(data['others_additional_particulars_amount'])
            - D(data['additional_discount_amount']),
            D(data['grand_total']),
        )

    def test_legacy_keys_from_older_clients_still_work(self):
        response = self.po_utils().create_po(self.create_payload(
            [{'ordered_quantity': '1', 'unit_price': '1000'}],
            default_value_added_tax_percentage=None, default_advance_income_tax_percentage=None,
            value_added_tax_percentage='7.500',
            others_additional_particulars='Shipping', others_additional_particulars_amount='200',
            additional_discount_amount='50',
        ))
        self.assertEqual(response.status_code, 201, response.data)
        po = PurchaseOrder.objects.get(pk=response.data['data']['id'])
        self.assertEqual(po.default_value_added_tax_percentage, D('7.500'))
        self.assertEqual(
            list(po.adjustments.values_list('name', 'direction', 'amount')),
            [('Shipping', 'ADD', D('200.000')), ('Additional discount', 'DEDUCT', D('50.000'))],
        )
        self.assertEqual(po.grand_total, D('1150.000'))

    def test_invalid_amounts_create_nothing(self):
        before = PurchaseOrder.objects.count()
        response = self.po_utils().create_po(self.create_payload(
            [{'ordered_quantity': '2', 'unit_price': '10', 'discount_amount': '25'}],
        ))
        self.assertEqual(response.status_code, 400)
        self.assertIn('cannot exceed', response.data['error'])

        response = self.po_utils().create_po(self.create_payload(
            [{'ordered_quantity': '1', 'unit_price': '100'}],
            adjustments=[{'name': 'Huge rebate', 'direction': 'DEDUCT', 'amount': '100.001'}],
        ))
        self.assertEqual(response.status_code, 400)
        self.assertIn('grand total negative', response.data['error'])
        self.assertEqual(PurchaseOrder.objects.count(), before)
        self.assertFalse(PurchaseOrderAdjustment.objects.filter(name='Huge rebate').exists())


class UpdatePOTests(POWritePathBase):

    def test_adjustments_replace_and_totals_follow(self):
        po = self.make_po(adjustments=[('Old charge', 'ADD', '10')])
        response = self.po_utils().update_po(po, {
            'default_value_added_tax_percentage': '7.500',  # strings, as the frontend sends
            'adjustments': [
                {'name': 'Freight', 'direction': 'ADD', 'amount': '250.000'},
                {'name': 'Discount', 'direction': 'DEDUCT', 'amount': '100.000'},
            ],
        })
        self.assertEqual(response.status_code, 200, response.data)
        po.refresh_from_db()
        self.assertEqual(po.default_value_added_tax_percentage, D('7.500'))
        self.assertEqual(list(po.adjustments.values_list('name', flat=True)), ['Freight', 'Discount'])
        self.assertEqual(po.grand_total, D('1250.000'))  # 1,100 + 250 − 100
        self.assertEqual([a['name'] for a in response.data['data']['adjustments']], ['Freight', 'Discount'])

    def test_legacy_rate_key_is_accepted(self):
        po = self.make_po()
        response = self.po_utils().update_po(po, {'advance_income_tax_percentage': '2.000'})
        self.assertEqual(response.status_code, 200, response.data)
        po.refresh_from_db()
        self.assertEqual(po.default_advance_income_tax_percentage, D('2.000'))

    def test_omitting_adjustments_leaves_them_alone(self):
        po = self.make_po(adjustments=[('Freight', 'ADD', '10')])
        self.assertEqual(self.po_utils().update_po(po, {'remarks': 'x'}).status_code, 200)
        self.assertEqual(po.adjustments.count(), 1)

    def test_refused_update_changes_nothing(self):
        po = self.make_po(adjustments=[('Freight', 'ADD', '10')])
        response = self.po_utils().update_po(po, {
            'remarks': 'should not be saved',
            'adjustments': [{'name': 'Too much', 'direction': 'DEDUCT', 'amount': '5000'}],
        })
        self.assertEqual(response.status_code, 400)
        po.refresh_from_db()
        self.assertNotEqual(po.remarks, 'should not be saved')
        self.assertEqual(list(po.adjustments.values_list('name', flat=True)), ['Freight'])
        self.assertEqual(po.grand_total, D('1110.000'))

        response = self.po_utils().update_po(po, {'default_value_added_tax_percentage': '101'})
        self.assertEqual(response.status_code, 400)


class LinePathTests(POWritePathBase):

    def test_create_line_refused_without_writing(self):
        po = self.make_po()
        response = self.line_utils().create_line_item(po.pk, {
            'item_id': self.item.pk, 'order_unit_id': self.uom.pk,
            'ordered_quantity': '1', 'unit_price': '10', 'discount_amount': '11',
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(po.line_items.count(), 1)

    def test_bulk_create_is_all_or_nothing(self):
        po = self.make_po()
        good = {'item_id': self.item.pk, 'order_unit_id': self.uom.pk, 'ordered_quantity': '1', 'unit_price': '10'}
        bad = dict(good, discount_amount='999')
        response = self.line_utils().bulk_create_line_items(po.pk, [good, bad])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(po.line_items.count(), 1)

    def test_update_line_checks_only_what_changes(self):
        po = self.make_po()
        line = po.line_items.get()
        PurchaseOrderLineItems.objects.filter(pk=line.pk).update(ordered_quantity=D('0'))  # legacy

        ok = self.line_utils().update_line_item(line.pk, {
            'description': 'remark only', 'ordered_quantity': '0', 'unit_price': '100',
        })
        self.assertEqual(ok.status_code, 200, ok.data)

        refused = self.line_utils().update_line_item(line.pk, {'unit_price': '100', 'discount_amount': '1'})
        self.assertEqual(refused.status_code, 400)  # discount now exceeds a zero gross
        line.refresh_from_db()
        self.assertEqual(line.discount_amount, D('0'))

    def test_delete_refused_when_deduction_would_go_negative(self):
        po = self.make_po(
            lines=(('1', '1000', '0', '0', '0'), ('1', '10', '0', '0', '0')),
            adjustments=[('Rebate', 'DEDUCT', '100')],
        )
        big = po.line_items.get(line_no=1)
        response = self.line_utils().delete_line_item(big.pk)
        self.assertEqual(response.status_code, 400)
        self.assertTrue(PurchaseOrderLineItems.objects.filter(pk=big.pk).exists())

    def test_line_changes_keep_adjustments(self):
        po = self.make_po(adjustments=[('Freight', 'ADD', '50')])
        line = po.line_items.get()
        response = self.line_utils().update_line_item(line.pk, {'ordered_quantity': '20'})
        self.assertEqual(response.status_code, 200, response.data)
        po.refresh_from_db()
        self.assertEqual(po.grand_total, D('2250.000'))  # 2,000 + 300 − 100 + 50


class SubmitTests(POWritePathBase):

    def test_negative_grand_total_cannot_be_submitted(self):
        po = self.make_po(adjustments=[('Rebate', 'DEDUCT', '2000')])  # written past the checks
        with patch('procurement.purchase_order.utils.purchase_order_utils._check_requisition_quantity_ceiling', return_value=[]):
            response = self.po_utils().submit_po(po)
        self.assertEqual(response.status_code, 400)
        self.assertIn('grand total negative', response.data['error'])
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatusChoices.DRAFT)


class ExportTests(POWritePathBase):

    def _context(self, po):
        from procurement.reports.purchase_order.utils import ExportPurchaseOrderUtils
        PurchaseOrder.objects.filter(pk=po.pk).update(status=PurchaseOrderStatusChoices.APPROVED)  # drafts don't export
        with patch('system_manager.signatory_layer.erp_signatory_approval.utils.ERPSignatoryApprovalUtils.get_signatory_details', return_value={}):
            return ExportPurchaseOrderUtils(self.request)._build_context(po.pk)

    def test_pdf_rows_list_each_adjustment_once_and_add_up(self):
        po = self.make_po(
            lines=(('10', '100', '15', '5', '20'),),
            adjustments=[('Freight', 'ADD', '300'), ('Rebate', 'DEDUCT', '80.5')],
        )
        ctx = self._context(po)
        labels = [label for label, _, _ in ctx['totals_rows']]
        self.assertEqual(labels, [
            'Subtotal', 'Less: Line Discounts', 'Taxable Value', 'Add: VAT', 'Subtotal after VAT',
            'Less: AIT (Withheld)', 'Add: Freight', 'Less: Rebate', 'NET PAYABLE',
        ])
        amounts = dict(
            (label, D(v.split(' ', 1)[1].replace(',', ''))) for label, v, _ in ctx['totals_rows']
        )
        # Running subtotals: VAT is charged on the discounted value.
        self.assertEqual(amounts['Taxable Value'], amounts['Subtotal'] - amounts['Less: Line Discounts'])
        self.assertEqual(amounts['Subtotal after VAT'], amounts['Taxable Value'] + amounts['Add: VAT'])
        self.assertEqual(
            amounts['Subtotal after VAT'] - amounts['Less: AIT (Withheld)']
            + amounts['Add: Freight'] - amounts['Less: Rebate'],
            amounts['NET PAYABLE'],
        )
        self.assertEqual(amounts['NET PAYABLE'], po.grand_total)

    def test_excel_summary_includes_every_adjustment_once(self):
        from procurement.reports.purchase_order.excel_export_utils import PurchaseOrderExcelExportUtil
        po = self.make_po(
            lines=(('10', '100', '15', '5', '20'),),
            adjustments=[('Freight', 'ADD', '300'), ('Rebate', 'DEDUCT', '80.5')],
        )
        ctx = self._context(po)
        util = PurchaseOrderExcelExportUtil(title='t', sub_header='s')
        util.build(
            info_data=ctx['info_data'], info_table_header='i', line_items=ctx['excel_rows'],
            line_items_table_header='l', adjustments=ctx['adjustments'], terms_text='',
        )
        ws = util.ws
        value_col = PurchaseOrderExcelExportUtil.COL_LINE_TOTAL
        label_col = PurchaseOrderExcelExportUtil.COL_AIT_PCT
        rows = {ws.cell(r, label_col).value: (r, ws.cell(r, value_col).value) for r in range(1, ws.max_row + 1)}
        self.assertEqual(rows['Add: Freight'][1], 300.0)
        self.assertEqual(rows['Less: Rebate'][1], -80.5)
        grand_formula = rows['NET PAYABLE'][1]
        # Running subtotals are shown but never summed into the net payable.
        self.assertIn('Taxable value', rows)
        self.assertIn('Subtotal after VAT', rows)
        summary_labels = ['Subtotal', 'Less: Line discounts', 'Add: VAT (on discounted value)',
                          'Less: AIT withheld (on discounted value)',
                          'Add: Freight', 'Less: Rebate']
        from openpyxl.utils import get_column_letter
        letter = get_column_letter(value_col)
        for label in summary_labels:
            self.assertEqual(grand_formula.count(f'{letter}{rows[label][0]}'), 1, label)
        summed_cells = grand_formula.split('SUM(', 1)[1].split(')', 1)[0].split(',')
        self.assertEqual(sorted(summed_cells), sorted(f'{letter}{rows[label][0]}' for label in summary_labels))


class MigrationDataMoveTests(POWritePathBase):
    """Runs 0027's data move against rows written through the pre-0027 model."""

    def test_others_and_additional_discount_become_rows_with_unchanged_grand_total(self):
        migration = importlib.import_module('procurement.migrations.0027_purchaseorder_adjustments')
        old_state = MigrationLoader(connection).project_state(
            ('procurement', '0026_purchaseorder_rename_header_tax_rates_to_default')
        )
        OldPO = old_state.apps.get_model('procurement', 'PurchaseOrder')

        po = self.make_po(lines=(('10', '100', '15', '5', '20'),))  # lines total 1,078 today; 1,080 under the old gross tax base
        # As the old code stored it: discount_amount = line discounts + additional discount.
        OldPO.objects.filter(pk=po.pk).update(
            others_additional_particulars='Freight', others_additional_particulars_amount=D('300'),
            additional_discount_amount=D('80.5'), discount_amount=D('100.5'), grand_total=D('1299.5'),
        )
        plain = self.make_po()  # nothing to move

        class Apps:
            @staticmethod
            def get_model(app, name):
                return OldPO if name == 'PurchaseOrder' else current_apps.get_model(app, name)

        migration.forwards(Apps, None)

        po.refresh_from_db()
        self.assertEqual(
            list(po.adjustments.values_list('sequence', 'name', 'direction', 'amount')),
            [(1, 'Freight', 'ADD', D('300.000')), (2, 'Additional discount', 'DEDUCT', D('80.500'))],
        )
        self.assertEqual(po.discount_amount, D('20.000'))
        self.assertEqual(po.grand_total, D('1299.500'))  # 0027 moves data, it never re-prices
        recalculate_po_totals(po)  # today's rule taxes the discounted value (0028 re-prices these)
        self.assertEqual(po.grand_total, D('1297.500'))
        self.assertFalse(plain.adjustments.exists())

        migration.backwards(Apps, None)
        old = OldPO.objects.get(pk=po.pk)
        self.assertEqual(
            (old.others_additional_particulars, old.others_additional_particulars_amount,
             old.additional_discount_amount, old.discount_amount),
            ('Freight', D('300.000'), D('80.500'), D('100.500')),
        )
