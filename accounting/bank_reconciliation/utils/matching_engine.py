"""
Reconciliation matching engine
===============================
Matches unmatched BankStatementLines against POSTED GL journal lines on the bank
account's tagged ledger account.

Sign convention:
  statement line  amount > 0  => money into bank  => GL debit on bank account
  GL signed amount = (debit - credit) on the bank account line

Passes:
  1. AUTO  — exact signed amount AND date within `date_tolerance_days`
  2. FUZZY — exact amount, wider date window or description/ref similarity >= threshold
             (returned as ranked suggestions; not auto-applied)
"""

from datetime import timedelta
from decimal import Decimal
from difflib import SequenceMatcher

from accounting.models import JournalLine
from accounting.bank_reconciliation.models import (
    BankStatementLine, LineMatchStatus,
)


def _gl_signed(line):
    return (line.debit or Decimal("0")) - (line.credit or Decimal("0"))


def _similarity(a, b):
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


class MatchingEngine:

    def __init__(self, date_tolerance_days=2, fuzzy_date_window=7, fuzzy_threshold=0.55):
        self.date_tolerance_days = date_tolerance_days
        self.fuzzy_date_window = fuzzy_date_window
        self.fuzzy_threshold = fuzzy_threshold

    def _candidate_gl_lines(self, statement):
        bank_gl_id = statement.bank_account.tagged_ledger_account_id
        already = set(
            BankStatementLine.objects
            .filter(statement__bank_account=statement.bank_account,
                    matched_journal_line__isnull=False)
            .values_list('matched_journal_line_id', flat=True)
        )
        qs = JournalLine.objects.filter(
            entry__status='POSTED',
            entry__company=statement.company,
            account_id=bank_gl_id,
        ).select_related('entry')
        if statement.period_start:
            qs = qs.filter(entry__date__gte=statement.period_start - timedelta(days=self.fuzzy_date_window))
        if statement.period_end:
            qs = qs.filter(entry__date__lte=statement.period_end + timedelta(days=self.fuzzy_date_window))
        return [l for l in qs if l.id not in already]

    def auto_match(self, statement):
        """Apply confident one-to-one matches. Returns counts."""
        gl_lines = self._candidate_gl_lines(statement)
        used = set()
        matched = 0
        for sline in statement.lines.filter(match_status=LineMatchStatus.UNMATCHED):
            target = sline.amount
            best = None
            for gl in gl_lines:
                if gl.id in used:
                    continue
                if _gl_signed(gl) != target:
                    continue
                day_gap = abs((gl.entry.date - sline.line_date).days)
                if day_gap <= self.date_tolerance_days:
                    best = gl
                    break
            if best:
                sline.matched_journal_line = best
                sline.match_status = LineMatchStatus.MATCHED
                sline.confidence = Decimal("1.0")
                sline.save(update_fields=['matched_journal_line', 'match_status', 'confidence'])
                used.add(best.id)
                matched += 1
        return {'matched': matched,
                'unmatched': statement.lines.filter(match_status=LineMatchStatus.UNMATCHED).count()}

    def suggest(self, statement_line):
        """Ranked fuzzy suggestions for one unmatched statement line."""
        statement = statement_line.statement
        gl_lines = self._candidate_gl_lines(statement)
        suggestions = []
        for gl in gl_lines:
            if _gl_signed(gl) != statement_line.amount:
                continue
            day_gap = abs((gl.entry.date - statement_line.line_date).days)
            desc_score = _similarity(statement_line.description, gl.description or "")
            ref_score = _similarity(statement_line.bank_ref, getattr(gl.entry, 'reference', '') or "")
            score = max(desc_score, ref_score)
            if day_gap <= self.fuzzy_date_window or score >= self.fuzzy_threshold:
                confidence = round(max(0.0, 1.0 - day_gap / (self.fuzzy_date_window + 1)) * 0.5 + score * 0.5, 4)
                suggestions.append({
                    'journal_line': str(gl.id),
                    'entry_date': gl.entry.date.isoformat(),
                    'doc_no': gl.entry.doc_no,
                    'description': gl.description,
                    'signed_amount': str(_gl_signed(gl)),
                    'day_gap': day_gap,
                    'confidence': confidence,
                })
        suggestions.sort(key=lambda s: s['confidence'], reverse=True)
        return suggestions
