"""
Reconciliation lifecycle service.
Reconciliation posts nothing itself; bank-only items (charges/interest) create
BankTransactions through the bank transaction engine, which post to the GL.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError

from accounting.models import JournalLine

from accounting.bank_management.models import BankAccount, BankTransaction
from accounting.bank_management.utils.bank_account_service import BankAccountService
from accounting.bank_management.utils.bank_transaction_service import BankTransactionService

from accounting.bank_reconciliation.models import (
    BankStatement, BankStatementLine, Reconciliation, ReconciliationMatch,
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

    @transaction.atomic
    def unmatch(self, statement_line_id):
        sline = BankStatementLine.objects.select_related('statement').get(pk=statement_line_id)
        ReconciliationMatch.objects.filter(statement_line=sline).delete()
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
        unmatched = statement.lines.exclude(
            match_status__in=[LineMatchStatus.MATCHED, LineMatchStatus.IGNORED]).count()
        if unmatched:
            raise ValidationError(
                f"{unmatched} statement line(s) still unmatched. Match or ignore them before closing.")

        recon.gl_balance = self._account_service.get_gl_balance(recon.bank_account)
        recon.statement_balance = statement.closing_balance
        recon.reconciled_balance = recon.gl_balance
        recon.status = ReconciliationStatus.CLOSED
        recon.closed_at = timezone.now()
        recon.closed_by = employee
        recon.save(update_fields=['gl_balance', 'statement_balance', 'reconciled_balance',
                                  'status', 'closed_at', 'closed_by'])

        statement.status = StatementStatus.RECONCILED
        statement.save(update_fields=['status'])
        recon.bank_account.last_reconciled_at = timezone.now()
        recon.bank_account.save(update_fields=['last_reconciled_at'])
        return recon

    # ── helpers ──────────────────────────────────────────────────────────────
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
