"""
What actually happens when payroll money leaves the business.

Until now "payment method" was a word on a payload that chose between two GL accounts and
nothing else. CHEQUE picked the bank account, same as a transfer, and then stopped: no
cheque was written, no leaf came off a book, nothing could be printed, and the treasury
modules never learned that the money had gone. This module is the difference between naming
a method and carrying one out.

Three mechanisms, one shape:

===========  ==================================  ==========================================
method       GL credit                           what else exists afterwards
===========  ==================================  ==========================================
BANK         BankAccount.tagged_ledger_account   a BankTransaction, so bank reconciliation
                                                 and the bank book see the payment
CASH         the named cash-on-hand account      nothing — cash has no instrument and no
                                                 statement to reconcile against
CHEQUE       BankAccount.tagged_ledger_account   a Cheque on a real leaf of a real book,
                                                 printable, with its own lifecycle
===========  ==================================  ==========================================

**Everything here is created unposted.** A payroll voucher rests at SUBMITTED until finance
posts it (see ``posting_common``), so its satellites must rest too — a POSTED BankTransaction
hanging off a SUBMITTED voucher would put the payment in the bank book while the ledger still
says nothing happened. ``post_linked_documents`` is the other half: it runs when the voucher
is finally posted and moves them all together.

**Cheques are issued against our voucher, not their own.** ``ChequeService.issue`` posts a
stage-1 entry for a standalone cheque — Dr the control account, Cr bank — which is line for
line what the payroll voucher already says. Left alone, every cheque disbursement would
post twice. So the cheque is linked to the payroll entry exactly the way
``PaymentPostingService`` links one to a payment, and its own posting is skipped.
"""

import logging
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

logger = logging.getLogger(__name__)

BANK = 'BANK'
CASH = 'CASH'
CHEQUE = 'CHEQUE'

METHODS = (BANK, CASH, CHEQUE)

#: Methods whose money leaves a bank account. Cheque belongs here: it is drawn on a bank and
#: credits the same GL account — when it clears is a reconciliation question, not a payroll
#: one — but unlike a transfer it also produces an instrument, which is why the two are still
#: distinguished everywhere below.
BANK_BACKED = (BANK, CHEQUE)


def normalise_method(value, default=BANK):
    """
    Coerce whatever arrived on the wire to one of the three, or refuse it.

    Refuses rather than falling back, which is the change from the old behaviour: MOBILE and
    EWALLET used to silently become BANK, so a company paying by mobile money got vouchers
    claiming a bank withdrawal that its statement would never show. If a fourth rail is
    wanted it should be added here deliberately.
    """
    method = str(value or default or BANK).upper().strip()
    if method not in METHODS:
        raise ValidationError(
            f"Unknown payment method {method!r}. Payroll can settle by "
            f"{', '.join(METHODS)}."
        )
    return method


class FundingSource:
    """
    Where one payment's money comes from: the GL account to credit, and the instrument
    behind it.

    Resolved once per method per batch rather than per employee — a 400-person run draws on
    one bank account, and looking it up 400 times would be 400 queries for one answer.
    """

    __slots__ = ('method', 'ledger_account', 'bank_account', 'cash_account')

    def __init__(self, method, ledger_account, bank_account=None, cash_account=None):
        self.method = method
        self.ledger_account = ledger_account
        self.bank_account = bank_account
        self.cash_account = cash_account

    @property
    def is_bank_backed(self):
        return self.method in BANK_BACKED

    def __repr__(self):
        return f"<FundingSource {self.method} -> {self.ledger_account}>"


def resolve_funding(company, config, method, *, erp_bank_account_id=None,
                    erp_cash_account_id=None):
    """
    The ``FundingSource`` for one method, with the account the caller named.

    A blank account id means "the company default", which is the ordinary case and stays a
    one-click choice; naming one overrides it. Both lookups are company-scoped inside the
    resolvers, so an id arriving over the wire cannot reach another company's ledger.
    """
    from accounting.payroll_accounting.utils.config_resolver import (
        resolve_bank_ledger, resolve_cash_ledger,
    )

    method = normalise_method(method)

    if method == CASH:
        account = resolve_cash_ledger(company, config, erp_cash_account_id)
        return FundingSource(CASH, account, cash_account=account)

    ledger, bank_account = resolve_bank_ledger(company, config, erp_bank_account_id)
    return FundingSource(method, ledger, bank_account=bank_account)


def resolve_funding_for_methods(company, config, methods, *, erp_bank_account_id=None,
                                erp_cash_account_id=None):
    """
    ``{method: FundingSource}`` for every method a batch actually uses.

    Only the methods present are resolved, so a company that never pays cash is not forced
    to configure a cash account before it can run payroll.
    """
    return {
        method: resolve_funding(
            company, config, method,
            erp_bank_account_id=erp_bank_account_id,
            erp_cash_account_id=erp_cash_account_id,
        )
        for method in {normalise_method(m) for m in methods}
    }


# =============================================================================
# BANK TRANSACTION
# =============================================================================

def create_bank_transaction(*, company, funding, entry, amount, txn_date, currency,
                            narration, reference, cost_center=None,
                            counterparty_account=None, subsidiary_entity=None,
                            incoming=False):
    """
    The bank book's record of this payment, sharing the voucher's journal entry.

    ``incoming=True`` records a deposit instead of a withdrawal, for money an employee
    pays back to the company.

    Created SUBMITTED, not POSTED. ``BankTransactionPostingService.post`` is what moves it,
    and it requires SUBMITTED — so this is both the honest state and the one that lets the
    cascade work later without special-casing.

    Returns None for cash, which has no bank leg to record.
    """
    from accounting.bank_management.models import (
        BankTransaction, BankTransactionDirection, BankTransactionStatus, BankTransactionType,
    )

    if not funding.is_bank_backed or funding.bank_account is None:
        return None

    amount = Decimal(str(amount or '0'))
    if amount <= 0:
        return None

    return BankTransaction.objects.create(
        company=company,
        bank_account=funding.bank_account,
        txn_type=(BankTransactionType.DEPOSIT if incoming
                  else BankTransactionType.WITHDRAWAL),
        # CREDIT is money leaving the bank — see BankTransactionDirection, where DEBIT means
        # money coming in. The naming is the bank's, not ours.
        direction=(BankTransactionDirection.DEBIT if incoming
                   else BankTransactionDirection.CREDIT),
        txn_date=txn_date,
        value_date=txn_date,
        amount=amount,
        currency=currency,
        base_amount=amount,
        counterparty_account=counterparty_account,
        subsidiary_entity=subsidiary_entity,
        cost_center=cost_center,
        narration=narration or '',
        reference=(reference or '')[:255],
        status=BankTransactionStatus.SUBMITTED,
        journal_entry=entry,
        # posted_at stays null: nothing has been posted yet.
    )


# =============================================================================
# CHEQUE
# =============================================================================

def issue_cheque(*, company, funding, entry, amount, cheque_date, journal, cost_center,
                 control_account, project=None, subsidiary_entity=None, cheque_book_id=None,
                 cheque_number=None, payee_name='', is_post_dated=False, remarks='',
                 user=None, user_name='', cheque_leaf_id=None):
    """
    Write one cheque on a real leaf, against a voucher that already carries the accounting.

    ``cheque_leaf_id`` writes it on that page of the book instead of the next free one. The
    leaf must belong to ``cheque_book_id`` and still be AVAILABLE; its page number becomes
    the cheque number, because a number that disagreed with the leaf it consumed would make
    the book unreconcilable.

    ``project`` is required by ``Cheque`` and is derived from the cost center when the caller
    does not name one — a payroll cost center is created against a location or a project, so
    following it is more likely to be right than asking a payroll user to pick one.

    The cheque is left linked to ``entry`` and *not* posted by the cheque module; see the
    module docstring for why that would otherwise double-post.
    """
    from accounting.cheque_management.models import ChequeDirection
    from accounting.cheque_management.utils.cheque_service import ChequeService

    if funding.bank_account is None:
        raise ValidationError(
            "A cheque must be drawn on a bank account, but none was resolved. Name a bank "
            "account on the disbursement, or set a default payroll bank account."
        )
    if not cheque_book_id:
        raise ValidationError(
            "A cheque book is required to issue a cheque — the cheque number comes off its "
            "next free leaf. Pick one of the books returned by the cheque-books endpoint."
        )
    book_bank_id = cheque_book_bank_account_id(company, cheque_book_id)
    if str(book_bank_id) != str(funding.bank_account.pk):
        raise ValidationError(
            f"Cheque book {cheque_book_id} belongs to a different bank account than "
            f"'{funding.bank_account.account_number}', which this cheque is drawn on. A "
            "cheque can only be written from a book of the account it draws on."
        )

    leaf = None
    if cheque_leaf_id:
        leaf = chosen_cheque_leaf(cheque_book_id, cheque_leaf_id)
        cheque_number = leaf.cheque_page_number

    project = project or _project_for(cost_center)
    if project is None:
        raise ValidationError(
            f"Cheques must be booked against a project, and cost center "
            f"'{getattr(cost_center, 'cost_center_name', cost_center)}' has none. Attach a "
            "project to that cost center, or name one on the disbursement."
        )

    service = ChequeService()
    cheque = service.create_cheque({
        'direction': ChequeDirection.ISSUED,
        'company': company.pk,
        'project': getattr(project, 'pk', project),
        'cost_center': getattr(cost_center, 'pk', cost_center),
        'account': getattr(control_account, 'pk', control_account),
        'subsidiary_entity': getattr(subsidiary_entity, 'pk', None),
        'journal_type': getattr(journal, 'pk', journal),
        'bank_account': funding.bank_account.pk,
        'cheque_book': cheque_book_id,
        # A chosen leaf is written on directly; otherwise create_cheque takes the next free one.
        **({'cheque_leaf': leaf.pk} if leaf is not None else {}),
        # Blank lets create_cheque take the next free leaf's page number, which is what a
        # cheque number is. Supplying one is for the case where the book is out of order.
        'cheque_number': cheque_number or None,
        'amount': Decimal(str(amount)),
        'cheque_date': cheque_date,
        'payee_name': payee_name or '',
        'is_post_dated': bool(is_post_dated),
        'remarks': remarks or '',
    }, user=user, user_name=user_name)

    service.issue_against_external_entry(
        cheque, entry, user=user, user_name=user_name,
        note='Issued for payroll' if not is_post_dated else 'Issued for payroll (post-dated)',
    )
    return cheque


def chosen_cheque_leaf(cheque_book_id, cheque_leaf_id):
    """The leaf a disburser picked, once it is known to be a free page of that book."""
    from accounting.cheque_management.models import ChequeLeaf, ChequeLeafStatus

    leaf = (ChequeLeaf.objects.select_for_update()
            .filter(pk=cheque_leaf_id).select_related('cheque_book').first())
    if leaf is None:
        raise ValidationError(f"Cheque page {cheque_leaf_id} does not exist.")
    if str(leaf.cheque_book_id) != str(cheque_book_id):
        raise ValidationError(
            f"Cheque page {leaf.cheque_page_number} is from book "
            f"{leaf.cheque_book.cheque_book_no}, not the book this cheque is written from.")
    if leaf.status != ChequeLeafStatus.AVAILABLE:
        raise ValidationError(
            f"Cheque page {leaf.cheque_page_number} is {leaf.get_status_display().lower()}, "
            f"so a cheque cannot be written on it. Pick another page.")
    return leaf


def drawable_cheque_books(company):
    """
    The cheque books a payroll cheque may be written from: one rule for the picker and the
    posting guard alike.

    A book is drawable when it is ACTIVE *and* its account is one the "Drawn On" picker
    offers — active, in ACTIVE status, and tagged to a ledger account. The account half
    matters because closing an account does not close its books: they stay ACTIVE with
    leaves unused. Without it the book list offered accounts the account list never showed,
    and a cheque written there credited a closed account's ledger.

    Free leaves are not part of this: that is a property of the moment, checked where a leaf
    is actually taken.
    """
    from accounting.bank_management.models import BankAccountStatus
    from accounting.cheque_management.models import ChequeBook, ChequeBookStatus

    return ChequeBook.objects.filter(
        bank_account__company=company,
        bank_account__is_active=True,
        bank_account__status=BankAccountStatus.ACTIVE,
        bank_account__tagged_ledger_account__isnull=False,
        status=ChequeBookStatus.ACTIVE,
    )


def cheque_book_bank_account_id(company, cheque_book_id):
    """
    The bank account a cheque book belongs to, company-scoped, or a refusal.

    A cheque is drawn on its book's account, so the book is the authority on which account
    that is. This is what lets a disburser pick a book without first naming the account.

    The book must also be drawable (see :func:`drawable_cheque_books`). The picker already
    hides the rest, but a page opened before an account was closed, or a direct API call,
    can still send one — and posting is where it would reach the ledger. The refusal says
    which condition failed, because "not found" for a book the user can see in Cheque
    Management would send them looking for the wrong problem.
    """
    from accounting.bank_management.models import BankAccountStatus
    from accounting.cheque_management.models import ChequeBook, ChequeBookStatus

    if drawable_cheque_books(company).filter(pk=cheque_book_id).exists():
        return (
            ChequeBook.objects.filter(pk=cheque_book_id)
            .values_list('bank_account_id', flat=True).first()
        )

    book = (
        ChequeBook.objects.select_related('bank_account')
        .filter(pk=cheque_book_id, bank_account__company=company)
        .first()
    )
    if book is None:
        raise ValidationError(
            f"Cheque book {cheque_book_id} was not found for this company. Pick one of the "
            "books returned by the cheque-books endpoint."
        )

    account = book.bank_account
    label = f"cheque book {book.cheque_book_no} (account {account.account_number})"
    if book.status != ChequeBookStatus.ACTIVE:
        why = f"the book itself is {book.get_status_display().lower()}"
    elif not account.is_active:
        why = "its bank account has been deactivated"
    elif account.status != BankAccountStatus.ACTIVE:
        why = f"its bank account is {account.get_status_display().lower()}"
    else:
        why = "its bank account has no tagged ledger account, so there is nothing to credit"
    raise ValidationError(
        f"A cheque cannot be written from {label}: {why}. Nothing was posted. Pick a book "
        "from an active bank account, or reactivate the account in Bank Management first."
    )


def _project_for(cost_center):
    """The project a cost center is booked against, if it has one."""
    return getattr(cost_center, 'cost_center_project', None)


# =============================================================================
# SOURCE LINK
# =============================================================================

def record_source_link(*, entry, company, source_type, hrm_object_id, hrm_parent_id='',
                       label=''):
    """
    Note which HRM object raised this voucher, so ERP can link back to it.

    Idempotent on the entry, because the posting services are: a retry that reaches an
    already-posted voucher must not leave a second link behind it.

    Never raises. A missing link makes the voucher's "Source Document" panel empty, which
    is exactly where it was before this existed — not a reason to fail a payroll posting
    that is otherwise complete and balanced.
    """
    from accounting.payroll_accounting.models import HRMVoucherSourceLink

    try:
        link, _ = HRMVoucherSourceLink.objects.update_or_create(
            journal_entry=entry,
            defaults={
                'company': company,
                'source_type': source_type,
                'hrm_object_id': str(hrm_object_id or '')[:64],
                'hrm_parent_id': str(hrm_parent_id or '')[:64],
                'label': (label or '')[:255],
            },
        )
        return link
    except Exception:                                           # pragma: no cover - defensive
        logger.exception(
            "Could not record the HRM source link for voucher %s (%s %s)",
            entry.pk, source_type, hrm_object_id,
        )
        return None


#: Voucher statuses under which a document link no longer reserves its HRM object. An
#: ARCHIVED voucher never reached the GL and a REVERSED one has been offset by its mirror,
#: so in both cases the loan or advance is free to be posted again.
DEAD_VOUCHER_STATUSES = ('ARCHIVED', 'REVERSED')


def live_linked_object_ids(*, source_type, hrm_object_ids):
    """
    Which of these HRM objects are already covered by a voucher that still stands.

    The double-post guard for consolidated vouchers. A per-object voucher is protected by
    ``JournalEntry.external_id`` — the key *is* the object id, so a second one cannot be
    created. A batch voucher keys on a digest of its members instead, which protects the
    batch and says nothing about any individual member: two overlapping batches would each
    pass the key check and debit the same loan twice.

    So membership is checked directly. Returns the subset of ``hrm_object_ids`` that already
    carry a live link, for the caller to drop from the batch.

    Reads, never writes, and is deliberately not wrapped in try/except: unlike the link
    *writes* around it — where a missing link only costs a panel on a page — a failure here
    would mean posting a voucher whose members were never checked, which is the exact thing
    this exists to prevent. Let it raise.
    """
    from accounting.payroll_accounting.models import HRMVoucherDocumentLink

    ids = [str(i)[:64] for i in hrm_object_ids if i not in (None, '')]
    if not ids:
        return set()

    return set(
        HRMVoucherDocumentLink.objects
        .filter(source_type=source_type, hrm_object_id__in=ids)
        .exclude(journal_entry__status__in=DEAD_VOUCHER_STATUSES)
        .values_list('hrm_object_id', flat=True)
    )


def record_document_links(*, entry, company, source_type, documents):
    """
    Note every HRM document this voucher covers — one row each, many per voucher.

    ``record_source_link`` above records the single object that *raised* the voucher;
    this records everything it *contains*. For a per-object voucher the two say the same
    thing, and that is fine: the row here is what makes the double-post guard work
    uniformly, so every payroll service writes it whether it batches or not.

    ``documents`` is an iterable of
    ``{'hrm_object_id', 'hrm_parent_id', 'employee_id', 'amount', 'label'}``.

    Replaces whatever this voucher had before, so an idempotent re-post does not double the
    list. Never raises, for the same reason ``record_source_link`` does not — the guard
    above is the part that must be right, and it has already run by the time we get here.
    """
    from accounting.payroll_accounting.models import HRMVoucherDocumentLink

    try:
        HRMVoucherDocumentLink.objects.filter(journal_entry=entry).delete()
        rows = [
            HRMVoucherDocumentLink(
                journal_entry=entry,
                company=company,
                source_type=source_type,
                hrm_object_id=str(doc.get('hrm_object_id') or '')[:64],
                hrm_parent_id=str(doc.get('hrm_parent_id') or '')[:64],
                employee_id=str(doc.get('employee_id') or '')[:64],
                amount=doc.get('amount') or 0,
                label=(doc.get('label') or '')[:255],
            )
            for doc in documents
            if doc.get('hrm_object_id')
        ]
        if rows:
            HRMVoucherDocumentLink.objects.bulk_create(rows, batch_size=500)
        return rows
    except Exception:                                           # pragma: no cover - defensive
        logger.exception(
            "Could not record HRM document links for voucher %s (%s)",
            getattr(entry, 'pk', None), source_type,
        )
        return []


# =============================================================================
# CASCADE — when finance finally posts the voucher
# =============================================================================

def post_linked_documents(entry):
    """
    Post the bank transactions and stamp the cheques that were waiting on this voucher.

    Payroll raises a voucher and its satellites together, all unposted, and this is what
    lets one action later move them as one. Called from the journal posting path for any
    entry carrying a payroll ``system_source``.

    Best-effort per document and never raises: the voucher is already posted by the time
    this runs, and failing the whole post because a bank transaction would not move would
    leave the GL and the bank book in exactly the disagreement this exists to prevent. Each
    failure is logged with the document that caused it.
    """
    from accounting.bank_management.models import BankTransaction, BankTransactionStatus
    from accounting.cheque_management.models import Cheque

    results = {'bank_transactions': [], 'cheques': [], 'errors': []}

    for txn in BankTransaction.objects.filter(
        journal_entry=entry, status=BankTransactionStatus.SUBMITTED,
    ):
        try:
            # The journal entry is already posted, so only the transaction's own state has
            # to move — its GL side is this very entry.
            txn.status = BankTransactionStatus.POSTED
            txn.posted_at = timezone.now()
            txn.save(update_fields=['status', 'posted_at'])
            results['bank_transactions'].append(txn.txn_no)
        except Exception as e:                                  # pragma: no cover - defensive
            logger.exception("Could not post bank transaction %s for entry %s", txn.pk, entry.pk)
            results['errors'].append(f"Bank transaction {txn.txn_no}: {e}")

    for cheque in Cheque.objects.filter(posted_journal_id=entry, posted_at__isnull=True):
        try:
            cheque.posted_at = timezone.now()
            cheque.save(update_fields=['posted_at'])
            results['cheques'].append(cheque.cheque_number)
        except Exception as e:                                  # pragma: no cover - defensive
            logger.exception("Could not stamp cheque %s for entry %s", cheque.pk, entry.pk)
            results['errors'].append(f"Cheque {cheque.cheque_number}: {e}")

    return results


def unwind_linked_documents(entry, *, reason=''):
    """
    Undo the satellites when their voucher is reversed or cancelled.

    A reversed payroll voucher whose cheque is still ISSUED means a cheque somebody can
    still cash for a payroll that no longer exists, and a live BankTransaction means the
    bank book keeps a withdrawal the ledger has taken back. Both are unwound here.

    Cheques go through ``ChequeService.sync_on_source_reversal``, which exists for exactly
    this situation: it walks the cheque to a truthful status without posting anything,
    because the GL has already been dealt with by the caller. An outgoing cheque lands on
    STOPPED rather than CANCELLED — it was written and may be in someone's hands, so the
    honest statement is "stop this at the bank", not "this never happened". Cheques already
    stopped, cancelled or bounced are left alone.
    """
    from accounting.bank_management.models import BankTransaction, BankTransactionStatus
    from accounting.cheque_management.models import Cheque, ChequeStatus
    from accounting.cheque_management.utils.cheque_service import ChequeService

    results = {'bank_transactions': [], 'cheques': [], 'needs_attention': [], 'errors': []}

    service = ChequeService()
    for cheque in Cheque.objects.filter(posted_journal_id=entry):
        try:
            before = cheque.status
            service.sync_on_source_reversal(
                cheque, reason=reason or 'Payroll reversed', user_name='Payroll reversal',
            )
            results['cheques'].append(cheque.cheque_number)
            if before in (ChequeStatus.PRESENTED, ChequeStatus.CLEARED):
                results['needs_attention'].append(
                    f"Cheque {cheque.cheque_number} was already {before} when the payroll "
                    "was reversed. It is marked STOPPED here, but the bank must be told."
                )
        except Exception as e:                                  # pragma: no cover - defensive
            logger.exception("Could not unwind cheque %s for entry %s", cheque.pk, entry.pk)
            results['errors'].append(f"Cheque {cheque.cheque_number}: {e}")

    for txn in BankTransaction.objects.filter(journal_entry=entry).exclude(
        status__in=[BankTransactionStatus.REVERSED, BankTransactionStatus.CANCELLED],
    ):
        try:
            # The GL side is the voucher, which the caller has already reversed or archived,
            # so the transaction only has to stop standing. A mirror transaction would
            # double-count against a reversal that has already happened in the ledger.
            txn.status = (
                BankTransactionStatus.REVERSED if txn.status == BankTransactionStatus.POSTED
                else BankTransactionStatus.CANCELLED
            )
            txn.narration = f"{txn.narration} [reversed: {reason}]".strip()[:2000] \
                if reason else txn.narration
            txn.save(update_fields=['status', 'narration'])
            results['bank_transactions'].append(txn.txn_no)
        except Exception as e:                                  # pragma: no cover - defensive
            logger.exception("Could not unwind bank transaction %s", txn.pk)
            results['errors'].append(f"Bank transaction {txn.txn_no}: {e}")

    return results
