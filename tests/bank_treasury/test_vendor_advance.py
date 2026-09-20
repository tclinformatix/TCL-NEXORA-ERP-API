"""
Vendor advances, supplier credits and Vendor Adjustments.

Every scenario checks the documents (bill open amount, credit balance, statuses) and the voucher
(balanced, supplier-tagged, right accounts and cost centers), because the two must never drift.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import F

from accounting.models import Account
from accounting.payment_management.models import PaymentType, PaymentMethod, PaymentStatus
from accounting.payment_management.utils.payment_service import PaymentService
from procurement.vendor_advance.models import (
    VendorAdvance, VendorCreditKind, VendorCreditSource, VendorCreditStatus, AdjustmentStatus,
)
from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
from procurement.vendor_advance.utils.vendor_adjustment_service import VendorAdjustmentService
from procurement.vendor_bill.models import BillPaymentStatus
from tests.bank_treasury.base import BankTreasuryBase, TODAY


class VendorAdvanceBase(BankTreasuryBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.supplier_advance = Account.objects.create(
            company=cls.company, code="1300", name="Advance to Suppliers", account_type="ASSET",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM")
        cls.proc_cfg.supplier_advance_account = cls.supplier_advance
        cls.proc_cfg.save(update_fields=['supplier_advance_account'])

    def setUp(self):
        self.pay = PaymentService()
        self.adj = VendorAdjustmentService()

    # ── helpers ──────────────────────────────────────────────────────────────
    def _run_to_posted(self, payment):
        self.pay.submit(payment, self.employee)
        self.pay.approve(payment, self.employee2)
        self.pay.release(payment, self.employee2)
        self.pay.post(payment, self.employee2)
        payment.refresh_from_db()
        return payment

    def advance_payment(self, amount, allocations=(), advance=None, **extra):
        allocations = list(allocations)
        allocated = sum((Decimal(a['allocated_amount']) for a in allocations), Decimal("0"))
        return self.pay.create_payment({
            'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk), 'payment_method': PaymentMethod.EFT,
            'amount': amount, 'payment_date': TODAY.isoformat(),
            'advance_amount': advance if advance is not None else str(Decimal(amount) - allocated),
            'allocations': allocations, **extra,
        }, self.employee)

    def posted_advance(self, amount, **extra):
        payment = self._run_to_posted(self.advance_payment(amount, **extra))
        return payment, VendorAdvance.objects.get(source_payment=payment)

    def run_adjustment(self, lines, date=TODAY):
        adjustment = self.adj.create({'supplier': str(self.supplier.pk), 'adjustment_date': date,
                                      'lines': lines}, self.employee)
        self.adj.submit(adjustment, self.employee)
        self.adj.approve(adjustment, self.employee2)
        return self.adj.post(adjustment, self.employee2)

    @staticmethod
    def balanced(entry):
        lines = list(entry.lines.all())
        return sum(l.debit for l in lines) == sum(l.credit for l in lines)


class TestAdvancePayments(VendorAdvanceBase):

    def test_an_advance_payment_debits_supplier_advance_and_opens_a_credit(self):
        payment, credit = self.posted_advance("50000.000")
        lines = payment.journal_entry.lines.all()
        adv_line = lines.get(account=self.supplier_advance)
        self.assertEqual(adv_line.debit, Decimal("50000.000"))
        self.assertEqual(adv_line.subsidiary_entity_id, self.supplier_entity.pk)
        self.assertFalse(lines.filter(account=self.ap).exists())
        self.assertTrue(self.balanced(payment.journal_entry))
        self.assertEqual(self.gl_balance(), Decimal("-50000.000"))
        self.assertEqual((credit.kind, credit.source, credit.amount, credit.status),
                         (VendorCreditKind.ADVANCE, VendorCreditSource.PAYMENT, Decimal("50000.000"),
                          VendorCreditStatus.OPEN))
        self.assertEqual(credit.ledger_account_id, self.supplier_advance.pk)

    def test_one_payment_can_pay_bills_and_advance_the_rest(self):
        bill = self.make_bill("3000.000")
        payment = self._run_to_posted(self.advance_payment(
            "5000.000", allocations=[{'vendor_bill': str(bill.pk), 'allocated_amount': '3000.000'}]))
        lines = payment.journal_entry.lines.all()
        self.assertEqual(lines.get(account=self.ap).debit, Decimal("3000.000"))
        self.assertEqual(lines.get(account=self.supplier_advance).debit, Decimal("2000.000"))
        self.assertTrue(self.balanced(payment.journal_entry))
        bill.refresh_from_db()
        self.assertEqual(bill.payment_status, BillPaymentStatus.FULLY_PAID)
        self.assertEqual(VendorAdvance.objects.get(source_payment=payment).amount, Decimal("2000.000"))

    def test_the_parts_must_add_up_to_the_amount(self):
        with self.assertRaises(ValidationError):
            self.advance_payment("5000.000", advance="4000.000")

    def test_an_advance_needs_the_supplier_advance_account(self):
        self.proc_cfg.supplier_advance_account = None
        self.proc_cfg.save(update_fields=['supplier_advance_account'])
        payment = self.advance_payment("1000.000")
        with self.assertRaises(ValidationError):
            self._run_to_posted(payment)

    def test_ait_on_a_mixed_payment_is_refused(self):
        bill = self.make_bill("3100.000")
        with self.assertRaises(ValidationError):
            self.advance_payment("5000.000", allocations=[{'vendor_bill': str(bill.pk), 'allocated_amount': '3100.000'}],
                                 withheld_ait='100.000', ait_account=str(self.ait_payable.pk))

    def test_an_advance_beyond_the_unbilled_po_value_needs_a_reason(self):
        bill = self.make_bill("4000.000")
        po = bill.purchase_order
        po.grand_total = Decimal("10000.000")
        po.save(update_fields=['grand_total'])
        # 10,000 PO − 4,000 billed = 6,000 room.
        self.advance_payment("6000.000", advance_purchase_order=str(po.pk)).delete()
        with self.assertRaises(ValidationError) as ctx:
            self.advance_payment("6500.000", advance_purchase_order=str(po.pk))
        self.assertIn('Give a reason', str(ctx.exception))
        payment = self.advance_payment("6500.000", advance_purchase_order=str(po.pk),
                                       advance_over_cap_reason="Mobilization agreed in the contract")
        self.assertEqual(payment.advance_over_cap_reason, "Mobilization agreed in the contract")

    def test_reversing_an_unused_advance_payment_reverses_the_credit(self):
        payment, credit = self.posted_advance("7000.000")
        self.pay.reverse(payment, TODAY, "wrong supplier", self.employee2)
        credit.refresh_from_db()
        self.assertEqual(credit.status, VendorCreditStatus.REVERSED)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))


class TestVendorAdjustments(VendorAdvanceBase):

    def test_an_advance_settles_a_later_bill(self):
        _, credit = self.posted_advance("10000.000")
        bill = self.make_bill("6000.000")
        adjustment = self.run_adjustment([{'advance': str(credit.pk), 'vendor_bill': str(bill.pk),
                                           'amount': '6000.000'}])
        bill.refresh_from_db(); credit.refresh_from_db()
        self.assertEqual(adjustment.status, AdjustmentStatus.POSTED)
        self.assertEqual((bill.advance_adjusted_amount, bill.open_amount, bill.payment_status),
                         (Decimal("6000.000"), Decimal("0.000"), BillPaymentStatus.FULLY_PAID))
        self.assertEqual((credit.adjusted_amount, credit.balance, credit.status),
                         (Decimal("6000.000"), Decimal("4000.000"), VendorCreditStatus.PARTIAL))
        entry = adjustment.journal_entry
        self.assertTrue(self.balanced(entry))
        self.assertEqual(entry.lines.get(account=self.ap).debit, Decimal("6000.000"))
        self.assertEqual(entry.lines.get(account=self.supplier_advance).credit, Decimal("6000.000"))
        self.assertTrue(all(l.subsidiary_entity_id == self.supplier_entity.pk
                            for l in entry.lines.filter(account__in=[self.ap, self.supplier_advance])))
        self.assertEqual(self.gl_balance(), Decimal("-10000.000"))   # no cash moved

    def test_an_advance_with_ait_releases_the_bills_duplicate_ait(self):
        # Advance 10,000 with 500 AIT withheld at payment; bill for goods of 10,000 with 500 AIT.
        _, credit = self.posted_advance("10000.000", withheld_ait='500.000', ait_account=str(self.ait_payable.pk))
        self.assertEqual(credit.ait_withheld, Decimal("500.000"))
        bill = self.make_bill("9500.000", ait="500.000")
        adjustment = self.run_adjustment([{'advance': str(credit.pk), 'vendor_bill': str(bill.pk),
                                           'amount': '10000.000'}])
        line = adjustment.lines.get()
        self.assertEqual((line.ait_released, line.ap_settled), (Decimal("500.000"), Decimal("9500.000")))
        entry = adjustment.journal_entry
        self.assertEqual(entry.lines.get(account=self.ap).debit, Decimal("9500.000"))
        self.assertEqual(entry.lines.get(account=self.ait_payable).debit, Decimal("500.000"))
        self.assertEqual(entry.lines.get(account=self.supplier_advance).credit, Decimal("10000.000"))
        bill.refresh_from_db(); credit.refresh_from_db()
        self.assertEqual(bill.payment_status, BillPaymentStatus.FULLY_PAID)
        self.assertEqual((credit.ait_released, credit.status), (Decimal("500.000"), VendorCreditStatus.CLOSED))

    def test_the_maker_cannot_approve_their_own_adjustment(self):
        _, credit = self.posted_advance("1000.000")
        bill = self.make_bill("1000.000")
        adjustment = self.adj.create({'supplier': str(self.supplier.pk), 'lines': [
            {'advance': str(credit.pk), 'vendor_bill': str(bill.pk), 'amount': '1000.000'}]}, self.employee)
        self.adj.submit(adjustment, self.employee)
        with self.assertRaises(ValidationError):
            self.adj.approve(adjustment, self.employee)

    def test_drafts_reserve_the_credit_and_the_bill(self):
        _, credit = self.posted_advance("5000.000")
        bill = self.make_bill("8000.000")
        self.adj.create({'supplier': str(self.supplier.pk), 'lines': [
            {'advance': str(credit.pk), 'vendor_bill': str(bill.pk), 'amount': '4000.000'}]}, self.employee)
        with self.assertRaises(ValidationError):      # only 1,000 of the credit is left
            self.adj.create({'supplier': str(self.supplier.pk), 'lines': [
                {'advance': str(credit.pk), 'vendor_bill': str(bill.pk), 'amount': '2000.000'}]}, self.employee)
        # A payment cannot take the 4,000 of the bill the draft adjustment holds.
        with self.assertRaises(ValidationError):
            self.pay.create_payment({
                'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
                'bank_account': str(self.bank_account.pk), 'amount': '5000.000',
                'payment_date': TODAY.isoformat(),
                'allocations': [{'vendor_bill': str(bill.pk), 'allocated_amount': '5000.000'}]}, self.employee)

    def test_a_po_advance_cannot_settle_another_pos_bill(self):
        own_bill = self.make_bill("2000.000")
        other_bill = self.make_bill("2100.000")
        po = own_bill.purchase_order
        po.grand_total = Decimal("50000.000")
        po.save(update_fields=['grand_total'])
        _, credit = self.posted_advance("3000.000", advance_purchase_order=str(po.pk))
        with self.assertRaises(ValidationError) as ctx:
            self.adj.create({'supplier': str(self.supplier.pk), 'lines': [
                {'advance': str(credit.pk), 'vendor_bill': str(other_bill.pk), 'amount': '1000.000'}]}, self.employee)
        self.assertIn('another PO', str(ctx.exception))

    def test_reversal_unwinds_everything_and_unblocks_the_payment(self):
        payment, credit = self.posted_advance("4000.000")
        bill = self.make_bill("4000.000")
        adjustment = self.run_adjustment([{'advance': str(credit.pk), 'vendor_bill': str(bill.pk),
                                           'amount': '4000.000'}])
        with self.assertRaises(ValidationError):   # the advance was used
            self.pay.reverse(payment, TODAY, "oops", self.employee2)
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        with self.assertRaises(ValidationError):   # the bill is settled by an adjustment
            VendorBillService().reverse(bill, self.employee2, "wrong bill")
        self.adj.reverse(adjustment, TODAY, "applied to the wrong bill", self.employee2)
        bill.refresh_from_db(); credit.refresh_from_db(); adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, AdjustmentStatus.REVERSED)
        self.assertIsNotNone(adjustment.reversal_entry_id)
        self.assertEqual((bill.advance_adjusted_amount, bill.payment_status),
                         (Decimal("0.000"), BillPaymentStatus.OUTSTANDING))
        self.assertEqual((credit.adjusted_amount, credit.status), (Decimal("0.000"), VendorCreditStatus.OPEN))
        self.pay.reverse(payment, TODAY, "now it can go", self.employee2)
        credit.refresh_from_db()
        self.assertEqual(credit.status, VendorCreditStatus.REVERSED)


class TestSupplierCredits(VendorAdvanceBase):

    def test_a_debit_note_beyond_the_bill_becomes_a_usable_ap_credit(self):
        bill = self.make_bill("1000.000")
        self._run_to_posted(self.advance_payment(
            "1000.000", allocations=[{'vendor_bill': str(bill.pk), 'allocated_amount': '1000.000'}]))
        # A 300 debit note lands on the fully paid bill.
        bill.refresh_from_db()
        bill.credited_amount = Decimal("300.000")
        bill.save(update_fields=['credited_amount'])
        credit = VendorAdvanceService.sync_bill_excess_credit(bill)
        self.assertEqual((credit.kind, credit.amount, credit.source_bill_id),
                         (VendorCreditKind.AP_CREDIT, Decimal("300.000"), bill.pk))
        # Use it on the next bill: both sides sit in AP on the same cost center, so no voucher.
        next_bill = self.make_bill("2000.000")
        adjustment = self.run_adjustment([{'advance': str(credit.pk), 'vendor_bill': str(next_bill.pk),
                                           'amount': '300.000'}])
        self.assertIsNone(adjustment.journal_entry_id)
        next_bill.refresh_from_db()
        self.assertEqual(next_bill.open_amount, Decimal("1700.000"))
        # The payment behind the excess cannot now be reversed: that would take back used credit.
        payment = bill.payment_allocations.get().payment
        with self.assertRaises(ValidationError):
            self.pay.reverse(payment, TODAY, "try", self.employee2)

    def test_the_excess_credit_follows_the_bill(self):
        bill = self.make_bill("1500.000")
        payment = self._run_to_posted(self.advance_payment(
            "1500.000", allocations=[{'vendor_bill': str(bill.pk), 'allocated_amount': '1500.000'}]))
        bill.refresh_from_db()
        bill.credited_amount = Decimal("200.000")
        bill.save(update_fields=['credited_amount'])
        credit = VendorAdvanceService.sync_bill_excess_credit(bill)
        self.assertEqual(credit.amount, Decimal("200.000"))
        self.pay.reverse(payment, TODAY, "bank bounced", self.employee2)   # unused → allowed
        credit.refresh_from_db()
        self.assertEqual((credit.amount, credit.status), (Decimal("0.000"), VendorCreditStatus.VOID))


class TestSuggestionsAndRefunds(VendorAdvanceBase):

    def test_suggestion_recovers_the_po_percentage(self):
        bill = self.make_bill("10000.000")
        po = bill.purchase_order
        po.grand_total = Decimal("100000.000")
        po.advance_recovery_percent = Decimal("10")
        po.save(update_fields=['grand_total', 'advance_recovery_percent'])
        _, credit = self.posted_advance("30000.000", advance_purchase_order=str(po.pk))
        lines = self.adj.suggest_lines(bill)
        self.assertEqual([(l['advance'], l['amount']) for l in lines], [(str(credit.pk), "1000.000")])
        adjustment = self.adj.suggest_for_bill(bill)
        self.assertTrue(adjustment.is_system_suggested)
        self.assertEqual(adjustment.status, AdjustmentStatus.DRAFT)

    def test_without_a_percentage_the_whole_bill_is_suggested(self):
        _, credit = self.posted_advance("30000.000")
        bill = self.make_bill("12000.000")
        self.assertEqual([l['amount'] for l in self.adj.suggest_lines(bill)], ["12000.000"])

    def test_a_supplier_refunds_part_of_an_advance(self):
        from django.contrib.contenttypes.models import ContentType
        from accounting.receipt_management.models import ReceiptType
        from accounting.receipt_management.utils.receipt_service import ReceiptService
        _, credit = self.posted_advance("5000.000")
        svc = ReceiptService()
        ct = ContentType.objects.get_for_model(VendorAdvance)
        receipt = svc.create_receipt({
            'receipt_type': ReceiptType.SUPPLIER_REFUND, 'bank_account': str(self.bank_account.pk),
            'amount': '2000.000', 'receipt_date': TODAY.isoformat(),
            'allocations': [{'target_content_type': ct.pk, 'target_object_id': str(credit.pk),
                             'allocated_amount': '2000.000'}],
        }, self.employee)
        with self.assertRaises(ValidationError):   # more than the credit holds
            svc.create_receipt({
                'receipt_type': ReceiptType.SUPPLIER_REFUND, 'bank_account': str(self.bank_account.pk),
                'amount': '3500.000', 'receipt_date': TODAY.isoformat(),
                'allocations': [{'target_content_type': ct.pk, 'target_object_id': str(credit.pk),
                                 'allocated_amount': '3500.000'}],
            }, self.employee)
        svc.submit(receipt, self.employee)
        svc.approve(receipt, self.employee2)
        svc.post(receipt, self.employee2)
        receipt.refresh_from_db(); credit.refresh_from_db()
        entry = receipt.journal_entry
        self.assertTrue(self.balanced(entry))
        adv = entry.lines.get(account=self.supplier_advance)
        self.assertEqual((adv.credit, adv.subsidiary_entity_id), (Decimal("2000.000"), self.supplier_entity.pk))
        self.assertEqual((credit.refunded_amount, credit.balance), (Decimal("2000.000"), Decimal("3000.000")))
        self.assertEqual(self.gl_balance(), Decimal("-3000.000"))
        svc.reverse(receipt, TODAY, "returned cheque", self.employee2)
        credit.refresh_from_db()
        self.assertEqual((credit.refunded_amount, credit.status), (Decimal("0.000"), VendorCreditStatus.OPEN))


class TestBackfillAndReconcile(VendorAdvanceBase):

    def _legacy_payment_with_remainder(self):
        """A POSTED payment from before the full-allocation rule: 5,000 paid, 3,000 allocated."""
        from accounting.payment_management.models import Payment, PaymentAllocation
        bill = self.make_bill("3300.000")
        payment = Payment.objects.create(
            company=self.company, payment_type=PaymentType.VENDOR, supplier=self.supplier,
            bank_account=self.bank_account, amount=Decimal("5000.000"), currency=self.currency,
            payment_date=TODAY, status=PaymentStatus.POSTED, created_by=self.employee)
        PaymentAllocation.objects.create(payment=payment, vendor_bill=bill, allocated_amount=Decimal("3000.000"))
        return payment

    def test_backfill_is_a_dry_run_unless_committed_and_is_idempotent(self):
        from io import StringIO
        from django.core.management import call_command
        payment = self._legacy_payment_with_remainder()
        out = StringIO()
        call_command('backfill_vendor_credits', company=str(self.company.pk), stdout=out)
        self.assertIn('DRY RUN', out.getvalue())
        self.assertFalse(VendorAdvance.objects.filter(source_payment=payment).exists())
        call_command('backfill_vendor_credits', company=str(self.company.pk), commit=True, stdout=StringIO())
        credit = VendorAdvance.objects.get(source_payment=payment)
        self.assertEqual((credit.kind, credit.source, credit.amount),
                         (VendorCreditKind.AP_CREDIT, VendorCreditSource.PAYMENT_REMAINDER, Decimal("2000.000")))
        self.assertEqual(credit.ledger_account_id, self.ap.pk)
        call_command('backfill_vendor_credits', company=str(self.company.pk), commit=True, stdout=StringIO())
        self.assertEqual(VendorAdvance.objects.filter(source_payment=payment).count(), 1)

    def test_reconcile_agrees_after_an_advance_and_its_adjustment(self):
        from io import StringIO
        from django.core.management import call_command
        _, credit = self.posted_advance("8000.000")
        out = StringIO()
        call_command('reconcile_vendor_subledger', company=str(self.company.pk), stdout=out)
        self.assertIn('Every supplier agrees', out.getvalue())


class TestFifoPlanner(VendorAdvanceBase):
    """The worked example from the plan: R/A bills cleared oldest first by a lump sum."""

    def _bills(self):
        from datetime import timedelta
        ra1 = self.make_bill("2742880.000")
        ra2 = self.make_bill("4000000.000")
        ra3 = self.make_bill("1500000.000")
        for bill, days_ago in ((ra1, 60), (ra2, 30), (ra3, 5)):
            bill.supplier_invoice_date = TODAY - timedelta(days=days_ago)
            bill.save(update_fields=['supplier_invoice_date'])
        return ra1, ra2, ra3

    def _planner(self, **kwargs):
        from accounting.payment_management.utils.allocation_planner import AllocationPlanner
        return AllocationPlanner(self.company, self.supplier, **kwargs)

    def test_a_lump_sum_clears_the_oldest_bill_first_and_part_of_the_next(self):
        ra1, ra2, ra3 = self._bills()
        plan = self._planner().plan("3000000.000")
        self.assertEqual([(a['bill_no'], a['allocated_amount']) for a in plan['allocations']],
                         [(ra1.bill_no, "2742880.000"), (ra2.bill_no, "257120.000")])
        self.assertEqual((plan['allocated'], plan['leftover']), ("3000000.000", "0.000"))
        self.assertEqual([b['bill_no'] for b in plan['bills']], [ra1.bill_no, ra2.bill_no, ra3.bill_no])

    def test_more_than_everything_owed_leaves_a_leftover(self):
        self._bills()
        plan = self._planner().plan("9000000.000")
        self.assertEqual(plan['leftover'], "757120.000")

    def test_a_held_bill_is_skipped_with_its_reason(self):
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        ra1, ra2, ra3 = self._bills()
        VendorBillService.set_payment_hold(ra1, True, "Short delivery under dispute", self.employee)
        plan = self._planner().plan("1000000.000")
        self.assertEqual([a['bill_no'] for a in plan['allocations']], [ra2.bill_no])
        self.assertIn("Short delivery under dispute", plan['skipped'][0]['reason'])

    def test_other_in_flight_payments_are_respected(self):
        ra1, ra2, _ = self._bills()
        self.advance_payment("742880.000", allocations=[
            {'vendor_bill': str(ra1.pk), 'allocated_amount': '742880.000'}], advance="0")
        plan = self._planner().plan("2500000.000")
        self.assertEqual([(a['bill_no'], a['allocated_amount']) for a in plan['allocations']],
                         [(ra1.bill_no, "2000000.000"), (ra2.bill_no, "500000.000")])

    def test_pinned_amounts_go_first_and_fifo_fills_the_rest(self):
        ra1, ra2, ra3 = self._bills()
        plan = self._planner().plan("2000000.000", pinned={str(ra3.pk): "1500000.000"})
        self.assertEqual({a['bill_no']: a['allocated_amount'] for a in plan['allocations']},
                         {ra3.bill_no: "1500000.000", ra1.bill_no: "500000.000"})

    def test_the_plan_posts_as_a_payment_that_settles_exactly_those_bills(self):
        ra1, ra2, _ = self._bills()
        plan = self._planner().plan("3000000.000")
        payment = self._run_to_posted(self.advance_payment(
            "3000000.000", allocations=plan['allocations'], advance="0",
            allocation_strategy='FIFO', allocation_criteria={'amount': '3000000.000'}))
        ra1.refresh_from_db(); ra2.refresh_from_db()
        self.assertEqual((ra1.payment_status, ra2.open_amount),
                         (BillPaymentStatus.FULLY_PAID, Decimal("3742880.000")))
        self.assertEqual(payment.allocation_strategy, 'FIFO')

    def test_vendor_position_sums_up_the_supplier(self):
        from accounting.payment_management.utils.allocation_planner import vendor_position
        ra1, _, _ = self._bills()
        self._run_to_posted(self.advance_payment("1000000.000", allocations=[
            {'vendor_bill': str(ra1.pk), 'allocated_amount': '1000000.000'}], advance="0"))
        self.posted_advance("250000.000")
        pos = vendor_position(self.company, self.supplier)
        self.assertEqual((pos['billed'], pos['paid'], pos['open'], pos['advances_open'], pos['net_payable']),
                         ("8242880.000", "1000000.000", "7242880.000", "250000.000", "6992880.000"))


class TestBillHistory(VendorAdvanceBase):

    def test_the_history_runs_down_to_the_open_amount(self):
        from procurement.vendor_advance.utils.bill_history import bill_settlement_history
        _, credit = self.posted_advance("500000.000")
        bill = self.make_bill("6242880.000")
        first = self._run_to_posted(self.advance_payment("1500000.000", allocations=[
            {'vendor_bill': str(bill.pk), 'allocated_amount': '1500000.000'}], advance="0"))
        self.run_adjustment([{'advance': str(credit.pk), 'vendor_bill': str(bill.pk), 'amount': '500000.000'}])
        self._run_to_posted(self.advance_payment("1000000.000", allocations=[
            {'vendor_bill': str(bill.pk), 'allocated_amount': '1000000.000'}], advance="0"))
        self.pay.reverse(first, TODAY, "bounced", self.employee2)
        self.advance_payment("100000.000", allocations=[
            {'vendor_bill': str(bill.pk), 'allocated_amount': '100000.000'}], advance="0")   # pending
        history = bill_settlement_history(bill)
        bill.refresh_from_db()
        self.assertEqual(Decimal(history['closing_balance']), bill.open_amount)
        self.assertEqual(Decimal(history['closing_balance']), Decimal("4742880.000"))
        self.assertEqual([e['kind'] for e in history['events']],
                         ['BILL', 'ADJUSTMENT', 'PAYMENT', 'PAYMENT', 'REVERSAL'])
        self.assertEqual([(p['kind'], p['amount']) for p in history['pending']], [('PAYMENT', '100000.000')])


class TestPayablesReports(VendorAdvanceBase):
    """B5–B8 (+ the B3 columns) build, preview, and render to PDF and Excel on real documents."""

    def setUp(self):
        super().setUp()
        from unittest.mock import patch
        for target, value in (('get_user_company', (self.company, [self.company])),
                              ('get_scoped_company', self.company)):
            patcher = patch(f'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.{target}',
                            return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # A supplier with an advance, a bill partly settled by it and partly paid.
        _, self.credit = self.posted_advance("300000.000")
        self.bill = self.make_bill("1000000.000")
        # The base fixture's bill has no lines; give it the GOODS line that bills the receipt so
        # the goods don't also show as received-not-invoiced (GR-IR) in the aging.
        from procurement.vendor_bill.models import VendorBillLineItem, ChargeType
        payable = self.bill.payable_records.get()
        grn_line = payable.grn.line_items.get()
        VendorBillLineItem.objects.create(
            vendor_bill=self.bill, charge_type=ChargeType.GOODS, grn_line=grn_line, po_line=grn_line.po_line_item,
            item=grn_line.po_line_item.item, billed_quantity=grn_line.accepted_quantity,
            po_unit_price=grn_line.po_line_item.unit_price, clearing_amount_base=payable.clearing_amount)
        self.bill.payable_records.update(billed_amount=F('clearing_amount'))
        self.run_adjustment([{'advance': str(self.credit.pk), 'vendor_bill': str(self.bill.pk), 'amount': '200000.000'}])
        self._run_to_posted(self.advance_payment("500000.000", allocations=[
            {'vendor_bill': str(self.bill.pk), 'allocated_amount': '500000.000'}], advance="0"))
        self.bill.refresh_from_db()

    def _run(self, report_class, **params):
        from django.test import RequestFactory
        from types import SimpleNamespace
        request = RequestFactory().get('/')
        request.user = SimpleNamespace(username='report-test', is_authenticated=True)
        params = {'company_id': str(self.company.pk), **{k: str(v) for k, v in params.items()}}
        report = report_class(request)
        built = report.build(params)
        report.preview(params)
        self.assertTrue(report_class(request).generate_pdf(params))
        self.assertTrue(report_class(request).generate_excel(params))
        return built

    @staticmethod
    def _section(built, header):
        return next(s for s in built['sections'] if s.get('header') == header)

    def test_statement_closing_ties_out_to_the_documents(self):
        from procurement.reports.vendor_statement.utils import VendorStatementReport
        built = self._run(VendorStatementReport, vendors=self.supplier.pk,
                          date_from=TODAY.replace(month=1, day=1), date_to=TODAY)
        tie = self._section(built, 'Tie-out — statement vs documents vs general ledger')['rows'][0]
        # Owed on the bill 300,000 (1,000,000 − 200,000 adjusted − 500,000 paid) less the 100,000
        # advance still held = 200,000.
        self.assertEqual(tie['closing'], Decimal("200000.000"))
        self.assertEqual(tie['documents'], Decimal("200000.000"))

    def test_bill_history_lists_the_bill_and_its_settlement(self):
        from procurement.reports.bill_payment_history.utils import BillPaymentHistoryReport
        built = self._run(BillPaymentHistoryReport, vendors=self.supplier.pk)
        row = self._section(built, 'Bills — Summary')['rows'][0]
        self.assertEqual((row['bill_no'], row['paid'], row['adjusted'], row['open']),
                         (self.bill.bill_no, Decimal("500000.000"), Decimal("200000.000"), Decimal("300000.000")))

    def test_delivery_statement_money_status(self):
        from procurement.reports.delivery_bill_statement.utils import DeliveryBillStatementReport
        built = self._run(DeliveryBillStatementReport, vendor=self.supplier.pk)
        status = {r['particular'][:2]: r['amount'] for r in self._section(built, 'Received Amount Status')['rows']}
        self.assertEqual((status['a.'], status['c.'], status['d.'], status['f.'], status['g.']),
                         (Decimal("1000000.000"), Decimal("500000.000"), Decimal("200000.000"),
                          Decimal("300000.000"), Decimal("100000.000")))

    def test_advance_register_ages_the_open_balance(self):
        from procurement.reports.vendor_advance_register.utils import VendorAdvanceRegisterReport
        built = self._run(VendorAdvanceRegisterReport, vendors=self.supplier.pk)
        row = self._section(built, 'Register')['rows'][0]
        self.assertEqual((row['advance_no'], row['adjusted'], row['balance']),
                         (self.credit.advance_no, Decimal("200000.000"), Decimal("100000.000")))

    def test_outstanding_report_nets_the_advances(self):
        from procurement.reports.vendor_outstanding.utils import VendorOutstandingReport
        built = self._run(VendorOutstandingReport)
        row = next(s for s in built['sections'] if s.get('kind') == 'table')['rows'][0]
        self.assertEqual((row['invoiced_ap_total'], row['advances_credits'], row['net_position']),
                         (Decimal("300000.000"), Decimal("100000.000"), Decimal("200000.000")))


class TestPoRecoveryPercent(BankTreasuryBase):
    """The PO's advance recovery %: blank means "as much as available", else 0 < % ≤ 100."""

    def test_the_recovery_percent_is_parsed_and_bounded(self):
        from procurement.purchase_order.utils.po_amount_rules import POAmountError
        from procurement.purchase_order.utils.purchase_order_utils import _recovery_percent
        self.assertIsNone(_recovery_percent(''))
        self.assertIsNone(_recovery_percent(None))
        self.assertEqual(_recovery_percent('12.5'), Decimal("12.5"))
        self.assertEqual(_recovery_percent('100'), Decimal("100"))
        for bad in ('0', '-5', '100.001', 'ten'):
            with self.assertRaises(POAmountError):
                _recovery_percent(bad)


class TestForeignCurrencyBills(VendorAdvanceBase):
    """A bill booked at one rate and paid at another: AP is relieved at the bill's rate, the
    difference is realized FX, and the aging reports what AP still carries in base currency."""

    def foreign_bill(self, total, rate):
        bill = self.make_bill(total)
        bill.exchange_rate = Decimal(rate)
        bill.total_payable_base = Decimal(total) * Decimal(rate)
        bill.save(update_fields=['exchange_rate', 'total_payable_base'])
        return bill

    def pay_at(self, bill, amount, fx_rate):
        return self._run_to_posted(self.advance_payment(
            amount, allocations=[{'vendor_bill': str(bill.pk), 'allocated_amount': amount}],
            advance="0", fx_rate=fx_rate))

    def test_paying_at_a_higher_rate_books_a_realized_loss(self):
        bill = self.foreign_bill("1000.000", "110")
        lines = self.pay_at(bill, "1000.000", "112").journal_entry.lines.all()
        self.assertEqual(lines.get(account=self.ap).debit, Decimal("110000.000"))
        self.assertEqual(lines.get(account=self.fx_rl).debit, Decimal("2000.000"))
        self.assertEqual(lines.get(account=self.bank_cash).credit, Decimal("112000.000"))
        self.assertFalse(lines.filter(account=self.fx_rg).exists())
        self.assertTrue(self.balanced(lines.first().entry))

    def test_paying_at_a_lower_rate_books_a_realized_gain(self):
        bill = self.foreign_bill("1000.000", "110")
        lines = self.pay_at(bill, "500.000", "108").journal_entry.lines.all()
        self.assertEqual(lines.get(account=self.ap).debit, Decimal("55000.000"))
        self.assertEqual(lines.get(account=self.fx_rg).credit, Decimal("1000.000"))
        self.assertTrue(self.balanced(lines.first().entry))

    def test_the_aging_converts_what_was_paid_at_the_bill_rate(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from procurement.reports.payables.utils import PayablesReportUtils
        bill = self.foreign_bill("1000.000", "110")
        self.pay_at(bill, "400.000", "112")
        with patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_scoped_company',
                   return_value=self.company):
            data = PayablesReportUtils(SimpleNamespace(user=None)).ap_aging(supplier_id=str(self.supplier.pk))
        # 110,000 booked − 400 × 110 relieved = 66,000 still in AP (not 110,000 − 400).
        self.assertEqual(data['rows'][0]['invoiced_ap_total'], Decimal("66000.000"))


class TestAgingAsAtAPastDate(VendorAdvanceBase):
    """The aging at a past date is the position as it stood then, not today's totals re-aged."""

    def aging(self, as_of):
        from unittest.mock import patch
        from types import SimpleNamespace
        from procurement.reports.payables.utils import PayablesReportUtils
        with patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_scoped_company',
                   return_value=self.company):
            data = PayablesReportUtils(SimpleNamespace(user=None)).ap_aging(
                as_of=as_of, supplier_id=str(self.supplier.pk))
        # Invoiced AP only (the fixture's receipt also sits in GR-IR, which is a separate block).
        return data['rows'][0]['invoiced_ap'] if data['rows'] else {'current': Decimal("0")}

    def setUp(self):
        super().setUp()
        from datetime import timedelta
        self.bill = self.make_bill("5000.000")
        self.bill.supplier_invoice_date = TODAY - timedelta(days=60)
        self.bill.save(update_fields=['supplier_invoice_date'])
        # Paid in full today.
        self._run_to_posted(self.advance_payment(
            "5000.000", allocations=[{'vendor_bill': str(self.bill.pk), 'allocated_amount': '5000.000'}], advance="0"))

    def test_today_the_paid_bill_is_not_owed(self):
        self.assertEqual(sum(self.aging(TODAY).values()), Decimal("0"))

    def test_a_month_ago_the_bill_was_owed_in_full_and_aged_from_its_invoice(self):
        from datetime import timedelta
        buckets = self.aging(TODAY - timedelta(days=30))
        self.assertEqual(buckets['1_30'], Decimal("5000.000"))
        self.assertEqual(sum(buckets.values()), Decimal("5000.000"))

    def test_before_its_invoice_date_the_bill_is_not_there(self):
        from datetime import timedelta
        self.assertEqual(sum(self.aging(TODAY - timedelta(days=61)).values()), Decimal("0"))

    def test_a_reversed_payment_still_counts_while_it_stood(self):
        from datetime import timedelta
        from accounting.payment_management.models import Payment
        payment = Payment.objects.get(allocations__vendor_bill=self.bill)
        self.pay.reverse(payment, TODAY, "bounced", self.employee2)
        # Reversed today: at today it no longer pays the bill; a month ago it had not happened yet.
        self.assertEqual(sum(self.aging(TODAY).values()), Decimal("5000.000"))
        self.assertEqual(sum(self.aging(TODAY - timedelta(days=30)).values()), Decimal("5000.000"))


class TestAdvanceRegisterAsAtAPastDate(VendorAdvanceBase):
    """An advance register at a past date shows the balance as it stood then."""

    def setUp(self):
        super().setUp()
        from datetime import timedelta
        from unittest.mock import patch
        for target, value in (('get_user_company', (self.company, [self.company])),
                              ('get_scoped_company', self.company)):
            patcher = patch(f'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.{target}',
                            return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        _, self.credit = self.posted_advance("300000.000")
        self.credit.advance_date = TODAY - timedelta(days=10)
        self.credit.save(update_fields=['advance_date'])
        self.bill = self.make_bill("1000000.000")
        self.run_adjustment([{'advance': str(self.credit.pk), 'vendor_bill': str(self.bill.pk),
                              'amount': '200000.000'}])

    def register_row(self, as_of):
        from django.test import RequestFactory
        from types import SimpleNamespace
        from procurement.reports.vendor_advance_register.utils import VendorAdvanceRegisterReport
        request = RequestFactory().get('/')
        request.user = SimpleNamespace(username='t', is_authenticated=True)
        built = VendorAdvanceRegisterReport(request).build(
            {'company_id': str(self.company.pk), 'as_of_date': as_of.isoformat()})
        return next(s for s in built['sections'] if s.get('header') == 'Register')['rows'][0]

    def test_before_the_adjustment_the_whole_advance_was_open(self):
        from datetime import timedelta
        row = self.register_row(TODAY - timedelta(days=1))
        self.assertEqual((row['adjusted'], row['balance'], row['status']),
                         (Decimal("0"), Decimal("300000.000"), 'Open'))

    def test_today_it_is_partly_used(self):
        row = self.register_row(TODAY)
        self.assertEqual((row['adjusted'], row['balance'], row['status']),
                         (Decimal("200000.000"), Decimal("100000.000"), 'Partially used'))


class TestReportLocationGating(VendorAdvanceBase):
    """
    A caller granted only some locations sees only those locations' projects, and only
    deliveries into warehouses they may read. Money reports stay vendor-wide: they tie to
    the supplier's ledger.
    """

    def setUp(self):
        super().setUp()
        from snapshot.models import LocationModelSnapshot
        from project_management.models import Project, ProjectType
        # A project reaches its company through its type (domain.PROJECT), so the
        # fixture needs one or the projects fall outside the company scope entirely.
        ptype = ProjectType.objects.create(company=self.company, type_name='Sites')
        self.dhaka = LocationModelSnapshot.objects.create(
            reference_id='LOC-DHK', location_name='Dhaka', company_reference_id=self.company.reference_id)
        self.khulna = LocationModelSnapshot.objects.create(
            reference_id='LOC-KHL', location_name='Khulna', company_reference_id=self.company.reference_id)
        self.dhaka_project = Project.objects.create(
            project_code='LOC-DHK-01', project_name='Dhaka Site', short_name='DHK',
            project_type=ptype, project_location=self.dhaka)
        self.khulna_project = Project.objects.create(
            project_code='LOC-KHL-01', project_name='Khulna Site', short_name='KHL',
            project_type=ptype, project_location=self.khulna)
        self.untied_project = Project.objects.create(
            project_code='LOC-NONE-01', project_name='Head Office', short_name='HO', project_type=ptype)

    def context(self, locations):
        """A report context for a caller granted `locations` (None = unrestricted)."""
        from unittest.mock import patch
        from types import SimpleNamespace
        from django.test import RequestFactory
        from procurement.reports.base.report_context import ProcurementReportContext
        request = RequestFactory().get('/')
        request.user = SimpleNamespace(username='loc-test', is_authenticated=True, is_superuser=False)
        patcher = patch('inventory_management.warehouse_management.utils.warehouse_scope.locations_unrestricted',
                        return_value=locations is None)
        patcher.start()
        self.addCleanup(patcher.stop)
        for target, value in (('get_user_location', (None, locations or [])),
                              ('get_user_company', (self.company, [self.company])),
                              ('get_scoped_company', self.company)):
            access = patch(f'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.{target}',
                           return_value=value)
            access.start()
            self.addCleanup(access.stop)
        return ProcurementReportContext(request)

    def test_a_restricted_caller_sees_only_their_locations_projects(self):
        codes = {p.project_code for p in self.context([self.dhaka]).company_projects(self.company)}
        self.assertIn('LOC-DHK-01', codes)
        self.assertNotIn('LOC-KHL-01', codes)
        # A project with no location belongs to no location, so it stays visible.
        self.assertIn('LOC-NONE-01', codes)

    def test_an_unrestricted_caller_sees_every_project(self):
        codes = {p.project_code for p in self.context(None).company_projects(self.company)}
        self.assertTrue({'LOC-DHK-01', 'LOC-KHL-01'} <= codes)

    def test_a_project_outside_the_grant_cannot_be_filtered_on(self):
        ctx = self.context([self.dhaka])
        with self.assertRaises(ValidationError):
            ctx.resolve_projects({'projects': self.khulna_project.project_code}, self.company)
        self.assertEqual(
            [p.project_code for p in ctx.resolve_projects({'projects': 'LOC-DHK-01'}, self.company)],
            ['LOC-DHK-01'])


class TestViewsetActionNames(VendorAdvanceBase):
    """
    No @action may be named after a DRF ViewSet attribute.

    The router assigns ``self.detail = True`` on a detail route, so an action method called
    ``detail`` is replaced by a bool and every request to it 500s with
    "'bool' object is not callable" — the convention here is ``get_detail`` behind
    ``url_path='detail'``.
    """

    RESERVED = {'detail', 'action', 'request', 'args', 'kwargs', 'basename', 'suffix',
                'name', 'description', 'queryset', 'serializer_class', 'lookup_field'}

    def test_no_action_shadows_a_viewset_attribute(self):
        from procurement.vendor_advance.views.vendor_advance_views import (
            VendorAdvanceViewSet, VendorAdjustmentViewSet,
        )
        offenders = []
        for viewset in (VendorAdvanceViewSet, VendorAdjustmentViewSet):
            for name in dir(viewset):
                attr = getattr(viewset, name, None)
                if getattr(attr, 'mapping', None) is not None and name in self.RESERVED:
                    offenders.append(f'{viewset.__name__}.{name}')
        self.assertEqual(offenders, [])

    def test_the_detail_routes_resolve_to_a_callable(self):
        from django.urls import resolve, reverse
        pk = '00000000-0000-0000-0000-000000000000'
        for name in ('vendor_advance:vendor-adjustment-get-detail',
                     'vendor_advance:vendor-advance-get-detail'):
            match = resolve(reverse(name, kwargs={'pk': pk}))
            self.assertTrue(callable(match.func))
