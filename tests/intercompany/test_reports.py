"""Phase 7b: I-03 reconciliation (due-from vs due-to with reasons) and I-04 elimination, plus the hub reports."""
from datetime import timedelta
from unittest.mock import patch

from rest_framework.test import APIClient

from accounting.intercompany.models import LinkStatus
from accounting.intercompany.utils import reports as icr
from sales.receivables.utils import settlement_service as ss

from tests.intercompany.base import D, TODAY, IntercompanyTestBase

SAND = 'sand'


class ICReportBase(IntercompanyTestBase):

    def sold(self, quantity='10', price='500', item=SAND):
        """Seller order → delivery → posted invoice. Returns (delivery, invoice)."""
        line = {'item': getattr(self.s, item), 'quantity': D(quantity), 'unit_price': D(price)}
        order = self.approve(self.order(lines=[line]))
        delivery = self.deliver(order, [quantity])
        return delivery, self.invoice([delivery])

    def booked(self, **kw):
        """... and the buyer approves the receipt and posts the bill."""
        delivery, invoice = self.sold(**kw)
        self.approve_grn(delivery.intercompany_link.grn)
        invoice.intercompany_link.refresh_from_db()
        bill = self.post_bill(invoice.intercompany_link.vendor_bill)
        return delivery, invoice, bill

    def seller_receipt(self, amount):
        from accounting.bank_management.models import Bank, BankAccount
        from accounting.receipt_management.models import Receipt
        from customer_management.utils.customer_ledger import customer_entity
        s = self.s
        bank = BankAccount.objects.create(
            bank=Bank.objects.create(company=s.company, name='Seller Bank', short_name='SB', created_by=s.employee),
            company=s.company, tagged_ledger_account=s.bank, currency=s.currency, branch_name='Main',
            account_number='S-1', address='Dhaka', city='Dhaka', zip_code='1212', created_by=s.employee)
        return Receipt.objects.create(
            company=s.company, receipt_type='CUSTOMER', receipt_date=TODAY, bank_account=bank, amount=D(amount),
            currency=s.currency, fx_rate=D('1'), status='POSTED', payer_subsidiary_entity=customer_entity(self.customer))


class ReconciliationTests(ICReportBase):

    def row(self, result, invoice):
        return next(r for r in result.rows if r['invoice_no'] == invoice.invoice_no)

    def test_goods_in_transit_until_the_buyer_books_the_bill(self):
        delivery, invoice = self.sold()                                  # 10 × 500 + 15 % = 5,750
        result = icr.reconcile(self.relation)
        row = self.row(result, invoice)
        self.assertEqual((row['seller_open'], row['buyer_open'], row['difference']), (D('5750'), D('0'), D('5750')))
        self.assertEqual(row['reason'], icr.GOODS_IN_TRANSIT)
        self.assertEqual(result.reasons, [{'reason': 'Goods in transit', 'amount': D('5750')}])
        # The ledger already carries the seller's side (vouchers awaiting posting included).
        self.assertEqual(result.totals['seller_ledger_all'], D('5750.00'))
        self.assertEqual(result.totals['buyer_ledger_all'], D('0'))

        self.approve_grn(delivery.intercompany_link.grn)                 # bill created, still a draft
        row = self.row(icr.reconcile(self.relation), invoice)
        self.assertEqual(row['reason'], icr.BILL_NOT_BOOKED.format(status='draft'))

    def test_booked_bill_agrees_then_cash_in_transit_then_matched(self):
        _, invoice, bill = self.booked()
        result = icr.reconcile(self.relation)
        self.assertEqual(result.totals['difference'], D('0'))
        self.assertEqual(result.totals['buyer_ledger_all'], D('5750.00'))
        self.assertEqual(result.totals['ledger_difference'], D('0'))
        self.assertEqual(self.row(result, invoice)['reason'], '')

        self.pay_bill(bill, '5750')                                      # buyer paid; seller not matched yet
        row = self.row(icr.reconcile(self.relation), invoice)
        self.assertEqual((row['buyer_open'], row['reason']), (D('0'), icr.CASH_IN_TRANSIT))
        self.assertEqual(icr.reconcile(self.relation).totals['buyer_ledger_all'], D('0'))

        receipt = self.seller_receipt('5750')                            # seller banks it, unmatched
        result = icr.reconcile(self.relation)
        self.assertEqual(result.totals['unmatched_receipts'], D('5750'))
        self.assertEqual(sum(r['amount'] for r in result.reasons), D('0'))   # fully explained

        ss.allocate(self.customer, ss.find_item(self.customer, 'invoice', invoice.pk), receipt, '5750',
                    self.s.employee)
        result = icr.reconcile(self.relation)
        self.assertEqual((result.totals['seller_due_from'], result.totals['buyer_due_to']), (D('0'), D('0')))
        self.assertEqual((result.receipts, result.reasons), ([], []))

    def test_amount_difference_and_exception_reasons(self):
        from procurement.vendor_bill.models import VendorBill
        _, invoice, bill = self.booked()
        VendorBill.objects.filter(pk=bill.pk).update(total_payable=D('5700'))
        row = self.row(icr.reconcile(self.relation), invoice)
        self.assertEqual(row['reason'], icr.AMOUNT_DIFFERS.format(invoice='5,750.00', bill='5,700.00'))
        self.assertEqual(row['difference'], D('50'))

        link = invoice.intercompany_link
        link.status, link.message = LinkStatus.EXCEPTION, 'Seller invoice reversed after the bill posted.'
        link.save()
        row = self.row(icr.reconcile(self.relation), invoice)
        self.assertEqual(row['reason'], 'Needs attention: Seller invoice reversed after the bill posted.')

    def test_seller_matched_more_than_the_buyer_paid(self):
        _, invoice, _ = self.booked()
        receipt = self.seller_receipt('1000')
        ss.allocate(self.customer, ss.find_item(self.customer, 'invoice', invoice.pk), receipt, '1000',
                    self.s.employee)
        row = self.row(icr.reconcile(self.relation), invoice)
        self.assertEqual((row['difference'], row['reason']), (D('-1000'), icr.SELLER_AHEAD))

    def test_as_of_before_the_invoice_shows_nothing(self):
        self.booked()
        result = icr.reconcile(self.relation, TODAY - timedelta(days=1))
        self.assertEqual((result.rows, result.totals['seller_due_from']), ([], D('0')))


class EliminationTests(ICReportBase):

    def test_revenue_cost_balances_and_unrealised_profit(self):
        # Sand cost 800 a unit (base stock_in), sold to the buyer at 900: margin 100 a unit.
        _, invoice, bill = self.booked(quantity='10', price='900')
        result = icr.eliminate(self.relation, TODAY, TODAY)
        t = result.totals
        self.assertEqual((t['revenue'], t['cost'], t['margin']), (D('9000.00'), D('8000.00'), D('1000.00')))
        self.assertEqual((t['purchases'], t['timing']), (D('9000.00'), D('0')))
        self.assertEqual((t['due_from'], t['due_to'], t['balance_difference']), (D('10350.00'), D('10350.00'), D('0')))
        # All 10 still in the buyer's store → the whole margin is unrealised.
        self.assertEqual(result.unrealised[0]['held'], D('10'))
        self.assertEqual(t['unrealised'], D('1000.00'))
        debits = sum(e['debit'] for e in result.entries)
        self.assertEqual(debits, sum(e['credit'] for e in result.entries))
        self.assertEqual([e['step'] for e in result.entries], [1, 1, 2, 2, 3, 3])

    def test_goods_used_by_the_buyer_release_the_margin_and_a_loss_is_not_deferred(self):
        from inventory_management.stock_management.models import InventoryStockLedger
        self.booked(quantity='10', price='900')
        row = InventoryStockLedger.objects.filter(company=self.b.company, item=self.buyer_sand).first()
        InventoryStockLedger.objects.create(
            company=self.b.company, movement_type=row.movement_type, stock_status=row.stock_status,
            item=self.buyer_sand, warehouse=row.warehouse, date=TODAY, quantity_in=D('0'), quantity_out=D('6'),
            unit_cost=row.unit_cost)
        self.assertEqual(icr.eliminate(self.relation, TODAY, TODAY).totals['unrealised'], D('400.00'))

        loss = icr.unrealised_profit(self.relation, TODAY)
        self.assertEqual(loss[0]['note'], '')
        self.booked(quantity='10', price='100')                          # sold far below cost
        rows = icr.unrealised_profit(self.relation, TODAY)
        self.assertLess(rows[0]['margin_per_unit'], 0)
        self.assertEqual(rows[0]['unrealised'], D('0'))
        self.assertIn('not deferred', rows[0]['note'])

    def test_unbilled_invoice_is_timing(self):
        self.sold(quantity='2', price='900')
        t = icr.eliminate(self.relation, TODAY, TODAY).totals
        self.assertEqual((t['revenue'], t['purchases'], t['timing']), (D('1800.00'), D('0'), D('1800.00')))


def authenticate(test):
    """An API client for ``test`` signed in as the seller's employee, with both companies granted."""
    test.companies = [test.s.company, test.b.company]
    token = {'valid': True, 'user_id': test.s.employee.employee_id, 'username': 'ic_user',
             'employee_id': test.s.employee.employee_id, 'company_reference_id': test.s.company.reference_id,
             'is_admin': False, 'is_blocked': False, 'is_verified': True, 'is_active': True,
             'is_staff': False, 'is_superuser': False, 'permissions': [], 'groups': []}
    for target, kwargs in (
        ('authentication.client.HRMAuthClient.validate_token', {'return_value': token}),
        ('authentication.user_handler.UserHandler.prepare_user_data',
         {'return_value': {'user_id': test.s.employee.employee_id}}),
        ('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
         {'side_effect': lambda *a, **k: (test.s.company, test.companies)}),
        ('permission_manager.client.HRMPermissionClient.check_user_permission', {'return_value': True}),
    ):
        patcher = patch(target, **kwargs)
        patcher.start()
        test.addCleanup(patcher.stop)
    test.client = APIClient()
    test.client.credentials(HTTP_AUTHORIZATION='Bearer ic-test')


class ReportAPITests(ICReportBase):

    def setUp(self):
        super().setUp()
        authenticate(self)

    def get(self, slug, company=None, status=200, kind='preview', **params):
        response = self.client.get(f'/api/sales/reports/{slug}/{kind}/',
                                   {'company_id': str((company or self.s.company).pk), **params})
        self.assertEqual(response.status_code, status, response.content[:500])
        return response

    def test_both_reports_preview_and_export_from_either_side(self):
        self.booked()
        for company in (self.s.company, self.b.company):
            data = self.get('intercompany-reconciliation', company).json()
            self.assertIn('Seller Co → Buyer Co', data['sub_title'])
            data = self.get('intercompany-elimination', company, date_from=TODAY.isoformat(),
                            date_to=TODAY.isoformat()).json()
            headers = [s.get('header') for s in data['sections']]
            self.assertIn('Proposed elimination entries', headers)
        self.assertEqual(self.get('intercompany-reconciliation', kind='pdf')['Content-Type'], 'application/pdf')
        self.assertIn('spreadsheet', self.get('intercompany-elimination', kind='excel')['Content-Type'])

    def test_relation_lookup_and_access_to_both_sides(self):
        body = self.client.get('/api/sales/reports/lookups/intercompany-relations/',
                               {'company_id': str(self.b.company.pk)}).json()
        self.assertEqual(body['results'], [{'id': str(self.relation.pk), 'label': 'Seller Co → Buyer Co'}])
        self.get('intercompany-reconciliation', intercompany_relation=str(self.relation.pk))

        self.companies = [self.s.company]                                # user lost the buyer company
        data = self.get('intercompany-reconciliation').json()            # nothing visible: empty, with a note
        self.assertIn('no inter-company relation', data['sections'][0]['text'])
        self.get('intercompany-elimination')
        error = self.get('intercompany-reconciliation', status=400,
                         intercompany_relation=str(self.relation.pk)).json()['error']
        self.assertIn('access to both companies', error)

    def test_more_than_one_relation_needs_a_choice(self):
        from accounting.intercompany.models import IntercompanyRelation
        from customer_management.models import Customer
        from tests.sales_management.base import build_world
        third = build_world('IC03', 'THD', 'Third Co')
        self.companies.append(third.company)
        customer = Customer.objects.create(company=self.s.company, customer_name='Third Co',
                                           customer_type='INTERCOMPANY', intercompany_company=third.company)
        IntercompanyRelation.objects.create(
            company=self.s.company, buyer_company=third.company, seller_customer=customer,
            due_from_account=self.due_from, buyer_vendor=self.vendor, due_to_account=self.due_to,
            receiving_warehouse=self.b.warehouse, buyer_agent=self.b.employee)
        error = self.get('intercompany-reconciliation', status=400).json()['error']
        self.assertIn('Select an inter-company relation', error)
        self.get('intercompany-reconciliation', intercompany_relation=str(self.relation.pk))
