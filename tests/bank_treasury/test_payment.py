from decimal import Decimal

from django.core.exceptions import ValidationError

from procurement.purchase_payable.models import PayableStatus
from procurement.vendor_bill.models import BillPaymentStatus
from accounting.payment_management.models import (
    Payment, PaymentAllocation, PaymentType, PaymentMethod, PaymentStatus,
)
from accounting.payment_management.utils.payment_service import PaymentService
from tests.bank_treasury.base import BankTreasuryBase, TODAY


class TestPayment(BankTreasuryBase):
    """Supplier payments settle posted vendor bills — the document that owns the AP credit."""

    def setUp(self):
        self.svc = PaymentService()

    def _vendor_payment(self, bill, amount, **extra):
        return self.svc.create_payment({
            'payment_type': PaymentType.VENDOR,
            'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk),
            'payment_method': PaymentMethod.EFT,
            'amount': amount,
            'payment_date': TODAY.isoformat(),
            'allocations': [{'vendor_bill': str(bill.pk), 'allocated_amount': amount}],
            **extra,
        }, self.employee)

    def _run_to_posted(self, payment):
        self.svc.submit(payment, self.employee)
        self.svc.approve(payment, self.employee2)
        self.svc.release(payment, self.employee2)
        self.svc.post(payment, self.employee2)

    def test_full_payment_settles_the_bill_and_its_receipt(self):
        bill = self.make_bill("10000.000")
        payable = bill.payable_records.get()
        payment = self._vendor_payment(bill, "10000.000")
        self._run_to_posted(payment)
        payment.refresh_from_db(); bill.refresh_from_db(); payable.refresh_from_db()
        self.assertEqual(payment.status, PaymentStatus.POSTED)
        self.assertEqual(bill.settled_amount, Decimal("10000.000"))
        self.assertEqual(bill.payment_status, BillPaymentStatus.FULLY_PAID)
        self.assertEqual(payable.status, PayableStatus.FULLY_PAID)
        self.assertEqual(self.gl_balance(), Decimal("-10000.000"))

    def test_source_link_resolves_tagged_external_id(self):
        """A payment voucher stores a TAGGED external_id (`PAY:<pk>`) to stay unique, which the
        GenericForeignKey cannot resolve. The resolver must still produce the human doc no and a
        route built from the BARE pk — a tagged pk would render a dead link."""
        from accounting.utility_funcs.source_link_resolver import resolve_source_document
        bill = self.make_bill("7000.000")
        payment = self._vendor_payment(bill, "7000.000")
        self._run_to_posted(payment)
        payment.refresh_from_db()
        entry = payment.journal_entry
        self.assertEqual(entry.external_id, f"PAY:{payment.pk}")   # tagged, GFK can't load it
        desc = resolve_source_document(entry)
        self.assertEqual(desc['source_type'], 'Payment')
        self.assertEqual(desc['source_label'], payment.payment_no)  # not the raw uuid
        self.assertEqual(desc['source_id'], str(payment.pk))
        self.assertIn(str(payment.pk), desc['frontend_route'])
        self.assertNotIn('PAY:', desc['frontend_route'])

    def test_partial_payment(self):
        bill = self.make_bill("10000.000")
        payment = self._vendor_payment(bill, "4000.000")
        self._run_to_posted(payment)
        bill.refresh_from_db()
        payable = bill.payable_records.get()
        self.assertEqual(bill.settled_amount, Decimal("4000.000"))
        self.assertEqual(bill.open_amount, Decimal("6000.000"))
        self.assertEqual(bill.payment_status, BillPaymentStatus.PARTIALLY_PAID)
        self.assertEqual(payable.status, PayableStatus.PARTIALLY_PAID)

    def test_maker_checker_blocks_self_approval(self):
        bill = self.make_bill("5000.000")
        payment = self._vendor_payment(bill, "5000.000")
        self.svc.submit(payment, self.employee)
        with self.assertRaises(ValidationError):
            self.svc.approve(payment, self.employee)  # same as submitter

    def test_allocation_cannot_exceed_amount(self):
        bill = self.make_bill("10000.000")
        with self.assertRaises(ValidationError):
            self.svc.create_payment({
                'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
                'bank_account': str(self.bank_account.pk), 'amount': '1000.000',
                'payment_date': TODAY.isoformat(),
                'allocations': [{'vendor_bill': str(bill.pk), 'allocated_amount': '5000.000'}],
            }, self.employee)

    def test_allocation_cannot_exceed_what_the_bill_still_owes(self):
        bill = self.make_bill("3000.000")
        with self.assertRaises(ValidationError):
            self._vendor_payment(bill, "3000.001")
        self._run_to_posted(self._vendor_payment(bill, "2000.000"))
        with self.assertRaises(ValidationError):
            self._vendor_payment(bill, "1000.001")
        second = self._vendor_payment(bill, "1000.000")         # exactly what is left
        # The second payment, still in flight, holds that 1000: a third cannot promise it again.
        with self.assertRaises(ValidationError) as ctx:
            self._vendor_payment(bill, "500.000")
        self.assertIn(second.payment_no, str(ctx.exception))
        self._run_to_posted(second)
        bill.refresh_from_db()
        self.assertEqual(bill.settled_amount, Decimal("3000.000"))

    def test_a_payment_that_slipped_past_reservations_is_still_refused_at_posting(self):
        """Posting re-checks the locked bill: a payment approved before reservations existed
        cannot overpay once another payment has settled the bill."""
        bill = self.make_bill("3000.000")
        first = self._vendor_payment(bill, "3000.000")
        self.svc.submit(first, self.employee)
        self.svc.approve(first, self.employee2)
        self.svc.release(first, self.employee2)
        stale = Payment.objects.create(
            company=self.company, payment_type=PaymentType.VENDOR, supplier=self.supplier,
            bank_account=self.bank_account, amount=Decimal("500.000"), currency=self.currency,
            payment_date=TODAY, status=PaymentStatus.RELEASED, created_by=self.employee)
        PaymentAllocation.objects.create(payment=stale, vendor_bill=bill, allocated_amount=Decimal("500.000"))
        self.svc.post(first, self.employee2)
        with self.assertRaises(ValidationError):
            self.svc.post(stale, self.employee2)
        bill.refresh_from_db()
        self.assertEqual(bill.settled_amount, Decimal("3000.000"))

    # ── Phase 0: no hidden remainder, reservations, DRAFT edit, AP per cost center ──

    def test_a_vendor_payment_must_be_allocated_in_full(self):
        bill = self.make_bill("10000.000")
        with self.assertRaises(ValidationError) as ctx:
            self.svc.create_payment({
                'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
                'bank_account': str(self.bank_account.pk), 'amount': '5000.000',
                'payment_date': TODAY.isoformat(),
                'allocations': [{'vendor_bill': str(bill.pk), 'allocated_amount': '4000.000'}],
            }, self.employee)
        self.assertIn('accounted for in full', str(ctx.exception))

    def test_rows_for_the_same_bill_are_judged_together(self):
        bill = self.make_bill("1000.000")
        with self.assertRaises(ValidationError):
            self.svc.create_payment({
                'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
                'bank_account': str(self.bank_account.pk), 'amount': '1200.000',
                'payment_date': TODAY.isoformat(),
                'allocations': [{'vendor_bill': str(bill.pk), 'allocated_amount': '600.000'},
                                {'vendor_bill': str(bill.pk), 'allocated_amount': '600.000'}],
            }, self.employee)

    def test_cancelling_a_draft_releases_its_reservation(self):
        bill = self.make_bill("2000.000")
        first = self._vendor_payment(bill, "2000.000")
        with self.assertRaises(ValidationError):
            self._vendor_payment(bill, "2000.000")
        self.svc.cancel(first, "duplicate", self.employee)
        self._run_to_posted(self._vendor_payment(bill, "2000.000"))
        bill.refresh_from_db()
        self.assertEqual(bill.payment_status, BillPaymentStatus.FULLY_PAID)

    def test_open_bills_report_what_other_payments_hold(self):
        from accounting.payment_management.serializers.payment_serializers import build_bill_trace
        from accounting.payment_management.utils.ap_settlement_service import APSettlementService
        bill = self.make_bill("5000.000")
        held = self._vendor_payment(bill, "1500.000")
        reservation = APSettlementService.reservations([bill.pk]).get(str(bill.pk))
        trace = build_bill_trace(bill, reservation)
        self.assertEqual((trace['reserved'], trace['available']), ("1500.000", "3500.000"))
        self.assertEqual(trace['reserved_by'], [held.payment_no])
        # A draft being edited does not reserve against itself.
        self.assertEqual(APSettlementService().available_to_allocate(bill, held.pk), Decimal("5000.000"))

    def test_edit_a_draft_replaces_its_allocations(self):
        bill_a = self.make_bill("1000.000")
        bill_b = self.make_bill("2000.000")
        payment = self._vendor_payment(bill_a, "1000.000")
        self.svc.update_payment(payment, {
            'amount': '2500.000', 'narration': 'lump sum',
            'allocations': [{'vendor_bill': str(bill_a.pk), 'allocated_amount': '1000.000'},
                            {'vendor_bill': str(bill_b.pk), 'allocated_amount': '1500.000'}],
        }, self.employee)
        payment.refresh_from_db()
        self.assertEqual((payment.amount, payment.narration), (Decimal("2500.000"), 'lump sum'))
        self.assertEqual([a.sequence for a in payment.allocations.all()], [1, 2])
        self.assertEqual(payment.allocated_total, Decimal("2500.000"))
        # Only drafts are editable.
        self.svc.submit(payment, self.employee)
        with self.assertRaises(ValidationError):
            self.svc.update_payment(payment, {'narration': 'late change'}, self.employee)

    def test_an_edit_that_leaves_a_remainder_is_refused(self):
        bill = self.make_bill("1000.000")
        payment = self._vendor_payment(bill, "1000.000")
        with self.assertRaises(ValidationError):
            self.svc.update_payment(payment, {'amount': '1200.000'}, self.employee)
        payment.refresh_from_db()
        self.assertEqual(payment.amount, Decimal("1000.000"))   # the atomic edit rolled back

    def _give_bill_a_voucher(self, bill, cost_center):
        """Attach a minimal bill voucher whose AP credit sits on ``cost_center``."""
        from accounting.models import JournalEntry, JournalLine
        entry = JournalEntry.objects.create(
            company=self.company, journal=self.purchase_journal, date=TODAY, period=self.period,
            currency=self.currency, narration=f"Bill {bill.bill_no}", status='DRAFT')
        JournalLine.objects.create(entry=entry, line_no=1, account=self.clearing, cost_center=cost_center,
                                   debit=bill.total_payable, credit=Decimal("0"))
        JournalLine.objects.create(entry=entry, line_no=2, account=self.ap, cost_center=cost_center,
                                   debit=Decimal("0"), credit=bill.total_payable,
                                   subsidiary_entity=self.supplier_entity)
        bill.journal_entry = entry
        bill.ap_account = self.ap
        bill.save(update_fields=['journal_entry', 'ap_account'])

    def test_the_ap_debit_follows_each_bills_cost_center(self):
        from cost_center.models import CostCenter
        site_a = CostCenter.objects.create(cost_center_type=self.cc_type, cost_center_name="Site A", short_name="SA")
        site_b = CostCenter.objects.create(cost_center_type=self.cc_type, cost_center_name="Site B", short_name="SB")
        bill_a, bill_b = self.make_bill("1000.000"), self.make_bill("3000.000")
        self._give_bill_a_voucher(bill_a, site_a)
        self._give_bill_a_voucher(bill_b, site_b)
        payment = self.svc.create_payment({
            'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk), 'amount': '2500.000',
            'payment_date': TODAY.isoformat(),
            'allocations': [{'vendor_bill': str(bill_a.pk), 'allocated_amount': '1000.000'},
                            {'vendor_bill': str(bill_b.pk), 'allocated_amount': '1500.000'}],
        }, self.employee)
        self._run_to_posted(payment)
        payment.refresh_from_db()
        ap_lines = {l.cost_center_id: l.debit for l in payment.journal_entry.lines.filter(account=self.ap)}
        self.assertEqual(ap_lines, {site_a.pk: Decimal("1000.000"), site_b.pk: Decimal("1500.000")})
        self.assertTrue(all(l.subsidiary_entity_id == self.supplier_entity.pk
                            for l in payment.journal_entry.lines.filter(account=self.ap)))
        self.assertEqual({a.vendor_bill_id: a.cost_center_id for a in payment.allocations.all()},
                         {bill_a.pk: site_a.pk, bill_b.pk: site_b.pk})
        lines = payment.journal_entry.lines.all()
        self.assertEqual(sum(l.debit for l in lines), sum(l.credit for l in lines))
        self.assertEqual(self.gl_balance(), Decimal("-2500.000"))

    def test_receipt_payables_are_no_longer_paid_directly(self):
        payable = self.make_payable("4000.000")
        with self.assertRaises(ValidationError):
            self.svc.create_payment({
                'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
                'bank_account': str(self.bank_account.pk), 'amount': '4000.000',
                'payment_date': TODAY.isoformat(),
                'allocations': [{'purchase_payable': str(payable.pk), 'allocated_amount': '4000.000'}],
            }, self.employee)

    def test_a_legacy_receipt_allocation_already_in_the_pipeline_still_posts(self):
        payable = self.make_payable("4000.000")
        payment = Payment.objects.create(
            company=self.company, payment_type=PaymentType.VENDOR, supplier=self.supplier,
            bank_account=self.bank_account, amount=Decimal("4000.000"), currency=self.currency,
            payment_date=TODAY, status=PaymentStatus.DRAFT, created_by=self.employee,
        )
        PaymentAllocation.objects.create(payment=payment, purchase_payable=payable,
                                         allocated_amount=Decimal("4000.000"))
        self._run_to_posted(payment)
        payable.refresh_from_db()
        self.assertEqual((payable.settled_amount, payable.status), (Decimal("4000.000"), PayableStatus.FULLY_PAID))

    def test_ait_withholding_three_line_entry(self):
        bill = self.make_bill("10000.000")          # no AIT withheld on the bill
        payment = self._vendor_payment(bill, "10000.000", withheld_ait='500.000',
                                       ait_account=str(self.ait_payable.pk))
        self._run_to_posted(payment)
        payment.refresh_from_db()
        lines = payment.journal_entry.lines.all()
        self.assertEqual(lines.count(), 3)
        # bank only reduced by net cash (10000 - 500)
        self.assertEqual(self.gl_balance(), Decimal("-9500.000"))

    def test_ait_is_not_withheld_twice(self):
        bill = self.make_bill("9500.000", ait="500.000")   # AIT already withheld on the bill
        with self.assertRaises(ValidationError) as ctx:
            self._vendor_payment(bill, "9500.000", withheld_ait='500.000',
                                 ait_account=str(self.ait_payable.pk))
        self.assertIn('already withheld', str(ctx.exception))

    def test_reverse_rolls_back_settlement(self):
        bill = self.make_bill("10000.000")
        payable = bill.payable_records.get()
        payment = self._vendor_payment(bill, "10000.000")
        self._run_to_posted(payment)
        self.svc.reverse(payment, TODAY, "mistake", self.employee2)
        payment.refresh_from_db(); bill.refresh_from_db(); payable.refresh_from_db()
        self.assertEqual(payment.status, PaymentStatus.REVERSED)
        self.assertEqual(bill.settled_amount, Decimal("0.000"))
        self.assertEqual(bill.payment_status, BillPaymentStatus.OUTSTANDING)
        self.assertEqual(payable.status, PayableStatus.BILLED)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))

    def test_open_items_list_bills_with_what_is_still_owed(self):
        bill = self.make_bill("8000.000", ait="400.000")
        self._run_to_posted(self._vendor_payment(bill, "3000.000"))
        bill.refresh_from_db()
        from accounting.payment_management.serializers.payment_serializers import build_bill_trace
        trace = build_bill_trace(bill)
        self.assertEqual((trace['remaining'], trace['ait_withheld_on_bill']), ("5000.000", "400.000"))
