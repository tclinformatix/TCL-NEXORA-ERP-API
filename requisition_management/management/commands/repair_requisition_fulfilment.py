"""
Repair requisition fulfilment linkage and figures.

Material issues and stock transfers raised from a GRN stamp `requisition_line` on each line so
the requisition's issued/transferred axes move at approval. Rows written before that stamping
existed carry `grn_line` and `purchase_order_line` but no `requisition_line`, so their
quantities never reached the requisition and — because the old services accumulated deltas
rather than recomputing — nothing ever healed them.

This command:

  1. stamps `requisition_line` on material-issue / stock-transfer lines where it is NULL and the
     PO provenance (`purchase_order_line.tagged_requisition_line`) resolves it;
  2. recomputes every fulfilment axis on the affected requisition lines and re-rolls the
     requisition header status, via `requisition_management.utils.fulfilment_sync` — the same
     code path the live approval cascade uses, so this is a replay, not a parallel formula;
  3. REPORTS (never writes) the budget consequence of the historical miss. Those issues were
     approved without `requisition_line`, and `MaterialIssueBudgetService._resolve_boq_line`
     reads only that field — so `BOQBudgetingLine.consumption` was never incremented and no
     `BudgetActualLink` was written. Budgets and accounting are deliberately left untouched:
     replaying them from a script risks double-counting, and the decision on how to settle the
     gap belongs to whoever owns the budget.

Read-only by default. Pass --apply to write.

    manage.py repair_requisition_fulfilment --requisition "PMP PNG-REQ-260709-2"
    manage.py repair_requisition_fulfilment --all --apply
"""

from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from requisition_management.models import Requisition, RequisitionLineItem
from requisition_management.utils.fulfilment_sync import (
    _sum_issued_quantity,
    _sum_transferred_quantity,
    recompute_for_lines,
    recompute_requisition_header_status,
)

_ZERO = Decimal('0')


class Command(BaseCommand):
    help = (
        'Backfill requisition_line on material-issue / stock-transfer lines from their PO '
        'provenance and recompute requisition fulfilment. Dry-run unless --apply is given.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--requisition',
            type=str,
            help='Limit to a single requisition, by requisition_no.',
        )
        parser.add_argument(
            '--all',
            action='store_true',
            help='Process every requisition. Required when --requisition is not given.',
        )
        parser.add_argument(
            '--apply',
            action='store_true',
            help='Write the changes. Without this the command only reports what it would do.',
        )

    def handle(self, *args, **options):
        requisition_no = options.get('requisition')
        process_all = options.get('all')
        apply_changes = options.get('apply')

        if not requisition_no and not process_all:
            raise CommandError('Pass --requisition <no> or --all.')

        requisitions = Requisition.objects.all()
        if requisition_no:
            requisitions = requisitions.filter(requisition_no=requisition_no)
            if not requisitions.exists():
                raise CommandError(f'Requisition {requisition_no!r} not found.')

        req_line_pks = list(
            RequisitionLineItem.objects
            .filter(requisition__in=requisitions)
            .values_list('pk', flat=True)
        )
        if not req_line_pks:
            self.stdout.write(self.style.WARNING('No requisition lines in scope.'))
            return

        mode = 'APPLY' if apply_changes else 'DRY-RUN'
        self.stdout.write(self.style.MIGRATE_HEADING(
            f'[{mode}] {len(req_line_pks)} requisition line(s) in scope'
        ))

        if apply_changes:
            with transaction.atomic():
                self._run(req_line_pks, requisitions, apply_changes=True)
        else:
            # Roll back so a dry-run cannot leave anything behind even if a recompute writes.
            with transaction.atomic():
                self._run(req_line_pks, requisitions, apply_changes=False)
                transaction.set_rollback(True)

    # ── Passes ────────────────────────────────────────────────────────────────

    def _run(self, req_line_pks, requisitions, *, apply_changes):
        stamped = self._pass_stamp_links(req_line_pks)
        self._pass_recompute(req_line_pks, requisitions)
        self._pass_report_budget_gap(stamped)

        if not apply_changes:
            self.stdout.write(self.style.WARNING(
                '\nDry-run - nothing was written. Re-run with --apply to commit.'
            ))
        else:
            self.stdout.write(self.style.SUCCESS('\nDone.'))

    def _pass_stamp_links(self, req_line_pks):
        """Stamp requisition_line where it is NULL but the PO provenance resolves it."""
        from inventory_management.material_issue.models import MaterialIssueLineItem
        from inventory_management.stock_transfer.models import StockTransferLineItem

        self.stdout.write('\n-- Pass 1: backfill requisition_line --')
        stamped = {'material_issue': [], 'stock_transfer': []}

        specs = (
            ('material_issue', MaterialIssueLineItem, 'material_issue', 'issue_no'),
            ('stock_transfer', StockTransferLineItem, 'stock_transfer', 'transfer_no'),
        )
        for key, model, doc_attr, doc_no_attr in specs:
            rows = (
                model.objects
                .filter(
                    requisition_line__isnull=True,
                    purchase_order_line__tagged_requisition_line__in=req_line_pks,
                )
                .select_related(doc_attr, 'purchase_order_line__tagged_requisition_line', 'item')
            )
            for line in rows:
                req_line = line.purchase_order_line.tagged_requisition_line
                doc = getattr(line, doc_attr)
                self.stdout.write(
                    f'  {getattr(doc, doc_no_attr)} line {line.line_no} '
                    f'({getattr(line.item, "name", "?")}, qty {line.quantity}) '
                    f'-> requisition line {req_line.line_no} of {req_line.requisition.requisition_no}'
                )
                line.requisition_line = req_line
                line.save(update_fields=['requisition_line'])
                stamped[key].append(line)

        total = len(stamped['material_issue']) + len(stamped['stock_transfer'])
        if not total:
            self.stdout.write('  nothing to stamp - every line already carries its link.')
        else:
            self.stdout.write(self.style.SUCCESS(
                f'  {len(stamped["material_issue"])} material-issue line(s), '
                f'{len(stamped["stock_transfer"])} stock-transfer line(s) stamped.'
            ))
        return stamped

    def _pass_recompute(self, req_line_pks, requisitions):
        """Replay the live recompute over every line in scope and report what moved."""
        self.stdout.write('\n-- Pass 2: recompute fulfilment --')

        before = {
            row['pk']: row for row in
            RequisitionLineItem.objects.filter(pk__in=req_line_pks).values(
                'pk', 'line_no', 'issued_quantity', 'issue_status',
                'transferred_quantity', 'transfer_status',
                'ordered_quantity', 'received_quantity',
                'requisition__requisition_no',
            )
        }

        recompute_for_lines(req_line_pks)
        for requisition_id in requisitions.values_list('pk', flat=True):
            recompute_requisition_header_status(requisition_id)

        changed = 0
        after = RequisitionLineItem.objects.filter(pk__in=req_line_pks).values(
            'pk', 'line_no', 'issued_quantity', 'issue_status',
            'transferred_quantity', 'transfer_status',
            'ordered_quantity', 'received_quantity',
            'requisition__requisition_no',
        )
        for row in after:
            old = before[row['pk']]
            deltas = [
                f'{field} {old[field]} -> {row[field]}'
                for field in (
                    'ordered_quantity', 'received_quantity',
                    'issued_quantity', 'issue_status',
                    'transferred_quantity', 'transfer_status',
                )
                if old[field] != row[field]
            ]
            if deltas:
                changed += 1
                self.stdout.write(
                    f'  {row["requisition__requisition_no"]} line {row["line_no"]}: '
                    + ', '.join(deltas)
                )

        if not changed:
            self.stdout.write('  every line already matched its source documents.')
        else:
            self.stdout.write(self.style.SUCCESS(f'  {changed} line(s) corrected.'))

    def _pass_report_budget_gap(self, stamped):
        """
        Report — never write — the BOQ / planning-budget consumption those historical issues
        should have recorded. See the module docstring for why this is report-only.
        """
        from project_management.planning_and_forecasting.models.budget import BudgetActualLink

        self.stdout.write('\n-- Pass 3: budget gap (report only) --')

        issue_lines = [
            l for l in stamped['material_issue']
            if l.material_issue.status == 'APPROVED' and not l.material_issue.is_reversed
        ]
        if not issue_lines:
            self.stdout.write('  no newly-linked approved issues - no budget gap.')
            return

        from inventory_management.material_issue.utils.material_issue_budget_service import (
            MaterialIssueBudgetService,
        )
        from project_management.planning_and_forecasting.models.budget import BudgetLine

        budget_service = MaterialIssueBudgetService()

        gap_by_boq = {}
        missing_actuals = []
        planning_configured = False
        for line in issue_lines:
            boq_line = budget_service._resolve_boq_line(line)
            if boq_line is None:
                continue
            gap_by_boq[boq_line.pk] = gap_by_boq.get(boq_line.pk, _ZERO) + (line.quantity or _ZERO)

            # A BudgetActualLink is only ever written when a planning BudgetLine maps to this
            # BOQ line — `_upsert_planning_actual` returns early otherwise. Without this check
            # the command reported every issue as "missing a link" on projects that simply do
            # not use the planning module, inventing a gap that never existed.
            planning_line = budget_service._resolve_planning_budget_line(
                boq_line, line.material_issue.project_id, BudgetLine,
            )
            if planning_line is None:
                continue
            planning_configured = True
            if not BudgetActualLink.objects.filter(
                actual_source='material_issue', actual_reference_id=str(line.pk),
            ).exists():
                missing_actuals.append(line)

        if not gap_by_boq:
            self.stdout.write(
                '  newly-linked issues carry no BOQ budget line (general items) - no gap.'
            )
            return

        from project_management.budgeting_and_estimation.models import BOQBudgetingLine
        for boq_pk, qty in gap_by_boq.items():
            boq_line = BOQBudgetingLine.objects.get(pk=boq_pk)
            self.stdout.write(self.style.WARNING(
                f'  BOQ line {boq_pk}: consumption is {boq_line.consumption}, '
                f'under-counted by {qty} (planned {boq_line.planned_quantity})'
            ))
            self.stdout.write(
                '    settle with: POST /boq-budgeting-lines/'
                f'{boq_pk}/record-consumption/ {{"quantity": {qty}, "note": "..."}}'
            )

        if not planning_configured:
            self.stdout.write(
                '  planning layer not configured for these projects '
                '(no BudgetLine maps to the BOQ line) - no actual link expected.'
            )
        else:
            for line in missing_actuals:
                self.stdout.write(self.style.WARNING(
                    f'  BudgetActualLink missing for material-issue line {line.pk} '
                    f'({line.material_issue.issue_no}, value {line.total_cost})'
                ))

        self.stdout.write(
            '  NOT corrected by this command - settle deliberately with the budget owner.'
        )
