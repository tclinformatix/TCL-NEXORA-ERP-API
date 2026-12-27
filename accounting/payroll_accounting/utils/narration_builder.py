"""
The words on a payroll voucher and on each of its lines.

A payroll voucher is read months after it was raised, usually by someone who was not
there when it was. ``Salary accrual — July 2026 Payroll`` on all forty lines tells that
reader nothing: not which site the expense belongs to, not who the payable is owed to,
not how many people are behind the figure. Every line already carries an account, a cost
center and often a subsidiary entity, but those render as codes; the description is the
one field that can say the thing in words.

So each line gets its own sentence, built here rather than inline in the posting services,
for two reasons. The obvious one is that the three services would otherwise drift into
three dialects of the same phrase. The less obvious one is that these strings are the
only part of a voucher a human reads first, and keeping them in one file makes it possible
to change how payroll *sounds* without touching how it posts.

**Amounts are formatted, not quantised, here.** The ledger's numbers come from
``quantize_amount``; these are prose. Formatting a figure for reading and rounding one for
posting are different jobs, and doing them in the same place is how a display helper ends
up deciding what the books say.
"""

from decimal import Decimal

ZERO = Decimal('0.00')

#: Separator between the clauses of a narration. A middle dot rather than a comma or a
#: dash: both of those already appear inside the clauses themselves (run labels carry
#: dashes, bank names carry commas), and a separator that also occurs inside its operands
#: cannot be read back out.
SEP = ' · '


def money(amount):
    """
    ``1234567.5`` → ``'12,34,567.50'`` — lakh/crore grouping, which is what a reader here
    expects to see. Falls back to plain grouping for anything that will not parse.
    """
    try:
        value = Decimal(str(amount or '0')).quantize(Decimal('0.01'))
    except Exception:
        return str(amount)

    sign = '-' if value < ZERO else ''
    whole, _, fraction = f"{abs(value):.2f}".partition('.')

    # Indian grouping: the last three digits, then pairs. Done by hand because
    # locale-aware formatting would depend on a locale being installed on the host.
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ','.join(parts + [tail])
    return f"{sign}{whole}.{fraction}"


def _clauses(*parts):
    """Join the non-empty clauses of a narration, so an absent one leaves no gap."""
    return SEP.join(str(p) for p in parts if p not in (None, '', 0))


def plural(count, noun, plural_form=None):
    """``3, 'employee'`` → ``'3 employees'``. Keeps the counts in narrations readable."""
    if count == 1:
        return f"1 {noun}"
    return f"{count} {plural_form or noun + 's'}"


# =============================================================================
# LOCATION NAMES
# =============================================================================

def location_of(employee, location_names, cost_center=None):
    """
    The best available human name for where this employee's cost sits.

    ``location_names`` is ``CostCenterMap.location_names`` — ``{location_reference_id:
    name}``, already built by ``build_cost_center_map`` on its way to resolving the cost
    centers. Reused rather than re-queried, and keyed on the same reference id
    ``payroll_location_ref`` resolves — salary location, falling back to working location —
    because that is the dimension ``build_cost_center_map`` actually indexed it by; the
    ERP-side UUID on ``LocationModelSnapshot.id`` is a different number entirely.

    Location name → cost center name → ``'Unassigned location'``. The cost center is a
    real fallback rather than a placeholder: it is the dimension the line posts to, so a
    reader who follows it lands somewhere true.
    """
    from accounting.payroll_accounting.utils.config_resolver import payroll_location_ref

    name = (location_names or {}).get(payroll_location_ref(employee))
    if name:
        return name
    if cost_center is not None:
        return getattr(cost_center, 'cost_center_name', None) or 'Unassigned location'
    return 'Unassigned location'


def who_is(employee, employee_id):
    """``'Md. Imran Islam (TCL-0042)'`` — the form every employee-tagged line uses."""
    name = (getattr(employee, 'employee_full_name', '') or '').strip()
    return f"{name} ({employee_id})" if name else str(employee_id)


# =============================================================================
# ACCRUAL
# =============================================================================

def accrual_narration(*, run_label, period_start=None, period_end=None,
                      headcount=0, location_count=0, gross=None):
    """
    ``Salary accrual — July 2026 Payroll · 01 Jul–31 Jul 2026 · 312 employees across
    4 locations · Gross 1,88,00,000.00``

    Everything after the run label is optional, because HRM has sent payloads without the
    period since before this existed and an older payload must still post.
    """
    period = None
    if period_start and period_end:
        period = f"{period_start} to {period_end}"
    elif period_end:
        period = f"period ending {period_end}"

    coverage = None
    if headcount:
        coverage = plural(headcount, 'employee')
        if location_count > 1:
            coverage += f" across {plural(location_count, 'location')}"

    return _clauses(
        f"Salary accrual — {run_label}",
        period,
        coverage,
        f"Gross {money(gross)}" if gross else None,
    )


def accrual_expense_line(*, component, location, run_label):
    """``Basic salary — Head Office · July 2026 Payroll``

    Expense lines merge across employees (one line per account per cost center), so this
    names the component and the place, never a person — there is no single person behind
    the merged figure.
    """
    return _clauses(f"{component} — {location}", run_label)


def accrual_employee_line(*, what, who, location):
    """``Net salary payable — Md. Imran Islam (TCL-0042) · Head Office``

    Employee-tagged lines stay one per employee, so these do name the person. That is the
    line a payroll query is answered from.
    """
    return _clauses(f"{what} — {who}", location)


# =============================================================================
# DISBURSEMENT
# =============================================================================

def disbursement_narration(*, run_label, batch_seq, method_summary=None,
                           headcount=0, total=None, advice_ref=None):
    """
    ``Salary disbursement — July 2026 Payroll · batch a1b2c3d4e5f6 · Bank transfer via
    Trust Bank Ltd 0210014001 · 312 employees · 1,72,00,000.00``
    """
    return _clauses(
        f"Salary disbursement — {run_label}",
        f"batch {batch_seq}" if batch_seq else None,
        method_summary,
        plural(headcount, 'employee') if headcount else None,
        money(total) if total else None,
        f"advice {advice_ref}" if advice_ref else None,
    )


def method_summary(method, bank_account=None, cash_account=None, cheque_count=0):
    """
    The clause naming how the money left: which rail, and out of what.

    A batch can mix methods once per-employee overrides are in play, in which case the
    caller passes the dominant one and the per-line descriptions carry the detail.
    """
    method = (method or '').upper()
    if method == 'CASH':
        name = getattr(cash_account, 'account_name', None) or 'cash in hand'
        return f"Cash from {name}"
    if method == 'CHEQUE':
        drawn = _bank_label(bank_account)
        counted = f"{plural(cheque_count, 'cheque')} " if cheque_count else ''
        return f"Cheque {counted}drawn on {drawn}" if drawn else f"Cheque {counted}".strip()
    drawn = _bank_label(bank_account)
    return f"Bank transfer via {drawn}" if drawn else 'Bank transfer'


def _bank_label(bank_account):
    """``'Trust Bank Ltd 0210014001'`` — bank and account, which is what identifies it."""
    if bank_account is None:
        return None
    bank = getattr(getattr(bank_account, 'bank', None), 'name', None) or ''
    number = getattr(bank_account, 'account_number', '') or ''
    return f"{bank} {number}".strip() or None


def disbursement_employee_line(*, who, location, method):
    """``Salary paid — Md. Imran Islam (TCL-0042) · Head Office · by bank transfer``"""
    return _clauses(f"Salary paid — {who}", location, f"by {_method_phrase(method)}")


def disbursement_funding_line(*, method, bank_account=None, cash_account=None,
                              headcount=0, location=None):
    """``Bank withdrawal — Trust Bank Ltd 0210014001 · 312 employees · Head Office``"""
    method = (method or '').upper()
    if method == 'CASH':
        head = f"Cash paid out — {getattr(cash_account, 'account_name', None) or 'cash in hand'}"
    elif method == 'CHEQUE':
        head = f"Cheque drawn on — {_bank_label(bank_account) or 'bank'}"
    else:
        head = f"Bank withdrawal — {_bank_label(bank_account) or 'bank'}"
    return _clauses(head, plural(headcount, 'employee') if headcount else None, location)


def _method_phrase(method):
    return {
        'CASH': 'cash',
        'CHEQUE': 'cheque',
        'BANK': 'bank transfer',
    }.get((method or '').upper(), 'bank transfer')


# =============================================================================
# LOAN / ADVANCE DISBURSEMENT
# =============================================================================

def control_disbursement_narration(*, document_label, who, method, bank_account=None,
                                   cash_account=None, cheque_number=None, reference=None):
    """
    ``Loan disbursement — Md. Imran Islam (TCL-0042) · by cheque 0316012205 drawn on
    Trust Bank Ltd 0210014001 · ref LN-2026-0031``
    """
    method = (method or '').upper()
    if method == 'CASH':
        how = f"in cash from {getattr(cash_account, 'account_name', None) or 'cash in hand'}"
    elif method == 'CHEQUE':
        drawn = _bank_label(bank_account)
        number = f" {cheque_number}" if cheque_number else ''
        how = f"by cheque{number}" + (f" drawn on {drawn}" if drawn else '')
    else:
        drawn = _bank_label(bank_account)
        how = 'by bank transfer' + (f" via {drawn}" if drawn else '')

    return _clauses(
        f"{document_label} — {who}",
        how,
        f"ref {reference}" if reference else None,
    )


def control_batch_narration(*, document_label, count, total=None, on_date=None,
                            reference=None):
    """
    ``Employee loan disbursement — 37 loans paid out · on 2026-09-04 · 4,120,000.00``

    The batch counterpart of ``control_disbursement_narration``. It names no employee and no
    single method, because a batch may mix them; what it can say — and what someone opening
    a voucher of two hundred lines actually wants first — is how many payments it is and
    what they came to. The method lives on each funding line, where it is true.
    """
    noun = 'loan' if 'loan' in document_label.lower() else 'advance'
    plural = f"{count} {noun}{'' if count == 1 else 's'} paid out"
    return _clauses(
        f"{document_label} — {plural}",
        f"on {on_date}" if on_date else None,
        money(total) if total else None,
        f"ref {reference}" if reference else None,
    )


def control_receivable_line(*, document_label, who, amount=None):
    """``Loan receivable raised — Md. Imran Islam (TCL-0042) · 1,50,000.00``"""
    noun = 'Loan receivable raised' if 'loan' in document_label.lower() \
        else 'Advance receivable raised'
    return _clauses(f"{noun} — {who}", money(amount) if amount else None)


def control_funding_line(*, method, bank_account=None, cash_account=None,
                         cheque_number=None, who=None):
    """``Paid by cheque 0316012205 — Trust Bank Ltd 0210014001 · Md. Imran Islam (TCL-0042)``"""
    method = (method or '').upper()
    if method == 'CASH':
        head = f"Paid in cash — {getattr(cash_account, 'account_name', None) or 'cash in hand'}"
    elif method == 'CHEQUE':
        number = f" {cheque_number}" if cheque_number else ''
        head = f"Paid by cheque{number} — {_bank_label(bank_account) or 'bank'}"
    else:
        head = f"Paid by bank transfer — {_bank_label(bank_account) or 'bank'}"
    return _clauses(head, who)


def control_receipt_narration(*, document_label, who, method, bank_account=None,
                              cash_account=None, cheque_number=None, reference=None):
    """
    ``Employee loan settlement — Md. Imran Islam (TCL-0042) · received by bank transfer into
    Trust Bank Ltd 0210014001 · ref LS-31``
    """
    return _clauses(
        f"{document_label} — {who}",
        _receipt_phrase(method, bank_account, cash_account, cheque_number),
        f"ref {reference}" if reference else None,
    )


def control_receipt_funding_line(*, method, bank_account=None, cash_account=None,
                                 cheque_number=None, who=None):
    """``Received in cash — Cash in Hand · Md. Imran Islam (TCL-0042)``"""
    phrase = _receipt_phrase(method, bank_account, cash_account, cheque_number)
    return _clauses(phrase[:1].upper() + phrase[1:], who)


def control_settled_line(*, who, amount=None):
    """``Loan principal repaid — Md. Imran Islam (TCL-0042) · 40,000.00``"""
    return _clauses(f"Loan principal repaid — {who}", money(amount) if amount else None)


def _receipt_phrase(method, bank_account, cash_account, cheque_number):
    method = (method or '').upper()
    if method == 'CASH':
        # ``name`` is the ledger account's own field; ``cash_account`` is a GL Account.
        return f"received in cash into {getattr(cash_account, 'name', None) or 'cash in hand'}"
    into = _bank_label(bank_account) or 'bank'
    if method == 'CHEQUE':
        return f"received by cheque{f' {cheque_number}' if cheque_number else ''} deposited to {into}"
    return f"received by bank transfer into {into}"


# =============================================================================
# OPENING BALANCES
# =============================================================================

def opening_balance_narration(*, document_label, who, as_of_date, reference=None):
    """
    ``Employee loan opening balance — Md. Imran Islam (TCL-0042) · disbursed before ledger
    integration · as at 2026-06-30 · ref LN-2024-0007``

    Says why the voucher exists in the voucher itself. Someone reading the ledger a year from
    now finds a receivable raised against no payment, and the narration is the only place
    that can explain it was money handed over in an earlier system rather than a posting that
    lost its other half.
    """
    return _clauses(
        f"{document_label} — {who}",
        'disbursed before ledger integration',
        f"as at {as_of_date}" if as_of_date else None,
        f"ref {reference}" if reference else None,
    )


def opening_balance_control_line(*, document_label, who, amount=None):
    """``Loan receivable brought forward — Md. Imran Islam (TCL-0042) · 45,000.00``"""
    noun = 'Loan receivable brought forward' if 'loan' in document_label.lower() \
        else 'Advance receivable brought forward'
    return _clauses(f"{noun} — {who}", money(amount) if amount else None)


def opening_balance_contra_line(*, who, as_of_date=None):
    """
    ``Opening balance brought forward — Md. Imran Islam (TCL-0042) · as at 2026-06-30``

    ``who=None`` on a batch voucher, where the contra side is one merged line per cost center
    rather than one per employee — naming an employee on a line that covers forty of them
    would be worse than naming nobody.
    """
    head = f"Opening balance brought forward — {who}" if who \
        else 'Opening balance brought forward'
    return _clauses(head, f"as at {as_of_date}" if as_of_date else None)


def opening_balance_batch_narration(*, document_label, count, as_of_date, total=None,
                                    reference=None):
    """
    ``Employee loan opening balance — 412 loans brought forward · disbursed before ledger
    integration · as at 2026-06-30 · 18,430,500.00``

    The batch counterpart of ``opening_balance_narration``. It cannot name an employee, so it
    says how many there are instead: the first question anyone asks of a voucher with four
    hundred lines is what it is a batch *of*, and the narration is where that belongs.
    """
    noun = 'loan' if 'loan' in document_label.lower() else 'advance'
    plural = f"{count} {noun}{'' if count == 1 else 's'} brought forward"
    return _clauses(
        f"{document_label} — {plural}",
        'disbursed before ledger integration',
        f"as at {as_of_date}" if as_of_date else None,
        money(total) if total else None,
        f"ref {reference}" if reference else None,
    )
