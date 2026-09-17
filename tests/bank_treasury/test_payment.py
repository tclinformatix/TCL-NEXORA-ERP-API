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
        second = self._vendor_payment(bill, "1000.000")         # exactly what is left
        with self.assertRaises(ValidationError):
            self._vendor_payment(bill, "1000.001")
        # Two drafts both fit when created; once one is paid the other is refused before it posts.
        third = self._vendor_payment(bill, "500.000")
        self.svc.submit(third, self.employee)
        self.svc.approve(third, self.employee2)
        self.svc.release(third, self.employee2)
        self._run_to_posted(second)
        with self.assertRaises(ValidationError):
            self.svc.post(third, self.employee2)
        bill.refresh_from_db()
        self.assertEqual(bill.settled_amount, Decimal("3000.000"))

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
