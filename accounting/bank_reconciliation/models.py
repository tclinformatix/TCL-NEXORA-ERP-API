import uuid
from decimal import Decimal

from django.db import models

from accounting.models import JournalLine, FiscalPeriod
from accounting.bank_management.models import BankAccount, BankTransaction
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class StatementFormat(models.TextChoices):
    CSV = "CSV", "CSV"
    EXCEL = "EXCEL", "Excel"
    MT940 = "MT940", "SWIFT MT940"
    CAMT053 = "CAMT053", "ISO 20022 CAMT.053"
    OFX = "OFX", "OFX"


class StatementStatus(models.TextChoices):
    IMPORTED = "IMPORTED", "Imported"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    RECONCILED = "RECONCILED", "Reconciled"


class LineMatchStatus(models.TextChoices):
    UNMATCHED = "UNMATCHED", "Unmatched"
    MATCHED = "MATCHED", "Matched"
    PARTIAL = "PARTIAL", "Partially Matched"
    EXCEPTION = "EXCEPTION", "Exception"
    IGNORED = "IGNORED", "Ignored"


class ReconciliationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    PARTIALLY_MATCHED = "PARTIALLY_MATCHED", "Partially Matched"
    MATCHED = "MATCHED", "Matched"
    EXCEPTION = "EXCEPTION", "Exception"
    CLOSED = "CLOSED", "Closed"


class MatchType(models.TextChoices):
    AUTO = "AUTO", "Auto"
    FUZZY = "FUZZY", "Fuzzy"
    MANUAL = "MANUAL", "Manual"
    SPLIT = "SPLIT", "Split"


class BankStatement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='bank_statements')
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='statements')

    statement_date = models.DateField(db_index=True)
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    opening_balance = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    closing_balance = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))

    source_format = models.CharField(max_length=10, choices=StatementFormat.choices)
    import_ref = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(max_length=15, choices=StatementStatus.choices, default=StatementStatus.IMPORTED)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-statement_date']
        indexes = [models.Index(fields=['company', 'bank_account', 'statement_date'])]

    def __str__(self):
        return f"Statement {self.bank_account_id} @ {self.statement_date}"


class BankStatementLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    statement = models.ForeignKey(BankStatement, on_delete=models.CASCADE, related_name='lines')

    line_date = models.DateField(db_index=True)
    value_date = models.DateField(null=True, blank=True)
    description = models.TextField(blank=True, default="")
    bank_ref = models.CharField(max_length=120, blank=True, default="")
    # signed: positive = credit to bank (money in), negative = debit (money out)
    amount = models.DecimalField(max_digits=18, decimal_places=3)

    match_status = models.CharField(max_length=12, choices=LineMatchStatus.choices,
                                    default=LineMatchStatus.UNMATCHED, db_index=True)
    matched_journal_line = models.ForeignKey(
        JournalLine, null=True, blank=True, on_delete=models.SET_NULL, related_name='recon_statement_lines')
    matched_bank_transaction = models.ForeignKey(
        BankTransaction, null=True, blank=True, on_delete=models.SET_NULL, related_name='recon_statement_lines')
    confidence = models.DecimalField(max_digits=5, decimal_places=4, default=Decimal("0"))

    class Meta:
        ordering = ['line_date']
        indexes = [models.Index(fields=['statement', 'match_status'])]

    def __str__(self):
        return f"{self.line_date} {self.amount} [{self.match_status}]"


class Reconciliation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='reconciliations')
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='reconciliations')
    period = models.ForeignKey(FiscalPeriod, null=True, blank=True, on_delete=models.PROTECT)
    statement = models.ForeignKey(BankStatement, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name='reconciliations')

    gl_balance = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    statement_balance = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    reconciled_balance = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))

    status = models.CharField(max_length=20, choices=ReconciliationStatus.choices,
                              default=ReconciliationStatus.PENDING)

    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'bank_account', 'status'])]

    def __str__(self):
        return f"Reconciliation {self.bank_account_id} [{self.status}]"


class ReconciliationMatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reconciliation = models.ForeignKey(Reconciliation, on_delete=models.CASCADE, related_name='matches')
    statement_line = models.ForeignKey(BankStatementLine, on_delete=models.CASCADE, related_name='matches')
    journal_line = models.ForeignKey(
        JournalLine, null=True, blank=True, on_delete=models.SET_NULL, related_name='recon_matches')
    bank_transaction = models.ForeignKey(
        BankTransaction, null=True, blank=True, on_delete=models.SET_NULL, related_name='recon_matches')
    match_type = models.CharField(max_length=10, choices=MatchType.choices, default=MatchType.MANUAL)
    amount = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['reconciliation']), models.Index(fields=['statement_line'])]


class ReconcileSource(models.TextChoices):
    MANUAL = "MANUAL", "Manual"
    AUTO = "AUTO", "Auto (statement match)"


class ReconciledLine(models.Model):
    """A single GL bank-book line ticked as cleared/passed the bank — the unit of
    classic 'tick & bash' manual reconciliation. It needs NO imported statement, so
    a user can reconcile straight from the cash book by stamping a bank-pass date.
    Auto-matching also writes a row here (source=AUTO) so the manual voucher screen
    and the statement-matching engine share one source of truth for what's cleared.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bank_account = models.ForeignKey(BankAccount, on_delete=models.CASCADE, related_name='reconciled_lines')
    journal_line = models.OneToOneField(JournalLine, on_delete=models.CASCADE, related_name='bank_reconciliation')
    reconciliation = models.ForeignKey(
        Reconciliation, null=True, blank=True, on_delete=models.SET_NULL, related_name='reconciled_lines')
    statement_line = models.ForeignKey(
        BankStatementLine, null=True, blank=True, on_delete=models.SET_NULL, related_name='reconciled_lines')

    bank_pass_date = models.DateField(null=True, blank=True, db_index=True)
    source = models.CharField(max_length=10, choices=ReconcileSource.choices, default=ReconcileSource.MANUAL)

    reconciled_at = models.DateTimeField(auto_now_add=True)
    reconciled_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        ordering = ['-bank_pass_date']
        indexes = [
            models.Index(fields=['bank_account', 'bank_pass_date']),
            models.Index(fields=['bank_account', 'source']),
        ]

    def __str__(self):
        return f"ReconciledLine {self.journal_line_id} @ {self.bank_pass_date} [{self.source}]"
