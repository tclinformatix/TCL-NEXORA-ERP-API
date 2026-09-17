"""
Cross-module integration: procurement AP (PurchasePayableRecord) is settled by a
Payment, and the supplier subsidiary ledger ties out to the AP control account.
"""

from decimal import Decimal

from django.db.models import Sum, DecimalField
from django.db.models.functions import Coalesce

from accounting.constants import BALANCE_STATUSES
from accounting.models import JournalLine
from procurement.purchase_payable.models import PayableStatus
from accounting.payment_management.models import PaymentType, PaymentMethod, PaymentStatus
from accounting.payment_management.utils.payment_service import PaymentService
from accounting.cheque_management.models import Cheque, ChequeDirection, ChequeStatus, ChequeLeafStatus
from accounting.cheque_management.utils.cheque_service import ChequeService
from tests.bank_treasury.base import BankTreasuryBase, TODAY


def _account_balance(account, subsidiary_entity=None):
    qs = JournalLine.objects.filter(entry__status__in=BALANCE_STATUSES, account=account)
    if subsidiary_entity is not None:
        qs = qs.filter(subsidiary_entity=subsidiary_entity)
    agg = qs.aggregate(
        d=Coalesce(Sum('debit'), Decimal('0'), output_field=DecimalField()),
        c=Coalesce(Sum('credit'), Decimal('0'), output_field=DecimalField()))
    return agg['d'] - agg['c']


class TestProcurementToPayment(BankTreasuryBase):

    def setUp(self):
        self.svc = PaymentService()

    def test_payment_settles_ap_and_subledger_ties_out(self):
        bill = self.make_bill("10000.000")
        payable = bill.payable_records.get()
        payment = self.svc.create_payment({
            'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk), 'payment_method': PaymentMethod.EFT,
            'amount': '10000.000', 'payment_date': TODAY.isoformat(),
            'allocations': [{'vendor_bill': str(bill.pk), 'allocated_amount': '10000.000'}],
        }, self.employee)
        self.svc.submit(payment, self.employee)
        self.svc.approve(payment, self.employee2)
        self.svc.release(payment, self.employee2)
        self.svc.post(payment, self.employee2)

        payable.refresh_from_db()
        self.assertEqual(payable.status, PayableStatus.FULLY_PAID)

        # Payment debits AP by 10000 (Dr AP); the whole movement is supplier-tagged so the
        # subsidiary ledger ties exactly to the AP control account. (The offsetting vendor-bill
        # credit is not posted by make_bill, hence the standalone +10000 debit here.)
        ap_balance = _account_balance(self.ap)
        ap_supplier = _account_balance(self.ap, self.supplier_entity)
        self.assertEqual(ap_balance, Decimal("10000.000"))
        self.assertEqual(ap_supplier, ap_balance)  # sub-ledger ties to control

    def test_vendor_payment_by_cheque_clears_to_bank(self):
        bill = self.make_bill("6000.000")
        payable = bill.payable_records.get()
        leaf = self.cheque_book.leaves.filter(status=ChequeLeafStatus.AVAILABLE).first()
        cheque = ChequeService().create_cheque({
            'direction': ChequeDirection.ISSUED, 'company': str(self.company.pk),
            'project': str(self.project.pk), 'cost_center': str(self.cost_center.pk),
            'account': str(self.ap.pk), 'subsidiary_entity': str(self.supplier_entity.pk),
            'journal_type': str(self.cheque_journal.pk), 'bank_account': str(self.bank_account.pk),
            'cheque_book': str(self.cheque_book.pk), 'cheque_leaf': str(leaf.pk),
            'cheque_number': 'CHQ-PAY-1', 'amount': '6000.000', 'cheque_date': TODAY.isoformat()})
        payment = self.svc.create_payment({
            'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk), 'payment_method': PaymentMethod.CHEQUE,
            'cheque': str(cheque.pk), 'amount': '6000.000', 'payment_date': TODAY.isoformat(),
            'allocations': [{'vendor_bill': str(bill.pk), 'allocated_amount': '6000.000'}],
        }, self.employee)
        self.svc.submit(payment, self.employee)
        self.svc.approve(payment, self.employee2)
        self.svc.release(payment, self.employee2)   # issues cheque
        self.svc.post(payment, self.employee2)       # direct method: Dr AP / Cr Bank

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.ISSUED)
        self.assertEqual(self.gl_balance(), Decimal("-6000.000"))  # bank moves at payment post

        # The voucher names the cheque: in the narration, on the cash leg, and as a related doc.
        from accounting.utility_funcs.source_link_resolver import resolve_related_documents
        payment.refresh_from_db()
        entry = payment.journal_entry
        self.assertIn("Cheque CHQ-PAY-1", entry.narration)
        cash_leg = entry.lines.get(account=self.bank_cash)
        self.assertIn("Cheque CHQ-PAY-1", cash_leg.description)
        related = resolve_related_documents(entry)
        chq = next(d for d in related if d['source_model'] == 'cheque')
        self.assertEqual(chq['source_label'], 'CHQ-PAY-1')
        self.assertEqual(chq['source_id'], str(cheque.pk))
        self.assertIn(f"openChequeId={cheque.pk}", chq['frontend_route'])

        ChequeService().clear(cheque, clear_date=TODAY)         # reconciliation-only, no new GL
        self.assertEqual(self.gl_balance(), Decimal("-6000.000"))
        payable.refresh_from_db()
        self.assertEqual(payable.status, PayableStatus.FULLY_PAID)

        # Reversing the payment must walk the cheque back too — a CLEARED cheque against a
        # REVERSED payment would make the cheque register lie.
        self.svc.reverse(payment, TODAY, "Wrong supplier", self.employee2)
        payment.refresh_from_db()
        cheque.refresh_from_db()
        self.assertEqual(payment.status, PaymentStatus.REVERSED)
        self.assertEqual(cheque.status, ChequeStatus.STOPPED)
        self.assertIsNone(cheque.cleared_date)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))
        payable.refresh_from_db()
        self.assertNotEqual(payable.status, PayableStatus.FULLY_PAID)
