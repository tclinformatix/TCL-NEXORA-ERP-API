"""
Resolve per-company Payroll accounting configuration + its fallbacks.

Same shape as ``accounting/bank_management/utils/config_resolver.py`` — plain functions,
no state, raising ``django.core.exceptions.ValidationError`` with a message that names the
configuration field an admin has to fill in.

The house fallback rule (``.documentation/accounting/module_integration/
accounting_integration_map.md`` §7) is: document → module config → company default →
**named, actionable error**. A leg is never silently dropped, and a posting never guesses a
GL account: a wrong account is worse than a refused posting, because the refusal is visible
and the wrong account is not.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError

from accounting.models import Account, Journal
from accounting.bank_management.models import BankAccount
from cost_center.models import CostCenter
from snapshot.models import LocationModelSnapshot

from accounting.payroll_accounting.models import (
    PayrollAccountingConfig,
    PayrollComponentAccountMap,
    PayrollComponentKind,
    PayrollEmployeeCostCenter,
)


# Account roles without which the *accrual* voucher cannot be produced at all. Reported by the
# config-status endpoint so HRM can warn before someone reaches the payment screen.
REQUIRED_CONFIG_FIELDS = (
    'payroll_journal',
    'basic_salary_expense',
    'salary_payable',
)

# Paying people is a second posting with its own accounts, and having the accrual's accounts
# says nothing about having these. A company can legitimately approve a run — recognising the
# expense and the liability — long before anyone decides which bank it is paid from, so these
# are reported separately rather than folded into ``configured``; a run that is ready to
# approve and not ready to pay is a normal state, not a misconfiguration.
#
# ``default_payroll_bank_account`` and ``default_cash_account`` are *defaults*: a disbursement
# may name its own account instead. So the blocker is not "no default" but "no default and
# nothing to pick either", which is what actually leaves the payment screen with no answer.
DISBURSEMENT_CONFIG_FIELDS = (
    'default_payroll_bank_account',
    'default_cash_account',
)

_ACCOUNT_SELECT_RELATED = (
    'company',
    'payroll_journal', 'disbursement_journal',
    'bank_payment_journal', 'cash_payment_journal', 'cheque_payment_journal',
    'employee_receipt_journal',
    'basic_salary_expense', 'allowance_expense_default', 'overtime_expense', 'bonus_expense',
    'salary_payable', 'tax_payable', 'other_deductions_payable_default', 'mess_fooding_payable',
    'employee_loan_receivable', 'employee_advance', 'loan_interest_income',
    'employee_control_opening_balance',
    'default_payroll_bank_account', 'default_payroll_bank_account__tagged_ledger_account',
    'default_cash_account',
)


# =============================================================================
# CONFIG
# =============================================================================

def get_payroll_config(company):
    """Return the company's PayrollAccountingConfig or raise an actionable error."""
    config = (
        PayrollAccountingConfig.objects
        .select_related(*_ACCOUNT_SELECT_RELATED)
        .filter(company=company)
        .first()
    )
    if not config:
        raise ValidationError(
            "Payroll accounting is not configured for this company. "
            "Create a Payroll Accounting Config (journals + GL accounts) before posting payroll."
        )
    return config


def get_missing_config_fields(config):
    """
    Names of the required account roles still unset. Empty list means postable.

    Used by the config-status endpoint rather than by the posting path — postings resolve
    field by field so the error names the one account that actually blocked them.
    """
    return [f for f in REQUIRED_CONFIG_FIELDS if getattr(config, f'{f}_id', None) is None]


def get_disbursement_blockers(company, config):
    """
    Why this company could not pay a payroll run right now. Empty list means it can.

    Checked against the same things ``resolve_bank_ledger`` and ``resolve_cash_ledger``
    resolve at posting time, so the screen cannot say "ready" for a payment those two would
    then refuse. The accrual's accounts are deliberately not repeated here — a company can be
    ready to accrue and not ready to pay, and reporting the two separately is the only way to
    say which.

    A *default* being unset is not on its own a blocker, because a disbursement may name its
    own bank account. It becomes one when there is nothing to name either: no default and no
    usable bank account on the company at all.
    """
    blockers = []

    bank_account = config.default_payroll_bank_account
    if bank_account and not bank_account.tagged_ledger_account_id:
        # Configured, but unpostable — worse than unset, because the screen looks complete.
        blockers.append(
            f"The default payroll bank account '{bank_account.account_number}' has no tagged "
            "ledger account, so there is no GL account to credit when salaries are paid. "
            "Tag it with a Chart of Accounts entry."
        )
        bank_account = None

    if not bank_account:
        # `tagged_ledger_account__isnull=False` because an untagged account cannot be posted
        # from, so offering it on the payment screen would only move the failure later.
        has_pickable_bank = BankAccount.objects.filter(
            company=company, is_active=True, tagged_ledger_account__isnull=False,
        ).exists()
        has_cash = config.default_cash_account_id is not None
        if not has_pickable_bank and not has_cash:
            blockers.append(
                'There is no account to pay from: this company has no default payroll bank '
                'account, no active bank account with a tagged ledger account to choose '
                'instead, and no default cash account. Set one on the Payroll Accounting '
                'Config, or tag a bank account in Bank Management.'
            )

    return blockers


def get_active_employees(company):
    """Employees payroll would post for — the population config-status is judged against.

    Keyed on ``employee_status``, the field HRM actually decides payment on, and not on
    ``health``. The two normally move together — ``upsert_employee`` derives one from the
    other — but a snapshot HRM no longer sends is never revisited by the sync and keeps
    whatever ``health`` it was first written with. Judging readiness on ``health`` let such
    a row (a migration artefact that exists in no HRM feed) block the ledger for someone
    HRM would never pay, and made ERP's active count disagree with HRM's by exactly it.
    """
    from snapshot.models import EmployeeModelSnapshot

    return EmployeeModelSnapshot.objects.filter(
        company_reference_id=company.reference_id, employee_status='Active',
    ).order_by('employee_id')


def build_config_status(company, config=None):
    """
    Can this company post payroll, and if not, what exactly is stopping it.

    Answers for both callers — the ERP config screen and HRM's preflight over the service
    endpoint — from one implementation, because the two disagreeing would be worse than
    either being wrong: HRM would green-light a run that ERP then refuses at the moment of
    paying people.

    Takes a company rather than a request: the service endpoint authenticates by HMAC and
    has no ERP user session to check company access against.
    """
    if config is None:
        config = (
            PayrollAccountingConfig.objects
            .select_related(*_ACCOUNT_SELECT_RELATED)
            .filter(company=company)
            .first()
        )

    if not config:
        return {
            'configured': False,
            'missing': list(REQUIRED_CONFIG_FIELDS),
            'unassigned_employees': [],
            'unassigned_employee_count': 0,
            'disbursement_ready': False,
            'disbursement_blockers': [
                'No payroll accounting config exists, so there is no account to pay from.'
            ],
            'detail': (
                'No payroll accounting config exists for this company. Create one before '
                'approving or paying a payroll run.'
            ),
        }

    missing = get_missing_config_fields(config)

    # A complete set of accounts is not enough on its own: an employee with no cost center
    # blocks posting just as hard as a missing account, and it is the failure a user is least
    # equipped to diagnose from the payroll screen.
    unassigned = find_unassigned_employees(company, config, get_active_employees(company))

    disbursement_blockers = get_disbursement_blockers(company, config)

    detail_parts = []
    if missing:
        detail_parts.append('Set the listed accounts on the Payroll Accounting Config.')
    if unassigned:
        detail_parts.append(
            f"{len(unassigned)} employee(s) need a cost center assigned before payroll "
            "can be posted."
        )
    if disbursement_blockers:
        detail_parts.append('Payroll cannot be disbursed yet.')

    return {
        # Still means only "the accrual can post", which is what HRM's approval gate reads.
        # Widening it to cover disbursement would block approving a run that is perfectly
        # accruable and simply has no bank account chosen yet.
        'configured': not missing and not unassigned,
        'missing': missing,
        'unassigned_employees': unassigned,
        'unassigned_employee_count': len(unassigned),
        # The separate answer to "can we actually pay people", for the disburse gate.
        'disbursement_ready': not disbursement_blockers,
        'disbursement_blockers': disbursement_blockers,
        'detail': ' '.join(detail_parts) or 'Payroll accounting is configured.',
    }


def require_account(config, field_name, purpose):
    """Read an account off the config or raise naming both the field and what it is for."""
    account = getattr(config, field_name, None)
    if not account:
        raise ValidationError(
            f"No GL account configured for {purpose}. "
            f"Set PayrollAccountingConfig.{field_name} for this company."
        )
    return account


# =============================================================================
# JOURNALS
# =============================================================================

def resolve_payroll_journal(config):
    """PAYROLL journal for the accrual voucher."""
    journal = config.payroll_journal
    if not journal:
        journal = Journal.objects.filter(company=config.company, category='PAYROLL').first()
    if not journal:
        raise ValidationError(
            "No PAYROLL journal configured for this company "
            "(set PayrollAccountingConfig.payroll_journal, or create a PAYROLL category journal)."
        )
    return journal


def resolve_disbursement_journal(config):
    """
    BANK/CASH journal for disbursement vouchers.

    Falls back to the payroll journal rather than erroring: a company that posts salary and
    its payment through one journal is a legitimate setup, not a misconfiguration.
    """
    journal = config.disbursement_journal
    if not journal:
        journal = Journal.objects.filter(company=config.company, category='BANK').first()
    if not journal:
        journal = resolve_payroll_journal(config)
    return journal


def resolve_payment_journal(config, method):
    """
    The configured voucher type for one payment method.

    One answer for every payment HRM makes to an employee — salary, loan and advance alike.
    The three per-method journals were first added for salary, but a loan paid by cheque is
    the same act of writing a cheque, and finance keeps one cheque-payment voucher series,
    not one per reason the cheque was written. Before loans and advances were routed here
    they all landed on ``disbursement_journal`` whatever the method, which is also where an
    unset method journal still falls back to.
    """
    field = {
        'BANK': 'bank_payment_journal',
        'CASH': 'cash_payment_journal',
        'CHEQUE': 'cheque_payment_journal',
    }.get(method)
    if field is None:
        raise ValidationError(f"Unsupported payment method: {method}.")
    return getattr(config, field) or resolve_disbursement_journal(config)


def resolve_employee_receipt_journal(config):
    """
    The voucher type for money coming *in* from an employee, such as a loan settlement.

    Not one of the payment journals above: those are numbered as payments, and a receipt
    booked there sits in the wrong series. A company that has never set one up still gets a
    voucher, on its treasury receipt journal if there is one and otherwise on the
    disbursement journal, because refusing the receipt would refuse the employee's money.
    """
    if config.employee_receipt_journal_id:
        return config.employee_receipt_journal

    from accounting.bank_management.models import TreasuryAccountingConfig

    treasury = (
        TreasuryAccountingConfig.objects.select_related('receipt_journal')
        .filter(company=config.company, receipt_journal__isnull=False).first()
    )
    return treasury.receipt_journal if treasury else resolve_disbursement_journal(config)


#: The name this carried while only salary used it. Kept so nothing importing it breaks.
resolve_salary_payment_journal = resolve_payment_journal


# =============================================================================
# CURRENCY
# =============================================================================

def get_base_currency(company):
    """Company base currency, from CompanyAccountingConfig."""
    from accounting.models import CompanyAccountingConfig

    config = (
        CompanyAccountingConfig.objects
        .select_related('currency')
        .filter(company=company)
        .first()
    )
    if not config or not config.currency_id:
        raise ValidationError(
            "Could not determine the base currency for this company. "
            "Set the currency on the Company Accounting Config."
        )
    return config.currency


# =============================================================================
# COST CENTERS
# =============================================================================

def payroll_location_ref(employee):
    """
    The location an employee's payroll is charged against, as a string reference id.

    HRM decides which run an employee belongs to by ``employee_salary_location or
    employee_working_location`` — the rule every payroll eligibility filter uses. ERP's
    cost-centre resolver has to charge the same location, or an employee run under one
    site's payroll can be billed to a different site's cost centre while the two systems
    each look internally consistent.

    Falls back to ``working_location_id`` whenever ``salary_location_id`` is blank — either
    because the employee has no salary location set in HRM, or because the snapshot predates
    the field and has not been re-synced yet. That fallback matches HRM's own rule exactly,
    so an employee resolves identically here whether or not the resync has run.
    """
    salary_ref = getattr(employee, 'salary_location_id', '') or ''
    if salary_ref:
        return str(salary_ref)
    return str(getattr(employee, 'working_location_id', '') or '')


def pin_payroll_locations(employees, employee_rows):
    """
    Charge each employee against the location their HRM payroll record was calculated for.

    HRM freezes the payroll location onto each record and sends it as ``payroll_location_id``.
    The snapshot here follows the employee's *current* salary location, so a transfer between
    HRM's calculation and this posting would otherwise charge the new site's cost centre for
    pay HRM still shows under the old one. Pinning it onto the in-memory snapshot (never
    saved) routes every resolver — cost centre, narration, the reasons a centre is missing —
    through the record's location without each having to know about the payload.

    A row without the field — an older HRM, or a record calculated before HRM kept it — keeps
    the snapshot's own location, which is the behaviour before this existed.
    """
    for row in employee_rows:
        ref = row.get('payroll_location_id')
        employee = employees.get(str(row.get('employee_id') or ''))
        if ref and employee is not None:
            employee.salary_location_id = str(ref)


class CostCenterMap:
    """
    Cost centers resolved per employee and per payroll location, plus why any of them failed.

    Two layers, because there are two kinds of answer. The location layer — the payroll
    location, salary then working — is the automatic derivation, and it decides first.
    ``employee_assignments`` is what a human pinned for one person, and is consulted only
    where that location resolves to nothing; see ``for_employee``.

    Behaves like the ``{location_reference_id: CostCenter}`` dict it replaces (``.get()``),
    so location-only callers are unchanged; use ``for_employee()`` to get the full chain.
    """

    def __init__(self, resolved, multi_center, unknown_locations, location_names,
                 employee_assignments=None):
        self._resolved = resolved
        # {employee_id: CostCenter} — explicit per-employee assignments, highest priority.
        self.employee_assignments = employee_assignments or {}
        # {location_reference_id: [CostCenter, ...]} for locations carrying more than one.
        # Informational only — these ARE resolved (see build_cost_center_map). Kept so the
        # config screen can show which locations have a choice available to pin.
        self.multi_center = multi_center
        # Location ids on employees that no LocationModelSnapshot matches.
        self.unknown_locations = unknown_locations
        self.location_names = location_names

    def get(self, location_reference_id, default=None):
        return self._resolved.get(location_reference_id, default)

    def for_employee(self, employee):
        """
        The cost center for one employee, or None if they need to be assigned one.

        The payroll location (salary, else working) decides, always. A per-employee
        assignment is consulted only when that location resolves to nothing. It used to
        be the other way round, and assignments made back when cost centres followed the
        working location kept charging a transferred employee's salary to their old site
        long after their salary location said otherwise.
        """
        resolved = self._resolved.get(payroll_location_ref(employee))
        if resolved:
            return resolved
        return self.employee_assignments.get(str(getattr(employee, 'pk', employee)))

    def reason_for(self, employee):
        """
        Why an employee has no cost center — one of ``PayrollEmployeeCostCenter``'s reason
        codes, so the assignment created from it records what it was solving.
        """
        ref = payroll_location_ref(employee)
        if not ref:
            return 'NO_LOCATION'
        if ref in self.unknown_locations:
            return 'LOCATION_NOT_SYNCED'
        return 'NO_COST_CENTER'

    def label_for(self, location_reference_id):
        name = self.location_names.get(location_reference_id)
        return f"{name} (id {location_reference_id})" if name else f"id {location_reference_id}"

    def __contains__(self, key):
        return key in self._resolved

    def __len__(self):
        return len(self._resolved)


def build_cost_center_map(company, config, location_reference_ids, employees=None):
    """
    Resolve cost centers for a whole payroll run in one pass.

    ``JournalLine.cost_center`` is not nullable, so a run of 1,000 employees needs 1,000 cost
    centers — but only as many *distinct* lookups as it has locations, plus one query for the
    per-employee assignments. Posting services call this once and then index the result.

    The chain, highest priority first:
      1. the payroll location's ``CostCenter.is_payroll_default`` active row;
      2. the payroll location's only active ``CostCenter``, if it has exactly one;
      3. several active centers and no default → the first by id;
      4. ``PayrollEmployeeCostCenter`` — what a human pinned for this specific employee,
         reached only where the location above yields nothing.

    There is no step 5. An employee who falls through all four is left unresolved and
    reported by ``find_unassigned_employees`` so the user can assign one; see
    ``PayrollEmployeeCostCenter``. Cost centres are tagged in exactly one place — the Cost
    Center screen in Accounting Configuration, via ``cost_center_location`` and
    ``is_payroll_default`` — so there is no second table for this function to consult; a
    location that previously needed a pinned override sets ``is_payroll_default`` on the
    centre itself instead.

    On step 4 with several cost centers at one location and no default set: the payroll data
    does not say which one, because an employee record carries a working location and not a
    cost center. Any choice is arbitrary, and asking someone to record an arbitrary choice
    adds ceremony without adding information — so one is picked, ordered by ``id`` rather
    than by name because it has to be *stable*: names get edited, and a pick that moved
    between months would scatter one location's salary across two cost centers and break
    exactly the per-cost-center comparison the multiple centers exist to support. UUIDs
    never change. A location that genuinely needs a specific center should set that
    center's ``is_payroll_default`` instead of relying on the arbitrary pick.

    ``employees`` is optional; pass it to populate the per-employee layer.

    Returns a ``CostCenterMap``.
    """
    refs = {str(r) for r in location_reference_ids if r}
    resolved = {}
    multi_center = {}
    location_names = {}

    # 0. Per-employee assignments — a human's decision, and it outranks everything derived.
    employee_assignments = {}
    if employees:
        employee_ids = [str(getattr(e, 'pk', e)) for e in employees]
        employee_assignments = {
            str(row.employee_id): row.cost_center
            for row in (
                PayrollEmployeeCostCenter.objects
                .select_related('cost_center')
                .filter(company=company, employee_id__in=employee_ids, is_active=True)
            )
        }

    known_refs = set()
    if refs:
        locations = LocationModelSnapshot.objects.filter(
            company_reference_id=company.reference_id, reference_id__in=refs,
        )
        location_by_id = {}
        for loc in locations:
            location_by_id[str(loc.id)] = loc.reference_id
            known_refs.add(loc.reference_id)
            location_names.setdefault(loc.reference_id, loc.location_name or '')

        if location_by_id:
            candidates = (
                CostCenter.objects
                .filter(cost_center_location_id__in=location_by_id.keys(), is_active=True)
                .order_by('id')  # stable: see the note in the docstring
            )
            by_location = {}
            for cc in candidates:
                by_location.setdefault(str(cc.cost_center_location_id), []).append(cc)

            for loc_pk, centers in by_location.items():
                ref = location_by_id[loc_pk]
                # 2. The location's payroll default, if one is set...
                default = next((c for c in centers if c.is_payroll_default), None)
                # ...else 3/4. its only center, or the first by id.
                resolved[ref] = default or centers[0]
                if len(centers) > 1:
                    multi_center[ref] = centers

    unknown_locations = sorted(refs - known_refs)

    return CostCenterMap(
        resolved, multi_center, unknown_locations, location_names, employee_assignments,
    )


def find_unassigned_employees(company, config, employees):
    """
    Employees whose payroll has nowhere to be charged, with everything needed to fix it.

    This is what turns a hard failure into a task: instead of a run dying on the first bad
    employee, the caller gets the full list up front, each row carrying the reason and the
    cost centers available at that employee's location, so the user can assign in one pass.

    Returns a list of dicts, empty when every employee resolves.
    """
    employees = list(employees)
    if not employees:
        return []

    cost_center_map = build_cost_center_map(
        company, config,
        {payroll_location_ref(e) for e in employees},
        employees=employees,
    )

    unassigned = []
    for employee in employees:
        if cost_center_map.for_employee(employee):
            continue
        location_ref = payroll_location_ref(employee)
        reason = cost_center_map.reason_for(employee)
        unassigned.append({
            'employee_id': str(employee.pk),
            'employee_name': getattr(employee, 'employee_full_name', '') or '',
            'department': getattr(employee, 'employee_department_name', '') or '',
            'designation': getattr(employee, 'employee_designation_title', '') or '',
            # Field names kept as `working_location_*` for the existing frontend contract;
            # the value is now the payroll location (salary-then-working), matching HRM.
            'working_location_id': location_ref or None,
            'working_location_name': cost_center_map.location_names.get(location_ref) or None,
            'reason': reason,
            'reason_label': _UNASSIGNED_REASON_LABEL[reason],
            'reason_display': _UNASSIGNED_REASON_TEXT[reason],
        })
    return unassigned


#: The same three reasons as a short chip, for a table cell that cannot hold a sentence.
#: The wording lives here beside the long form because the assignment screen used to keep
#: its own copy of these strings, and it drifted: it still read "No working location set"
#: long after the rule became salary-then-working. The frontend renders what it is given.
_UNASSIGNED_REASON_LABEL = {
    'NO_LOCATION': 'No payroll location set',
    'LOCATION_NOT_SYNCED': 'Location not synced to ERP',
    'NO_COST_CENTER': 'Location has no cost centre',
}

_UNASSIGNED_REASON_TEXT = {
    'NO_LOCATION': 'This employee has neither a salary location nor a working location set in HRM.',
    'LOCATION_NOT_SYNCED': (
        'Their payroll location (salary location, else working location) has not synced '
        'from HRM to ERP yet.'
    ),
    'NO_COST_CENTER': (
        'Their payroll location (salary location, else working location) has no active '
        'cost center.'
    ),
}


def validate_cost_center_coverage(cost_center_map, employees, config=None):
    """
    Refuse the whole run up front if any employee has no cost center, naming every one.

    ``JournalLine.cost_center`` is not nullable, so an employee with nothing to charge to
    cannot produce a voucher at any price. Resolving inside the posting loop would stop at
    the first such employee, so someone with twelve of them would fix one, retry, fix the
    next, retry. This reports all of them in one message before any line is built, and the
    same list is available as structured data from ``find_unassigned_employees`` for the UI
    that does the assigning.
    """
    unassigned = [e for e in employees if not cost_center_map.for_employee(e)]
    if not unassigned:
        return

    by_reason = {}
    for employee in unassigned:
        by_reason.setdefault(cost_center_map.reason_for(employee), []).append(employee)

    problems = []
    for reason, group in sorted(by_reason.items()):
        names = [
            f"{e.pk} ({getattr(e, 'employee_full_name', '') or 'unnamed'})" for e in group
        ]
        sample = ', '.join(names[:5])
        more = f" and {len(names) - 5} more" if len(names) > 5 else ''
        problems.append(
            f"{_UNASSIGNED_REASON_TEXT[reason]} - {len(group)} employee(s): {sample}{more}"
        )

    bullets = '\n  - '.join(problems)
    raise ValidationError(
        f"{len(unassigned)} employee(s) have no cost center to charge their payroll to:"
        f"\n  - {bullets}"
        "\nAssign a cost center to each of them (Payroll > Employee Cost Centers, or the "
        "prompt shown when the payroll run was created). Each assignment is remembered, so "
        "this is asked once per employee, and stays editable. No voucher was created."
    )


def resolve_cost_center_for_employee(employee, cost_center_map, config=None):
    """
    Cost center for one employee, from a map built by ``build_cost_center_map``.

    Its failure branch is normally unreachable, because posting services call
    ``validate_cost_center_coverage`` first - but it is the last line of defence, so it
    still names the employee rather than letting a null reach the database.
    """
    cost_center = cost_center_map.for_employee(employee)
    if cost_center:
        return cost_center

    employee_id = getattr(employee, 'employee_id', '?')
    employee_name = getattr(employee, 'employee_full_name', '') or ''
    who = f"{employee_id} ({employee_name})" if employee_name else str(employee_id)
    reason = cost_center_map.reason_for(employee)

    raise ValidationError(
        f"No cost center for employee {who}. {_UNASSIGNED_REASON_TEXT[reason]} "
        "Assign one under Payroll > Employee Cost Centers; it is remembered afterwards. "
        "No voucher was created."
    )


# =============================================================================
# COMPONENT ACCOUNTS
# =============================================================================

def build_component_account_map(company, kinds=None):
    """
    ``{(component_kind, component_ref_id): Account}`` for the company, in one query.

    Built once per posting so a run with fifty allowance types costs one query, not fifty.
    """
    qs = (
        PayrollComponentAccountMap.objects
        .select_related('account')
        .filter(company=company, is_active=True)
    )
    if kinds:
        qs = qs.filter(component_kind__in=list(kinds))
    return {(row.component_kind, str(row.component_ref_id)): row.account for row in qs}


def resolve_component_account(component_map, kind, ref_id, fallback_account, label=''):
    """
    Account for one payroll component: explicit map row, else the config default.

    ``fallback_account`` is the config's ``*_default``; when that is unset too, the error
    names the component so an admin knows which one to map.
    """
    if ref_id is not None:
        account = component_map.get((kind, str(ref_id)))
        if account:
            return account
    if fallback_account:
        return fallback_account

    kind_label = dict(PayrollComponentKind.choices).get(kind, kind)
    default_field = (
        'allowance_expense_default'
        if kind in (PayrollComponentKind.ALLOWANCE, PayrollComponentKind.BONUS,
                    PayrollComponentKind.OVERTIME)
        else 'other_deductions_payable_default'
    )
    raise ValidationError(
        f"No GL account for {kind_label.lower()} '{label or ref_id}'. "
        f"Map it in the Payroll Component Account Map, or set "
        f"PayrollAccountingConfig.{default_field} as a catch-all."
    )


# =============================================================================
# PAYMENT SOURCES
# =============================================================================

def resolve_bank_ledger(company, config, erp_bank_account_id=None):
    """
    Resolve the bank account money is paid from, and its GL account.

    Returns ``(Account, BankAccount)``. ``BankAccount.validate()`` already guarantees
    ``tagged_ledger_account`` is a non-null ASSET account, so the GL side needs no
    re-checking here — but a bank account belonging to another company does, which is why
    the lookup is company-scoped rather than by pk alone.
    """
    bank_account = None
    if erp_bank_account_id:
        bank_account = (
            BankAccount.objects
            .select_related('tagged_ledger_account', 'bank')
            .filter(id=erp_bank_account_id, company=company)
            .first()
        )
        if not bank_account:
            raise ValidationError(
                f"Bank account {erp_bank_account_id} was not found for this company. "
                "Pick one of the accounts returned by the payroll bank-accounts endpoint."
            )
    else:
        bank_account = config.default_payroll_bank_account
        if not bank_account:
            raise ValidationError(
                "No bank account was supplied and this company has no default. "
                "Either name a bank account on the disbursement, or set "
                "PayrollAccountingConfig.default_payroll_bank_account."
            )

    if not bank_account.tagged_ledger_account_id:
        raise ValidationError(
            f"Bank account '{bank_account.account_number}' has no tagged ledger account, "
            "so there is no GL account to credit. Tag it with a Chart of Accounts entry."
        )
    return bank_account.tagged_ledger_account, bank_account


def resolve_cash_ledger(company, config, erp_cash_account_id=None):
    """
    GL account credited for a cash payout.

    ``erp_cash_account_id`` names a specific cash-on-hand account, for a company that keeps
    more than one — a site office paying its own workers is not drawing on the same physical
    cash as head office, and posting both to one account makes neither countable. Falls back
    to the configured default, which is the common case and stays a one-click choice.

    Scoped by company for the same reason ``resolve_bank_ledger`` is: an account id that
    arrives over the wire must never be able to reach another company's ledger.
    """
    if erp_cash_account_id:
        account = (
            Account.objects
            .filter(id=erp_cash_account_id, company=company, is_active=True,
                    is_header=False)
            .first()
        )
        if not account:
            raise ValidationError(
                f"Cash account {erp_cash_account_id} was not found for this company, or is "
                "a header account that cannot be posted to. Pick one of the accounts "
                "returned by the payroll cash-accounts endpoint."
            )
        return account

    account = config.default_cash_account
    if not account:
        raise ValidationError(
            "This payment is in CASH but no cash GL account was named and this company has "
            "no default. Either name a cash account on the disbursement, or set "
            "PayrollAccountingConfig.default_cash_account."
        )
    return account


# =============================================================================
# HELPERS
# =============================================================================

def quantize_amount(value):
    """
    Two decimal places, the precision every payroll amount is compared at.

    ROUND_HALF_UP explicitly — Decimal's default is banker's rounding, which would round a
    .005 payroll component down half the time and leave the debit and credit sides of a
    voucher disagreeing by a paisa.
    """
    return Decimal(str(value or '0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
