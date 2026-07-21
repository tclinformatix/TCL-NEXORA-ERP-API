from decimal import Decimal

from django.core.exceptions import ValidationError

from procurement.purchase_payable.models import PayableStatus
from accounting.payment_management.models import Payment, PaymentType, PaymentMethod, PaymentStatus
from accounting.payment_management.utils.payment_service import PaymentService
from tests.bank_treasury.base import BankTreasuryBase, TODAY


class TestPayment(BankTreasuryBase):

    def setUp(self):
        self.svc = PaymentService()

    def _vendor_payment(self, payable, amount):
        return self.svc.create_payment({
            'payment_type': PaymentType.VENDOR,
            'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk),
            'payment_method': PaymentMethod.EFT,
            'amount': amount,
            'payment_date': TODAY.isoformat(),
            'allocations': [{'purchase_payable': str(payable.pk), 'allocated_amount': amount}],
        }, self.employee)

    def _run_to_posted(self, payment):
        self.svc.submit(payment, self.employee)
        self.svc.approve(payment, self.employee2)
        self.svc.release(payment, self.employee2)
        self.svc.post(payment, self.employee2)

    def test_full_payment_settles_payable_and_moves_bank(self):
        payable = self.make_payable("10000.000")
        payment = self._vendor_payment(payable, "10000.000")
        self._run_to_posted(payment)
        payment.refresh_from_db(); payable.refresh_from_db()
        self.assertEqual(payment.status, PaymentStatus.POSTED)
        self.assertEqual(payable.settled_amount, Decimal("10000.000"))
        self.assertEqual(payable.status, PayableStatus.FULLY_PAID)
        self.assertEqual(self.gl_balance(), Decimal("-10000.000"))

    def test_source_link_resolves_tagged_external_id(self):
        """A payment voucher stores a TAGGED external_id (`PAY:<pk>`) to stay unique, which the
        GenericForeignKey cannot resolve. The resolver must still produce the human doc no and a
        route built from the BARE pk — a tagged pk would render a dead link."""
        from accounting.utility_funcs.source_link_resolver import resolve_source_document
        payable = self.make_payable("7000.000")
        payment = self._vendor_payment(payable, "7000.000")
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
        payable = self.make_payable("10000.000")
        payment = self._vendor_payment(payable, "4000.000")
        self._run_to_posted(payment)
        payable.refresh_from_db()
        self.assertEqual(payable.settled_amount, Decimal("4000.000"))
        self.assertEqual(payable.status, PayableStatus.PARTIALLY_PAID)

    def test_maker_checker_blocks_self_approval(self):
        payable = self.make_payable("5000.000")
        payment = self._vendor_payment(payable, "5000.000")
        self.svc.submit(payment, self.employee)
        with self.assertRaises(ValidationError):
            self.svc.approve(payment, self.employee)  # same as submitter

    def test_allocation_cannot_exceed_amount(self):
        payable = self.make_payable("10000.000")
        with self.assertRaises(ValidationError):
            self.svc.create_payment({
                'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
                'bank_account': str(self.bank_account.pk), 'amount': '1000.000',
                'payment_date': TODAY.isoformat(),
                'allocations': [{'purchase_payable': str(payable.pk), 'allocated_amount': '5000.000'}],
            }, self.employee)

    def test_ait_withholding_three_line_entry(self):
        payable = self.make_payable("10000.000")
        payment = self.svc.create_payment({
            'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk), 'amount': '10000.000',
            'withheld_ait': '500.000', 'ait_account': str(self.ait_payable.pk),
            'payment_date': TODAY.isoformat(),
            'allocations': [{'purchase_payable': str(payable.pk), 'allocated_amount': '10000.000'}],
        }, self.employee)
        self._run_to_posted(payment)
        payment.refresh_from_db()
        lines = payment.journal_entry.lines.all()
        self.assertEqual(lines.count(), 3)
        # bank only reduced by net cash (10000 - 500)
        self.assertEqual(self.gl_balance(), Decimal("-9500.000"))

    def test_reverse_rolls_back_settlement(self):
        payable = self.make_payable("10000.000")
        payment = self._vendor_payment(payable, "10000.000")
        self._run_to_posted(payment)
        self.svc.reverse(payment, TODAY, "mistake", self.employee2)
        payment.refresh_from_db(); payable.refresh_from_db()
        self.assertEqual(payment.status, PaymentStatus.REVERSED)
        self.assertEqual(payable.settled_amount, Decimal("0.000"))
        self.assertEqual(payable.status, PayableStatus.BILLED)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))
