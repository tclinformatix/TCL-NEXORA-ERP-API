"""
Inventory GL Reconciliation Service
===================================
Document lifecycle: create for a period → run the decomposition → route the findings
to real correcting documents → submit → approve → close, with reopen.

Design rule the whole module hangs off: **this service never posts a plug.** There is
no code path here that writes a journal to make two numbers agree. `route_line` raises
a DRAFT Stock Adjustment or hands back a pre-filled JV payload, both of which go
through their own approval. A reconciliation that could balance itself would be a
place to hide a broken posting path, which is the opposite of a control.

Mirrors the lifecycle vocabulary of accounting.bank_reconciliation.ReconciliationService.
"""

import logging
from datetime import date as date_cls
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from inventory_management.gl_reconciliation.models import (
    DIAGNOSTIC_BUCKETS, MATERIALITY, InventoryGLReconciliation,
    InventoryReconciliationAction, InventoryReconciliationLine,
    ReconciliationStatus, RoutedDocumentType, VarianceBucket,
)
from inventory_management.gl_reconciliation.utils.variance_decomposition_service import (
    VarianceDecompositionService,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


class InventoryReconciliationService:
    """Stateless — instantiate per operation."""

    def __init__(self):
        self._decomposition = VarianceDecompositionService()

    # ── preview (no document) ──────────────────────────────────────────────────

    def preview(self, company_id, as_of=None, warehouse_id=None, detailed=True):
        """Run the decomposition without persisting anything."""
        return self._decomposition.decompose(
            company_id, as_of=as_of, warehouse_id=warehouse_id, detailed=detailed,
        )

    # ── create / run ───────────────────────────────────────────────────────────

    @transaction.atomic
    def create_for_period(self, company, period, employee, as_of=None, remarks=None):
        """
        Open a reconciliation for a fiscal period. `as_of` defaults to the period end —
        the month-end cut-off — rather than today, so re-running it next week still
        reports the same position.
        """
        existing = InventoryGLReconciliation.objects.filter(
            company=company, period=period,
        ).exclude(status=ReconciliationStatus.REJECTED).first()
        if existing:
            raise ValidationError(
                f'A reconciliation already exists for this period '
                f'({existing.reconciliation_no}, {existing.get_status_display()}). '
                f'Reopen it instead of creating a second one.'
            )

        recon = InventoryGLReconciliation.objects.create(
            company=company, period=period,
            as_of_date=as_of or period.end_date,
            status=ReconciliationStatus.DRAFT,
            remarks=remarks, created_by=employee,
        )
        self.run(recon, employee=employee)
        return recon

    @transaction.atomic
    def run(self, reconciliation, employee=None):
        """
        (Re)compute the decomposition and replace this reconciliation's lines.

        Lines are rebuilt wholesale rather than merged: they are a snapshot of one
        computation, and a half-refreshed set would report a position that never
        existed. The `actions` recording what was routed survive, because they point at
        real documents and outlive any single run.
        """
        if not reconciliation.is_editable:
            raise ValidationError(
                f'Reconciliation {reconciliation.reconciliation_no} is '
                f'{reconciliation.get_status_display()} and cannot be re-run. '
                f'Reopen it first.'
            )

        result = self._decomposition.decompose(
            reconciliation.company_id, as_of=reconciliation.as_of_date, detailed=True,
        )
        figures = result['figures']

        reconciliation.lines.all().delete()
        line_objs = []
        for bucket in result['buckets']:
            if abs(bucket['amount'] or _ZERO) < MATERIALITY and not bucket.get('is_residual'):
                continue
            line_objs.extend(self._build_lines(reconciliation, bucket))
        InventoryReconciliationLine.objects.bulk_create(line_objs)

        reconciliation.ledger_value = figures['ledger_value']
        reconciliation.balance_value = figures.get('balance_value') or _ZERO
        reconciliation.gl_value = figures['gl_value']
        reconciliation.gross_variance = figures['gross_variance']
        reconciliation.explained_total = figures['explained_total']
        reconciliation.residual_variance = figures['residual_variance']
        reconciliation.subledger_drift = figures.get('subledger_drift') or _ZERO
        reconciliation.last_run_at = timezone.now()
        reconciliation.last_updated_by = employee or reconciliation.last_updated_by
        if reconciliation.status == ReconciliationStatus.DRAFT:
            reconciliation.status = ReconciliationStatus.IN_PROGRESS
        reconciliation.save()

        logger.info(
            'Reconciliation %s run: gross=%s explained=%s residual=%s drift=%s',
            reconciliation.reconciliation_no, reconciliation.gross_variance,
            reconciliation.explained_total, reconciliation.residual_variance,
            reconciliation.subledger_drift,
        )
        return reconciliation

    def _build_lines(self, reconciliation, bucket):
        """
        One summary line per bucket, plus one line per drilled document.

        The summary line carries the bucket's whole amount; the detail lines carry
        their own amounts and are marked so totalling never double-counts them.
        """
        is_diagnostic = bucket['bucket'] in DIAGNOSTIC_BUCKETS
        objs = [InventoryReconciliationLine(
            reconciliation=reconciliation,
            bucket=bucket['bucket'],
            description=bucket['label'],
            amount=bucket['amount'],
            is_explained=not bucket.get('is_residual') and not is_diagnostic,
            detail={
                'is_summary': True,
                'is_diagnostic': is_diagnostic,
                'count': bucket['count'],
                'truncated': bucket.get('truncated', False),
                'note': bucket.get('note', ''),
            },
        )]
        for row in bucket['lines']:
            objs.append(InventoryReconciliationLine(
                reconciliation=reconciliation,
                bucket=bucket['bucket'],
                description=self._describe(bucket['bucket'], row),
                amount=row.get('amount') or _ZERO,
                reference=row.get('voucher_no') or row.get('item_name'),
                document_date=row.get('voucher_date') or row.get('date'),
                account_id=row.get('account_id'),
                warehouse_id=row.get('warehouse_id'),
                item_id=row.get('item_id'),
                # Detail rows roll up into their summary line — never counted twice.
                is_explained=False,
                detail=self._json_safe(dict(row, is_summary=False)),
            ))
        return objs

    @staticmethod
    def _json_safe(payload):
        """
        `detail` is a JSONField, and the decomposition hands back native `date` and
        `Decimal` values — correct for the DRF preview response, unserialisable for
        psycopg. Dates become ISO strings and decimals strings (not floats, which would
        quietly round money at the third decimal place).
        """
        def convert(value):
            if isinstance(value, Decimal):
                return str(value)
            if isinstance(value, date_cls):  # datetime subclasses date, so both land here
                return value.isoformat()
            if isinstance(value, dict):
                return {k: convert(v) for k, v in value.items()}
            if isinstance(value, (list, tuple)):
                return [convert(v) for v in value]
            if value is None or isinstance(value, (str, int, float, bool)):
                return value
            return str(value)

        return {k: convert(v) for k, v in payload.items()}

    @staticmethod
    def _describe(bucket, row):
        if bucket == VarianceBucket.VOUCHER_WITHOUT_STOCK:
            return (f"{row.get('voucher_no') or 'Voucher'} — "
                    f"{row.get('account_code') or ''} {row.get('account_name') or ''} "
                    f"({row.get('system_source') or 'manual'})").strip()
        if bucket in (VarianceBucket.UNPOSTED_VOUCHER, VarianceBucket.PERIOD_CUTOFF):
            return (f"{row.get('movement_type') or 'Movement'} — {row.get('item_name') or ''} "
                    f"@ {row.get('warehouse_name') or ''} "
                    f"(voucher {row.get('voucher_no') or '—'}, {row.get('voucher_status') or '—'})")
        if bucket == VarianceBucket.STOCK_WITHOUT_VOUCHER:
            return (f"{row.get('movement_type') or 'Movement'} — {row.get('item_name') or ''} "
                    f"@ {row.get('warehouse_name') or ''} (no voucher)")
        if bucket == VarianceBucket.ZERO_QTY_RESIDUAL:
            return (f"{row.get('item_name') or 'Item'} @ {row.get('warehouse_name') or ''} "
                    f"— value with zero quantity")
        if bucket == VarianceBucket.NON_AVAILABLE_STATUS:
            return f"{row.get('stock_status')} stock"
        return str(row.get('description') or row.get('stock_status') or 'Reconciling item')

    # ── remediation: route, never plug ─────────────────────────────────────────

    @transaction.atomic
    def route_line(self, reconciliation, line, employee, document_type=None,
                   cost_center=None, warehouse=None, notes=None):
        """
        Raise the correcting document for a reconciling line.

        Stock-side buckets get a DRAFT `StockAdjustment` the user then completes and
        submits for approval; GL-side buckets get a pre-filled JV payload the caller
        opens in the voucher screen. Either way the correction is a normal, approvable
        document — the reconciliation only records that it prompted it.
        """
        if not reconciliation.is_editable:
            raise ValidationError(
                f'Reconciliation {reconciliation.reconciliation_no} is '
                f'{reconciliation.get_status_display()}; reopen it before routing.'
            )
        document_type = document_type or self._default_route(line.bucket)

        if document_type == RoutedDocumentType.STOCK_ADJUSTMENT:
            return self._route_to_stock_adjustment(
                reconciliation, line, employee, cost_center, warehouse, notes,
            )
        if document_type == RoutedDocumentType.EXISTING_VOUCHER:
            return self._route_to_existing_voucher(reconciliation, line, employee, notes)
        return self._route_to_journal(reconciliation, line, employee, notes)

    @staticmethod
    def _default_route(bucket):
        """
        Each cause has exactly one correct fix, and sending a variance to the wrong one
        is how a real problem gets papered over:

          stock-side drift        → Stock Adjustment (the stock is wrong)
          a voucher not yet posted→ post that voucher (nothing new to raise; creating a
                                    correcting JV here would double the entry)
          everything else         → a manual JV (the GL is wrong)
        """
        stock_side = {
            VarianceBucket.LEDGER_VS_BALANCE,
            VarianceBucket.ZERO_QTY_RESIDUAL,
            VarianceBucket.STOCK_WITHOUT_VOUCHER,
        }
        already_has_a_voucher = {
            VarianceBucket.UNPOSTED_VOUCHER,
            VarianceBucket.PERIOD_CUTOFF,
        }
        if bucket in stock_side:
            return RoutedDocumentType.STOCK_ADJUSTMENT
        if bucket in already_has_a_voucher:
            return RoutedDocumentType.EXISTING_VOUCHER
        return RoutedDocumentType.JOURNAL_ENTRY

    def _route_to_stock_adjustment(self, reconciliation, line, employee,
                                   cost_center, warehouse, notes):
        from inventory_management.stock_adjustment.models import StockAdjustment

        warehouse = warehouse or line.warehouse
        if warehouse is None:
            raise ValidationError(
                'A warehouse is required to raise the Stock Adjustment. Pick one, or '
                'route a warehouse-specific detail line rather than the bucket summary.'
            )

        adjustment = StockAdjustment.objects.create(
            company=reconciliation.company,
            warehouse=warehouse,
            cost_center=cost_center,
            adjustment_date=reconciliation.as_of_date,
            reason=(
                f'Inventory GL reconciliation {reconciliation.reconciliation_no} — '
                f'{line.get_bucket_display()}. {notes or line.description}'
            ),
            created_by=employee,
        )
        # Deliberately created with no line items: the quantities that correct the drift
        # are a stock decision the storekeeper makes and an approver signs, not something
        # a reconciliation gets to infer.
        action = InventoryReconciliationAction.objects.create(
            reconciliation=reconciliation, line=line,
            document_type=RoutedDocumentType.STOCK_ADJUSTMENT,
            document_content_type=ContentType.objects.get_for_model(StockAdjustment),
            document_id=str(adjustment.pk),
            document_reference=adjustment.adjustment_no,
            amount=line.amount, notes=notes, created_by=employee,
        )
        return {
            'action': action,
            'document_type': RoutedDocumentType.STOCK_ADJUSTMENT,
            'document_id': str(adjustment.pk),
            'document_reference': adjustment.adjustment_no,
            'next_step': ('Add the correcting lines to the draft adjustment, then submit '
                          'it for approval. The reconciliation clears when it posts.'),
        }

    def _route_to_existing_voucher(self, reconciliation, line, employee, notes):
        """
        The voucher already exists — it just has not been posted. Record the action
        against it and hand the caller its identity so the UI can link straight to the
        voucher screen. Deliberately does NOT post it: posting is the accountant's
        approval step, and a reconciliation that could post vouchers on their behalf
        would be able to close its own gap.
        """
        from accounting.models import JournalEntry

        detail = line.detail or {}
        entry_id = detail.get('entry_id') or detail.get('journal_entry_id')
        entry = JournalEntry.objects.filter(pk=entry_id).first() if entry_id else None

        action = InventoryReconciliationAction.objects.create(
            reconciliation=reconciliation, line=line,
            document_type=RoutedDocumentType.EXISTING_VOUCHER,
            document_content_type=(
                ContentType.objects.get_for_model(JournalEntry) if entry else None),
            document_id=str(entry.pk) if entry else None,
            document_reference=(entry.doc_no if entry else line.reference),
            amount=line.amount, notes=notes, created_by=employee,
        )
        return {
            'action': action,
            'document_type': RoutedDocumentType.EXISTING_VOUCHER,
            'document_id': str(entry.pk) if entry else None,
            'document_reference': (entry.doc_no if entry else line.reference),
            'voucher_status': entry.status if entry else None,
            'next_step': ('This voucher already exists — post it rather than raising a '
                          'correcting entry. The gap closes when it reaches POSTED.'),
        }

    def _route_to_journal(self, reconciliation, line, employee, notes):
        """
        No JV is created here — only the payload for one. Creating a balanced
        correcting entry would mean choosing its contra account automatically, and that
        choice is exactly the judgement a plug button takes away from the accountant.
        """
        action = InventoryReconciliationAction.objects.create(
            reconciliation=reconciliation, line=line,
            document_type=RoutedDocumentType.JOURNAL_ENTRY,
            amount=line.amount, notes=notes, created_by=employee,
        )
        return {
            'action': action,
            'document_type': RoutedDocumentType.JOURNAL_ENTRY,
            'prefill': {
                'company_id': str(reconciliation.company_id),
                'date': str(reconciliation.as_of_date),
                'account_id': str(line.account_id) if line.account_id else None,
                'amount': line.amount,
                'narration': (
                    f'Inventory GL reconciliation {reconciliation.reconciliation_no} — '
                    f'{line.description}'
                ),
                'reference': reconciliation.reconciliation_no,
            },
            'next_step': ('Open a manual voucher with this prefill, choose the contra '
                          'account, and submit it through the normal approval.'),
        }

    @transaction.atomic
    def link_action_document(self, action, document, reference=None):
        """Attach a document raised outside the routing flow to an existing action."""
        action.document_content_type = ContentType.objects.get_for_model(document.__class__)
        action.document_id = str(document.pk)
        action.document_reference = reference or str(document)
        action.save(update_fields=[
            'document_content_type', 'document_id', 'document_reference',
        ])
        return action

    # ── lifecycle ──────────────────────────────────────────────────────────────

    @transaction.atomic
    def submit(self, reconciliation, employee):
        if not reconciliation.is_editable:
            raise ValidationError(
                f'Only a draft, in-progress or reopened reconciliation can be submitted.'
            )
        if reconciliation.last_run_at is None:
            raise ValidationError('Run the reconciliation before submitting it.')
        self._guard_residual(reconciliation)
        reconciliation.status = ReconciliationStatus.PENDING_APPROVAL
        reconciliation.last_updated_by = employee
        reconciliation.save()
        return reconciliation

    @transaction.atomic
    def approve(self, reconciliation, employee):
        if reconciliation.status != ReconciliationStatus.PENDING_APPROVAL:
            raise ValidationError('Only a pending reconciliation can be approved.')
        self._guard_residual(reconciliation)
        now = timezone.now()
        reconciliation.status = ReconciliationStatus.CLOSED
        reconciliation.approved_by = employee
        reconciliation.approved_at = now
        reconciliation.closed_by = employee
        reconciliation.closed_at = now
        reconciliation.last_updated_by = employee
        reconciliation.save()
        logger.info(
            'Reconciliation %s closed by %s with residual %s',
            reconciliation.reconciliation_no, getattr(employee, 'pk', None),
            reconciliation.residual_variance,
        )
        return reconciliation

    @transaction.atomic
    def reject(self, reconciliation, employee, reason):
        if reconciliation.status != ReconciliationStatus.PENDING_APPROVAL:
            raise ValidationError('Only a pending reconciliation can be rejected.')
        if not reason:
            raise ValidationError('A rejection reason is required.')
        reconciliation.status = ReconciliationStatus.REJECTED
        reconciliation.rejected_by = employee
        reconciliation.rejected_at = timezone.now()
        reconciliation.rejection_reason = reason
        reconciliation.last_updated_by = employee
        reconciliation.save()
        return reconciliation

    @transaction.atomic
    def reopen(self, reconciliation, employee, reason):
        if reconciliation.status != ReconciliationStatus.CLOSED:
            raise ValidationError('Only a closed reconciliation can be reopened.')
        if not reason:
            raise ValidationError('A reason is required to reopen a closed reconciliation.')
        reconciliation.status = ReconciliationStatus.REOPENED
        reconciliation.reopened_at = timezone.now()
        reconciliation.reopen_reason = reason
        reconciliation.last_updated_by = employee
        reconciliation.save()
        return reconciliation

    @staticmethod
    def _guard_residual(reconciliation):
        """
        A material residual — or a drifting balance cache — blocks sign-off unless
        someone writes down why. The override is recorded on the document precisely so
        an auditor can read the justification next to the number it excuses.
        """
        residual = abs(reconciliation.residual_variance or _ZERO)
        drift = abs(reconciliation.subledger_drift or _ZERO)
        if (residual < MATERIALITY and drift < MATERIALITY) or reconciliation.override_reason:
            return
        problems = []
        if residual >= MATERIALITY:
            problems.append(f'unexplained residual of {reconciliation.residual_variance}')
        if drift >= MATERIALITY:
            problems.append(f'subledger drift of {reconciliation.subledger_drift}')
        raise ValidationError(
            f'Cannot sign off with {" and ".join(problems)}. Route the findings to '
            f'correcting documents and re-run, or record an override reason explaining '
            f'why the variance is being accepted.'
        )

    # ── signatory-engine hooks (mirrors StockAdjustmentService) ────────────────

    @classmethod
    def post_approval_logic(cls, reconciliation_id):
        recon = InventoryGLReconciliation.objects.filter(pk=reconciliation_id).first()
        if not recon:
            return None
        return cls().approve(recon, recon.last_updated_by or recon.created_by)

    @classmethod
    def post_rejection_logic(cls, reconciliation_id):
        recon = InventoryGLReconciliation.objects.filter(pk=reconciliation_id).first()
        if not recon:
            return None
        return cls().reject(
            recon, recon.last_updated_by or recon.created_by,
            recon.rejection_reason or 'Rejected through the signatory workflow.',
        )

    @classmethod
    def get_main_status(cls, reconciliation_id):
        recon = InventoryGLReconciliation.objects.filter(pk=reconciliation_id).first()
        return recon.status if recon else None
