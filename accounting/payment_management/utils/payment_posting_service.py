"""
Payment posting service
========================
Posts the disbursement journal for a Payment and links a POSTED BankTransaction
(cash leg) for bank-book / reconciliation visibility. A single balanced journal
entry is created:

  Dr AP / expense / tax control      (gross, supplier-tagged for VENDOR)
      Cr Bank                        (net cash out)
      Cr AIT payable                 (withholding, if any)

AP settlement against procurement payables is handled by APSettlementService.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine
from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType

from accounting.bank_management.models import (
    BankTransaction, BankTransactionType, BankTransactionDirection, BankTransactionStatus,
)
from accounting.bank_management.utils.config_resolver import (
    get_treasury_config, resolve_payment_journal, get_default_cost_center,
)
from accounting.bank_management.utils.posting_common import finalize_posted, to_date

from accounting.payment_management.models import Payment, PaymentType, PaymentStatus, PaymentMethod


def _q3(value):
    return Decimal(value).quantize(Decimal("0.001"))


class PaymentPostingService:

    def __init__(self):
        self._engine = PostingEngine()
        self._resolver = ResolversAndValidators()

    def _resolve_ap_account(self, payment, config):
        if payment.ap_account_id:
            return payment.ap_account
        if payment.payment_type == PaymentType.EMPLOYEE:
            from procurement.purchase_payable.models import ProcurementAccountingConfig
            proc = ProcurementAccountingConfig.objects.filter(company=payment.company).first()
            acc = (proc.employee_purchase_account if proc else None)
            if not acc:
                raise ValidationError(
                    "No employee purchase account: set "
                    "ProcurementAccountingConfig.employee_purchase_account, or pass ap_account.")
            return acc
        if payment.payment_type == PaymentType.VENDOR:
            # Real AP from procurement config.
            from procurement.purchase_payable.models import ProcurementAccountingConfig
            proc = ProcurementAccountingConfig.objects.filter(company=payment.company).first()
            acc = (proc.grni_ap_account if proc else None) or config.default_ap_control
            if not acc:
                raise ValidationError(
                    "No AP account: set ProcurementAccountingConfig.grni_ap_account or "
                    "TreasuryAccountingConfig.default_ap_control, or pass ap_account.")
            return acc
        # Tax / utility / misc must specify the debit account.
        if config.default_ap_control:
            return config.default_ap_control
        raise ValidationError("ap_account is required for this payment type.")

    def _supplier_entity(self, payment):
        if payment.payee_subsidiary_entity_id:
            return payment.payee_subsidiary_entity
        if payment.supplier_id:
            return self._resolver.resolve_subsidiary_entity(
                company=payment.company, entity_type=SubsidiaryEntityType.SUPPLIER,
                obj=payment.supplier)
        if payment.payee_employee_id:
            from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
                get_employee_subsidiary,
            )
            return get_employee_subsidiary(payment.company, payment.payee_employee)
        return None

    @staticmethod
    def bill_ap_cost_center(bill):
        """
        The cost center the bill's own voucher credited supplier AP on, or None when the bill has
        no voucher line to read (a bill created before vouchers, or in a test fixture).
        """
        if not bill or not bill.journal_entry_id:
            return None
        ap_account_id = bill.ap_account_id
        lines = JournalLine.objects.filter(entry_id=bill.journal_entry_id, credit__gt=0)
        if ap_account_id:
            lines = lines.filter(account_id=ap_account_id)
        line = lines.exclude(subsidiary_entity__isnull=True).order_by('line_no').first() or lines.order_by('line_no').first()
        return line.cost_center if line else None

    @staticmethod
    def _advance_target(payment, default_cc):
        """Supplier Advance account + the cost center the advance is booked on (project's, else payment's)."""
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        from procurement.vendor_advance.utils.vendor_advance_service import project_cost_center
        proc = ProcurementAccountingConfig.objects.filter(company=payment.company).first()
        account = proc.supplier_advance_account if proc else None
        if account is None:
            raise ValidationError(
                "This payment carries an advance: set the Supplier Advance account in Procurement "
                "Accounting Config first.")
        return account, project_cost_center(payment.advance_project) or payment.cost_center or default_cc

    def _ap_debit_split(self, payment, gross, default_cc, fx, default_account=None):
        """
        Split the payment's AP debit (base currency) by the AP account and cost center of each settled bill.

        Returns ``(splits, fx_rows)``. ``splits`` is ``[(amount_base, cost_center, account), ...]``: each
        bill's share relieves AP at the **bill's** rate — the rate AP was credited at — so a
        foreign-currency bill leaves nothing behind in AP once settled. ``fx_rows`` is
        ``[(difference_base, cost_center, bill_no), ...]``: what the payment rate cost more
        (positive = realized loss) or less (negative = realized gain) than the bill rate.
        ``Σ splits + Σ fx_rows == gross``. Allocations to bills whose AP cost center is unknown,
        and any unallocated part (non-vendor payments), stay on the payment's own cost center.
        Each allocation's cost center is snapshotted. A bill is relieved on the AP account it was
        credited on (``bill.ap_account``) — an inter-company bill credits Due-to, not trade AP — and
        everything else on ``default_account``.
        """
        buckets = {}
        order = []
        fx_rows = []

        def add(cc_obj, amount, account=None):
            account = account or default_account
            key = (cc_obj.pk if cc_obj else None, account.pk if account else None)
            if key not in buckets:
                buckets[key] = [Decimal("0"), cc_obj, account]
                order.append(key)
            buckets[key][0] += amount

        allocated_base = Decimal("0")
        for alloc in payment.allocations.select_related('vendor_bill__ap_account').order_by('sequence', 'id'):
            line_cc = self.bill_ap_cost_center(alloc.vendor_bill) if alloc.vendor_bill_id else None
            line_cc = line_cc or default_cc
            if alloc.cost_center_id != line_cc.pk:
                alloc.cost_center = line_cc
                alloc.save(update_fields=['cost_center'])
            paid_base = _q3(alloc.allocated_amount * fx)
            allocated_base += paid_base
            bill_rate = (alloc.vendor_bill.exchange_rate or Decimal("1")) if alloc.vendor_bill_id else fx
            ap_base = _q3(alloc.allocated_amount * bill_rate)
            bill_account = alloc.vendor_bill.ap_account if alloc.vendor_bill_id and alloc.vendor_bill.ap_account_id else None
            add(line_cc, ap_base, bill_account)
            if paid_base != ap_base:
                fx_rows.append((paid_base - ap_base, line_cc, alloc.vendor_bill.bill_no))
        remainder = gross - allocated_base
        if remainder != 0 or not order:
            add(default_cc, remainder)
        return [tuple(buckets[k]) for k in order if buckets[k][0] != 0], fx_rows

    @transaction.atomic
    def post(self, payment: Payment):
        if payment.status != PaymentStatus.RELEASED:
            raise ValidationError("Only RELEASED payments can be posted.")
        if payment.journal_entry_id:
            raise ValidationError("Payment already posted.")

        company = payment.company
        config = get_treasury_config(company)
        journal = resolve_payment_journal(config)
        cc = payment.cost_center or get_default_cost_center(company, config)
        bank_gl = payment.bank_account.tagged_ledger_account
        if not bank_gl:
            raise ValidationError("Bank account has no tagged ledger account.")

        fx = payment.fx_rate or Decimal("1")
        gross = payment.amount * fx
        withheld = (payment.withheld_ait or Decimal("0")) * fx
        net_cash = gross - withheld
        if net_cash <= 0:
            raise ValidationError("Net cash amount must be greater than zero.")

        ap_account = self._resolve_ap_account(payment, config)
        # Tag the party for an employee payment too: the employee purchase account
        # carries a REQUIRED employee sub-ledger policy, which would otherwise
        # reject the voucher.
        sub_entity = (
            self._supplier_entity(payment)
            if payment.payment_type in (PaymentType.VENDOR, PaymentType.EMPLOYEE)
            else None
        )

        # Direct method: cheque payments credit Bank at post, exactly like a bank transfer.
        # The uncleared cheque is a bank-reconciliation item (tracked by cheque status), not a
        # GL clearing balance. The cash-leg BankTransaction is created here for both methods.
        by_cheque = payment.payment_method == PaymentMethod.CHEQUE
        cash_leg_account = bank_gl

        # Tag the cheque on the voucher so the instrument is identifiable from the GL alone
        # (the cheque is also surfaced as a related document by source_link_resolver).
        cheque_no = payment.cheque.cheque_number if payment.cheque_id else ""
        cheque_tag = f" | Cheque {cheque_no}" if cheque_no else ""

        pay_date = to_date(payment.payment_date)
        period = FiscalPeriod.find_for_date(company=company, on_date=pay_date, require_open=True)
        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=pay_date, period=period,
            currency=payment.currency,
            narration=(payment.narration or f"Payment {payment.payment_no}") + cheque_tag,
            reference=payment.payment_no, status='SUBMITTED',
            external_model_content_type=ContentType.objects.get_for_model(Payment),
            external_id=f"PAY:{payment.pk}",
        )

        lines = []
        # Dr Supplier Advance — the part paid ahead of any bill (VENDOR only).
        advance_base = (payment.advance_amount or Decimal("0")) * fx
        if advance_base > 0:
            advance_account, advance_cc = self._advance_target(payment, cc)
            adv = JournalLine(entry=entry, line_no=1, account=advance_account, cost_center=advance_cc,
                              description=f"Advance to supplier {payment.payment_no}",
                              debit=advance_base, credit=Decimal("0"))
            if sub_entity:
                adv.subsidiary_entity = sub_entity
                adv.subsidiary_entity_type = sub_entity.entity_type
                adv.subsidiary_code = sub_entity.code or ""
                adv.subsidiary_name = sub_entity.display_name or ""
            lines.append(adv)
        # Dr AP / expense / tax (gross) — one line per cost center the settled bills credited AP
        # on, so the supplier's AP nets to zero per project, not just in total.
        ap_splits, fx_rows = self._ap_debit_split(payment, gross - advance_base, cc, fx, ap_account)
        for amount_base, line_cc, line_account in ap_splits:
            dr = JournalLine(entry=entry, line_no=len(lines) + 1, account=line_account, cost_center=line_cc,
                             description=f"Payment {payment.payment_no}", debit=amount_base, credit=Decimal("0"))
            if sub_entity:
                dr.subsidiary_entity = sub_entity
                dr.subsidiary_entity_type = sub_entity.entity_type
                dr.subsidiary_code = sub_entity.code or ""
                dr.subsidiary_name = sub_entity.display_name or ""
            lines.append(dr)
        # Realized FX: the bills were booked at their own rate; the payment rate differs.
        if fx_rows:
            fx_loss, fx_gain = config.fx_realized_loss, config.fx_realized_gain
            if fx_loss is None or fx_gain is None:
                raise ValidationError(
                    "This payment settles bills at a different exchange rate from the one they were "
                    "booked at: set the realized FX gain/loss accounts in Treasury Accounting Config.")
            for diff, line_cc, bill_no in fx_rows:
                lines.append(JournalLine(
                    entry=entry, line_no=len(lines) + 1, account=fx_loss if diff > 0 else fx_gain,
                    cost_center=line_cc,
                    description=f"Realized FX {'loss' if diff > 0 else 'gain'} on {bill_no} — {payment.payment_no}",
                    debit=diff if diff > 0 else Decimal("0"), credit=-diff if diff < 0 else Decimal("0")))
        # Cr Bank or Cr outstanding-cheques-clearing (net cash)
        lines.append(JournalLine(entry=entry, line_no=len(lines) + 1, account=cash_leg_account, cost_center=cc,
                                 description=(f"{'Cheque payment' if by_cheque else 'Bank disbursement'} "
                                              f"{payment.payment_no}{cheque_tag}"),
                                 debit=Decimal("0"), credit=net_cash))
        # Cr AIT payable (withholding)
        if withheld > 0:
            if not payment.ait_account_id:
                raise ValidationError("withheld_ait > 0 requires ait_account.")
            lines.append(JournalLine(entry=entry, line_no=len(lines) + 1, account=payment.ait_account,
                                     cost_center=cc, description=f"AIT withheld {payment.payment_no}",
                                     debit=Decimal("0"), credit=withheld))
        JournalLine.objects.bulk_create(lines)

        self._engine.post_entry(entry, create=True)
        finalize_posted(entry)

        # Cash-leg BankTransaction (shares the same journal entry; not re-posted). Created for
        # every payment method — cheque payments credit Bank directly under the direct method.
        bank_txn = BankTransaction.objects.create(
            company=company, bank_account=payment.bank_account,
            txn_type=BankTransactionType.WITHDRAWAL, direction=BankTransactionDirection.CREDIT,
            txn_date=payment.payment_date, value_date=payment.payment_date,
            amount=payment.amount - (payment.withheld_ait or Decimal("0")),
            currency=payment.currency, fx_rate=fx, base_amount=net_cash,
            counterparty_account=ap_account, subsidiary_entity=sub_entity, cost_center=cc,
            narration=f"Payment {payment.payment_no}", reference=payment.payment_no,
            status=BankTransactionStatus.POSTED, journal_entry=entry, posted_at=timezone.now(),
            created_by=payment.created_by,
            source_content_type=ContentType.objects.get_for_model(Payment),
            source_object_id=str(payment.pk),
        )
        # Link the paying cheque to this stage-1 entry so its lifecycle (clear/bounce) can
        # find and, if needed, reverse the payment.
        if by_cheque and payment.cheque_id:
            from accounting.cheque_management.models import Cheque
            Cheque.objects.filter(pk=payment.cheque_id, posted_journal_id__isnull=True).update(
                posted_journal_id=entry, posted_at=timezone.now())

        payment.journal_entry = entry
        payment.bank_transaction = bank_txn
        payment.status = PaymentStatus.POSTED
        payment.posted_at = timezone.now()
        payment.save(update_fields=['journal_entry', 'bank_transaction', 'status', 'posted_at'])
        return entry

    @transaction.atomic
    def reverse(self, payment: Payment, reversal_date, reason=""):
        if payment.status != PaymentStatus.POSTED:
            raise ValidationError("Only POSTED payments can be reversed.")
        if not payment.journal_entry_id:
            raise ValidationError("Payment has no journal entry to reverse.")
        rev = self._engine.reverse_entry(payment.journal_entry, reversal_date,
                                         reason or f"Reversal of {payment.payment_no}")
        # Mark the cash-leg bank transaction reversed (no second GL entry — shares reversal).
        if payment.bank_transaction_id:
            BankTransaction.objects.filter(pk=payment.bank_transaction_id).update(
                status=BankTransactionStatus.REVERSED)
        payment.status = PaymentStatus.REVERSED
        payment.save(update_fields=['status'])
        return rev
