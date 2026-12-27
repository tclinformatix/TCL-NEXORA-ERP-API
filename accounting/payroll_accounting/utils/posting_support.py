"""
Shared machinery for the four payroll posting services.

Three things all of them need, and which are easy to get subtly wrong if each service
rolls its own: the idempotency key lookup, line accumulation with correct grouping, and a
balance assertion that fails with a message someone can act on.

Not in the plan's original file list — extracted once the second service repeated the
first. The services themselves stay thin: read config, build lines, post.
"""

from collections import OrderedDict
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.models import JournalEntry
from accounting.payroll_accounting.utils.config_resolver import quantize_amount


ZERO = Decimal('0.00')


# =============================================================================
# IDEMPOTENCY
# =============================================================================

# JournalEntry.external_id is globally unique, which is what makes it the idempotency key.
# HRM retries a failed post — a network timeout after ERP committed is the case that
# matters — and must not produce a second voucher for the same payroll run.

SOURCE_PAYROLL_ACCRUAL = 'PAYROLL_ACCRUAL'
SOURCE_PAYROLL_DISB = 'PAYROLL_DISB'
SOURCE_EMP_LOAN_DISB = 'EMP_LOAN_DISB'
SOURCE_EMP_ADV_DISB = 'EMP_ADV_DISB'

# Money coming back: an employee paying a loan down outside payroll. Keyed on the receipt,
# not the settlement, because one settlement may be paid in several parts.
SOURCE_EMP_LOAN_SETTLE = 'EMP_LOAN_SETTLE'

# Legacy debt brought onto the ledger. Keyed on the loan or advance itself rather than on a
# disbursement: a legacy row's outstanding balance is a property of the parent, and several
# legacy disbursements against one loan are one opening balance, not several.
SOURCE_EMP_LOAN_OPENING = 'EMP_LOAN_OPENING'
SOURCE_EMP_ADV_OPENING = 'EMP_ADV_OPENING'


def build_batch_id(*parts):
    """
    A stable 12-hex digest of what a batch contains.

    Content-hashed rather than counted, for the same reason
    ``utils_payroll_accounting.build_batch_seq`` is: a counter needs somewhere to keep the
    count and gets it wrong the moment two callers race, while a digest of the members is
    the same value every time the same batch is sent and a different one the moment the
    membership changes. That is exactly the property the idempotency key needs — a retry
    after a timeout must land on the voucher that already exists, and a genuinely different
    batch must not.

    Callers pass the discriminators that define the batch (the cut-off date, the sorted
    object ids); ordering inside the digest is the caller's job, because "the same set in a
    different order" must hash the same.
    """
    import hashlib

    material = '|'.join(str(p) for p in parts)
    return hashlib.sha256(material.encode('utf-8')).hexdigest()[:12]


def build_external_id(source, *parts):
    """``SOURCE:part:part`` — the voucher's idempotency key. Max 120 chars in the column."""
    key = ':'.join([source] + [str(p) for p in parts if p not in (None, '')])
    if len(key) > 120:
        raise ValidationError(f"Idempotency key is too long for the column: {key!r}")
    return key


def find_existing_entry(external_id):
    """
    The voucher already posted under this key, if any.

    Deliberately does not filter on status: a REVERSED entry still occupies the key, and
    returning it tells the caller "this was posted and then reversed" rather than letting a
    re-post fail on the unique constraint. ``posting_reversal_service`` releases the key
    when a corrected re-post is intended.
    """
    return (
        JournalEntry.objects
        .select_related('journal', 'company', 'currency')
        .filter(external_id=external_id)
        .first()
    )


# =============================================================================
# LINE ACCUMULATION
# =============================================================================

class LineAccumulator:
    """
    Collects journal lines, merging those that are genuinely the same line.

    Grouping key is ``(account, cost_center, subsidiary_entity, side)``. That is what makes
    a 400-employee run produce a readable voucher: the expense side collapses to a handful
    of lines per cost center, while the employee-tagged control legs stay one per employee
    because their subsidiary differs.

    Insertion order is preserved (debits added first stay first), so the voucher reads the
    way an accountant would write it.
    """

    def __init__(self):
        self._lines = OrderedDict()

    def add(self, *, account, cost_center, amount, side, description,
            subsidiary_entity=None, merge=True):
        """
        Add one leg. ``amount`` is quantised and zero amounts are dropped.

        ``merge=False`` forces a distinct line even when the key matches — used where a
        per-employee breakdown must survive even if two employees somehow share a
        subsidiary entity.
        """
        amount = quantize_amount(amount)
        if amount == ZERO:
            return
        if amount < ZERO:
            raise ValidationError(
                f"Negative amount {amount} for '{description}'. Payroll postings carry the "
                "sign in the debit/credit side, never in the amount."
            )
        if account is None:
            raise ValidationError(f"No GL account resolved for '{description}'.")
        if cost_center is None:
            raise ValidationError(f"No cost center resolved for '{description}'.")

        key = (
            str(getattr(account, 'pk', account)),
            str(getattr(cost_center, 'pk', cost_center)),
            str(getattr(subsidiary_entity, 'pk', '')) if subsidiary_entity else '',
            side,
            len(self._lines) if not merge else '',
        )
        existing = self._lines.get(key)
        if existing:
            existing[side] += amount
            return

        self._lines[key] = {
            'account': account,
            'cost_center': cost_center,
            'subsidiary_entity': subsidiary_entity,
            'description': description,
            'debit': amount if side == 'debit' else ZERO,
            'credit': amount if side == 'credit' else ZERO,
        }

    def debit(self, **kwargs):
        self.add(side='debit', **kwargs)

    def credit(self, **kwargs):
        self.add(side='credit', **kwargs)

    def totals(self):
        debit = sum((ln['debit'] for ln in self._lines.values()), ZERO)
        credit = sum((ln['credit'] for ln in self._lines.values()), ZERO)
        return quantize_amount(debit), quantize_amount(credit)

    def as_lines(self):
        """
        Debits first, then credits, each in the order they were added.

        Services build lines employee by employee, which would otherwise interleave the two
        sides. A voucher reads the way it is written down — every debit, then every credit.
        """
        lines = list(self._lines.values())
        return (
            [ln for ln in lines if ln['debit'] > ZERO]
            + [ln for ln in lines if ln['debit'] == ZERO]
        )

    def __len__(self):
        return len(self._lines)


# =============================================================================
# VALIDATION
# =============================================================================

def assert_balanced(accumulator, context):
    """
    Refuse an unbalanced voucher before it reaches PostingEngine.

    PostingEngine checks this too, but its message names only the two totals. By the time
    it fires, the entry row and all its lines already exist and have to be rolled back. A
    payload arithmetic error is HRM's bug, and the message should say so with the numbers.
    """
    debit, credit = accumulator.totals()
    if debit != credit:
        raise ValidationError(
            f"{context} does not balance: debit {debit} vs credit {credit} "
            f"(difference {quantize_amount(debit - credit)}). "
            "The payroll figures sent by HRM are internally inconsistent; no voucher was created."
        )
    if debit == ZERO:
        raise ValidationError(
            f"{context} has no amounts to post. Every line came to zero."
        )
    return debit


def post_employee_control_disbursement(
    *, company, payload, source, control_account_field, control_purpose,
    document_label, id_field,
):
    """
    Post a two-line "money out to one employee against an employee control account" voucher,
    and create whatever instrument the payment method actually implies.

        Dr  <control account>  [EMP]   disbursed amount
            Cr  Bank / Cash ledger

    Loans and advances differ only in which control account is debited and what the voucher
    is called, so both services delegate here rather than each carrying its own copy of the
    resolve-check-post sequence. Recovery of either is a credit inside the monthly accrual,
    not a voucher of its own.

    **The method is carried out, not just recorded.** BANK produces a ``BankTransaction`` so
    the payment reaches the bank book and the reconciliation; CHEQUE writes a real cheque on
    a real leaf, printable, with its own lifecycle; CASH credits the named cash-on-hand
    account and produces no instrument, because there is none. Until this change CHEQUE was
    a word on the payload that quietly posted as a bank transfer and left nothing behind.

    ``payload`` (beyond the identifiers):

        {
          'amount', 'disbursement_date', 'reference',
          'payment_method':      'BANK' | 'CASH' | 'CHEQUE',
          'erp_bank_account_id': uuid|None,   # BANK / CHEQUE; None ⇒ company default
          'erp_cash_account_id': uuid|None,   # CASH;           None ⇒ company default
          'erp_cost_center_id':  uuid|None,   # override; else derived from the employee
          'erp_project_id':      uuid|None,   # cheques need a project; else from the cost center
          'cheque': {'cheque_book_id', 'cheque_number', 'cheque_date',
                     'payee_name', 'is_post_dated',
                     'cheque_leaf_id'},       # the page to write on; None ⇒ next free
        }

    Returns ``(JournalEntry, amount)``. The entry is left SUBMITTED — see ``posting_common``.
    """
    from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

    from accounting.payroll_accounting.utils.config_resolver import (
        build_cost_center_map,
        get_base_currency,
        get_payroll_config,
        payroll_location_ref,
        require_account,
        resolve_cost_center_for_employee,
        resolve_payment_journal,
    )
    from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
        get_employee_subsidiary,
        get_employees_by_id,
    )
    from accounting.payroll_accounting.utils.narration_builder import (
        control_disbursement_narration,
        control_funding_line,
        control_receivable_line,
        who_is,
    )
    from accounting.payroll_accounting.utils.payment_mechanism import (
        CASH, CHEQUE, create_bank_transaction, issue_cheque, record_document_links,
        record_source_link, resolve_funding,
    )

    disbursement_id = payload.get(id_field)
    if not disbursement_id:
        raise ValidationError(f"{id_field} is required to post a {document_label.lower()}.")

    employee_id = str(payload.get('employee_id') or '')
    if not employee_id:
        raise ValidationError(f"employee_id is required to post a {document_label.lower()}.")

    external_id = build_external_id(source, disbursement_id)
    existing = find_existing_entry(external_id)
    if existing:
        return existing, entry_debit_total(existing)

    amount = quantize_amount(payload.get('amount'))
    if amount <= ZERO:
        article = 'An' if document_label[:1].upper() in 'AEIOU' else 'A'
        raise ValidationError(
            f"{article} {document_label.lower()} must be for a positive amount (got {amount})."
        )

    config = get_payroll_config(company)
    currency = get_base_currency(company)
    disbursement_date = to_date(payload.get('disbursement_date'))
    if not disbursement_date:
        raise ValidationError(
            f"disbursement_date is required to post a {document_label.lower()}."
        )

    control_account = require_account(config, control_account_field, control_purpose)

    employee = get_employees_by_id(company, [employee_id])[employee_id]
    subsidiary = get_employee_subsidiary(company, employee)
    cost_center_map = build_cost_center_map(
        company, config, {payroll_location_ref(employee)}, employees=[employee],
    )
    cost_center = _resolve_cost_center(
        payload.get('erp_cost_center_id'), employee, cost_center_map, config,
        resolve_cost_center_for_employee,
    )
    who = who_is(employee, employee_id)

    funding = resolve_funding(
        company, config, payload.get('payment_method'),
        erp_bank_account_id=payload.get('erp_bank_account_id'),
        erp_cash_account_id=payload.get('erp_cash_account_id'),
    )
    # The voucher type follows how the money actually left — the same bank / cash / cheque
    # payment journals salary uses — so it is resolved after the method is settled, not before.
    journal = resolve_payment_journal(config, funding.method)
    cheque_config = payload.get('cheque') or {}
    cheque_number = cheque_config.get('cheque_number')

    lines = LineAccumulator()
    lines.debit(
        account=control_account, cost_center=cost_center, amount=amount,
        subsidiary_entity=subsidiary,
        description=control_receivable_line(
            document_label=document_label, who=who, amount=amount),
    )
    lines.credit(
        account=funding.ledger_account, cost_center=cost_center, amount=amount,
        description=control_funding_line(
            method=funding.method, bank_account=funding.bank_account,
            cash_account=funding.cash_account, cheque_number=cheque_number, who=who,
        ),
    )

    total = assert_balanced(lines, f"{document_label} for {who}")

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=disbursement_date,
        currency=currency,
        narration=control_disbursement_narration(
            document_label=document_label, who=who, method=funding.method,
            bank_account=funding.bank_account, cash_account=funding.cash_account,
            cheque_number=cheque_number, reference=payload.get('reference'),
        ),
        reference=payload.get('reference') or str(disbursement_id),
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=f"HRM {document_label} {disbursement_id} — {who}",
        is_system_generated=True,
        system_source=source,
        # Left SUBMITTED for finance to post; the instrument below is created unposted to
        # match. See posting_common and payment_mechanism.
        finalize=False,
    )

    record_source_link(
        entry=entry, company=company,
        source_type=source,
        hrm_object_id=disbursement_id,
        # The disbursement has no page of its own; the loan or advance does.
        hrm_parent_id=payload.get('hrm_parent_id') or '',
        label=f"{document_label} — {who}",
    )
    # A single-object voucher has exactly one document, and writing it here is not
    # redundant with the source link above: the document links are what the batch guard
    # reads, so a disbursement posted through this path must be visible to it. Otherwise a
    # batch could later cover a disbursement that already has a voucher of its own.
    record_document_links(
        entry=entry, company=company, source_type=source,
        documents=[{
            'hrm_object_id': disbursement_id,
            'hrm_parent_id': payload.get('hrm_parent_id') or '',
            'employee_id': employee_id,
            'amount': amount,
            'label': f"{document_label} — {who}",
        }],
    )

    # ── The instrument the method actually implies ───────────────────────────
    cheque = None
    bank_txn = None

    if funding.method == CHEQUE:
        cheque = issue_cheque(
            company=company, funding=funding, entry=entry, journal=journal,
            amount=amount, cheque_date=to_date(cheque_config.get('cheque_date'))
            or disbursement_date,
            cost_center=cost_center, control_account=control_account,
            project=_resolve_project(payload.get('erp_project_id')),
            subsidiary_entity=subsidiary,
            cheque_book_id=cheque_config.get('cheque_book_id'),
            cheque_number=cheque_number,
            cheque_leaf_id=cheque_config.get('cheque_leaf_id') or None,
            payee_name=(
                cheque_config.get('payee_name')
                or getattr(employee, 'employee_full_name', '') or employee_id
            ),
            is_post_dated=bool(cheque_config.get('is_post_dated')),
            remarks=f"{document_label} {disbursement_id}",
        )
    elif funding.method != CASH:
        bank_txn = create_bank_transaction(
            company=company, funding=funding, entry=entry, amount=amount,
            txn_date=disbursement_date, currency=currency,
            narration=control_funding_line(
                method=funding.method, bank_account=funding.bank_account, who=who),
            reference=payload.get('reference') or str(disbursement_id),
            cost_center=cost_center, counterparty_account=control_account,
            subsidiary_entity=subsidiary,
        )

    from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

    # Handed back so HRM can store the ids and link to the instrument from its own screens.
    entry._payroll_cheque = cheque
    entry._payroll_bank_transaction = bank_txn
    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    return entry, total


def post_employee_control_receipt(
    *, company, payload, source, control_account_field, control_purpose,
    interest_account_field, interest_purpose, document_label, id_field,
):
    """
    Post "money in from one employee against an employee control account".

        Dr  Bank / Cash ledger               principal + interest
            Cr  <control account>  [EMP]     principal
            Cr  Interest income              interest (only when there is any)

    The mirror of :func:`post_employee_control_disbursement`. A cheque here is one the
    *employee* wrote, so no leaf comes off the company's books: it is banked, and its number
    is kept in the reference and narration.

    ``payload`` (beyond the identifiers): ``principal_amount``, ``interest_amount``,
    ``receipt_date``, ``payment_method``, ``erp_bank_account_id``, ``erp_cash_account_id``,
    ``erp_cost_center_id``, ``cheque_number``, ``reference``, ``hrm_parent_id``.

    Returns ``(JournalEntry, amount)``. The entry is left SUBMITTED — see ``posting_common``.
    """
    from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

    from accounting.payroll_accounting.utils.config_resolver import (
        build_cost_center_map, get_base_currency, get_payroll_config, payroll_location_ref,
        require_account, resolve_cost_center_for_employee, resolve_employee_receipt_journal,
    )
    from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
        get_employee_subsidiary, get_employees_by_id,
    )
    from accounting.payroll_accounting.utils.narration_builder import (
        control_receipt_funding_line, control_receipt_narration, control_settled_line, who_is,
    )
    from accounting.payroll_accounting.utils.payment_mechanism import (
        create_bank_transaction, record_document_links, record_source_link, resolve_funding,
    )
    from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

    receipt_id = payload.get(id_field)
    if not receipt_id:
        raise ValidationError(f"{id_field} is required to post an {document_label.lower()}.")
    employee_id = str(payload.get('employee_id') or '')
    if not employee_id:
        raise ValidationError(f"employee_id is required to post an {document_label.lower()}.")

    external_id = build_external_id(source, receipt_id)
    existing = find_existing_entry(external_id)
    if existing:
        return existing, entry_debit_total(existing)

    principal = quantize_amount(payload.get('principal_amount') or 0)
    interest = quantize_amount(payload.get('interest_amount') or 0)
    if principal < ZERO or interest < ZERO or principal + interest <= ZERO:
        raise ValidationError(
            f"An {document_label.lower()} must be for a positive amount "
            f"(got principal {principal}, interest {interest})."
        )
    amount = principal + interest

    receipt_date = to_date(payload.get('receipt_date'))
    if not receipt_date:
        raise ValidationError(f"receipt_date is required to post an {document_label.lower()}.")

    config = get_payroll_config(company)
    currency = get_base_currency(company)
    control_account = require_account(config, control_account_field, control_purpose)

    employee = get_employees_by_id(company, [employee_id])[employee_id]
    subsidiary = get_employee_subsidiary(company, employee)
    cost_center = _resolve_cost_center(
        payload.get('erp_cost_center_id'), employee,
        build_cost_center_map(
            company, config, {payroll_location_ref(employee)}, employees=[employee]),
        config, resolve_cost_center_for_employee,
    )
    who = who_is(employee, employee_id)
    funding = resolve_funding(
        company, config, payload.get('payment_method'),
        erp_bank_account_id=payload.get('erp_bank_account_id'),
        erp_cash_account_id=payload.get('erp_cash_account_id'),
    )
    how = {
        'method': funding.method, 'bank_account': funding.bank_account,
        'cash_account': funding.cash_account, 'cheque_number': payload.get('cheque_number'),
    }
    reference = payload.get('reference') or payload.get('cheque_number') or str(receipt_id)
    funding_line = control_receipt_funding_line(who=who, **how)

    lines = LineAccumulator()
    lines.debit(account=funding.ledger_account, cost_center=cost_center, amount=amount,
                description=funding_line)
    lines.credit(account=control_account, cost_center=cost_center, amount=principal,
                 subsidiary_entity=subsidiary,
                 description=control_settled_line(who=who, amount=principal))
    if interest:
        lines.credit(account=require_account(config, interest_account_field, interest_purpose),
                     cost_center=cost_center, amount=interest,
                     description=f"Loan interest received — {who}")
    total = assert_balanced(lines, f"{document_label} for {who}")

    entry = post_entry_lines(
        company=company, journal=resolve_employee_receipt_journal(config),
        date=receipt_date, currency=currency,
        narration=control_receipt_narration(
            document_label=document_label, who=who, reference=payload.get('reference'), **how),
        reference=reference,
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=f"HRM {document_label} {receipt_id} — {who}",
        is_system_generated=True,
        system_source=source,
        finalize=False,
    )

    label = f"{document_label} — {who}"
    parent_id = payload.get('hrm_parent_id') or ''
    record_source_link(entry=entry, company=company, source_type=source,
                       hrm_object_id=receipt_id, hrm_parent_id=parent_id, label=label)
    record_document_links(entry=entry, company=company, source_type=source, documents=[{
        'hrm_object_id': receipt_id, 'hrm_parent_id': parent_id,
        'employee_id': employee_id, 'amount': amount, 'label': label,
    }])

    # Cash has no bank leg, for which this returns None.
    entry._payroll_cheque = None
    entry._payroll_bank_transaction = create_bank_transaction(
        company=company, funding=funding, entry=entry, amount=amount,
        txn_date=receipt_date, currency=currency, narration=funding_line,
        reference=reference, cost_center=cost_center, counterparty_account=control_account,
        subsidiary_entity=subsidiary, incoming=True,
    )
    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    return entry, total


def post_employee_control_opening(
    *, company, payload, source, control_account_field, control_purpose,
    document_label, id_field,
):
    """
    Bring one legacy loan or advance onto the ledger.

        Dr  <control account>  [EMP]   outstanding legacy balance
            Cr  Opening balance / suspense

    **Why this voucher has to exist.** A loan disbursed before the integration was money that
    left the business with no journal entry, so the employee's control account has never been
    debited. Payroll then recovers it and credits that account every month, driving the
    receivable — and the employee's sub-ledger — steadily negative. The company appears to owe
    its staff money it is in fact collecting from them. Nothing else in the system can fix
    that: the recovery postings are correct, it is the opening position that is missing.

    **Why the credit is not bank or cash.** The cash went out in an earlier period and is
    already reflected in whatever opening trial balance was loaded. Crediting bank here would
    say it left twice. The contra is an equity or suspense account — the ordinary treatment
    for any balance carried in from a prior system — which is why
    ``employee_control_opening_balance`` refuses an asset account.

    ``payload``:

        {
          '<id_field>':        str,          # HRM loan / advance pk — the idempotency key
          'employee_id':       str,
          'amount':            Decimal-ish,  # outstanding, not originally disbursed
          'as_of_date':        'YYYY-MM-DD',
          'reference':         str,          # optional
          'erp_cost_center_id': uuid|None,   # optional override
        }

    Returns ``(JournalEntry, amount)``. Left SUBMITTED like every other payroll voucher —
    a backfill is a set of ordinary vouchers a human still has to approve, not a privileged
    write that bypasses the books.
    """
    from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

    from accounting.payroll_accounting.utils.config_resolver import (
        build_cost_center_map,
        get_base_currency,
        get_payroll_config,
        payroll_location_ref,
        require_account,
        resolve_cost_center_for_employee,
        resolve_payroll_journal,
    )
    from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
        get_employee_subsidiary,
        get_employees_by_id,
    )
    from accounting.payroll_accounting.utils.narration_builder import (
        opening_balance_contra_line,
        opening_balance_control_line,
        opening_balance_narration,
        who_is,
    )
    from accounting.payroll_accounting.utils.payment_mechanism import (
        record_document_links, record_source_link,
    )

    parent_id = payload.get(id_field)
    if not parent_id:
        raise ValidationError(f"{id_field} is required to post a {document_label.lower()}.")

    employee_id = str(payload.get('employee_id') or '')
    if not employee_id:
        raise ValidationError(f"employee_id is required to post a {document_label.lower()}.")

    external_id = build_external_id(source, parent_id)
    existing = find_existing_entry(external_id)
    if existing:
        return existing, entry_debit_total(existing)

    amount = quantize_amount(payload.get('amount'))
    if amount <= ZERO:
        raise ValidationError(
            f"A {document_label.lower()} must be for a positive amount (got {amount}). "
            "A legacy loan with nothing left outstanding needs no opening balance."
        )

    config = get_payroll_config(company)
    # The payroll journal, not the disbursement one: no money moves here. A disbursement
    # journal is usually a BANK/CASH journal, and a bank journal carrying an entry that never
    # touches the bank is exactly the kind of thing that makes a reconciliation unexplainable.
    journal = resolve_payroll_journal(config)
    currency = get_base_currency(company)

    as_of_date = to_date(payload.get('as_of_date'))
    if not as_of_date:
        raise ValidationError(
            f"as_of_date is required to post a {document_label.lower()} — it is the date the "
            "balance is being brought forward at."
        )

    control_account = require_account(config, control_account_field, control_purpose)
    contra_account = require_account(
        config, 'employee_control_opening_balance',
        'opening balance contra account for legacy employee debt',
    )

    employee = get_employees_by_id(company, [employee_id])[employee_id]
    subsidiary = get_employee_subsidiary(company, employee)
    cost_center_map = build_cost_center_map(
        company, config, {payroll_location_ref(employee)}, employees=[employee],
    )
    cost_center = _resolve_cost_center(
        payload.get('erp_cost_center_id'), employee, cost_center_map, config,
        resolve_cost_center_for_employee,
    )
    who = who_is(employee, employee_id)

    lines = LineAccumulator()
    lines.debit(
        account=control_account, cost_center=cost_center, amount=amount,
        subsidiary_entity=subsidiary,
        description=opening_balance_control_line(
            document_label=document_label, who=who, amount=amount),
    )
    lines.credit(
        account=contra_account, cost_center=cost_center, amount=amount,
        description=opening_balance_contra_line(who=who, as_of_date=as_of_date),
    )

    total = assert_balanced(lines, f"{document_label} for {who}")

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=as_of_date,
        currency=currency,
        narration=opening_balance_narration(
            document_label=document_label, who=who, as_of_date=as_of_date,
            reference=payload.get('reference'),
        ),
        reference=payload.get('reference') or str(parent_id),
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=f"HRM {document_label} {parent_id} — {who}",
        is_system_generated=True,
        system_source=source,
        finalize=False,
    )

    record_source_link(
        entry=entry, company=company,
        source_type=source,
        hrm_object_id=parent_id,
        # The loan or advance is both the key and the page to open — unlike a disbursement,
        # which has a parent because it has no page of its own.
        hrm_parent_id=parent_id,
        label=f"{document_label} — {who}",
    )
    # Written for the batch guard's benefit as much as the reader's: a loan brought forward
    # through this single-object path must be visible to the batch service, or a later batch
    # would bring it forward a second time.
    record_document_links(
        entry=entry, company=company, source_type=source,
        documents=[{
            'hrm_object_id': parent_id,
            'hrm_parent_id': parent_id,
            'employee_id': employee_id,
            'amount': amount,
            'label': f"{document_label} — {who}",
        }],
    )

    from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    return entry, total


def post_employee_control_opening_batch(
    *, company, payload, source, control_account_field, control_purpose,
    document_label, id_field,
):
    """
    Bring a whole batch of legacy loans or advances onto the ledger in **one** voucher.

        Dr  <control account>  [EMP A]   outstanding at the cut-off
        Dr  <control account>  [EMP B]   outstanding at the cut-off
        ...
            Cr  Opening balance / suspense   the total

    The single-object ``post_employee_control_opening`` above is unchanged and still serves
    its own endpoint. This exists because the backfill it was written for is not a one-object
    operation: a company with four hundred staff each holding a loan and an advance produced
    eight hundred separate vouchers, every one of them SUBMITTED into the same approval
    queue, for what is a single accounting event — "here is the debt we are carrying in from
    the old system". Nobody reviews eight hundred vouchers, and the ledger is no more
    accurate for having them.

    **Consolidating costs the sub-ledger nothing, which is the only reason it is safe.** Each
    employee keeps a debit line of their own, tagged to their own subsidiary entity
    (``merge=False``), so ``Σ subsidiary balances == the control account balance`` exactly as
    before. Only the contra side collapses, and it collapses per cost center rather than to a
    single line, so a cost-center report still reads true.

    ``payload``:

        {
          'batch_id':   str,            # optional; derived from the members if absent
          'as_of_date': 'YYYY-MM-DD',
          'reference':  str,            # optional, batch-level
          'items': [
            {
              '<id_field>':         str,          # loan / advance pk
              'employee_id':        str,
              'amount':             Decimal-ish,  # outstanding, not originally disbursed
              'reference':          str,          # optional, per item
              'erp_cost_center_id': uuid|None,    # optional override
            },
            ...
          ],
        }

    Returns ``(JournalEntry|None, total, results)``. The entry is ``None`` when every member
    was already covered by a voucher that still stands — a re-run of a finished backfill,
    which is a success and not an error. ``results`` carries the per-member outcome either
    way, because the caller has to record what happened to each one.
    """
    from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

    from accounting.payroll_accounting.utils.config_resolver import (
        build_cost_center_map,
        get_base_currency,
        get_payroll_config,
        payroll_location_ref,
        require_account,
        resolve_cost_center_for_employee,
        resolve_payroll_journal,
    )
    from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
        get_employee_subsidiaries,
        get_employees_by_id,
    )
    from accounting.payroll_accounting.utils.narration_builder import (
        opening_balance_batch_narration,
        opening_balance_contra_line,
        opening_balance_control_line,
        who_is,
    )
    from accounting.payroll_accounting.utils.payment_mechanism import (
        live_linked_object_ids, record_document_links, record_source_link,
    )

    as_of_date = to_date(payload.get('as_of_date'))
    if not as_of_date:
        raise ValidationError(
            f"as_of_date is required to post a batch {document_label.lower()} — it is the "
            "date the balances are being brought forward at."
        )

    candidates = _validate_batch_items(
        payload.get('items') or [], id_field=id_field, document_label=document_label,
    )

    # The key is derived from the batch as sent, before anything is dropped. Order matters:
    # deriving it from the survivors instead would mean an exact retry hashed to a different
    # key every time, because the first attempt's own voucher covers every member.
    batch_id = str(payload.get('batch_id') or '').strip() or build_batch_id(
        as_of_date.isoformat(), *sorted(c['object_id'] for c in candidates),
    )
    external_id = build_external_id(source, batch_id)
    existing = find_existing_entry(external_id)
    if existing:
        # An exact retry of this batch. Hand back the voucher it already made.
        existing._payroll_batch_id = batch_id
        existing._payroll_batch_items = [
            {
                'id': c['object_id'], 'employee_id': c['employee_id'],
                'amount': str(c['amount']), 'outcome': 'POSTED',
                'detail': f"Already posted on voucher {existing.doc_no}.",
            }
            for c in candidates
        ]
        return existing, entry_debit_total(existing), existing._payroll_batch_items

    members, results = _drop_live_linked(
        candidates, source=source, live_lookup=live_linked_object_ids,
    )
    if not members:
        # Every member is already covered by some other voucher. A finished backfill re-run
        # answers "nothing to do" rather than failing — the same contract the single-object
        # path has.
        return None, ZERO, results

    config = get_payroll_config(company)
    # The payroll journal, not the disbursement one: no money moves here. See the
    # single-object service above for the full reasoning.
    journal = resolve_payroll_journal(config)
    currency = get_base_currency(company)

    control_account = require_account(config, control_account_field, control_purpose)
    contra_account = require_account(
        config, 'employee_control_opening_balance',
        'opening balance contra account for legacy employee debt',
    )

    # Resolved once for the whole batch rather than once per member, for the same reason the
    # accrual service bulk-resolves: four hundred members is otherwise four hundred trips.
    employee_ids = sorted({m['employee_id'] for m in members})
    employees = get_employees_by_id(company, employee_ids)
    subsidiaries = get_employee_subsidiaries(company, list(employees.values()))
    cost_center_map = build_cost_center_map(
        company, config,
        {payroll_location_ref(e) for e in employees.values()},
        employees=list(employees.values()),
    )

    lines = LineAccumulator()
    documents = []
    for member in members:
        employee = employees[member['employee_id']]
        subsidiary = subsidiaries.get(member['employee_id'])
        cost_center = _resolve_cost_center(
            member['erp_cost_center_id'], employee, cost_center_map, config,
            resolve_cost_center_for_employee,
        )
        who = who_is(employee, member['employee_id'])

        # merge=False: one visible line per loan, even where two loans belong to the same
        # employee and would otherwise collapse. The point of consolidating the voucher is
        # that nothing is lost by doing so.
        lines.add(
            side='debit', merge=False,
            account=control_account, cost_center=cost_center, amount=member['amount'],
            subsidiary_entity=subsidiary,
            description=opening_balance_control_line(
                document_label=document_label, who=who, amount=member['amount']),
        )
        # The contra side merges per cost center, which is what keeps the voucher readable.
        lines.credit(
            account=contra_account, cost_center=cost_center, amount=member['amount'],
            description=opening_balance_contra_line(who=None, as_of_date=as_of_date),
        )

        documents.append({
            'hrm_object_id': member['object_id'],
            # A loan is both the thing keyed on and the page to open.
            'hrm_parent_id': member['object_id'],
            'employee_id': member['employee_id'],
            'amount': member['amount'],
            'label': f"{document_label} — {who}",
        })
        results.append({
            'id': member['object_id'],
            'employee_id': member['employee_id'],
            'amount': str(member['amount']),
            'outcome': 'POSTED',
            'detail': '',
        })

    total = assert_balanced(lines, f"{document_label} batch of {len(members)} item(s)")

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=as_of_date,
        currency=currency,
        narration=opening_balance_batch_narration(
            document_label=document_label, count=len(members), as_of_date=as_of_date,
            total=total, reference=payload.get('reference'),
        ),
        reference=payload.get('reference') or f"{source}-{batch_id}",
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=(
            f"HRM {document_label} — {len(members)} item(s) as at {as_of_date}"
        ),
        is_system_generated=True,
        system_source=source,
        finalize=False,
    )

    record_source_link(
        entry=entry, company=company,
        source_type=source,
        # A batch has no single HRM object behind it, so the batch id identifies it.
        # hrm_parent_id stays blank: there is no one page to send a reader to, which is
        # exactly what the document links below are for.
        hrm_object_id=batch_id,
        hrm_parent_id='',
        label=f"{document_label} — {len(members)} item(s) as at {as_of_date}",
    )
    record_document_links(
        entry=entry, company=company, source_type=source, documents=documents,
    )

    from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    entry._payroll_batch_id = batch_id
    entry._payroll_batch_items = results
    return entry, total, results


def post_employee_control_disbursement_batch(
    *, company, payload, source, control_account_field, control_purpose,
    document_label, id_field,
):
    """
    Pay out many loans or advances on **one** voucher, and create the instruments behind it.

        Dr  <control account>  [EMP A]   disbursed to A
        Dr  <control account>  [EMP B]   disbursed to B
        ...
            Cr  Bank / Cash ledger        per funding account and cost center

    The single-disbursement service above is unchanged and still serves the one-at-a-time
    path, which is the right shape for a payment somebody makes deliberately. This is for the
    case that shape cannot cover: paying out an approved batch of loans in one go, where a
    voucher each would mean hundreds of vouchers for one act of paying people.

    **One voucher per payment method.** A voucher carries one voucher type, and the type
    follows the method — the bank, cash and cheque payment journals on
    ``PayrollAccountingConfig`` that salary already uses (see ``resolve_payment_journal``). A
    batch that mixes methods therefore posts one voucher per method, all inside this one
    call, so they commit or fail together. The split lives here rather than in HRM on
    purpose: the batch key is derived from HRM disbursement rows that HRM rolls back when a
    call fails, so an HRM-side split that failed on its second method would leave the first
    voucher orphaned under a key no retry could ever produce again.

    A single-method batch keeps the key it always had (``SOURCE:{batch_id}``); each voucher of
    a mixed batch is keyed ``SOURCE:{batch_id}-{method}``. The first key is still checked
    first, so a mixed batch posted before the split existed is returned, not posted again.

    Within one method, employees are grouped by the account that pays them so each account's
    balance stays true. Each bank group produces its own ``BankTransaction``; cheque items
    write a cheque per employee, because a cheque is made out to a person.

    ``payload``:

        {
          'batch_id':        str,          # optional; derived from the members if absent
          'disbursement_date': 'YYYY-MM-DD',
          'reference':       str,          # optional, batch-level
          'payment_method':  'BANK' | 'CASH' | 'CHEQUE',   # batch default
          'erp_bank_account_id', 'erp_cash_account_id',    # batch defaults
          'cheque':          {'cheque_book_id', 'is_post_dated'},
          'items': [
            {
              '<id_field>':  str,            # the disbursement row's pk
              'employee_id': str,
              'amount':      Decimal-ish,
              'hrm_parent_id': str,          # the loan or advance — the page to open
              'reference':   str,
              'payment_method', 'erp_bank_account_id', 'erp_cash_account_id',
              'erp_cost_center_id', 'erp_project_id',
              'cheque':      {'cheque_number', 'cheque_date', 'payee_name',
                              'cheque_leaf_id'},   # the page; None ⇒ next free
            }, ...
          ],
        }

    Returns ``(JournalEntry|None, total, results)``. The entry is the first voucher posted;
    every voucher is on its ``_payroll_vouchers``. ``results`` carries each member's outcome,
    the voucher that covers it, and for a cheque or bank payment the instrument created for
    it, so HRM can store the ids against its own rows.
    """
    from accounting.bank_management.utils.posting_common import to_date

    from accounting.payroll_accounting.utils.payment_mechanism import METHODS, normalise_method

    disbursement_date = to_date(payload.get('disbursement_date'))
    if not disbursement_date:
        raise ValidationError(
            f"disbursement_date is required to post a batch {document_label.lower()}."
        )

    candidates = _validate_batch_items(
        payload.get('items') or [], id_field=id_field, document_label=document_label,
    )

    # Keyed on the batch as sent, before anything is dropped — see the opening-balance
    # service for why that order is the one that makes a retry idempotent.
    batch_id = str(payload.get('batch_id') or '').strip() or build_batch_id(
        disbursement_date.isoformat(), *sorted(c['object_id'] for c in candidates),
    )
    external_id = build_external_id(source, batch_id)
    existing = find_existing_entry(external_id)
    if existing:
        # Either an exact retry of a single-method batch, or a mixed batch posted as one
        # voucher before vouchers were split by method. Both are answered with what exists.
        results = _covered_results(candidates, existing)
        existing._payroll_batch_id = batch_id
        existing._payroll_batch_items = results
        existing._payroll_vouchers = [existing]
        return existing, entry_debit_total(existing), results

    by_method = OrderedDict()
    for candidate in candidates:
        method = normalise_method(
            candidate['raw'].get('payment_method') or payload.get('payment_method') or 'BANK'
        )
        by_method.setdefault(method, []).append(candidate)

    common = dict(
        company=company, payload=payload, source=source,
        control_account_field=control_account_field, control_purpose=control_purpose,
        document_label=document_label, disbursement_date=disbursement_date,
    )

    if len(by_method) == 1:
        (method, members), = by_method.items()
        entry, total, results = _post_control_batch_group(
            members=members, method=method, batch_id=batch_id, external_id=external_id,
            **common,
        )
        if entry is not None:
            entry._payroll_vouchers = [entry]
        return entry, total, results

    posted, results, total = [], [], ZERO
    for method in METHODS:
        members = by_method.get(method)
        if not members:
            continue
        group_batch_id = f"{batch_id}-{method.lower()}"
        entry, group_total, group_results = _post_control_batch_group(
            members=members, method=method, batch_id=group_batch_id,
            external_id=build_external_id(source, group_batch_id), **common,
        )
        results.extend(group_results)
        total += group_total
        if entry is not None:
            posted.append(entry)

    if not posted:
        return None, ZERO, results

    primary = posted[0]
    primary._payroll_batch_id = batch_id
    primary._payroll_batch_items = results
    primary._payroll_vouchers = posted
    return primary, total, results


def _voucher_fields(entry):
    """What a batch member needs to know about the voucher that covers it."""
    return {
        'voucher_no': entry.doc_no,
        'journal_entry_id': str(entry.pk),
        'voucher_status': entry.status,
    }


def _covered_results(members, entry):
    """Every member reported as already posted on ``entry`` — the idempotent-return answer."""
    return [
        {
            'id': m['object_id'], 'employee_id': m['employee_id'],
            'amount': str(m['amount']), 'outcome': 'POSTED',
            'detail': f"Already posted on voucher {entry.doc_no}.",
            **_voucher_fields(entry),
        }
        for m in members
    ]


def _post_control_batch_group(
    *, company, payload, source, control_account_field, control_purpose,
    document_label, disbursement_date, members, method, batch_id, external_id,
):
    """
    Post the voucher for one payment method's share of a loan or advance batch.

    ``members`` are already validated and all paid by ``method``; the voucher type is that
    method's payment journal. Returns ``(JournalEntry|None, total, results)`` exactly as the
    public batch service does, for this group alone.
    """
    from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

    from accounting.payroll_accounting.utils.config_resolver import (
        build_cost_center_map,
        get_base_currency,
        get_payroll_config,
        payroll_location_ref,
        require_account,
        resolve_cost_center_for_employee,
        resolve_payment_journal,
    )
    from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
        get_employee_subsidiaries,
        get_employees_by_id,
    )
    from accounting.payroll_accounting.utils.narration_builder import (
        control_batch_narration,
        control_funding_line,
        control_receivable_line,
        who_is,
    )
    from accounting.payroll_accounting.utils.payment_mechanism import (
        CASH, CHEQUE, create_bank_transaction, issue_cheque, live_linked_object_ids,
        record_document_links, record_source_link, resolve_funding_for_methods,
    )

    candidates = members
    existing = find_existing_entry(external_id)
    if existing:
        existing._payroll_batch_id = batch_id
        existing._payroll_batch_items = _covered_results(candidates, existing)
        return existing, entry_debit_total(existing), existing._payroll_batch_items

    members, results = _drop_live_linked(
        candidates, source=source, live_lookup=live_linked_object_ids,
    )
    if not members:
        return None, ZERO, results

    config = get_payroll_config(company)
    journal = resolve_payment_journal(config, method)
    currency = get_base_currency(company)
    control_account = require_account(config, control_account_field, control_purpose)

    employee_ids = sorted({m['employee_id'] for m in members})
    employees = get_employees_by_id(company, employee_ids)
    subsidiaries = get_employee_subsidiaries(company, list(employees.values()))
    cost_center_map = build_cost_center_map(
        company, config,
        {payroll_location_ref(e) for e in employees.values()},
        employees=list(employees.values()),
    )

    batch_cheque = payload.get('cheque') or {}
    # Resolved once per method, not once per employee: a two-hundred-person bank batch needs
    # one account lookup, not two hundred.
    funding_by_method = resolve_funding_for_methods(
        company, config,
        [
            (member['raw'].get('payment_method') or payload.get('payment_method') or 'BANK')
            for member in members
        ],
        erp_bank_account_id=payload.get('erp_bank_account_id'),
        erp_cash_account_id=payload.get('erp_cash_account_id'),
    )

    lines = LineAccumulator()
    documents = []
    prepared = []

    for member in members:
        item = member['raw']
        employee = employees[member['employee_id']]
        subsidiary = subsidiaries.get(member['employee_id'])
        cost_center = _resolve_cost_center(
            member['erp_cost_center_id'], employee, cost_center_map, config,
            resolve_cost_center_for_employee,
        )
        who = who_is(employee, member['employee_id'])

        method = item.get('payment_method') or payload.get('payment_method') or 'BANK'
        # An employee paid from an account of their own gets their own FundingSource; the
        # rest share the batch's, already resolved above.
        if item.get('erp_bank_account_id') or item.get('erp_cash_account_id'):
            from accounting.payroll_accounting.utils.payment_mechanism import resolve_funding
            funding = resolve_funding(
                company, config, method,
                erp_bank_account_id=item.get('erp_bank_account_id'),
                erp_cash_account_id=item.get('erp_cash_account_id'),
            )
        else:
            from accounting.payroll_accounting.utils.payment_mechanism import (
                normalise_method,
            )
            funding = funding_by_method[normalise_method(method)]

        item_cheque = item.get('cheque') or {}
        cheque_number = item_cheque.get('cheque_number')

        # merge=False: one line per disbursement, so a second loan paid to the same employee
        # in the same batch stays visible instead of collapsing into the first.
        lines.add(
            side='debit', merge=False,
            account=control_account, cost_center=cost_center, amount=member['amount'],
            subsidiary_entity=subsidiary,
            description=control_receivable_line(
                document_label=document_label, who=who, amount=member['amount']),
        )
        # The funding side merges per (account, cost center), which is what makes a
        # two-hundred-person batch readable without losing whose money went where.
        lines.credit(
            account=funding.ledger_account, cost_center=cost_center,
            amount=member['amount'],
            description=control_funding_line(
                method=funding.method, bank_account=funding.bank_account,
                cash_account=funding.cash_account, cheque_number=None, who=None,
            ),
        )

        prepared.append({
            'member': member, 'item': item, 'employee': employee, 'who': who,
            'funding': funding, 'cost_center': cost_center, 'subsidiary': subsidiary,
            'cheque_number': cheque_number, 'item_cheque': item_cheque,
        })
        documents.append({
            'hrm_object_id': member['object_id'],
            'hrm_parent_id': item.get('hrm_parent_id') or '',
            'employee_id': member['employee_id'],
            'amount': member['amount'],
            'label': f"{document_label} — {who}",
        })

    chosen_pages = [
        str(row['item_cheque']['cheque_leaf_id']) for row in prepared
        if row['funding'].method == CHEQUE and row['item_cheque'].get('cheque_leaf_id')
    ]
    if len(chosen_pages) != len(set(chosen_pages)):
        raise ValidationError(
            "The same cheque page was chosen for more than one item in this batch. Each "
            "cheque needs a page of its own.")

    total = assert_balanced(lines, f"{document_label} batch of {len(members)} item(s)")

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=disbursement_date,
        currency=currency,
        narration=control_batch_narration(
            document_label=document_label, count=len(members), total=total,
            on_date=disbursement_date, reference=payload.get('reference'),
        ),
        reference=payload.get('reference') or f"{source}-{batch_id}",
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=(
            f"HRM {document_label} — {len(members)} item(s) on {disbursement_date}"
        ),
        is_system_generated=True,
        system_source=source,
        # Left SUBMITTED for finance to post, like every other payroll voucher; the
        # instruments below are created unposted to match.
        finalize=False,
    )

    record_source_link(
        entry=entry, company=company, source_type=source,
        hrm_object_id=batch_id, hrm_parent_id='',
        label=f"{document_label} — {len(members)} item(s) on {disbursement_date}",
    )
    record_document_links(
        entry=entry, company=company, source_type=source, documents=documents,
    )

    # ── The instruments the methods actually imply ───────────────────────────
    # A cheque is written per employee, because a cheque is made out to a person. A bank
    # transfer is one movement per funding account, because that is what leaves the account.
    instruments = {}
    bank_totals = OrderedDict()

    # Chosen pages first, so a cheque taking the next free page cannot use one that another
    # member of this batch was given by name.
    for row in sorted(prepared, key=lambda r: not r['item_cheque'].get('cheque_leaf_id')):
        member, funding = row['member'], row['funding']
        if funding.method == CHEQUE:
            cheque = issue_cheque(
                company=company, funding=funding, entry=entry, journal=journal,
                amount=member['amount'],
                cheque_date=to_date(row['item_cheque'].get('cheque_date'))
                or disbursement_date,
                cost_center=row['cost_center'], control_account=control_account,
                project=_resolve_project(row['item'].get('erp_project_id')),
                subsidiary_entity=row['subsidiary'],
                cheque_book_id=(
                    row['item_cheque'].get('cheque_book_id')
                    or batch_cheque.get('cheque_book_id')
                ),
                cheque_number=row['cheque_number'],
                cheque_leaf_id=row['item_cheque'].get('cheque_leaf_id') or None,
                payee_name=(
                    row['item_cheque'].get('payee_name')
                    or getattr(row['employee'], 'employee_full_name', '')
                    or member['employee_id']
                ),
                is_post_dated=bool(
                    row['item_cheque'].get('is_post_dated')
                    if 'is_post_dated' in row['item_cheque']
                    else batch_cheque.get('is_post_dated')
                ),
                remarks=f"{document_label} {member['object_id']}",
            )
            instruments[member['object_id']] = {
                'cheque_id': str(cheque.pk) if cheque else None,
                'cheque_number': getattr(cheque, 'cheque_number', None),
            }
        elif funding.method != CASH:
            key = str(getattr(funding.bank_account, 'pk', '') or funding.method)
            bucket = bank_totals.setdefault(
                key, {'funding': funding, 'amount': ZERO, 'members': [],
                      'cost_center': row['cost_center']},
            )
            bucket['amount'] += member['amount']
            bucket['members'].append(member['object_id'])
        else:
            # Cash produces no instrument; there is none.
            instruments[member['object_id']] = {}

    for bucket in bank_totals.values():
        bank_txn = create_bank_transaction(
            company=company, funding=bucket['funding'], entry=entry,
            amount=bucket['amount'], txn_date=disbursement_date, currency=currency,
            narration=control_funding_line(
                method=bucket['funding'].method,
                bank_account=bucket['funding'].bank_account,
                who=f"{len(bucket['members'])} employee(s)",
            ),
            reference=payload.get('reference') or f"{source}-{batch_id}",
            cost_center=bucket['cost_center'], counterparty_account=control_account,
        )
        for object_id in bucket['members']:
            instruments[object_id] = {
                'bank_transaction_id': str(bank_txn.pk) if bank_txn else None,
                'bank_transaction_no': getattr(bank_txn, 'txn_no', None),
            }

    for row in prepared:
        member = row['member']
        results.append({
            'id': member['object_id'],
            'employee_id': member['employee_id'],
            'amount': str(member['amount']),
            'outcome': 'POSTED',
            'detail': '',
            **_voucher_fields(entry),
            **(instruments.get(member['object_id']) or {}),
        })

    from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    entry._payroll_batch_id = batch_id
    entry._payroll_batch_items = results
    return entry, total, results


def _validate_batch_items(items, *, id_field, document_label, amount_key='amount'):
    """
    Normalise and check a batch's members. Returns them in payload order.

    Everything that is a caller mistake — a missing id, a duplicate, a non-positive amount —
    is raised rather than skipped: those are payload defects, and quietly posting the
    remainder would hide them.

    Deliberately does not consult existing vouchers. That check has to happen *after* the
    batch's idempotency key is derived from these members, or an exact retry would find every
    member already covered by the voucher it is retrying and conclude there was nothing to do
    — instead of returning the voucher it already made. See ``_drop_live_linked``.
    """
    cleaned = []
    seen = set()
    for position, item in enumerate(items or [], start=1):
        object_id = str(item.get(id_field) or '')
        if not object_id:
            raise ValidationError(
                f"Item {position} of this batch has no {id_field}, so it could be neither "
                "posted nor identified afterwards."
            )
        if object_id in seen:
            raise ValidationError(
                f"{id_field} {object_id} appears twice in this batch. Posting it twice in "
                "one voucher would bring the same balance forward twice."
            )
        seen.add(object_id)

        employee_id = str(item.get('employee_id') or '')
        if not employee_id:
            raise ValidationError(
                f"Item {position} ({id_field} {object_id}) has no employee_id."
            )

        amount = quantize_amount(item.get(amount_key))
        if amount <= ZERO:
            raise ValidationError(
                f"{id_field} {object_id} was sent with an amount of {amount}. A "
                f"{document_label.lower()} must be for a positive amount; an item with "
                "nothing outstanding does not belong in the batch."
            )

        cleaned.append({
            'object_id': object_id,
            'employee_id': employee_id,
            'amount': amount,
            'reference': item.get('reference') or '',
            'erp_cost_center_id': item.get('erp_cost_center_id'),
            'raw': item,
        })

    if not cleaned:
        raise ValidationError(
            f"A batch {document_label.lower()} needs at least one item to post."
        )
    return cleaned


def _drop_live_linked(members, *, source, live_lookup):
    """
    Remove the members already covered by a voucher that still stands.

    The double-post guard, and the reason batching is safe at all. A per-object voucher is
    protected by ``JournalEntry.external_id`` — the key *is* the object id, so a second
    voucher for the same loan cannot be created. A batch voucher keys on a digest of its
    members instead, which protects a retry of *that* batch and says nothing about a member
    arriving in a different one: two overlapping batches would each pass the key check and
    debit the same loan twice.

    Called only after the key check has already failed to find an existing voucher, so an
    exact retry never reaches here.

    Returns ``(remaining, skipped_results)``.
    """
    already = live_lookup(
        source_type=source, hrm_object_ids=[m['object_id'] for m in members],
    )
    results = [
        {
            'id': m['object_id'],
            'employee_id': m['employee_id'],
            'amount': str(m['amount']),
            'outcome': 'SKIPPED',
            'detail': 'Already covered by a voucher that still stands.',
        }
        for m in members if m['object_id'] in already
    ]
    return [m for m in members if m['object_id'] not in already], results


def _resolve_cost_center(named, employee, cost_center_map, config, fallback):
    """
    The cost center this disbursement is booked against.

    A caller may name one — a loan paid to someone on secondment belongs to the project
    bearing the cost, not to wherever their employee record still points. Otherwise it is
    derived from the employee exactly as everything else in payroll is.
    """
    if named:
        from cost_center.models import CostCenter
        cost_center = CostCenter.objects.filter(pk=named, is_active=True).first()
        if not cost_center:
            raise ValidationError(
                f"Cost center {named} was not found or is inactive."
            )
        return cost_center
    return fallback(employee, cost_center_map, config)


def _resolve_project(named):
    """An explicitly named project for a cheque, or None to derive it from the cost center."""
    if not named:
        return None
    from project_management.models import Project
    project = Project.objects.filter(pk=named).first()
    if not project:
        raise ValidationError(f"Project {named} was not found.")
    return project


def entry_debit_total(entry):
    """Debit total of a posted entry — the amount, for the idempotent-return path."""
    from django.db.models import Sum
    from django.db.models.functions import Coalesce

    total = entry.lines.aggregate(debit=Coalesce(Sum('debit'), Decimal('0')))['debit']
    return quantize_amount(total)


def assert_employee_balanced(employee_id, debit_total, credit_total):
    """
    Per-employee balance check, run before the voucher-wide one.

    A 400-employee run that is out by 0.02 is nearly impossible to diagnose from the
    voucher totals alone. Checking each employee's own gross-vs-(net + deductions) first
    means the error names the one employee whose figures are wrong.
    """
    debit_total = quantize_amount(debit_total)
    credit_total = quantize_amount(credit_total)
    if debit_total != credit_total:
        raise ValidationError(
            f"Payroll figures for employee {employee_id} do not balance: gross components "
            f"{debit_total} but net pay plus deductions {credit_total} "
            f"(difference {quantize_amount(debit_total - credit_total)}). "
            "Check that gross = basic + allowances + overtime + bonus and "
            "net = gross - all deductions for this employee."
        )
