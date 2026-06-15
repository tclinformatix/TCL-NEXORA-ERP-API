"""
Reconciliation lifecycle service.
Reconciliation posts nothing itself; bank-only items (charges/interest) create
BankTransactions through the bank transaction engine, which post to the GL.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum, DecimalField
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.core.exceptions import ValidationError

from accounting.models import JournalLine

from accounting.bank_management.models import BankAccount, BankTransaction
from accounting.bank_management.utils.bank_account_service import BankAccountService, BALANCE_STATUSES
from accounting.bank_management.utils.bank_transaction_service import BankTransactionService

from accounting.bank_reconciliation.models import (
    BankStatement, BankStatementLine, Reconciliation, ReconciliationMatch,
    ReconciledLine, ReconcileSource,
    StatementStatus, LineMatchStatus, ReconciliationStatus, MatchType,
)
from accounting.bank_reconciliation.utils.importers import parse_statement
from accounting.bank_reconciliation.utils.matching_engine import MatchingEngine


class ReconciliationService:

    def __init__(self):
        self._account_service = BankAccountService()
        self._txn_service = BankTransactionService()
        self._engine = MatchingEngine()

    @transaction.atomic
    def import_statement(self, payload, file_obj, employee=None) -> BankStatement:
        bank_account = BankAccount.objects.get(pk=payload['bank_account'])
        company = bank_account.company or bank_account.bank.company
        source_format = payload['source_format']

        rows = parse_statement(file_obj, source_format)
        if not rows:
            raise ValidationError("No statement lines could be parsed from the file.")

        statement = BankStatement.objects.create(
            company=company, bank_account=bank_account,
            statement_date=payload.get('statement_date') or rows[-1]['line_date'],
            period_start=payload.get('period_start') or rows[0]['line_date'],
            period_end=payload.get('period_end') or rows[-1]['line_date'],
            opening_balance=Decimal(str(payload.get('opening_balance', '0'))),
            closing_balance=Decimal(str(payload.get('closing_balance', '0'))),
            source_format=source_format, import_ref=payload.get('import_ref', ''),
            status=StatementStatus.IMPORTED, created_by=employee,
        )
        BankStatementLine.objects.bulk_create([
            BankStatementLine(
                statement=statement, line_date=r['line_date'], value_date=r['value_date'],
                description=r['description'], bank_ref=r['bank_ref'], amount=r['amount'],
            ) for r in rows
        ])
        return statement

    @transaction.atomic
    def auto_match(self, statement: BankStatement):
        result = self._engine.auto_match(statement)
        recon = self._get_or_create_reconciliation(statement)
        # record match rows for the auto-matched lines that don't yet have a ReconciliationMatch
        for sline in statement.lines.filter(match_status=LineMatchStatus.MATCHED,
                                            matched_journal_line__isnull=False):
            ReconciliationMatch.objects.get_or_create(
                reconciliation=recon, statement_line=sline,
                journal_line=sline.matched_journal_line,
                defaults={'match_type': MatchType.AUTO, 'amount': sline.amount},
            )
            # Mirror into the shared cleared-lines store so the manual voucher screen
            # reflects statement auto-matches (and vice-versa).
            self._mark_cleared(
                statement.bank_account, sline.matched_journal_line,
                bank_pass_date=sline.value_date or sline.line_date,
                source=ReconcileSource.AUTO, reconciliation=recon, statement_line=sline,
            )
        self._refresh_status(recon)
        return result

    def suggest(self, statement_line_id):
        sline = BankStatementLine.objects.select_related('statement', 'statement__bank_account').get(
            pk=statement_line_id)
        return self._engine.suggest(sline)

    @transaction.atomic
    def manual_match(self, statement_line_id, journal_line_id, employee=None):
        sline = BankStatementLine.objects.select_related('statement').get(pk=statement_line_id)
        gl = JournalLine.objects.get(pk=journal_line_id)
        sline.matched_journal_line = gl
        sline.match_status = LineMatchStatus.MATCHED
        sline.confidence = Decimal("1.0")
        sline.save(update_fields=['matched_journal_line', 'match_status', 'confidence'])
        recon = self._get_or_create_reconciliation(sline.statement)
        ReconciliationMatch.objects.get_or_create(
            reconciliation=recon, statement_line=sline, journal_line=gl,
            defaults={'match_type': MatchType.MANUAL, 'amount': sline.amount})
        self._refresh_status(recon)
        return sline

    def suggest_split(self, statement_line_id, max_terms=4):
        sline = BankStatementLine.objects.select_related('statement', 'statement__bank_account').get(
            pk=statement_line_id)
        return self._engine.suggest_split(sline, max_terms=int(max_terms or 4))

    @transaction.atomic
    def split_match(self, statement_line_id, journal_line_ids, employee=None):
        """Match one statement line to several GL lines (split). The GL signed amounts
        must total the statement line amount. Records a SPLIT ReconciliationMatch per
        GL line and mirrors each into the shared cleared-lines store."""
        sline = BankStatementLine.objects.select_related('statement').get(pk=statement_line_id)
        if not journal_line_ids or len(journal_line_ids) < 2:
            raise ValidationError("A split needs at least two GL lines.")
        gls = list(JournalLine.objects.filter(pk__in=journal_line_ids).select_related('entry'))
        if len(gls) != len(set(journal_line_ids)):
            raise ValidationError("One or more GL lines could not be found.")
        total = sum(((g.debit or Decimal('0')) - (g.credit or Decimal('0')) for g in gls), Decimal('0'))
        if total != sline.amount:
            raise ValidationError(
                f"Split total {total} does not equal the statement line amount {sline.amount}.")

        recon = self._get_or_create_reconciliation(sline.statement)
        sline.matched_journal_line = gls[0]
        sline.match_status = LineMatchStatus.MATCHED
        sline.confidence = Decimal("1.0")
        sline.save(update_fields=['matched_journal_line', 'match_status', 'confidence'])
        for gl in gls:
            ReconciliationMatch.objects.get_or_create(
                reconciliation=recon, statement_line=sline, journal_line=gl,
                defaults={'match_type': MatchType.SPLIT,
                          'amount': (gl.debit or Decimal('0')) - (gl.credit or Decimal('0'))})
            self._mark_cleared(sline.statement.bank_account, gl,
                               bank_pass_date=sline.value_date or sline.line_date,
                               source=ReconcileSource.AUTO, reconciliation=recon, statement_line=sline)
        self._refresh_status(recon)
        return {'matched': len(gls), 'statement_line': str(sline.pk)}

    def suggest_group(self, statement_line_id, max_terms=4):
        sline = BankStatementLine.objects.select_related('statement', 'statement__bank_account').get(
            pk=statement_line_id)
        return self._engine.suggest_group(sline, max_terms=int(max_terms or 4))

    @transaction.atomic
    def group_match(self, statement_line_ids, journal_line_id, employee=None):
        """Match several statement lines to one GL line (reverse split). The statement
        line amounts must total the GL line's signed amount. All statement lines must
        belong to the same statement. Records a SPLIT ReconciliationMatch per statement
        line and clears the single GL line once."""
        if not statement_line_ids or len(statement_line_ids) < 2:
            raise ValidationError("A group needs at least two statement lines.")
        slines = list(BankStatementLine.objects.filter(pk__in=statement_line_ids).select_related('statement'))
        if len(slines) != len(set(statement_line_ids)):
            raise ValidationError("One or more statement lines could not be found.")
        statements = {l.statement_id for l in slines}
        if len(statements) != 1:
            raise ValidationError("All statement lines must belong to the same statement.")
        gl = JournalLine.objects.select_related('entry').get(pk=journal_line_id)
        gl_signed = (gl.debit or Decimal('0')) - (gl.credit or Decimal('0'))
        total = sum((l.amount for l in slines), Decimal('0'))
        if total != gl_signed:
            raise ValidationError(
                f"Statement lines total {total} does not equal the GL line amount {gl_signed}.")

        statement = slines[0].statement
        recon = self._get_or_create_reconciliation(statement)
        earliest = min(l.value_date or l.line_date for l in slines)
        for sline in slines:
            sline.matched_journal_line = gl
            sline.match_status = LineMatchStatus.MATCHED
            sline.confidence = Decimal("1.0")
            sline.save(update_fields=['matched_journal_line', 'match_status', 'confidence'])
            ReconciliationMatch.objects.get_or_create(
                reconciliation=recon, statement_line=sline, journal_line=gl,
                defaults={'match_type': MatchType.SPLIT, 'amount': sline.amount})
        self._mark_cleared(statement.bank_account, gl, bank_pass_date=earliest,
                           source=ReconcileSource.AUTO, reconciliation=recon, statement_line=slines[0])
        self._refresh_status(recon)
        return {'matched': len(slines), 'journal_line': str(gl.pk)}

    @transaction.atomic
    def reopen(self, reconciliation_id, employee=None):
        """Un-close a CLOSED reconciliation so matching/ticking can resume. Works for
        both statement-driven and manual reconciliations. The bank account's
        `last_reconciled_at` history stamp is intentionally left untouched."""
        recon = Reconciliation.objects.select_related('statement').get(pk=reconciliation_id)
        if recon.status != ReconciliationStatus.CLOSED:
            raise ValidationError("Only a closed reconciliation can be re-opened.")
        recon.closed_at = None
        recon.closed_by = None
        if recon.statement_id:
            recon.statement.status = StatementStatus.IN_PROGRESS
            recon.statement.save(update_fields=['status'])
            recon.save(update_fields=['closed_at', 'closed_by'])
            self._refresh_status(recon)
        else:
            recon.save(update_fields=['closed_at', 'closed_by'])
            self._refresh_manual_status(recon)
        return recon

    @transaction.atomic
    def unmatch(self, statement_line_id):
        sline = BankStatementLine.objects.select_related('statement').get(pk=statement_line_id)
        ReconciliationMatch.objects.filter(statement_line=sline).delete()
        # drop the auto-mirrored cleared marks (keep any independent MANUAL ticks)
        ReconciledLine.objects.filter(statement_line=sline, source=ReconcileSource.AUTO).delete()
        sline.matched_journal_line = None
        sline.matched_bank_transaction = None
        sline.match_status = LineMatchStatus.UNMATCHED
        sline.confidence = Decimal("0")
        sline.save(update_fields=['matched_journal_line', 'matched_bank_transaction',
                                  'match_status', 'confidence'])
        return sline

    @transaction.atomic
    def create_adjustment(self, statement_line_id, payload, employee=None):
        """Create + post a BankTransaction for a bank-only item, then match to it."""
        sline = BankStatementLine.objects.select_related('statement', 'statement__bank_account').get(
            pk=statement_line_id)
        bank_account = sline.statement.bank_account
        txn = self._txn_service.create_draft({
            'bank_account': str(bank_account.pk),
            'txn_type': payload['txn_type'],
            'txn_date': payload.get('txn_date') or sline.line_date.isoformat(),
            'amount': abs(sline.amount),
            'counterparty_account': payload.get('counterparty_account'),
            'narration': payload.get('narration', sline.description),
            'reference': sline.bank_ref,
        }, employee)
        self._txn_service.submit(txn, employee)
        self._txn_service.post(txn, employee)

        sline.matched_bank_transaction = BankTransaction.objects.get(pk=txn.pk)
        # Link to the GL line on the bank account from the posted entry
        gl = JournalLine.objects.filter(
            entry=txn.journal_entry, account_id=bank_account.tagged_ledger_account_id).first()
        sline.matched_journal_line = gl
        sline.match_status = LineMatchStatus.MATCHED
        sline.confidence = Decimal("1.0")
        sline.save(update_fields=['matched_bank_transaction', 'matched_journal_line',
                                  'match_status', 'confidence'])
        recon = self._get_or_create_reconciliation(sline.statement)
        ReconciliationMatch.objects.create(
            reconciliation=recon, statement_line=sline, journal_line=gl,
            bank_transaction=sline.matched_bank_transaction, match_type=MatchType.MANUAL,
            amount=sline.amount)
        self._refresh_status(recon)
        return txn

    @transaction.atomic
    def close(self, reconciliation_id, employee=None):
        recon = Reconciliation.objects.select_related('bank_account', 'statement').get(pk=reconciliation_id)
        if recon.status == ReconciliationStatus.CLOSED:
            raise ValidationError("Reconciliation already closed.")
        statement = recon.statement

        if statement is None:
            # Manual (file-less) reconciliation: finalize the ticked cash-book lines.
            cleared = ReconciledLine.objects.filter(reconciliation=recon)
            if not cleared.exists():
                raise ValidationError("Nothing to close — no vouchers have been reconciled yet.")
            agg = cleared.aggregate(
                d=Coalesce(Sum('journal_line__debit'), Decimal('0'), output_field=DecimalField()),
                c=Coalesce(Sum('journal_line__credit'), Decimal('0'), output_field=DecimalField()))
            recon.gl_balance = self._account_service.get_gl_balance(recon.bank_account)
            recon.reconciled_balance = agg['d'] - agg['c']
            recon.statement_balance = Decimal('0')
        else:
            unmatched = statement.lines.exclude(
                match_status__in=[LineMatchStatus.MATCHED, LineMatchStatus.IGNORED]).count()
            if unmatched:
                raise ValidationError(
                    f"{unmatched} statement line(s) still unmatched. Match or ignore them before closing.")
            recon.gl_balance = self._account_service.get_gl_balance(recon.bank_account)
            recon.statement_balance = statement.closing_balance
            recon.reconciled_balance = recon.gl_balance
            statement.status = StatementStatus.RECONCILED
            statement.save(update_fields=['status'])

        recon.status = ReconciliationStatus.CLOSED
        recon.closed_at = timezone.now()
        recon.closed_by = employee
        recon.save(update_fields=['gl_balance', 'statement_balance', 'reconciled_balance',
                                  'status', 'closed_at', 'closed_by'])

        recon.bank_account.last_reconciled_at = timezone.now()
        recon.bank_account.save(update_fields=['last_reconciled_at'])
        return recon

    # ── manual / file-less reconciliation (cash-book "tick & bash") ────────────
    def load_vouchers(self, bank_account_id, from_date=None, to_date=None, pending_only=False):
        """Return the bank-book (GL) lines on the bank's tagged ledger account in a
        date window, each annotated with its cleared status + bank-pass date, plus a
        summary (totals + book opening balance). Needs no imported statement."""
        bank_account = BankAccount.objects.select_related('bank', 'tagged_ledger_account').get(pk=bank_account_id)
        if not bank_account.tagged_ledger_account_id:
            raise ValidationError("This bank account has no tagged ledger (cash) account.")
        company = bank_account.company or bank_account.bank.company

        fd = parse_date(from_date) if isinstance(from_date, str) else from_date
        td = parse_date(to_date) if isinstance(to_date, str) else to_date

        qs = JournalLine.objects.filter(
            entry__status__in=BALANCE_STATUSES,
            entry__company=company,
            account_id=bank_account.tagged_ledger_account_id,
        ).select_related('entry', 'entry__journal', 'account')
        if fd:
            qs = qs.filter(entry__date__gte=fd)
        if td:
            qs = qs.filter(entry__date__lte=td)
        qs = qs.order_by('entry__date', 'entry__doc_no', 'line_no')

        cleared = {
            r.journal_line_id: r for r in ReconciledLine.objects.filter(
                bank_account=bank_account, journal_line__in=qs.values_list('id', flat=True))
        }

        rows, reconciled_count, pending_count = [], 0, 0
        for line in qs:
            rec = cleared.get(line.id)
            if rec and rec.bank_pass_date:
                status, reconciled_count = 'RECONCILED', reconciled_count + 1
            elif rec:
                status, pending_count = 'PENDING', pending_count + 1
            else:
                status = 'NEW'
            if pending_only and status == 'RECONCILED':
                continue
            rows.append({
                'journal_line': str(line.id),
                'entry': str(line.entry_id),
                'voucher_date': line.entry.date.isoformat(),
                'voucher_no': line.entry.doc_no or '',
                'journal_code': getattr(line.entry.journal, 'code', '') or '',
                'account_code': line.account.code,
                'account_name': line.account.name,
                'particular': line.description or line.entry.narration or '',
                'debit': str(line.debit or Decimal('0')),
                'credit': str(line.credit or Decimal('0')),
                'bank_pass_date': rec.bank_pass_date.isoformat() if rec and rec.bank_pass_date else None,
                'status': status,
                'source': rec.source if rec else None,
            })

        total = qs.count()
        open_recon = Reconciliation.objects.filter(
            bank_account=bank_account, statement__isnull=True
        ).exclude(status=ReconciliationStatus.CLOSED).first()
        return {
            'bank_account': str(bank_account.pk),
            'company': str(company.pk),
            'book_opening_balance': str(self._book_opening_balance(bank_account, fd)),
            'summary': {
                'total': total,
                'reconciled': reconciled_count,
                'pending': pending_count,
                'new': total - reconciled_count - pending_count,
            },
            'open_reconciliation': {
                'id': str(open_recon.pk),
                'status': open_recon.status,
                'cleared_count': ReconciledLine.objects.filter(reconciliation=open_recon).count(),
            } if open_recon else None,
            'rows': rows,
        }

    @transaction.atomic
    def reconcile_vouchers(self, bank_account_id, items, employee=None):
        """Mark the given GL lines as cleared with a bank-pass date. `items` is a list
        of {journal_line, bank_pass_date}. Attaches them to an open manual reconciliation."""
        bank_account = BankAccount.objects.select_related('bank').get(pk=bank_account_id)
        if not items:
            raise ValidationError("Select at least one voucher to reconcile.")
        recon = self._get_or_create_manual_reconciliation(bank_account)
        done = 0
        for item in items:
            jl_id = item.get('journal_line')
            if not jl_id:
                continue
            line = JournalLine.objects.select_related('account').get(pk=jl_id)
            if line.account_id != bank_account.tagged_ledger_account_id:
                raise ValidationError("A selected voucher line is not on this bank account's ledger.")
            pass_date = item.get('bank_pass_date')
            pass_date = parse_date(pass_date) if isinstance(pass_date, str) else pass_date
            self._mark_cleared(bank_account, line, bank_pass_date=pass_date or line.entry.date,
                               source=ReconcileSource.MANUAL, reconciliation=recon, employee=employee)
            done += 1
        self._refresh_manual_status(recon)
        return {'reconciled': done, 'reconciliation': str(recon.pk)}

    @transaction.atomic
    def unreconcile_vouchers(self, bank_account_id, journal_line_ids):
        """Clear the cleared mark from the given GL lines (manual un-tick)."""
        if not journal_line_ids:
            raise ValidationError("Select at least one voucher to un-reconcile.")
        qs = ReconciledLine.objects.filter(
            bank_account_id=bank_account_id, journal_line_id__in=journal_line_ids)
        recons = set(qs.exclude(reconciliation__isnull=True).values_list('reconciliation_id', flat=True))
        removed = qs.count()
        qs.delete()
        for rid in recons:
            recon = Reconciliation.objects.filter(pk=rid).first()
            if recon and recon.status != ReconciliationStatus.CLOSED:
                self._refresh_manual_status(recon)
        return {'unreconciled': removed}

    # ── helpers ──────────────────────────────────────────────────────────────
    def _mark_cleared(self, bank_account, journal_line, bank_pass_date, source,
                      reconciliation=None, statement_line=None, employee=None):
        rec, created = ReconciledLine.objects.get_or_create(
            journal_line=journal_line,
            defaults={
                'bank_account': bank_account, 'bank_pass_date': bank_pass_date,
                'source': source, 'reconciliation': reconciliation,
                'statement_line': statement_line, 'reconciled_by': employee,
            },
        )
        if not created:
            rec.bank_pass_date = bank_pass_date
            if reconciliation:
                rec.reconciliation = reconciliation
            if statement_line:
                rec.statement_line = statement_line
            rec.save(update_fields=['bank_pass_date', 'reconciliation', 'statement_line'])
        return rec

    def _book_opening_balance(self, bank_account, from_date):
        """Σ(debit-credit) on the tagged account for POSTED/REVERSED lines dated
        strictly before the window start. With no start date the opening is zero."""
        if not from_date:
            return Decimal('0')
        agg = JournalLine.objects.filter(
            entry__status__in=BALANCE_STATUSES,
            entry__company=bank_account.company,
            account_id=bank_account.tagged_ledger_account_id,
            entry__date__lt=from_date,
        ).aggregate(
            debit=Coalesce(Sum('debit'), Decimal('0'), output_field=DecimalField()),
            credit=Coalesce(Sum('credit'), Decimal('0'), output_field=DecimalField()),
        )
        return agg['debit'] - agg['credit']

    def _get_or_create_manual_reconciliation(self, bank_account):
        recon = Reconciliation.objects.filter(
            bank_account=bank_account, statement__isnull=True
        ).exclude(status=ReconciliationStatus.CLOSED).first()
        if recon:
            return recon
        company = bank_account.company or bank_account.bank.company
        return Reconciliation.objects.create(
            company=company, bank_account=bank_account, statement=None,
            status=ReconciliationStatus.PENDING)

    def _refresh_manual_status(self, recon):
        lines = ReconciledLine.objects.filter(reconciliation=recon)
        count = lines.count()
        bal = lines.aggregate(
            d=Coalesce(Sum('journal_line__debit'), Decimal('0'), output_field=DecimalField()),
            c=Coalesce(Sum('journal_line__credit'), Decimal('0'), output_field=DecimalField()),
        )
        recon.reconciled_balance = bal['d'] - bal['c']
        recon.status = ReconciliationStatus.PARTIALLY_MATCHED if count else ReconciliationStatus.PENDING
        recon.save(update_fields=['reconciled_balance', 'status'])

    def _get_or_create_reconciliation(self, statement):
        recon = Reconciliation.objects.filter(
            statement=statement).exclude(status=ReconciliationStatus.CLOSED).first()
        if recon:
            return recon
        return Reconciliation.objects.create(
            company=statement.company, bank_account=statement.bank_account,
            statement=statement, statement_balance=statement.closing_balance,
            status=ReconciliationStatus.PENDING)

    def _refresh_status(self, recon):
        statement = recon.statement
        total = statement.lines.count()
        matched = statement.lines.filter(match_status=LineMatchStatus.MATCHED).count()
        if total and matched == total:
            recon.status = ReconciliationStatus.MATCHED
        elif matched:
            recon.status = ReconciliationStatus.PARTIALLY_MATCHED
        else:
            recon.status = ReconciliationStatus.PENDING
        recon.save(update_fields=['status'])
