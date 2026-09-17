"""
Procurement analytics: currency normalisation, parity with the reports, and the
refusal to call a missing accounting record a settled balance.

Built on `tests.procurement_management.test_vendor_bill.VendorBillBase` -- the
procurement team's own object graph -- for the same reason the finance tests are
built on the accounting team's ledger. It already satisfies the validation this
subsystem enforces (a PO needs a currency, an exchange currency, a purchaser and
a delivery address; a payable needs an AP account and a config row), and a
dashboard that claims to reconcile with the commitment and payables reports has
to be tested against the graph those reports are tested against.

Three tests here are load-bearing:

`test_a_foreign_currency_order_is_valued_at_its_exchange_rate` is trap 1 of the
procurement domain module. Line prices are stored in the PO's own currency, and
the failure is silent: a USD order at 110 sums as though it were taka, the total
is wrong by two orders of magnitude, and nothing raises. This deployment is
entirely BDT at a rate of 1, so nothing in the live data would ever catch it.

`test_the_flow_totals_match_the_commitment_report` and
`test_the_payables_totals_match_the_ap_aging_report` are section 12: a KPI that
disagrees with the report behind the same filters means the dashboard invented a
rule. They compare against the reports' own output, not against a second copy of
the arithmetic.

`test_an_approved_receipt_without_a_payable_is_named` is the one that matters on
the real data, where it fires on 2,510 rows: goods received, approved, and no
accounting record of the liability anywhere.
"""

import datetime as dt
from decimal import Decimal
from unittest import mock

from accounting.models import Currency
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteStatus,
)
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
)
from procurement.purchase_payable.models import PayableStatus
from snapshot.models import CompanyModelSnapShot
from supplier_management.models import Supplier
from tests.procurement_management.test_vendor_bill import VendorBillBase

from analytics.procurement.payables import SupplierPayables
from analytics.procurement.prices import PriceMovers
from analytics.procurement.service import STALE_DAYS, ProcurementService
from analytics.procurement.work import GRANTS, WorkQueue

TODAY = dt.date.today()


class ProcurementServiceTestBase(VendorBillBase):

    def service(self, **params):
        """
        The service over a stubbed context.

        `ERPAnalyticsContext.build` round-trips to HRM over HMAC for the caller's
        grant, and none of these tests are about that transport -- they are about
        what the service does with a scope once it has one.
        """
        context = mock.Mock()
        context.scoped_company_ids = params.get('companies', (self.company.id,))
        context.as_of = params.get('as_of', TODAY)
        context.date_from = params.get('date_from')
        context.date_to = params.get('date_to')
        return ProcurementService(context)

    # ── fixture helpers ──────────────────────────────────────────────────

    def _order(self, po_no, status=PurchaseOrderStatusChoices.APPROVED,
               currency=None, exchange_rate='1.000', expected=None,
               company=None, created=None):
        order = PurchaseOrder(
            company=company or self.company, po_no=po_no, supplier=self.supplier,
            purchase_currency=currency or self.currency,
            exchange_currency=currency or self.currency,
            exchange_rate=Decimal(exchange_rate), purchaser=self.employee,
            created_by=self.employee,
            expected_delivery_date=expected or (TODAY + dt.timedelta(days=30)),
            delivery_address='Addr', status=status,
        )
        order.save()
        if created is not None:
            # `created_at` is auto_now_add, so it can only be set afterwards.
            PurchaseOrder.objects.filter(pk=order.pk).update(created_at=created)
            order.refresh_from_db()
        return order

    def _line(self, order, ordered='10.000', price='100.000',
              received='0.000', billed='0.000', line_no=1):
        return PurchaseOrderLineItems.objects.create(
            purchase_order=order, line_no=line_no, item=self.item,
            order_unit=self.uom, ordered_quantity=Decimal(ordered),
            unit_price=Decimal(price), received_quantity=Decimal(received),
            billed_quantity=Decimal(billed), created_by=self.employee,
        )

    def _receipt(self, order, grn_no, status=GoodsReceiptNoteStatus.APPROVED,
                 receive_date=None):
        """A receipt with no payable record -- the state the live data is in."""
        receipt = GoodsReceiptNote(
            purchase_order=order, warehouse=self.warehouse,
            challan_no=f'CHN-{grn_no}', receive_date=receive_date or TODAY,
            received_by=self.employee, created_by=self.employee, status=status,
            approved_by=(
                self.employee if status == GoodsReceiptNoteStatus.APPROVED else None),
        )
        receipt.save()
        return receipt

    def summary(self, **params):
        return self.service(**params).summary()['data']

    def groups(self, **params):
        return {
            group['key']: group
            for group in self.service(**params).attention()['data']['groups']
        }


class CurrencyTest(ProcurementServiceTestBase):

    def test_a_foreign_currency_order_is_valued_at_its_exchange_rate(self):
        """
        Trap 1. `unit_price` is in the PO's own currency; the base-currency
        value is `qty x price x exchange_rate`. Omit the rate and a USD order
        sums as taka -- silently, with no error and a plausible-looking total.
        """
        usd = Currency.objects.create(
            company=self.company, code='USD', name='Dollar', symbol='$')
        order = self._order('FX-PO-001', currency=usd, exchange_rate='110.000')
        self._line(order, ordered='10.000', price='100.000')

        # The fixture's own PO contributes 100 x 500 at a rate of 1.
        flow = self.summary()['flow']

        self.assertEqual(
            Decimal(flow['committed']),
            Decimal('50000.00') + Decimal('110000.00'),
        )

    def test_the_headline_and_the_status_breakdown_agree(self):
        """
        Two panels, one number. They are computed by different queries -- the
        breakdown groups by status, the flow does not -- and quantizing each
        status before adding them puts the headline a paisa out.
        """
        self._line(self._order('R-PO-001'), ordered='3.000', price='33.333')

        data = self.summary()

        self.assertEqual(
            Decimal(data['orders']['committed_value']),
            Decimal(data['flow']['committed']),
        )


class OrdersTest(ProcurementServiceTestBase):

    def test_a_draft_order_is_not_a_commitment(self):
        """
        DRAFT and PENDING_APPROVAL are outside `COMMITTED_PO_STATES`: nobody has
        agreed a price, so counting them as committed spend overstates what the
        company owes.
        """
        draft = self._order('D-PO-001', status=PurchaseOrderStatusChoices.DRAFT)
        self._line(draft, ordered='10.000', price='1000.000')

        orders = self.summary()['orders']

        self.assertEqual(Decimal(orders['in_flight_value']), Decimal('10000.00'))
        self.assertEqual(Decimal(orders['committed_value']), Decimal('50000.00'))

    def test_a_cancelled_order_is_neither_committed_nor_in_flight(self):
        cancelled = self._order(
            'C-PO-001', status=PurchaseOrderStatusChoices.CANCELLED)
        self._line(cancelled, ordered='10.000', price='1000.000')

        orders = self.summary()['orders']
        groups = {row['key']: row['group'] for row in orders['statuses']}

        self.assertEqual(groups['CANCELLED'], 'closed')
        self.assertEqual(Decimal(orders['committed_value']), Decimal('50000.00'))
        self.assertEqual(Decimal(orders['in_flight_value']), Decimal('0.00'))

    def test_an_order_with_no_lines_is_counted_and_reported(self):
        """
        18 of the 365 orders in the live data carry no line items. They are real
        orders, so they belong in the count; they commit nothing, so they add no
        value; and a line-derived count would lose them without saying so.
        """
        self._order('EMPTY-PO-001')

        orders = self.summary()['orders']

        self.assertEqual(orders['without_lines'], 1)
        self.assertEqual(orders['total_count'], 2)
        self.assertEqual(Decimal(orders['committed_value']), Decimal('50000.00'))


class ReconciliationTest(ProcurementServiceTestBase):
    """The dashboard against the reports, on one object graph."""

    def _report_request(self):
        request = mock.Mock()
        request.query_params = {}
        return request

    def _commitment_totals(self):
        """
        The commitment report's own figures, read from the breakdown rows it
        builds rather than from its formatted cards -- the rows carry raw
        Decimals, and comparing strings would test the formatter.
        """
        from procurement.reports.commitment.utils import CommitmentReport

        with mock.patch(
            'procurement.reports.base.report_context.UserAccessServiceUtils'
        ) as access, mock.patch(
            'procurement.reports.base.report_context.SystemManager'
            '._check_user_company_permission'
        ):
            access.return_value.get_user_company.return_value = (
                self.company, [self.company])
            report = CommitmentReport(self._report_request())
            built = report.build({
                'company_id': str(self.company.pk),
                'date_from': (TODAY - dt.timedelta(days=365)).isoformat(),
                'date_to': (TODAY + dt.timedelta(days=1)).isoformat(),
            })

        vendors = next(
            section for section in built['sections']
            if section.get('header') == 'By Vendor'
        )
        return {
            'committed': sum(row['committed'] for row in vendors['rows']),
            'billed': sum(row['billed'] for row in vendors['rows']),
        }

    def test_the_flow_totals_match_the_commitment_report(self):
        self._line(self._order('REC-PO-001'), ordered='7.000', price='125.500',
                   received='3.000', billed='2.000')

        report = self._commitment_totals()
        flow = self.summary(
            date_from=TODAY - dt.timedelta(days=365),
            date_to=TODAY + dt.timedelta(days=1),
        )['flow']

        self.assertEqual(
            Decimal(flow['committed']),
            Decimal(report['committed']).quantize(Decimal('0.01')),
        )
        self.assertEqual(
            Decimal(flow['billed']),
            Decimal(report['billed']).quantize(Decimal('0.01')),
        )

    def test_the_payables_totals_match_the_ap_aging_report(self):
        """
        The payables report loops per row and skips any whose open amount is
        <= 0; the service clamps each row at zero in SQL. Same arithmetic, one
        query instead of one per row -- and this is what proves it.
        """
        from procurement.reports.payables.utils import PayablesReportUtils

        self._build_approved_grn('P1', received_qty='40.000')
        self._build_approved_grn('P2', received_qty='60.000')

        with mock.patch(
            'procurement.reports.payables.utils.UserAccessServiceUtils'
        ) as access:
            access.return_value.get_scoped_company.return_value = self.company
            aged = PayablesReportUtils(mock.Mock()).ap_aging(as_of=TODAY)

        payables = self.summary()['payables']

        self.assertEqual(
            Decimal(payables['gr_ir_open']),
            Decimal(aged['totals']['gr_ir_total']).quantize(Decimal('0.01')),
        )
        self.assertEqual(
            Decimal(payables['invoiced_open']),
            Decimal(aged['totals']['invoiced_ap_total']).quantize(Decimal('0.01')),
        )

    def test_an_over_billed_payable_never_pushes_the_balance_negative(self):
        """
        A negative open amount is not a credit against another supplier's
        balance. The report drops the row; the clamp must do the same, or one
        over-billed receipt quietly reduces the reported GR-IR exposure.
        """
        _, _, first = self._build_approved_grn('N1', received_qty='40.000')
        _, _, second = self._build_approved_grn('N2', received_qty='10.000')
        second.billed_amount = (second.gross_amount or Decimal('0')) * 3
        second.save(update_fields=['billed_amount'])

        payables = self.summary()['payables']

        self.assertEqual(
            Decimal(payables['gr_ir_open']),
            Decimal(first.gross_amount).quantize(Decimal('0.01')),
        )

    def test_the_series_reconciles_with_the_summary(self):
        """Two endpoints answering one question at different resolutions."""
        self._line(self._order('S-PO-001'), ordered='4.000', price='250.000',
                   received='1.000')

        service = self.service()
        buckets = service.series()['data']['buckets']
        flow = service.summary()['data']['flow']

        self.assertEqual(
            sum(Decimal(bucket['committed']) for bucket in buckets),
            Decimal(flow['committed']),
        )
        self.assertEqual(
            sum(Decimal(bucket['received']) for bucket in buckets),
            Decimal(flow['received']),
        )


class PayablesTest(ProcurementServiceTestBase):

    def test_a_reversed_payable_is_not_an_open_balance(self):
        _, _, payable = self._build_approved_grn('RV1', received_qty='25.000')
        payable.status = PayableStatus.REVERSED
        payable.save(update_fields=['status'])

        payables = self.summary()['payables']

        self.assertEqual(Decimal(payables['gr_ir_open']), Decimal('0.00'))
        self.assertEqual(payables['gr_ir_record_count'], 0)

    def test_a_receipt_with_a_payable_reconciles(self):
        self._build_approved_grn('OK1', received_qty='25.000')

        payables = self.summary()['payables']

        self.assertEqual(payables['receipts_without_payable'], 0)
        self.assertTrue(payables['reconciles'])

    def test_a_receipt_without_a_payable_does_not(self):
        """
        The live data's condition, in one row. Goods received and approved, and
        no payable record: the value is real and the ledger has no liability for
        it. `reconciles` is what stops a zero payables figure reading as "we owe
        nothing".
        """
        self._receipt(self.po, 'ORPHAN-1')

        payables = self.summary()['payables']

        self.assertEqual(Decimal(payables['gr_ir_open']), Decimal('0.00'))
        self.assertEqual(payables['receipts_without_payable'], 1)
        self.assertFalse(payables['reconciles'])


class AttentionTest(ProcurementServiceTestBase):

    def test_an_overdue_short_delivery_is_surfaced(self):
        order = self._order('LATE-PO-001', expected=TODAY - dt.timedelta(days=5))
        self._line(order, ordered='10.000', price='100.000', received='4.000')

        group = self.groups()['deliveries_overdue']

        self.assertEqual(group['count'], 1)
        # 6 outstanding at 100, not the full 10.
        self.assertEqual(Decimal(group['value']), Decimal('600.00'))
        self.assertEqual(group['rows'][0]['title'], 'LATE-PO-001')

    def test_a_fully_received_line_is_not_overdue(self):
        order = self._order('DONE-PO-001', expected=TODAY - dt.timedelta(days=5))
        self._line(order, ordered='10.000', price='100.000', received='10.000')

        self.assertNotIn('deliveries_overdue', self.groups())

    def test_a_short_delivery_not_yet_due_is_not_overdue(self):
        order = self._order('SOON-PO-001', expected=TODAY + dt.timedelta(days=5))
        self._line(order, ordered='10.000', price='100.000')

        self.assertNotIn('deliveries_overdue', self.groups())

    def test_a_draft_order_is_only_stalled_once_it_is_old(self):
        fresh = self._order('NEW-PO-001', status=PurchaseOrderStatusChoices.DRAFT)
        self.assertNotIn('orders_stalled', self.groups())

        PurchaseOrder.objects.filter(pk=fresh.pk).update(
            created_at=dt.datetime.now(dt.timezone.utc)
            - dt.timedelta(days=STALE_DAYS + 1))

        self.assertEqual(self.groups()['orders_stalled']['count'], 1)

    def test_a_draft_receipt_is_surfaced(self):
        """It moves no stock and creates no payable, so it is in none of the figures."""
        self._receipt(self.po, 'DRAFT-1', status=GoodsReceiptNoteStatus.DRAFT)

        group = self.groups()['receipts_draft']

        self.assertEqual(group['count'], 1)

    def test_an_approved_receipt_without_a_payable_is_named(self):
        self._receipt(self.po, 'ORPHAN-2')

        group = self.groups()['receipts_without_payable']

        self.assertEqual(group['count'], 1)
        self.assertEqual(group['severity'], 'danger')

    def test_an_approved_receipt_with_a_payable_is_not(self):
        self._build_approved_grn('WITH-1', received_qty='5.000')

        self.assertNotIn('receipts_without_payable', self.groups())

    def test_a_quiet_queue_returns_no_groups_rather_than_empty_ones(self):
        """
        A zero-count group is noise: five headings reading "0" say nothing and
        push the one that matters off the screen.
        """
        self.assertEqual(self.service().attention()['data']['groups'], [])


class ScopeTest(ProcurementServiceTestBase):

    def _other_company(self):
        company = CompanyModelSnapShot.objects.create(
            reference_id='OTHER99', company_name='Other Co',
            company_short_name='OTH')
        currency = Currency.objects.create(
            company=company, code='BDT', name='Taka', symbol='BDT')
        supplier = Supplier.objects.create(
            company=company, supplier_name='Other Supplier', office_address='Dhaka',
            bank_name='Bank', branch_name='Main', account_name='Acc',
            account_no='222', bank_routing_no='888')
        order = PurchaseOrder(
            company=company, po_no='OTHER-PO-001', supplier=supplier,
            purchase_currency=currency, exchange_currency=currency,
            exchange_rate=Decimal('1.000'), purchaser=self.employee,
            created_by=self.employee,
            expected_delivery_date=TODAY + dt.timedelta(days=10),
            delivery_address='Addr',
            status=PurchaseOrderStatusChoices.APPROVED)
        order.save()
        PurchaseOrderLineItems.objects.create(
            purchase_order=order, line_no=1, item=self.item, order_unit=self.uom,
            ordered_quantity=Decimal('99.000'), unit_price=Decimal('9999.000'),
            created_by=self.employee)
        return company

    def test_another_companys_orders_are_never_included(self):
        self._other_company()

        data = self.summary()

        self.assertEqual(Decimal(data['flow']['committed']), Decimal('50000.00'))
        self.assertEqual(data['orders']['total_count'], 1)

    def test_the_other_companys_own_scope_sees_only_its_own(self):
        other = self._other_company()

        data = self.summary(companies=(other.id,))

        self.assertEqual(
            Decimal(data['flow']['committed']), Decimal('989901.00'))

    def test_no_scope_yields_no_figures_rather_than_all_of_them(self):
        """Fail closed: an empty grant must not fall through to an open query."""
        service = self.service(companies=())

        self.assertFalse(service.summary()['data']['has_scope'])
        self.assertFalse(service.series()['data']['has_scope'])
        self.assertFalse(service.attention()['data']['has_scope'])

    def test_a_receipt_is_scoped_through_its_order_when_its_warehouse_is_orphaned(self):
        """
        Trap 2: a goods receipt has no company FK, and the fixture's warehouse
        has neither a project nor a cost centre -- so the warehouse routes are
        both dead ends and the PO route is the only one that reaches a company.
        Trusting the warehouse alone would drop every receipt here.
        """
        self.assertIsNone(self.warehouse.project_id)
        self.assertIsNone(self.warehouse.cost_center_id)

        self._receipt(self.po, 'SCOPED-1')

        self.assertEqual(self.summary()['payables']['approved_receipts'], 1)


class PriceMoversTest(ProcurementServiceTestBase):
    """
    The fixture's own order is 100 units at 500, raised today -- the current
    window. Each test adds history before the window and reads the move.
    """

    WINDOW = {'date_from': TODAY - dt.timedelta(days=29), 'date_to': TODAY}

    def movers(self, **params):
        context = mock.Mock()
        context.scoped_company_ids = params.get('companies', (self.company.id,))
        context.as_of = TODAY
        context.date_from = params.get('date_from', self.WINDOW['date_from'])
        context.date_to = params.get('date_to', self.WINDOW['date_to'])
        return PriceMovers(context).build()['data']

    def _history(self, po_no, price, days_ago, ordered='100.000', **order):
        created = dt.datetime.combine(
            TODAY - dt.timedelta(days=days_ago), dt.time(12), tzinfo=dt.timezone.utc)
        order = self._order(po_no, created=created, **order)
        self._line(order, ordered=ordered, price=price)
        return order

    def test_a_rise_against_the_baseline_is_measured_and_costed(self):
        self._history('BASE-PO-001', '400.000', days_ago=60)

        rising = self.movers()['rising']

        self.assertEqual(len(rising), 1)
        self.assertEqual(Decimal(rising[0]['baseline_price']), Decimal('400.00'))
        self.assertEqual(Decimal(rising[0]['current_price']), Decimal('500.00'))
        self.assertEqual(Decimal(rising[0]['change_pct']), Decimal('25.0'))
        # 100 extra per unit over the 100 bought this period.
        self.assertEqual(Decimal(rising[0]['impact']), Decimal('10000.00'))

    def test_the_baseline_is_valued_at_its_exchange_rate(self):
        """Trap 1 again: 4 USD at 110 is 440 taka, not 4."""
        usd = Currency.objects.create(
            company=self.company, code='USD', name='Dollar', symbol='$')
        self._history('FX-BASE-001', '4.000', days_ago=60,
                      currency=usd, exchange_rate='110.000')

        rising = self.movers()['rising']

        self.assertEqual(Decimal(rising[0]['baseline_price']), Decimal('440.00'))

    def test_the_average_is_weighted_by_quantity(self):
        """A small top-up at a premium must not move the price like a bulk order."""
        self._history('BULK-PO-001', '400.000', days_ago=60, ordered='900.000')
        self._history('TOPUP-PO-001', '1400.000', days_ago=50, ordered='100.000')

        rising = self.movers()['rising']

        # (900 x 400 + 100 x 1400) / 1000 = 500 -- the same as today.
        self.assertEqual(rising, [])

    def test_a_zero_priced_line_is_not_a_price(self):
        self._history('BASE-PO-002', '400.000', days_ago=60)
        placeholder = self._order('ZERO-PO-001')
        self._line(placeholder, ordered='1000.000', price='0.000')

        rising = self.movers()['rising']

        self.assertEqual(Decimal(rising[0]['current_price']), Decimal('500.00'))

    def test_an_item_bought_only_in_one_window_is_not_compared(self):
        self.assertEqual(self.movers()['items_compared'], 0)

    def test_a_draft_order_is_not_a_price_anyone_agreed(self):
        self._history('DRAFT-BASE-001', '100.000', days_ago=60,
                      status=PurchaseOrderStatusChoices.DRAFT)

        self.assertEqual(self.movers()['items_compared'], 0)

    def test_it_is_one_query(self):
        self._history('BASE-PO-003', '400.000', days_ago=60)

        with self.assertNumQueries(1):
            self.movers()

    def test_no_scope_yields_nothing(self):
        self.assertFalse(self.movers(companies=())['has_scope'])


class SupplierPayablesTest(ProcurementServiceTestBase):

    def payables(self, company_id=None, companies=None):
        context = mock.Mock()
        context.scoped_company_ids = companies or (self.company.id,)
        context.company_id = company_id
        context.as_of = TODAY
        context.request = mock.Mock()
        with mock.patch('procurement.reports.payables.utils.UserAccessServiceUtils'):
            return SupplierPayables(context).build()['data']

    def test_the_totals_are_the_ap_aging_reports(self):
        from procurement.reports.payables.utils import PayablesReportUtils

        self._build_approved_grn('SP1', received_qty='40.000')

        with mock.patch(
            'procurement.reports.payables.utils.UserAccessServiceUtils'
        ) as access:
            access.return_value.get_scoped_company.return_value = self.company
            aged = PayablesReportUtils(mock.Mock()).ap_aging(as_of=TODAY)

        data = self.payables(company_id=str(self.company.id))

        self.assertEqual(
            Decimal(data['gr_ir_total']),
            Decimal(aged['totals']['gr_ir_total']).quantize(Decimal('0.01')))
        self.assertEqual(
            Decimal(data['ap']['total']),
            Decimal(aged['totals']['invoiced_ap_total']).quantize(Decimal('0.01')))
        self.assertEqual(data['suppliers'][0]['label'], self.supplier.supplier_name)

    def test_a_single_company_grant_needs_no_selection(self):
        data = self.payables()

        self.assertNotIn('needs_company', data)
        self.assertEqual(data['bills']['pending_approval']['count'], 0)

    def test_a_wider_grant_must_choose(self):
        data = self.payables(companies=(self.company.id, 'another'))

        self.assertTrue(data['needs_company'])


class WorkQueueTest(ProcurementServiceTestBase):

    def work(self, denied=()):
        context = mock.Mock()
        context.scoped_company_ids = (self.company.id,)
        context.as_of = TODAY
        context.has = lambda feature, action='view': (feature, action) not in denied
        return WorkQueue(context).build()['data']

    def keys(self, **kwargs):
        return {group['key']: group for group in self.work(**kwargs)['groups']}

    def test_a_draft_order_is_work_for_someone_who_can_submit_it(self):
        self._order('WQ-DRAFT-001', status=PurchaseOrderStatusChoices.DRAFT)

        group = self.keys()['po_drafts']

        self.assertEqual(group['count'], 1)
        self.assertEqual(group['params'], {'status': 'DRAFT'})

    def test_and_is_not_offered_to_someone_who_cannot(self):
        self._order('WQ-DRAFT-002', status=PurchaseOrderStatusChoices.DRAFT)

        self.assertNotIn('po_drafts', self.keys(denied={('purchase-order', 'submit')}))

    def test_an_open_payable_is_a_receipt_to_bill(self):
        self._build_approved_grn('WQ1', received_qty='10.000')

        self.assertEqual(self.keys()['receipts_to_bill']['count'], 1)

    def test_a_fully_billed_payable_is_not(self):
        _, _, payable = self._build_approved_grn('WQ2', received_qty='10.000')
        payable.billed_amount = payable.gross_amount
        payable.save(update_fields=['billed_amount'])

        self.assertNotIn('receipts_to_bill', self.keys())

    def test_an_approved_order_awaits_delivery(self):
        self._order('WQ-OPEN-001', status=PurchaseOrderStatusChoices.APPROVED)

        # The fixture's own order is FULLY_RECEIVED, so it is not counted.
        self.assertEqual(self.keys()['orders_to_receive']['count'], 1)

    def test_no_grant_means_no_queries_and_no_groups(self):
        with self.assertNumQueries(0):
            data = self.work(denied=set(GRANTS))

        self.assertEqual(data['groups'], [])

    def test_every_grant_costs_at_most_seven_queries(self):
        with self.assertNumQueries(7):
            self.work()

    def test_held_is_the_cache_fingerprint(self):
        context = mock.Mock()
        context.has = lambda feature, action='view': feature == 'vendor-bill'

        self.assertEqual(
            WorkQueue(context).held(),
            (('vendor-bill', 'create'), ('vendor-bill', 'submit')))
