"""
The approved decisions, and the one function that applies them to source lines.

Since July 2026 payroll has been run in Nexora, and finance kept re-keying the
same salary accruals, payments, advances and loans into KGeCom. Migrating both
would book every one of them twice. The user's decision (2026-12-23) is that
**Nexora's own voucher wins**: the KGeCom voucher — or, on a mixed voucher, only
the KGeCom lines Nexora already recorded, with the cash or bank line reduced by
the same amount — is left out of the ledger.

Which vouchers and lines those are is decided once, by ``matcher.py``, written
to ``payroll_overlap_decisions.json`` beside this file, reviewed and approved by
the user. Everything downstream reads that file and nothing else, so wave 6,
wave 12's line bridge and the reconciliation always agree on what the source
*effectively* says.

The file is a contract, so it is checked rather than trusted:

* a live run refuses a file that is not approved, or whose decisions changed
  after approval (``sha256``);
* every line a decision touches must still carry, in KGeCom, the exact amount
  the decision recorded. A restore that moved it raises ``StaleDecision``
  instead of applying a decision made against different data;
* a voucher's own imbalance must be the same before and after: a removed debit
  is always matched by an equal removed or reduced credit.
"""
import hashlib
import json
from decimal import Decimal
from pathlib import Path

from ....base.quantities import ZERO, dec

DECISIONS_FILE = Path(__file__).with_name('payroll_overlap_decisions.json')

EXCLUDE_VOUCHER = 'EXCLUDE_VOUCHER'
EDIT_LINES = 'EDIT_LINES'
REMOVE = 'remove'
REDUCE = 'reduce'


class DecisionError(Exception):
    """The decisions file cannot be used as it stands."""


class StaleDecision(DecisionError):
    """KGeCom no longer holds what a decision was made against."""


def load_decisions(*, live, log=print, path=DECISIONS_FILE):
    """
    The decisions every consumer must use, checked for a live run, and said out
    loud — a run log must show which decision set, if any, shaped the ledger.
    """
    decisions = DecisionSet.load(path)
    decisions.require_usable(live=live)
    if decisions:
        state = (f"approved by {decisions.approval.get('approved_by')} "
                 f"{decisions.approval.get('approved_at', '')}" if decisions.approved
                 else 'NOT APPROVED (dry run only)')
        log(f"[payroll_overlap] {len(decisions)} decisions, sha256 {decisions.sha256[:12]}, {state}")
    else:
        log(f"[payroll_overlap] no decisions file at {Path(path).name} — nothing superseded")
    return decisions


def superseded_note(decision):
    """The Nexora voucher(s) a superseded KGeCom voucher gives way to, for narrations."""
    docs = [n.get('doc_no') or n.get('external_id') for n in decision.get('nexora') or []]
    return ', '.join(d for d in docs if d) or 'Nexora payroll'


#: 1 hashed the decisions as written, Nexora ``doc_no`` included. Wave 6 renumbers
#: Nexora's vouchers, so a rebuild *after* a run produced the same decisions under
#: a different hash and dropped the approval (2026-12-24: d1065e5cf801 became
#: 6e05e1de830e with nothing changed). 2 leaves the Nexora numbers out; the
#: ``external_id`` beside each one still pins the voucher. A file with no
#: ``hash_version`` is version 1, so approvals made before this stay valid.
HASH_VERSION = 2


def _without_nexora_numbers(decisions):
    def strip(refs):
        return [{k: v for k, v in ref.items() if k != 'doc_no'} for ref in refs or []]
    return [
        {**d, 'nexora': strip(d.get('nexora')),
         'lines': [{**line, 'matched': strip(line.get('matched'))} for line in d.get('lines') or []]}
        for d in decisions
    ]


def canonical_hash(decisions, version=HASH_VERSION):
    """SHA-256 of the decision list, independent of key order and whitespace."""
    payload = decisions if version == 1 else _without_nexora_numbers(decisions)
    blob = json.dumps(payload, sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


class DecisionSet:
    """The approved decisions, indexed by KGeCom ``VoucherId``."""

    def __init__(self, document=None, *, path=None):
        self.path = Path(path) if path else DECISIONS_FILE
        self.document = document or {}
        decisions = self.document.get('decisions') or []
        self.hash_version = int(self.document.get('hash_version') or 1)
        self.sha256 = canonical_hash(decisions, self.hash_version)
        approval = self.document.get('approval') or {}
        self.approved = bool(approval.get('approved_by')) and approval.get('sha256') == self.sha256
        self.approval = approval
        self.by_voucher = {}
        for decision in decisions:
            vid = int(decision['voucher_id'])
            if vid in self.by_voucher:
                raise DecisionError(f'two decisions for KGeCom voucher {vid}')
            self.by_voucher[vid] = decision

    # ---------------------------------------------------------------- loading

    @classmethod
    def load(cls, path=DECISIONS_FILE):
        """The decisions on disk, or an empty set when there is no file."""
        path = Path(path)
        if not path.exists():
            return cls({}, path=path)
        with path.open(encoding='utf-8') as handle:
            return cls(json.load(handle), path=path)

    def require_usable(self, *, live):
        """
        Refuse an unapproved or altered file on a live run.

        A dry run may preview unapproved decisions — that is how they are
        reviewed — but nothing is written from them until they are approved.
        """
        if not self.by_voucher or not live:
            return
        if not self.approval.get('approved_by'):
            raise DecisionError(
                f'{self.path.name} is not approved — run '
                '`manage.py payroll_overlap --approve <name>` after review')
        if self.approval.get('sha256') != self.sha256:
            raise DecisionError(
                f'{self.path.name} changed after it was approved '
                f'(approved {self.approval.get("sha256", "")[:12]}, now {self.sha256[:12]})')

    def __len__(self):
        return len(self.by_voucher)

    def __bool__(self):
        return bool(self.by_voucher)

    # --------------------------------------------------------------- applying

    def superseded(self, voucher_id):
        """The EXCLUDE_VOUCHER decision for a voucher, or None."""
        decision = self.by_voucher.get(int(voucher_id))
        if decision and decision['action'] == EXCLUDE_VOUCHER:
            return decision
        return None

    def apply(self, voucher_id, lines):
        """
        The lines KGeCom effectively holds for one voucher once decisions apply.

        ``lines`` are source rows carrying ``VoucherDetailId``, ``DebitAmount``
        and ``CreditAmount`` in source order; the result keeps that order, so a
        line's position stays its rank among the lines that remain. Rows are
        copied, never mutated.
        """
        decision = self.by_voucher.get(int(voucher_id))
        if decision is None:
            return list(lines)

        by_detail = {int(line['VoucherDetailId']): line for line in lines}
        for touched in decision.get('lines', []):
            self._check_unchanged(decision, by_detail, touched)

        if decision['action'] == EXCLUDE_VOUCHER:
            # A line added in KGeCom after the decision would vanish with the
            # rest of the voucher without anyone having looked at it.
            expected = {int(t['detail_id']) for t in decision['lines']}
            if set(by_detail) != expected:
                raise StaleDecision(
                    f"voucher {decision.get('voucher_no') or voucher_id}: KGeCom now has "
                    f"lines {sorted(set(by_detail) - expected)} the decision never saw")
            return []
        if decision['action'] != EDIT_LINES:
            raise DecisionError(f"unknown action {decision['action']!r} on voucher {voucher_id}")

        edits = {int(t['detail_id']): t for t in decision['lines']}
        before = self._imbalance(lines)
        result = []
        for line in lines:
            edit = edits.get(int(line['VoucherDetailId']))
            if edit is None:
                result.append(line)
            elif edit['op'] == REDUCE:
                result.append(self._reduced(line, edit, decision))
            elif edit['op'] != REMOVE:
                raise DecisionError(f"unknown op {edit['op']!r} on voucher {voucher_id}")
        after = self._imbalance(result)
        if before != after:
            raise DecisionError(
                f"decision on voucher {decision.get('voucher_no') or voucher_id} would move "
                f"its balance from {before} to {after}")
        return result

    @staticmethod
    def _check_unchanged(decision, by_detail, touched):
        detail_id = int(touched['detail_id'])
        line = by_detail.get(detail_id)
        label = decision.get('voucher_no') or decision['voucher_id']
        if line is None:
            raise StaleDecision(
                f'voucher {label}: line {detail_id} the decision touches is no '
                'longer active in KGeCom')
        side = 'DebitAmount' if touched['side'] == 'debit' else 'CreditAmount'
        if dec(line.get(side)) != Decimal(touched['source_amount']):
            raise StaleDecision(
                f"voucher {label}: line {detail_id} is {dec(line.get(side))} in KGeCom, "
                f"the decision was made against {touched['source_amount']}")

    @staticmethod
    def _reduced(line, edit, decision):
        side = 'DebitAmount' if edit['side'] == 'debit' else 'CreditAmount'
        amount = Decimal(edit['amount'])
        remaining = dec(line.get(side)) - amount
        if amount <= ZERO or remaining <= ZERO:
            raise DecisionError(
                f"voucher {decision.get('voucher_no')}: reducing line {edit['detail_id']} "
                f"by {amount} leaves {remaining}; a full reduction must be a removal")
        reduced = dict(line)
        reduced[side] = remaining
        return reduced

    @staticmethod
    def _imbalance(lines):
        return sum((dec(l.get('DebitAmount')) - dec(l.get('CreditAmount')) for l in lines), ZERO)

    # -------------------------------------------------------------- reporting

    def removed_amounts(self, voucher_id):
        """``(debit, credit)`` the decision takes out of one voucher's lines."""
        decision = self.by_voucher.get(int(voucher_id))
        debit = credit = ZERO
        for touched in (decision or {}).get('lines', []):
            amount = Decimal(touched['source_amount'] if decision['action'] == EXCLUDE_VOUCHER
                             or touched['op'] == REMOVE else touched['amount'])
            if touched['side'] == 'debit':
                debit += amount
            else:
                credit += amount
        return debit, credit
