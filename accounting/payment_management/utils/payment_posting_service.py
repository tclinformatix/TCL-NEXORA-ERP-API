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


class PaymentPostingService:

    def __init__(self):
        self._engine = PostingEngine()
        self._resolver = ResolversAndValidators()

    def _resolve_ap_account(self, payment, config):
        if payment.ap_account_id:
            return payment.ap_account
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
        return None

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
        sub_entity = self._supplier_entity(payment) if payment.payment_type == PaymentType.VENDOR else None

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
        # Dr AP / expense / tax (gross)
        dr = JournalLine(entry=entry, line_no=1, account=ap_account, cost_center=cc,
                         description=f"Payment {payment.payment_no}", debit=gross, credit=Decimal("0"))
        if sub_entity:
            dr.subsidiary_entity = sub_entity
            dr.subsidiary_entity_type = sub_entity.entity_type
            dr.subsidiary_code = sub_entity.code or ""
            dr.subsidiary_name = sub_entity.display_name or ""
        lines.append(dr)
        # Cr Bank or Cr outstanding-cheques-clearing (net cash)
        lines.append(JournalLine(entry=entry, line_no=2, account=cash_leg_account, cost_center=cc,
                                 description=(f"{'Cheque payment' if by_cheque else 'Bank disbursement'} "
                                              f"{payment.payment_no}{cheque_tag}"),
                                 debit=Decimal("0"), credit=net_cash))
        # Cr AIT payable (withholding)
        if withheld > 0:
            if not payment.ait_account_id:
                raise ValidationError("withheld_ait > 0 requires ait_account.")
            lines.append(JournalLine(entry=entry, line_no=3, account=payment.ait_account, cost_center=cc,
                                     description=f"AIT withheld {payment.payment_no}",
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
