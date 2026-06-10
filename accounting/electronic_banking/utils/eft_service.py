"""
Electronic banking — generate payment files from released payments, track
transmission/acknowledgement/settlement, and confirm settlement (auto-posting
released payments). Accounting is inherited from Payment.post (no new GL here).
"""

from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankAccount
from accounting.payment_management.models import Payment, PaymentStatus
from accounting.payment_management.utils.payment_service import PaymentService

from accounting.electronic_banking.models import (
    EFTInstruction, EFTInstructionItem, EFTStatus, EFTFileFormat,
)


class EFTService:

    # ── file builders ────────────────────────────────────────────────────────
    def _payee_line(self, payment):
        sup = payment.supplier
        return {
            "ref": payment.payment_no,
            "payee": (sup.supplier_name if sup else payment.payee_name) or "",
            "bank": (sup.bank_name if sup else ""),
            "account": (sup.account_no if sup else ""),
            "routing": (sup.bank_routing_no if sup else ""),
            "amount": str(payment.amount),
            "currency": payment.currency.code if payment.currency_id else "",
        }

    def _build_file(self, instruction, payments):
        rows = [self._payee_line(p) for p in payments]
        fmt = instruction.file_format
        if fmt == EFTFileFormat.MT103:
            blocks = []
            for r in rows:
                blocks.append(
                    f":20:{r['ref']}\n:32A:{r['currency']}{r['amount']}\n"
                    f":59:/{r['account']}\n{r['payee']}\n:71A:OUR\n-")
            return "\n".join(blocks)
        # NACHA / BEFTN -> CSV-style file (header + detail + trailer)
        lines = ["H,{},{},{},{}".format(
            instruction.file_ref, instruction.channel,
            instruction.bank_account.account_number, len(rows))]
        for r in rows:
            lines.append("D,{ref},{payee},{bank},{account},{routing},{currency},{amount}".format(**r))
        total = sum(Decimal(r["amount"]) for r in rows) if rows else Decimal("0")
        lines.append("T,{},{}".format(len(rows), total))
        return "\n".join(lines)

    # ── generate ───────────────────────────────────────────────────────────────
    @transaction.atomic
    def generate(self, payload: dict, employee=None) -> EFTInstruction:
        bank_account = BankAccount.objects.get(pk=payload['bank_account'])
        company = bank_account.company or bank_account.bank.company
        payment_ids = payload.get('payments', []) or []
        if not payment_ids:
            raise ValidationError("At least one payment is required.")
        payments = list(Payment.objects.filter(pk__in=payment_ids, company=company))
        if len(payments) != len(payment_ids):
            raise ValidationError("One or more payments not found for this company.")
        for p in payments:
            if p.status not in (PaymentStatus.APPROVED, PaymentStatus.RELEASED, PaymentStatus.POSTED):
                raise ValidationError(f"Payment {p.payment_no} must be APPROVED/RELEASED/POSTED.")

        instruction = EFTInstruction.objects.create(
            company=company, bank_account=bank_account, channel=payload['channel'],
            file_format=payload.get('file_format', EFTFileFormat.BEFTN_CSV),
            status=EFTStatus.GENERATED, created_by=employee,
            total_amount=sum((p.amount for p in payments), Decimal("0")), item_count=len(payments))
        instruction.generated_content = self._build_file(instruction, payments)
        instruction.save(update_fields=['generated_content'])
        EFTInstructionItem.objects.bulk_create([
            EFTInstructionItem(instruction=instruction, payment=p, amount=p.amount) for p in payments])
        return instruction

    # ── lifecycle ──────────────────────────────────────────────────────────────
    @transaction.atomic
    def transmit(self, instruction):
        if instruction.status != EFTStatus.GENERATED:
            raise ValidationError("Only GENERATED files can be transmitted.")
        instruction.status = EFTStatus.TRANSMITTED
        instruction.save(update_fields=['status'])
        return instruction

    @transaction.atomic
    def acknowledge(self, instruction, ref=""):
        if instruction.status != EFTStatus.TRANSMITTED:
            raise ValidationError("Only TRANSMITTED files can be acknowledged.")
        instruction.status = EFTStatus.ACKED
        instruction.settlement_ref = ref or instruction.settlement_ref
        instruction.save(update_fields=['status', 'settlement_ref'])
        return instruction

    @transaction.atomic
    def settle(self, instruction, settlement_ref="", employee=None):
        if instruction.status not in (EFTStatus.TRANSMITTED, EFTStatus.ACKED):
            raise ValidationError("Only TRANSMITTED/ACKED files can settle.")
        svc = PaymentService()
        for item in instruction.items.select_related('payment'):
            p = item.payment
            if p.status == PaymentStatus.APPROVED:
                svc.release(p, employee)
            if p.status == PaymentStatus.RELEASED:
                svc.post(p, employee)
        instruction.status = EFTStatus.SETTLED
        instruction.settlement_ref = settlement_ref or instruction.settlement_ref
        instruction.save(update_fields=['status', 'settlement_ref'])
        return instruction

    @transaction.atomic
    def reject(self, instruction, reason=""):
        if instruction.status in (EFTStatus.SETTLED,):
            raise ValidationError("A settled file cannot be rejected.")
        instruction.status = EFTStatus.REJECTED
        instruction.rejection_reason = reason
        instruction.save(update_fields=['status', 'rejection_reason'])
        return instruction
