"""
Receipt posting service. Posts the collection journal and links a POSTED
BankTransaction (DEPOSIT cash leg).

  CUSTOMER : Dr Bank / Cr AR control (payer-tagged) [/ Cr Customer Advance (overpayment)]
  ADVANCE  : Dr Bank / Cr Customer Advance (liability)
  DEPOSIT  : Dr Bank / Cr Security Deposit (liability)
  REFUND   : Dr Customer Advance / Cr Bank   (cash out — refunds an advance)
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

from accounting.bank_management.models import (
    BankTransaction, BankTransactionType, BankTransactionDirection, BankTransactionStatus,
)
from accounting.bank_management.utils.config_resolver import (
    get_treasury_config, resolve_receipt_journal, get_default_cost_center,
)
from accounting.bank_management.utils.posting_common import finalize_posted, to_date

from accounting.receipt_management.models import Receipt, ReceiptType, ReceiptStatus, ReceiptMethod


class ReceiptPostingService:

    def __init__(self):
        self._engine = PostingEngine()

    def _ar_account(self, receipt, config):
        if receipt.ar_account_id:
            return receipt.ar_account
        acc = config.default_ar_control
        if not acc:
            raise ValidationError(
                "No AR account: set TreasuryAccountingConfig.default_ar_control or pass ar_account.")
        return acc

    @transaction.atomic
    def post(self, receipt: Receipt):
        if receipt.status != ReceiptStatus.APPROVED:
            raise ValidationError("Only APPROVED receipts can be posted.")
        if receipt.journal_entry_id:
            raise ValidationError("Receipt already posted.")

        company = receipt.company
        config = get_treasury_config(company)
        journal = resolve_receipt_journal(config)
        cc = receipt.cost_center or get_default_cost_center(company, config)
        bank_gl = receipt.bank_account.tagged_ledger_account
        if not bank_gl:
            raise ValidationError("Bank account has no tagged ledger account.")

        fx = receipt.fx_rate or Decimal("1")
        amount = receipt.amount * fx
        sub_entity = receipt.payer_subsidiary_entity

        # Cheque receipts debit "cheques-in-hand" (asset) instead of Bank; Bank only
        # moves when the cheque clears (two-stage). Cash-leg txn created at clearing.
        by_cheque = receipt.receipt_method == ReceiptMethod.CHEQUE
        if by_cheque:
            cash_leg_account = config.cheques_in_hand_account
            if not cash_leg_account:
                raise ValidationError("Configure TreasuryAccountingConfig.cheques_in_hand_account.")
        else:
            cash_leg_account = bank_gl

        # Tag the cheque on the voucher so the instrument is identifiable from the GL alone
        # (mirrors PaymentPostingService; the cheque is also a related document).
        cheque_no = receipt.incoming_cheque.cheque_number if receipt.incoming_cheque_id else ""
        cheque_tag = f" | Cheque {cheque_no}" if cheque_no else ""

        rcpt_date = to_date(receipt.receipt_date)
        period = FiscalPeriod.find_for_date(company=company, on_date=rcpt_date, require_open=True)
        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=rcpt_date, period=period,
            currency=receipt.currency,
            narration=(receipt.narration or f"Receipt {receipt.receipt_no}") + cheque_tag,
            reference=receipt.receipt_no, status='SUBMITTED',
            external_model_content_type=ContentType.objects.get_for_model(Receipt),
            external_id=f"RCP:{receipt.pk}",
        )

        lines = []
        txn_type = BankTransactionType.DEPOSIT
        txn_direction = BankTransactionDirection.DEBIT

        if receipt.receipt_type == ReceiptType.REFUND:
            # Cash out: Dr advance liability / Cr bank
            adv = config.customer_advance_account
            if not adv:
                raise ValidationError("Configure TreasuryAccountingConfig.customer_advance_account.")
            lines.append(self._line(entry, 1, adv, cc, receipt, debit=amount, credit=Decimal("0"),
                                    sub_entity=sub_entity))
            lines.append(self._line(entry, 2, bank_gl, cc, receipt, debit=Decimal("0"), credit=amount))
            txn_type = BankTransactionType.WITHDRAWAL
            txn_direction = BankTransactionDirection.CREDIT
        else:
            # Cash in: Dr bank|cheques-in-hand / Cr (AR control / advance / deposit)
            lines.append(self._line(entry, 1, cash_leg_account, cc, receipt, debit=amount, credit=Decimal("0")))
            if receipt.receipt_type == ReceiptType.CUSTOMER:
                ar = self._ar_account(receipt, config)
                allocated = (receipt.allocated_total or Decimal("0")) * fx
                settled = min(allocated, amount) if allocated > 0 else amount
                lines.append(self._line(entry, 2, ar, cc, receipt, debit=Decimal("0"), credit=settled,
                                        sub_entity=sub_entity))
                residual = amount - settled
                if residual > 0:  # overpayment -> customer advance liability
                    adv = config.customer_advance_account
                    if not adv:
                        raise ValidationError(
                            "Overpayment requires TreasuryAccountingConfig.customer_advance_account.")
                    lines.append(self._line(entry, 3, adv, cc, receipt, debit=Decimal("0"),
                                            credit=residual, sub_entity=sub_entity))
            elif receipt.receipt_type == ReceiptType.ADVANCE:
                adv = config.customer_advance_account
                if not adv:
                    raise ValidationError("Configure TreasuryAccountingConfig.customer_advance_account.")
                lines.append(self._line(entry, 2, adv, cc, receipt, debit=Decimal("0"), credit=amount,
                                        sub_entity=sub_entity))
            elif receipt.receipt_type == ReceiptType.SUPPLIER_REFUND:
                # Cr the account each returned credit sits in: Supplier Advance (advance) or AP
                # (a debit balance in AP), on the credit's own cost center, supplier-tagged.
                from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
                from procurement.purchase_payable.models import ProcurementAccountingConfig
                proc = ProcurementAccountingConfig.objects.filter(company=company).first()
                for alloc, credit in VendorAdvanceService.refund_targets(receipt):
                    account = credit.ledger_account
                    if account is None and proc is not None:
                        account = (proc.supplier_advance_account if credit.kind == 'ADVANCE'
                                   else proc.grni_ap_account)
                    if account is None:
                        raise ValidationError(f"No ledger account for vendor credit {credit.advance_no}.")
                    at_credit_rate = alloc.allocated_amount * (credit.fx_rate or Decimal("1"))
                    lines.append(self._line(entry, len(lines) + 1, account, credit.cost_center or cc, receipt,
                                            debit=Decimal("0"), credit=at_credit_rate, sub_entity=sub_entity))
                    diff = alloc.allocated_amount * fx - at_credit_rate
                    if diff > 0:
                        lines.append(self._line(entry, len(lines) + 1, config.fx_realized_gain, cc, receipt,
                                                debit=Decimal("0"), credit=diff))
                    elif diff < 0:
                        lines.append(self._line(entry, len(lines) + 1, config.fx_realized_loss, cc, receipt,
                                                debit=-diff, credit=Decimal("0")))
            elif receipt.receipt_type == ReceiptType.EMPLOYEE_REFUND:
                # Dr bank (above) / Cr employee purchase account: the buyer's running
                # balance falls by exactly what they handed back.
                from procurement.purchase_payable.models import ProcurementAccountingConfig
                proc = ProcurementAccountingConfig.objects.filter(company=company).first()
                account = proc.employee_purchase_account if proc else None
                if account is None:
                    raise ValidationError(
                        "Configure ProcurementAccountingConfig.employee_purchase_account before "
                        "taking back an employee's unspent advance.")
                lines.append(self._line(entry, 2, account, cc, receipt, debit=Decimal("0"),
                                        credit=amount, sub_entity=sub_entity))
            elif receipt.receipt_type == ReceiptType.SECURITY_DEPOSIT:
                dep = config.security_deposit_account
                if not dep:
                    raise ValidationError("Configure TreasuryAccountingConfig.security_deposit_account.")
                lines.append(self._line(entry, 2, dep, cc, receipt, debit=Decimal("0"), credit=amount,
                                        sub_entity=sub_entity))

        JournalLine.objects.bulk_create(lines)
        self._engine.post_entry(entry, create=True)
        finalize_posted(entry)

        bank_txn = None
        if by_cheque and receipt.receipt_type != ReceiptType.REFUND:
            # Stage-1 cheque entry; cash leg comes at cheque clearing.
            if receipt.incoming_cheque_id:
                from accounting.cheque_management.models import Cheque
                Cheque.objects.filter(pk=receipt.incoming_cheque_id, posted_journal_id__isnull=True).update(
                    posted_journal_id=entry, posted_at=timezone.now())
        else:
            bank_txn = BankTransaction.objects.create(
                company=company, bank_account=receipt.bank_account, txn_type=txn_type, direction=txn_direction,
                txn_date=receipt.receipt_date, value_date=receipt.receipt_date, amount=receipt.amount,
                currency=receipt.currency, fx_rate=fx, base_amount=amount, subsidiary_entity=sub_entity,
                cost_center=cc, narration=f"Receipt {receipt.receipt_no}", reference=receipt.receipt_no,
                status=BankTransactionStatus.POSTED, journal_entry=entry, posted_at=timezone.now(),
                created_by=receipt.created_by,
                source_content_type=ContentType.objects.get_for_model(Receipt), source_object_id=str(receipt.pk),
            )

        receipt.journal_entry = entry
        receipt.bank_transaction = bank_txn
        receipt.status = ReceiptStatus.POSTED
        receipt.posted_at = timezone.now()
        receipt.save(update_fields=['journal_entry', 'bank_transaction', 'status', 'posted_at'])
        return entry

    def _line(self, entry, line_no, account, cc, receipt, *, debit, credit, sub_entity=None):
        line = JournalLine(entry=entry, line_no=line_no, account=account, cost_center=cc,
                           description=receipt.narration or receipt.receipt_no, debit=debit, credit=credit)
        if sub_entity is not None:
            line.subsidiary_entity = sub_entity
            line.subsidiary_entity_type = sub_entity.entity_type
            line.subsidiary_code = sub_entity.code or ""
            line.subsidiary_name = sub_entity.display_name or ""
        return line

    @transaction.atomic
    def reverse(self, receipt: Receipt, reversal_date, reason=""):
        if receipt.status != ReceiptStatus.POSTED:
            raise ValidationError("Only POSTED receipts can be reversed.")
        if not receipt.journal_entry_id:
            raise ValidationError("Receipt has no journal entry to reverse.")
        rev = self._engine.reverse_entry(receipt.journal_entry, reversal_date,
                                         reason or f"Reversal of {receipt.receipt_no}")
        if receipt.bank_transaction_id:
            BankTransaction.objects.filter(pk=receipt.bank_transaction_id).update(
                status=BankTransactionStatus.REVERSED)
        receipt.status = ReceiptStatus.REVERSED
        receipt.save(update_fields=['status'])
        return rev
