"""
Find the KGeCom payroll vouchers and lines that Nexora's payroll already recorded.

Read-only. ``match()`` is pure — plain dicts in, the decisions document out — so
every rule below is testable without either database; ``collect_*`` read the
two sides.

What "already recorded" means, per kind (decision 2026-12-23, see
``22_PAYROLL_OVERLAP_2026_12.md``):

* **accrual** — a KGeCom salary JV for month M whose credit to Salary &
  Allowance Payable equals, to the taka, the payable Nexora's accruals for M
  credit. Finance re-keyed Nexora's figure; the whole JV goes.
* **payment** — a KGeCom line debiting Payable, for salary of July 2026 or later,
  that is the same payment as a Nexora ``PAYROLL_DISB`` line. The line goes and
  the voucher's cash or bank line shrinks by the same amount.
* **advance / loan** — a KGeCom line debiting an employee's
  ``Adv. Salary-…`` / ``Loan-…`` head that is the same payout as a Nexora
  ``EMP_ADV_DISB`` / ``EMP_LOAN_DISB`` line, by employee code.

A KGeCom line is only ever removed against a Nexora line nobody else has
claimed, and a match is only accepted when it is the single best one. Anything
short of that — two candidates, an amount that nearly agrees, a salary month the
text does not state, a funding side that cannot be reduced unambiguously, a
line a bank statement already cleared — is reported for review and left alone.
Leaving a duplicate in is visible and fixable; removing a real voucher is not.
"""
import itertools
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from difflib import SequenceMatcher

from .decisions import EDIT_LINES, EXCLUDE_VOUCHER, HASH_VERSION, REDUCE, REMOVE, canonical_hash

ZERO = Decimal('0.000')

#: KGeCom ``HeadGL.AccCode``s.
PAYABLE = '2401001002001'            # Salary & Allowance Payable
SALARY_EXPENSE = '4401001001001'     # Salary and Allowance (Nexora 21103 "Salary Expense")
ADVANCE_PREFIX = '1302001013'        # Adv. Salary- <name> (TCLxxxx)
LOAN_PREFIX = '1302001008'           # Loan- <name> (TCLxxxx)
FUNDING_PREFIXES = ('1301001', '1301002')   # cash in hand, bank

#: The first salary month Nexora's payroll accounted for.
FIRST_NEXORA_MONTH = (2026, 7)

#: A payment keyed on a different day than Nexora's must still be within this.
DATE_WINDOW = timedelta(days=45)

#: Subset search is exact-sum only and capped so it stays a search, not a guess.
SUBSET_MAX_LINES = 14

NEXORA_SOURCES = {
    'accrual': 'PAYROLL_ACCRUAL',
    'payment': 'PAYROLL_DISB',
    'advance': 'EMP_ADV_DISB',
    'loan': 'EMP_LOAN_DISB',
}

_MONTHS = {m: i for i, m in enumerate(
    ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'), 1)}
_MONTH_RE = re.compile(
    r'\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?[\s,.\-]*(?:20)?(2[4-8])\b', re.I)
_CODE_RE = re.compile(r'\bTCL\s*-?\s*(\d{3,6})\b', re.I)
_NAME_NOISE = {
    'md', 'mohammad', 'mohammed', 'muhammad', 'mohd', 'mst', 'most', 'engr', 'eng', 'mr', 'mrs',
    'ms', 'dr', 'sk', 'sheikh', 'shaikh', 'retd', 'col', 'lt', 'maj', 'abu', 'al', 'and', 'the',
    'salary', 'paid', 'payment', 'for', 'month', 'of', 'to', 'site', 'ho',
}
#: Name parts too common on this payroll to identify anyone on their own.
_COMMON_NAMES = {
    'hasan', 'hassan', 'hossain', 'hossen', 'hosen', 'hussain', 'islam', 'rahman', 'alam', 'alom',
    'mia', 'miah', 'ahmed', 'ahmad', 'uddin', 'udin', 'khan', 'ali', 'kumar', 'roy', 'das', 'akter',
    'akhter', 'begum', 'khatun', 'sarkar', 'chowdhury', 'haque', 'hoque', 'kabir', 'karim', 'mollah',
    'molla', 'mondol', 'mondal', 'sheikh', 'shikder', 'sikder', 'miya', 'bhuiyan', 'talukder',
}


# ============================================================================ text

def stated_months(*texts):
    """Every ``(year, month)`` a narration or particular names, e.g. "June-26"."""
    found = set()
    for text in texts:
        for month, year in _MONTH_RE.findall(text or ''):
            found.add((2000 + int(year), _MONTHS[month[:3].lower()]))
    return sorted(found)


def employee_code(text):
    match = _CODE_RE.search(text or '')
    return f"TCL{match.group(1)}" if match else None


def _tokens(text):
    return [t for t in re.findall(r'[a-z]+', (text or '').lower())
            if len(t) >= 3 and t not in _NAME_NOISE]


def _similar(a, b):
    return a == b or (min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.75)


def name_matches(name, text):
    """
    True when ``text`` names the employee.

    KGeCom spells names by hand and often only in part — "Tarik Alom" for
    Md. Tarik Alam, "Prottoy" for Syed Rumel Anwar Prottoy, "Shoven Hasan" for
    Shovon Hasan (examples, not real staff) — so a part may differ by a letter or two and not every part need be
    there. What is required is one *distinctive* part, or two common ones:
    "Hasan" alone names half the payroll. This is never the only evidence — the
    amount must agree to the taka and be the single candidate as well.
    """
    wanted = _tokens(name)
    have = _tokens(text)
    if not wanted or not have:
        return False
    hits = [w for w in wanted if any(_similar(w, h) for h in have)]
    return any(w not in _COMMON_NAMES for w in hits) or len(hits) >= 2


def _month_of(day):
    return (day.year, day.month)


# ===================================================================== matching

class _Pool:
    """Nexora employee lines of one kind, each claimable once."""

    def __init__(self, entries, kind):
        self.lines = []
        for entry in entries:
            if entry['source'] != NEXORA_SOURCES[kind]:
                continue
            for index, line in enumerate(entry['lines']):
                if line['debit'] > ZERO and line.get('emp_code'):
                    self.lines.append({
                        'key': (entry['external_id'], index),
                        'entry': entry, 'amount': line['debit'],
                        'emp_code': line['emp_code'], 'emp_name': line.get('emp_name') or '',
                        'date': entry['date'], 'run_month': entry.get('run_month'),
                    })
        self.claimed = {}

    def free(self):
        return [l for l in self.lines if l['key'] not in self.claimed]

    def claim(self, nx_lines, by):
        for line in nx_lines:
            assert line['key'] not in self.claimed, line['key']
            self.claimed[line['key']] = by

    def release(self, by):
        for key in [k for k, v in self.claimed.items() if v == by]:
            del self.claimed[key]


def _identity_ok(kg_line, nx_line, kind, *, strict=True):
    """Whether the KGeCom line names the Nexora line's employee."""
    if kind in ('advance', 'loan'):
        # The KGeCom head itself is per employee and carries the code.
        return employee_code(kg_line['head_name']) == nx_line['emp_code']
    # The line's own text only — a voucher narration names whoever the voucher
    # is about, not necessarily this line's payee.
    text = kg_line['particular']
    code = employee_code(text)
    if code:
        return code == nx_line['emp_code']
    return name_matches(nx_line['emp_name'], text)


def match(kg_vouchers, nx_entries, *, bank_ticked=(), nexora_ticked=(), overrides=None,
          remove_bank_cleared=False):
    """
    The decisions document for one KGeCom restore against one Nexora database.

    ``kg_vouchers``: ``[{voucher_id, voucher_no, type_code, date, narration,
    lines: [{detail_id, head_code, head_name, debit, credit, particular}]}]``.
    ``nx_entries``: live native payroll entries, ``[{external_id, doc_no, source,
    date, run_month, lines: [{account_code, debit, credit, emp_code, emp_name}]}]``.
    ``bank_ticked``: KGeCom ``VoucherDetailId``s a bank statement cleared.
    ``nexora_ticked``: KGeCom ``VoucherId``s whose migrated entry carries a bank
    tick made in Nexora. ``overrides``: ``{detail_id: 'keep'}`` from review.
    ``remove_bank_cleared``: a line KGeCom cleared on a bank statement is still
    removed when it is a duplicate (user, 2026-12-23); its KGeCom tick is then
    not migrated and finance reconciles the bank against Nexora's voucher. A
    tick a person made in Nexora always holds the voucher back.
    """
    overrides = {int(k): v for k, v in (overrides or {}).items()}
    bank_ticked = {int(x) for x in bank_ticked}
    nexora_ticked = {int(x) for x in nexora_ticked}
    review, kept = [], []

    for voucher in kg_vouchers:
        for line in voucher['lines']:
            line['narration'] = voucher.get('narration') or ''
            line['voucher'] = voucher

    decisions = _match_accruals(kg_vouchers, nx_entries, review)
    excluded_ids = {d['voucher_id'] for d in decisions}

    pools = {kind: _Pool(nx_entries, kind) for kind in ('payment', 'advance', 'loan')}
    first_nexora = {kind: min((l['date'] for l in pool.lines), default=None)
                    for kind, pool in pools.items()}
    candidates = defaultdict(list)     # kind -> KGeCom lines
    for voucher in kg_vouchers:
        if voucher['voucher_id'] in excluded_ids or voucher['type_code'] == 'JV':
            continue
        for line in voucher['lines']:
            kind = _kind_of(line)
            if kind is None or line['debit'] <= ZERO:
                continue
            if overrides.get(line['detail_id']) == 'keep':
                kept.append(_row(line, kind, 'kept by review override'))
                continue
            if kind == 'payment':
                months = stated_months(line['particular'], line['narration'])
                if months and max(months) < FIRST_NEXORA_MONTH:
                    kept.append(_row(line, kind, f"salary for {_fmt_months(months)}, before Nexora's payroll"))
                    continue
                line['months'] = months
            elif first_nexora[kind] is None or line['voucher']['date'] < first_nexora[kind] - DATE_WINDOW:
                kept.append(_row(line, kind, f'before Nexora recorded any {kind}'))
                continue
            candidates[kind].append(line)

    # detail_id -> (kind, tier, [nexora lines], claim key). A claim key is the
    # detail id, or "group:<nexora external id>" when several KGeCom lines are
    # together one Nexora voucher.
    claims = {}
    for kind, lines in candidates.items():
        pool = pools[kind]
        for tier in ('exact', 'window', 'subset'):
            for line in lines:
                if line['detail_id'] in claims:
                    continue
                found = _find(line, pool, kind, tier)
                if found:
                    pool.claim(found, line['detail_id'])
                    claims[line['detail_id']] = (kind, tier, found, line['detail_id'])
        if kind == 'payment':
            for kg_lines, nx_lines in _find_groups(lines, pool, claims):
                by = f"group:{nx_lines[0]['entry']['external_id']}"
                pool.claim(nx_lines, by)
                for line in kg_lines:
                    claims[line['detail_id']] = (kind, 'group', nx_lines, by)

    # Turn claims into per-voucher edits, with the funding side resolved. A
    # voucher that cannot be edited releases its claims; a group claim spans
    # vouchers, so its release fails every voucher holding part of it, until
    # nothing more fails.
    by_voucher = defaultdict(list)
    for kind, lines in candidates.items():
        for line in lines:
            if line['detail_id'] in claims:
                by_voucher[line['voucher']['voucher_id']].append(line)
            else:
                review.append(_row(line, kind, _why_unmatched(line, kind)))

    vouchers = {v['voucher_id']: v for v in kg_vouchers}
    problems, edits_for = {}, {}
    for voucher_id, claimed_lines in by_voucher.items():
        voucher = vouchers[voucher_id]
        problem = _ticked(voucher, claimed_lines, set() if remove_bank_cleared else bank_ticked,
                          nexora_ticked)
        edits = None if problem else _funding_edits(voucher, claimed_lines)
        if edits is None:
            problems[voucher_id] = problem or 'cash/bank side cannot be reduced unambiguously'
        else:
            edits_for[voucher_id] = edits
    while True:
        failed_keys = {claims[l['detail_id']][3] for vid in problems for l in by_voucher[vid]}
        spread = [vid for vid in edits_for
                  if any(claims[l['detail_id']][3] in failed_keys for l in by_voucher[vid])]
        if not spread:
            break
        for vid in spread:
            del edits_for[vid]
            problems[vid] = 'part of a group of lines whose other part cannot be applied'

    for voucher_id, problem in problems.items():
        for line in by_voucher[voucher_id]:
            kind, _tier, found, by = claims.pop(line['detail_id'])
            pools[kind].release(by)
            review.append(_row(line, kind, problem, candidates=found))
    for voucher_id, edits in edits_for.items():
        decisions.append(_decision(vouchers[voucher_id], by_voucher[voucher_id], claims, edits))

    decisions.sort(key=lambda d: (d['voucher_date'], d['voucher_id']))
    unclaimed = [
        {'kind': kind, 'external_id': l['entry']['external_id'], 'doc_no': l['entry']['doc_no'],
         'date': str(l['date']), 'emp_code': l['emp_code'], 'emp_name': l['emp_name'],
         'amount': str(l['amount'])}
        for kind, pool in pools.items() for l in pool.free()]

    return {
        'version': 1,
        'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'rules': {
            'first_nexora_salary_month': '%04d-%02d' % FIRST_NEXORA_MONTH,
            'date_window_days': DATE_WINDOW.days,
            'remove_bank_cleared': remove_bank_cleared,
            'kgecom_heads': {'payable': PAYABLE, 'salary_expense': SALARY_EXPENSE,
                             'advance_prefix': ADVANCE_PREFIX, 'loan_prefix': LOAN_PREFIX,
                             'funding_prefixes': list(FUNDING_PREFIXES)},
        },
        'decisions': decisions,
        'hash_version': HASH_VERSION,
        'sha256': canonical_hash(decisions, HASH_VERSION),
        'review': sorted(review, key=lambda r: (r['date'], r['voucher_no'], r['detail_id'])),
        'kept': sorted(kept, key=lambda r: (r['date'], r['voucher_no'], r['detail_id'])),
        'nexora_unclaimed': sorted(unclaimed, key=lambda r: (r['date'], r['doc_no'])),
        'summary': _summary(decisions, review, kept, nx_entries),
        'bank_cleared_removed': sorted(
            t['detail_id'] for d in decisions for t in d['lines'] if t['detail_id'] in bank_ticked),
        'approval': {},
    }


# -------------------------------------------------------------------- accruals

def _match_accruals(kg_vouchers, nx_entries, review):
    nexora_by_month = defaultdict(lambda: ZERO)
    nexora_docs = defaultdict(list)
    for entry in nx_entries:
        if entry['source'] != NEXORA_SOURCES['accrual']:
            continue
        month = _month_of(entry['date'])
        nexora_by_month[month] += sum(
            (l['credit'] for l in entry['lines'] if l.get('is_payable') and l['credit'] > ZERO), ZERO)
        nexora_docs[month].append(entry)

    decisions = []
    for voucher in kg_vouchers:
        if voucher['type_code'] != 'JV' or _month_of(voucher['date']) < FIRST_NEXORA_MONTH:
            continue
        payable = sum((l['credit'] - l['debit'] for l in voucher['lines'] if l['head_code'] == PAYABLE), ZERO)
        expense = sum((l['debit'] for l in voucher['lines'] if l['head_code'] == SALARY_EXPENSE), ZERO)
        if payable <= ZERO or expense <= ZERO:
            continue
        month = _month_of(voucher['date'])
        nexora = nexora_by_month.get(month, ZERO)
        first = voucher['lines'][0]
        if nexora and payable == nexora:
            decisions.append({
                'voucher_id': voucher['voucher_id'], 'voucher_no': voucher['voucher_no'],
                'voucher_date': str(voucher['date']), 'voucher_type': voucher['type_code'],
                'kind': 'accrual', 'action': EXCLUDE_VOUCHER,
                'evidence': (f"credits Salary & Allowance Payable {payable} for "
                             f"{_fmt_months([month])}; Nexora's accruals for that month credit "
                             f"exactly {nexora}"),
                'nexora': [{'external_id': e['external_id'], 'doc_no': e['doc_no'],
                            'date': str(e['date'])} for e in nexora_docs[month]],
                'lines': [_touch(l, REMOVE) for l in voucher['lines']],
            })
        else:
            row = _row(first, 'accrual',
                       f"salary JV crediting Payable {payable} for {_fmt_months([month])}; "
                       f"Nexora's accruals for that month credit {nexora}", voucher=voucher)
            row.update(detail_id=None, head=f'{PAYABLE} Salary & Allowance Payable',
                       debit='0.000', credit=str(payable))
            review.append(row)
    return decisions


# -------------------------------------------------------------------- payments

def _kind_of(line):
    code = line['head_code']
    if code == PAYABLE:
        return 'payment'
    if code.startswith(ADVANCE_PREFIX):
        return 'advance'
    if code.startswith(LOAN_PREFIX):
        return 'loan'
    return None


def _find(line, pool, kind, tier):
    """The Nexora line(s) this KGeCom line is, under one tier, or None."""
    day = line['voucher']['date']
    amount = line['debit']
    free = pool.free()

    if tier == 'exact':
        if kind == 'payment':
            # A whole Nexora voucher keyed as one KGeCom line.
            by_entry = defaultdict(list)
            for l in pool.lines:
                if l['date'] == day:
                    by_entry[l['entry']['external_id']].append(l)
            # Several employees summing to the taka is evidence enough; the
            # month KGeCom's text names is not required to agree (see below).
            whole = [ls for ls in by_entry.values()
                     if all(l['key'] not in pool.claimed for l in ls) and len(ls) > 1
                     and sum((l['amount'] for l in ls), ZERO) == amount]
            if len(whole) == 1:
                return whole[0]
        # A lone amount match is not enough: KGeCom pays cooks and casual staff
        # Nexora has never heard of, and 8,000 on the same day as a Nexora
        # 8,000 is a coincidence until a name or code says otherwise.
        #
        # The salary month KGeCom's text states is NOT required to agree here:
        # a same-day, same-amount payment to the named person is the same
        # payment, and KGeCom's labels drift (a 10 Sep payment seen in the data
        # is "August" in KGeCom and Nexora's July run).
        same = [l for l in free if l['date'] == day and l['amount'] == amount
                and _identity_ok(line, l, kind, strict=True)]
        return same if len(same) == 1 else None

    if tier == 'window':
        near = [l for l in free if l['amount'] == amount and abs(l['date'] - day) <= DATE_WINDOW
                and _months_agree(line, l) and _identity_ok(line, l, kind, strict=True)]
        if not near:
            return None
        near.sort(key=lambda l: abs(l['date'] - day))
        if len(near) > 1 and abs(near[0]['date'] - day) == abs(near[1]['date'] - day):
            return None
        return [near[0]]

    if tier == 'subset' and kind == 'payment':
        found = []
        by_entry = defaultdict(list)
        for l in free:
            if l['date'] == day and l['amount'] < amount and _months_agree(line, l):
                by_entry[l['entry']['external_id']].append(l)
        for lines in by_entry.values():
            if len(lines) > SUBSET_MAX_LINES:
                continue
            for size in range(2, len(lines) + 1):
                for combo in itertools.combinations(lines, size):
                    if sum((l['amount'] for l in combo), ZERO) == amount:
                        found.append(list(combo))
        # Only a single exact solution is a match; two different sets adding up
        # to the same figure is a coincidence to be looked at.
        return found[0] if len(found) == 1 else None
    return None


def _find_groups(lines, pool, claims):
    """
    ``[(kgecom lines, nexora lines)]`` where several KGeCom lines of one day are
    together exactly one whole, untouched Nexora payment voucher.

    KGeCom often keys a Nexora batch per site ("Partial Salary Payment for Aug
    26 - HO / AWT / DNCC …", BPV-2611-0060) or across two vouchers of the same
    day. Same rules as everywhere else: same day, exact sum, and a single
    solution — two different sets of lines making the same total is left alone.
    """
    groups = []
    free_kg = defaultdict(list)
    for line in lines:
        if line['detail_id'] not in claims:
            free_kg[line['voucher']['date']].append(line)
    for day, kg_lines in free_kg.items():
        if len(kg_lines) < 2 or len(kg_lines) > SUBSET_MAX_LINES:
            continue
        by_entry = defaultdict(list)
        for l in pool.lines:
            if l['date'] == day:
                by_entry[l['entry']['external_id']].append(l)
        used = set()
        for nx_lines in by_entry.values():
            if any(l['key'] in pool.claimed for l in nx_lines):
                continue
            total = sum((l['amount'] for l in nx_lines), ZERO)
            avail = [l for l in kg_lines if l['detail_id'] not in used]
            found = [combo for size in range(2, len(avail) + 1)
                     for combo in itertools.combinations(avail, size)
                     if sum((l['debit'] for l in combo), ZERO) == total]
            if len(found) == 1:
                used.update(l['detail_id'] for l in found[0])
                groups.append((list(found[0]), nx_lines))
    return groups


def _months_agree(kg_line, nx_line):
    months = kg_line.get('months')
    if not months or nx_line.get('run_month') is None:
        return True
    return tuple(nx_line['run_month']) in months


def _why_unmatched(line, kind):
    if kind == 'payment' and not line.get('months'):
        return 'no salary month stated and no Nexora payment matches'
    if kind == 'payment':
        return f"salary for {_fmt_months(line['months'])}; no Nexora payment matches"
    return f'no Nexora {kind} for this employee and amount'


# --------------------------------------------------------------------- funding

def _ticked(voucher, claimed_lines, bank_ticked, nexora_ticked):
    if voucher['voucher_id'] in nexora_ticked:
        return 'its Nexora entry carries a bank reconciliation tick'
    if any(l['detail_id'] in bank_ticked for l in voucher['lines']):
        return 'a line of this voucher was cleared on a bank statement in KGeCom'
    return None


def _funding_edits(voucher, claimed_lines):
    """
    ``{detail_id: (op, amount)}`` for the claimed debits and the credits that
    paid them, or None when that cannot be decided without guessing.

    A removed debit takes with it a cash/bank credit of the same amount when the
    voucher has one per payment; otherwise the voucher's single funding credit
    is reduced. Several funding lines and no exact pairing is a guess, so None.
    """
    edits = {l['detail_id']: (REMOVE, l['debit']) for l in claimed_lines}
    funding = [l for l in voucher['lines']
               if l['credit'] > ZERO and l['head_code'].startswith(FUNDING_PREFIXES)]
    used = set()
    unpaired = ZERO
    for debit in sorted(claimed_lines, key=lambda l: (-l['debit'], l['detail_id'])):
        twin = next((f for f in funding if f['detail_id'] not in used and f['credit'] == debit['debit']), None)
        if twin is None:
            unpaired += debit['debit']
        else:
            used.add(twin['detail_id'])
            edits[twin['detail_id']] = (REMOVE, twin['credit'])
    if unpaired:
        rest = [f for f in funding if f['detail_id'] not in used]
        if len(rest) != 1 or rest[0]['credit'] < unpaired:
            return None
        op = REMOVE if rest[0]['credit'] == unpaired else REDUCE
        edits[rest[0]['detail_id']] = (op, unpaired)
    return edits


# --------------------------------------------------------------------- output

def _touch(line, op, amount=None):
    side = 'debit' if line['debit'] > ZERO else 'credit'
    source = line['debit'] if side == 'debit' else line['credit']
    return {
        'detail_id': line['detail_id'], 'side': side, 'op': op,
        'source_amount': str(source), 'amount': str(amount if amount is not None else source),
        'head': f"{line['head_code']} {line['head_name']}", 'particular': line['particular'][:200],
    }


def _decision(voucher, claimed_lines, claims, edits):
    by_id = {l['detail_id']: l for l in voucher['lines']}
    whole = len(edits) == len(voucher['lines']) and all(op == REMOVE for op, _ in edits.values())
    touched = []
    for detail_id, (op, amount) in sorted(edits.items()):
        row = _touch(by_id[detail_id], op, amount)
        if detail_id in claims:
            kind, tier, found, _by = claims[detail_id]
            row['kind'], row['tier'] = kind, tier
            row['matched'] = [_nx(l) for l in found]
        touched.append(row)
    kinds = sorted({claims[l['detail_id']][0] for l in claimed_lines})
    matched = {}
    for t in touched:
        for m in t.get('matched', []):
            matched[m['external_id']] = {k: m[k] for k in ('external_id', 'doc_no', 'date')}
    removed = sum((l['debit'] for l in claimed_lines), ZERO)
    return {
        'voucher_id': voucher['voucher_id'], 'voucher_no': voucher['voucher_no'],
        'voucher_date': str(voucher['date']), 'voucher_type': voucher['type_code'],
        'kind': kinds[0] if len(kinds) == 1 else 'mixed',
        'action': EXCLUDE_VOUCHER if whole else EDIT_LINES,
        'evidence': (f"{len(claimed_lines)} of {len(voucher['lines'])} line(s), {removed}, "
                     "already recorded by Nexora" + ('' if whole else '; cash/bank side reduced by the same')),
        'nexora': sorted(matched.values(), key=lambda m: (m['date'], m['doc_no'] or '')),
        'lines': touched,
    }


def _nx(l):
    return {'external_id': l['entry']['external_id'], 'doc_no': l['entry']['doc_no'],
            'date': str(l['date']), 'emp_code': l['emp_code'], 'emp_name': l['emp_name'],
            'amount': str(l['amount'])}


def _row(line, kind, reason, candidates=None, voucher=None):
    voucher = voucher or line['voucher']
    row = {
        'kind': kind, 'voucher_id': voucher['voucher_id'], 'voucher_no': voucher['voucher_no'],
        'date': str(voucher['date']), 'detail_id': line['detail_id'],
        'head': f"{line['head_code']} {line['head_name']}",
        'debit': str(line['debit']), 'credit': str(line['credit']),
        'particular': (line.get('particular') or '')[:200], 'reason': reason,
    }
    if candidates:
        row['candidates'] = [_nx(l) for l in candidates]
    return row


def _fmt_months(months):
    return ', '.join(date(y, m, 1).strftime('%b %Y') for y, m in months)


def _summary(decisions, review, kept, nx_entries):
    out = defaultdict(lambda: defaultdict(lambda: ZERO))
    for d in decisions:
        for line in d['lines']:
            if line['side'] != 'debit':
                continue
            kind = line.get('kind') or d['kind']
            amount = Decimal(line['source_amount'] if line['op'] == REMOVE else line['amount'])
            out[d['voucher_date'][:7]][f'kgecom_{kind}_removed'] += amount
    for row in review:
        out[row['date'][:7]][f"kgecom_{row['kind']}_review"] += Decimal(row['debit']) or Decimal(row['credit'])
    for row in kept:
        out[row['date'][:7]][f"kgecom_{row['kind']}_kept"] += Decimal(row['debit'])
    for entry in nx_entries:
        kind = next(k for k, s in NEXORA_SOURCES.items() if s == entry['source'])
        out[str(entry['date'])[:7]][f'nexora_{kind}'] += sum((l['debit'] for l in entry['lines']), ZERO)
    return {month: {k: str(v) for k, v in sorted(vals.items())} for month, vals in sorted(out.items())}


# ================================================================== collection

KG_SQL = """
SELECT v.VoucherId, v.VoucherNo, t.Code, v.VoucherDate, v.Narration,
       d.VoucherDetailId, h.AccCode, h.AccName, d.DebitAmount, d.CreditAmount, d.Particular
FROM dbo.Voucher v
JOIN dbo.VoucherType t ON t.VoucherTypeId = v.VoucherTypeId
JOIN dbo.VoucherDetail d ON d.VoucherId = v.VoucherId AND d.IsActive = 1
     AND (ISNULL(d.DebitAmount,0) <> 0 OR ISNULL(d.CreditAmount,0) <> 0)
JOIN dbo.HeadGL h ON h.Id = d.AccountHeadId
WHERE v.CompanyId = ? AND v.VoucherDate >= ?
  AND v.VoucherId IN (
      SELECT d2.VoucherId FROM dbo.VoucherDetail d2
      JOIN dbo.HeadGL h2 ON h2.Id = d2.AccountHeadId
      WHERE d2.IsActive = 1 AND (h2.AccCode IN (?, ?) OR h2.AccCode LIKE ? OR h2.AccCode LIKE ?))
ORDER BY v.VoucherId, d.VoucherDetailId
"""


def collect_kgecom(cursor, company_id_old, since=date(2026, 6, 1)):
    """Every KGeCom voucher since ``since`` that touches a payroll head, with all its lines."""
    from ....base.quantities import dec

    cursor.execute(KG_SQL, (company_id_old, since, PAYABLE, SALARY_EXPENSE,
                            ADVANCE_PREFIX + '%', LOAN_PREFIX + '%'))
    vouchers = {}
    for (vid, vno, code, vdate, narration, did, acc, accname, debit, credit,
         particular) in cursor.fetchall():
        vid = int(vid)
        voucher = vouchers.setdefault(vid, {
            'voucher_id': vid, 'voucher_no': vno, 'type_code': (code or '').strip(),
            'date': vdate.date() if hasattr(vdate, 'date') else vdate,
            'narration': ' '.join((narration or '').split()), 'lines': []})
        voucher['lines'].append({
            'detail_id': int(did), 'head_code': (acc or '').strip(),
            'head_name': ' '.join((accname or '').split()),
            'debit': dec(debit), 'credit': dec(credit),
            'particular': ' '.join((particular or '').split())})

    cursor.execute("SELECT DISTINCT br.VoucherDetailId FROM dbo.BankReconciliation br "
                   "WHERE br.VoucherDetailId IS NOT NULL")
    ticked = {int(r[0]) for r in cursor.fetchall()}
    return list(vouchers.values()), ticked


def collect_nexora(company, kgecom_voucher_ids):
    """Live native payroll entries, and which KGeCom vouchers carry a Nexora bank tick."""
    from accounting.bank_reconciliation.models import ReconciledLine
    from accounting.models import Account, JournalEntry, JournalLine

    from ....base.mapping_store import MappingStore, is_pending

    # The account Nexora's payroll *actually* credits — its own configuration,
    # not the migrated KGeCom leaf. They differ: in production the config names
    # 12112, the header KGeCom 2401001002, while KGeCom posts to the leaf
    # 2401001002001 (Nexora 18073). Matching on the leaf would find no accrual.
    from accounting.payroll_accounting.models import PayrollAccountingConfig
    config = PayrollAccountingConfig.objects.filter(company=company).first()
    if config is None or config.salary_payable_id is None:
        raise RuntimeError('no PayrollAccountingConfig.salary_payable for the company')
    payable_pk = config.salary_payable_id
    del Account  # only the config decides

    entries = {}
    qs = (JournalEntry.objects.filter(company=company, system_source__in=NEXORA_SOURCES.values())
          .exclude(status='ARCHIVED'))
    for entry in qs:
        entries[entry.pk] = {
            'entry_id': str(entry.pk), 'external_id': entry.external_id, 'doc_no': entry.doc_no,
            'source': entry.system_source, 'date': entry.date, 'status': entry.status,
            'run_id': _run_id(entry.external_id), 'lines': []}
    for line in (JournalLine.objects.filter(entry_id__in=entries).order_by('entry_id', 'line_no')
                 .values('entry_id', 'account_id', 'account__code', 'debit', 'credit',
                         'subsidiary_code', 'subsidiary_name')):
        entries[line['entry_id']]['lines'].append({
            'account_code': line['account__code'], 'is_payable': line['account_id'] == payable_pk,
            'debit': line['debit'], 'credit': line['credit'],
            'emp_code': (line['subsidiary_code'] or '').strip() or None,
            'emp_name': line['subsidiary_name'] or ''})

    # A payment's salary month is its run's: the accrual is dated the period end.
    run_month = {e['run_id']: _month_of(e['date']) for e in entries.values()
                 if e['source'] == NEXORA_SOURCES['accrual']}
    for entry in entries.values():
        entry['run_month'] = run_month.get(entry['run_id']) if entry['source'] == 'PAYROLL_DISB' else None

    journal = MappingStore('journal')
    journal.load('journal_entries')
    by_entry = {}
    for vid in kgecom_voucher_ids:
        pk = journal.get('journal_entries', vid)
        if pk and not is_pending(pk):
            by_entry[str(pk)] = vid
    # Only ticks a person made in Nexora hold a voucher back: ticks wave 12
    # migrated from KGeCom follow KGeCom's lines, whatever happens to them.
    ticks = MappingStore('bank_reconciliation')
    ticks.load('reconciled_lines')
    migrated = {str(v) for v in ticks.as_dict('reconciled_lines').values() if v}
    ticked_entries = {str(entry) for pk, entry in
                      ReconciledLine.objects.filter(journal_line__entry_id__in=list(by_entry))
                      .values_list('pk', 'journal_line__entry_id') if str(pk) not in migrated}
    nexora_ticked = {by_entry[str(pk)] for pk in ticked_entries}
    return list(entries.values()), nexora_ticked


def _run_id(external_id):
    parts = (external_id or '').split(':')
    return parts[1] if len(parts) > 1 and parts[0] in ('PAYROLL_ACCRUAL', 'PAYROLL_DISB') else None
