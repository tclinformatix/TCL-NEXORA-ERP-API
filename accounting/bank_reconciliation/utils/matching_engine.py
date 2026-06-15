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

    def suggest_split(self, statement_line, max_terms=4, max_combos=5):
        """Subset-sum: find combinations of GL lines whose signed amounts total the
        statement line amount — the one-statement-line ↔ many-GL-lines split case
        (e.g. a single bank deposit batching several receipts). Returns ranked combos.

        Candidates are restricted to the same sign as the target and within the fuzzy
        date window, then a bounded DFS enumerates subsets of size 2..max_terms that
        sum exactly to the target. Smaller, tighter-dated combos rank first.
        """
        target = statement_line.amount
        if target == 0:
            return []
        gl_lines = [g for g in self._candidate_gl_lines(statement_line.statement)
                    if _gl_signed(g) != 0 and (_gl_signed(g) > 0) == (target > 0)]
        # tightest-dated first keeps the search focused and the best combos on top
        gl_lines.sort(key=lambda g: abs((g.entry.date - statement_line.line_date).days))
        gl_lines = gl_lines[:40]  # bound the search space

        combos = []

        def dfs(start, chosen, running):
            if len(combos) >= max_combos:
                return
            if len(chosen) >= 2 and running == target:
                combos.append(list(chosen))
                return
            if len(chosen) >= max_terms or running.copy_abs() > target.copy_abs():
                return
            for i in range(start, len(gl_lines)):
                gl = gl_lines[i]
                chosen.append(gl)
                dfs(i + 1, chosen, running + _gl_signed(gl))
                chosen.pop()

        dfs(0, [], Decimal("0"))

        out = []
        for combo in combos:
            gaps = [abs((g.entry.date - statement_line.line_date).days) for g in combo]
            out.append({
                'total': str(sum((_gl_signed(g) for g in combo), Decimal("0"))),
                'avg_day_gap': round(sum(gaps) / len(gaps), 1),
                'lines': [{
                    'journal_line': str(g.id),
                    'entry_date': g.entry.date.isoformat(),
                    'doc_no': g.entry.doc_no,
                    'description': g.description,
                    'signed_amount': str(_gl_signed(g)),
                } for g in combo],
            })
        out.sort(key=lambda c: (len(c['lines']), c['avg_day_gap']))
        return out

    def suggest_group(self, statement_line, max_terms=4, max_combos=5):
        """Reverse split — several statement lines ↔ one GL line. Given a starting
        unmatched statement line, find subsets of unmatched statement lines (on the
        same statement, same sign, including the starting one) whose amounts total a
        single candidate GL line's signed amount (e.g. the bank posted one ledger
        payment as several statement entries). Returns ranked {journal_line, lines}.
        """
        from collections import defaultdict

        target_sign = statement_line.amount
        if target_sign == 0:
            return []
        statement = statement_line.statement
        gl_by_amount = defaultdict(list)
        for g in self._candidate_gl_lines(statement):
            gl_by_amount[_gl_signed(g)].append(g)
        if not gl_by_amount:
            return []

        # unmatched sibling statement lines with the same sign, starting line first
        siblings = [
            l for l in statement.lines.filter(match_status=LineMatchStatus.UNMATCHED)
            if l.id != statement_line.id and l.amount != 0 and (l.amount > 0) == (target_sign > 0)
        ]
        siblings.sort(key=lambda l: abs((l.line_date - statement_line.line_date).days))
        siblings = siblings[:40]

        max_target = max(amt.copy_abs() for amt in gl_by_amount)  # prune past the biggest GL line
        combos, seen = [], set()

        def dfs(start, chosen, running):
            if len(combos) >= max_combos:
                return
            if len(chosen) >= 2:
                gls = gl_by_amount.get(running)
                if gls:
                    key = tuple(sorted(str(l.id) for l in chosen))
                    if key not in seen:
                        seen.add(key)
                        combos.append((list(chosen), gls[0]))
                        return
            if len(chosen) >= max_terms or running.copy_abs() > max_target:
                return
            for i in range(start, len(siblings)):
                sib = siblings[i]
                chosen.append(sib)
                dfs(i + 1, chosen, running + sib.amount)
                chosen.pop()

        dfs(0, [statement_line], statement_line.amount)

        out = []
        for lines, gl in combos:
            out.append({
                'journal_line': str(gl.id),
                'gl_entry_date': gl.entry.date.isoformat(),
                'gl_doc_no': gl.entry.doc_no,
                'gl_signed_amount': str(_gl_signed(gl)),
                'total': str(sum((l.amount for l in lines), Decimal("0"))),
                'statement_lines': [{
                    'id': str(l.id),
                    'line_date': l.line_date.isoformat(),
                    'description': l.description,
                    'amount': str(l.amount),
                } for l in lines],
            })
        out.sort(key=lambda c: len(c['statement_lines']))
        return out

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
