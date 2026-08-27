"""
Cheque lifecycle service.

Outgoing:  DRAFT -> ISSUED -> PRESENTED -> CLEARED ; side exits CANCELLED / STOPPED / BOUNCED
Incoming:  RECEIVED -> DEPOSITED -> CLEARED ; side exit BOUNCED (returned)

Posting is two-stage (see ChequePostingService). Cheques linked to a Payment/Receipt
reuse that document's stage-1 entry; standalone cheques post their own stage-1.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError

from accounting.cheque_management.models import (
    Cheque, ChequeLeaf, ChequeDirection, ChequeStatus, ChequeStatusHistory, BounceReason,
)
from accounting.cheque_management.utils.cheque_posting_service import ChequePostingService
from accounting.cheque_management.utils.cheque_book_service import ChequeBookService


class ChequeService:

    def __init__(self):
        self._poster = ChequePostingService()
        self._books = ChequeBookService()

    # ── history ────────────────────────────────────────────────────────────────
    def _history(self, cheque, frm, to, note, user=None, user_name=""):
        ChequeStatusHistory.objects.create(
            cheque=cheque, from_status=frm or "", to_status=to,
            action_note=note or "",
            acted_by=user if _is_db_user(user) else None,
            acted_by_name=user_name or (str(user) if user else ""),
        )

    def _linked_payment(self, cheque):
        return cheque.payments.first() if hasattr(cheque, 'payments') else None

    def _linked_receipt(self, cheque):
        return cheque.receipts.first() if hasattr(cheque, 'receipts') else None

    # ── create ───────────────────────────────────────────────────────────────
    @transaction.atomic
    def create_cheque(self, payload: dict, user=None, user_name="") -> Cheque:
        direction = payload['direction']
        leaf = None
        if payload.get('cheque_leaf'):
            leaf = ChequeLeaf.objects.get(pk=payload['cheque_leaf'])
        elif payload.get('cheque_book') and direction == ChequeDirection.ISSUED:
            # Auto-select the next available leaf from the cheque book.
            from accounting.cheque_management.models import ChequeBook
            book = ChequeBook.objects.get(pk=payload['cheque_book'])
            leaf = self._books.next_available_leaf(book)
            if not leaf:
                raise ValidationError(f"Cheque book {book.cheque_book_no} has no available leaves.")
            if not payload.get('cheque_number'):
                payload['cheque_number'] = leaf.cheque_page_number
        cheque = Cheque(
            company_id=payload['company'],
            direction=direction,
            project_id=payload['project'],
            cost_center_id=payload['cost_center'],
            account_id=payload['account'],
            subsidiary_entity_id=payload.get('subsidiary_entity'),
            journal_type_id=payload['journal_type'],
            bank_account_id=payload['bank_account'],
            cheque_book_id=payload.get('cheque_book'),
            cheque_leaf=leaf,
            cheque_number=payload['cheque_number'],
            amount=Decimal(str(payload['amount'])),
            cheque_date=payload['cheque_date'],
            received_or_issued_date=payload.get('received_or_issued_date', payload['cheque_date']),
            clearing_date=payload.get('clearing_date', payload['cheque_date']),
            payee_name=payload.get('payee_name', ''),
            drawer_name=payload.get('drawer_name', ''),
            is_post_dated=bool(payload.get('is_post_dated', False)),
            remarks=payload.get('remarks', ''),
            status=ChequeStatus.DRAFT if direction == ChequeDirection.ISSUED else ChequeStatus.RECEIVED,
        )
        cheque.save()
        self._history(cheque, "", cheque.status, "Created", user, user_name)
        return cheque

    # ── update (only before posting) ──────────────────────────────────────────
    @transaction.atomic
    def update(self, cheque, payload: dict, user=None, user_name=""):
        """Edit an unposted cheque. Only DRAFT (issued) / RECEIVED (incoming)
        cheques that have not posted a GL entry yet can be edited."""
        if cheque.posted_journal_id_id:
            raise ValidationError("A posted cheque cannot be edited; reverse it instead.")
        if cheque.status not in (ChequeStatus.DRAFT, ChequeStatus.RECEIVED):
            raise ValidationError("Only DRAFT / RECEIVED (unposted) cheques can be edited.")

        fk_fields = {
            'account': 'account_id', 'cost_center': 'cost_center_id', 'project': 'project_id',
            'subsidiary_entity': 'subsidiary_entity_id', 'journal_type': 'journal_type_id',
            'bank_account': 'bank_account_id', 'cheque_book': 'cheque_book_id',
        }
        for key, attr in fk_fields.items():
            if key in payload:
                setattr(cheque, attr, payload.get(key) or None)

        for f in ('cheque_number', 'payee_name', 'drawer_name', 'remarks', 'bank_reference'):
            if payload.get(f) is not None:
                setattr(cheque, f, payload.get(f))

        if payload.get('amount') not in (None, ''):
            from decimal import Decimal as _D
            cheque.amount = _D(str(payload['amount']))

        for d in ('cheque_date', 'received_or_issued_date', 'clearing_date'):
            if payload.get(d):
                setattr(cheque, d, payload[d])

        if 'is_post_dated' in payload:
            cheque.is_post_dated = bool(payload['is_post_dated'])

        cheque.save()
        self._history(cheque, cheque.status, cheque.status, "Edited", user, user_name)
        return cheque

    # ── outgoing transitions ──────────────────────────────────────────────────
    @transaction.atomic
    def issue(self, cheque, user=None, user_name=""):
        if cheque.direction != ChequeDirection.ISSUED:
            raise ValidationError("Only outgoing cheques can be issued.")
        if cheque.status != ChequeStatus.DRAFT:
            raise ValidationError("Only DRAFT cheques can be issued.")
        if cheque.cheque_leaf and cheque.cheque_leaf.status == 'AVAILABLE':
            self._books.consume_leaf(cheque.cheque_leaf)
        cheque.status = ChequeStatus.ISSUED
        cheque.save(update_fields=['status'])
        # Standalone cheque (no linked payment) posts its own stage-1 unless post-dated.
        if not self._linked_payment(cheque) and not cheque.is_post_dated:
            self._poster.post_outgoing_issue(cheque)
        self._history(cheque, ChequeStatus.DRAFT, ChequeStatus.ISSUED, "Issued", user, user_name)
        return cheque

    @transaction.atomic
    def issue_against_external_entry(self, cheque, entry, note="", user=None, user_name=""):
        """Issue a cheque whose accounting is already carried by someone else's voucher.

        ``issue()`` posts a stage-1 entry for any cheque with no linked Payment — Dr the
        cheque's account, Cr bank. Payroll writes exactly those two lines itself, on the
        disbursement voucher, for the whole batch at once. Routing payroll through
        ``issue()`` would therefore post the same money twice.

        So this does the parts that are still true — consume the leaf, move to ISSUED,
        record the history — and links the cheque to the caller's entry instead of raising
        one, which is what ``PaymentPostingService`` already does for cheque payments.

        ``posted_at`` is deliberately left unset: the linked entry may itself be waiting to
        be posted, and stamping a time here would claim the cheque had hit the ledger before
        it had."""
        if cheque.direction != ChequeDirection.ISSUED:
            raise ValidationError("Only outgoing cheques can be issued.")
        if cheque.status != ChequeStatus.DRAFT:
            raise ValidationError("Only DRAFT cheques can be issued.")
        if cheque.cheque_leaf and cheque.cheque_leaf.status == 'AVAILABLE':
            self._books.consume_leaf(cheque.cheque_leaf)
        cheque.status = ChequeStatus.ISSUED
        cheque.posted_journal_id = entry
        cheque.save(update_fields=['status', 'posted_journal_id'])
        self._history(cheque, ChequeStatus.DRAFT, ChequeStatus.ISSUED,
                      note or "Issued against an external voucher", user, user_name)
        return cheque

    @transaction.atomic
    def post_due_pdc(self, cheque, user=None, user_name=""):
        if not cheque.is_post_dated:
            raise ValidationError("Cheque is not post-dated.")
        if cheque.posted_journal_id_id:
            raise ValidationError("PDC stage-1 entry already posted.")
        if self._linked_payment(cheque):
            raise ValidationError("PDC is linked to a payment; post the payment instead.")
        self._poster.post_outgoing_issue(cheque)
        self._history(cheque, cheque.status, cheque.status, "PDC posted on due date", user, user_name)
        return cheque

    @transaction.atomic
    def present(self, cheque, user=None, user_name=""):
        if cheque.status != ChequeStatus.ISSUED:
            raise ValidationError("Only ISSUED cheques can be presented.")
        cheque.status = ChequeStatus.PRESENTED
        cheque.presented_date = timezone.now().date()
        cheque.save(update_fields=['status', 'presented_date'])
        self._history(cheque, ChequeStatus.ISSUED, ChequeStatus.PRESENTED, "Presented", user, user_name)
        return cheque

    @transaction.atomic
    def clear(self, cheque, clear_date=None, user=None, user_name=""):
        if cheque.status not in (ChequeStatus.ISSUED, ChequeStatus.PRESENTED,
                                 ChequeStatus.RECEIVED, ChequeStatus.DEPOSITED):
            raise ValidationError(f"Cannot clear a cheque in status {cheque.status}.")
        cheque.cleared_date = clear_date or timezone.now().date()
        frm = cheque.status
        cheque.status = ChequeStatus.CLEARED
        cheque.save(update_fields=['status', 'cleared_date'])
        # ensure stage-1 exists (PDC may not have been posted yet). Direct method: this
        # already credited Bank at issue, so clear_outgoing posts no further GL for new
        # cheques (it settles grandfathered two-stage cheques only).
        if cheque.direction == ChequeDirection.ISSUED:
            if not cheque.posted_journal_id_id and not self._linked_payment(cheque):
                self._poster.post_outgoing_issue(cheque)
            self._poster.clear_outgoing(cheque)
        else:
            if not cheque.posted_journal_id_id and not self._linked_receipt(cheque):
                self._poster.post_incoming_receipt(cheque)
            self._poster.post_incoming_clear(cheque)
        self._history(cheque, frm, ChequeStatus.CLEARED, "Cleared", user, user_name)
        return cheque

    @transaction.atomic
    def unclear(self, cheque, reason="", user=None, user_name=""):
        """Undo a clearing that should not have happened; the cheque becomes outstanding again.

        A CLEARED cheque cannot bounce or be stopped directly — un-clear it first, then apply the
        correct exit. Direct-method outgoing cheques post no GL here (Bank moved at issue and stays
        moved); incoming and grandfathered outgoing cheques get their stage-2 entry reversed."""
        if cheque.status != ChequeStatus.CLEARED:
            raise ValidationError("Only CLEARED cheques can be un-cleared.")
        self._poster.reverse_clearing(
            cheque, timezone.now().date(), reason or f"Un-clear cheque {cheque.cheque_number}")
        frm = cheque.status
        cheque.status = self._pre_clear_status(cheque)
        cheque.cleared_date = None
        cheque.save(update_fields=['status', 'cleared_date'])
        self._history(cheque, frm, cheque.status, reason or "Un-cleared", user, user_name)
        return cheque

    def _pre_clear_status(self, cheque):
        """The status a cheque returns to when its clearing is undone."""
        if cheque.direction == ChequeDirection.ISSUED:
            return ChequeStatus.PRESENTED if cheque.presented_date else ChequeStatus.ISSUED
        return ChequeStatus.DEPOSITED if cheque.deposited_date else ChequeStatus.RECEIVED

    @transaction.atomic
    def sync_on_source_reversal(self, cheque, reason="", user=None, user_name=""):
        """Walk a cheque back to a truthful status after its Payment/Receipt was reversed.

        Called from PaymentService.reverse / ReceiptService.reverse: those unwind the GL entry and
        the cash-leg bank transaction, but the cheque itself would otherwise keep reading CLEARED
        against a REVERSED document. The source document's reversal already covers the GL, so this
        only moves cheque state — no posting."""
        if cheque is None or cheque.status in (ChequeStatus.CANCELLED, ChequeStatus.STOPPED,
                                               ChequeStatus.BOUNCED):
            return cheque
        note = reason or "Source document reversed"
        if cheque.status == ChequeStatus.CLEARED:
            self.unclear(cheque, note, user, user_name)
        # Outgoing: the cheque is dead in the payee's hands -> STOPPED. Incoming: we never
        # collected on it -> CANCELLED (STOPPED belongs to the issued flow only).
        to = (ChequeStatus.STOPPED if cheque.direction == ChequeDirection.ISSUED
              else ChequeStatus.CANCELLED)
        frm = cheque.status
        cheque.status = to
        cheque.save(update_fields=['status'])
        self._history(cheque, frm, to, note, user, user_name)
        return cheque

    @transaction.atomic
    def stop(self, cheque, reason="", user=None, user_name=""):
        if cheque.status not in (ChequeStatus.ISSUED, ChequeStatus.PRESENTED):
            raise ValidationError("Only ISSUED/PRESENTED cheques can be stopped.")
        self._unwind_stage1(cheque, reason or "Stop payment")
        frm = cheque.status
        cheque.status = ChequeStatus.STOPPED
        cheque.save(update_fields=['status'])
        self._history(cheque, frm, ChequeStatus.STOPPED, reason or "Stopped", user, user_name)
        return cheque

    @transaction.atomic
    def cancel(self, cheque, reason="", user=None, user_name=""):
        if cheque.status not in (ChequeStatus.DRAFT, ChequeStatus.RECEIVED):
            raise ValidationError("Only DRAFT/RECEIVED (unposted) cheques can be cancelled.")
        if cheque.posted_journal_id_id:
            raise ValidationError("Posted cheque cannot be cancelled; use stop/bounce (reversal).")
        frm = cheque.status
        cheque.status = ChequeStatus.CANCELLED
        cheque.save(update_fields=['status'])
        if cheque.cheque_leaf:
            self._books.void_leaf(cheque.cheque_leaf)
        self._history(cheque, frm, ChequeStatus.CANCELLED, reason or "Cancelled", user, user_name)
        return cheque

    # ── incoming transitions ────────────────────────────────────────────────────
    @transaction.atomic
    def deposit(self, cheque, user=None, user_name=""):
        if cheque.direction != ChequeDirection.RECEIVED:
            raise ValidationError("Only incoming cheques can be deposited.")
        if cheque.status != ChequeStatus.RECEIVED:
            raise ValidationError("Only RECEIVED cheques can be deposited.")
        cheque.status = ChequeStatus.DEPOSITED
        cheque.deposited_date = timezone.now().date()
        cheque.save(update_fields=['status', 'deposited_date'])
        self._history(cheque, ChequeStatus.RECEIVED, ChequeStatus.DEPOSITED, "Deposited", user, user_name)
        return cheque

    @transaction.atomic
    def receive_post(self, cheque, user=None, user_name=""):
        """Post stage-1 receipt for a standalone incoming cheque (no linked Receipt)."""
        if cheque.direction != ChequeDirection.RECEIVED:
            raise ValidationError("Only incoming cheques.")
        if self._linked_receipt(cheque):
            raise ValidationError("Linked to a Receipt; post the receipt instead.")
        self._poster.post_incoming_receipt(cheque)
        self._history(cheque, cheque.status, cheque.status, "Receipt entry posted", user, user_name)
        return cheque

    # ── bounce (both directions) ────────────────────────────────────────────────
    @transaction.atomic
    def bounce(self, cheque, reason=BounceReason.INSUFFICIENT_FUNDS, note="",
               fee_amount=Decimal("0"), user=None, user_name=""):
        if cheque.status == ChequeStatus.CLEARED:
            raise ValidationError("A CLEARED cheque cannot bounce; reverse the clearing instead.")
        if cheque.status in (ChequeStatus.DRAFT, ChequeStatus.CANCELLED):
            raise ValidationError("Cheque is not in a bounce-able state.")
        frm = cheque.status
        cheque.bounced_date = timezone.now().date()
        cheque.bounce_reason = reason
        cheque.bounce_note = note or ""
        self._unwind_stage1(cheque, f"Bounce: {note or reason}")
        if fee_amount and Decimal(str(fee_amount)) > 0:
            self._poster.post_bounce_fee(cheque, Decimal(str(fee_amount)))
        cheque.status = ChequeStatus.BOUNCED
        cheque.save(update_fields=['status', 'bounced_date', 'bounce_reason', 'bounce_note'])
        self._history(cheque, frm, ChequeStatus.BOUNCED, note or reason, user, user_name)
        return cheque

    # ── helpers ──────────────────────────────────────────────────────────────
    def _unwind_stage1(self, cheque, reason):
        """Reverse the stage-1 entry. If linked to a Payment/Receipt, reverse that doc."""
        rev_date = timezone.now().date()
        payment = self._linked_payment(cheque)
        receipt = self._linked_receipt(cheque)
        if payment is not None:
            from accounting.payment_management.utils.payment_service import PaymentService
            from accounting.payment_management.models import PaymentStatus
            if payment.status == PaymentStatus.POSTED:
                PaymentService().reverse(payment, rev_date, reason)
            return
        if receipt is not None:
            from accounting.receipt_management.utils.receipt_service import ReceiptService
            from accounting.receipt_management.models import ReceiptStatus
            if receipt.status == ReceiptStatus.POSTED:
                ReceiptService().reverse(receipt, rev_date, reason)
            return
        if cheque.posted_journal_id_id:
            self._poster.reverse_stage1(cheque, rev_date, reason)


def _is_db_user(user):
    """ChequeStatusHistory.acted_by is an ERPUserModel FK; only set it for real DB users."""
    try:
        from authentication.models import ERPUserModel
        return isinstance(user, ERPUserModel) and getattr(user, 'pk', None)
    except Exception:
        return False
