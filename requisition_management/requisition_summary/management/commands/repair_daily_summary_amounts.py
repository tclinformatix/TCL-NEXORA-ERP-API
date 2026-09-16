"""
Repair daily site requisition line amounts written by two old bugs.

  1. "Add multiple to today" stored the FIRST line's total as the amount of every line in
     the batch, so a ৳1,00,000 table added alongside a ৳4,000 chair was sheeted at ৳4,000.
  2. "Add to today" set the amount but left `due` at its default 0, and the create
     serializer did the opposite (due set, amount 0).

This command recomputes each line from the same rule the API now applies —
amount = staged_quantity × unit_price (line_total when fully staged), due = amount − paid —
and re-rolls the totals of every header it touched, marking those top-sheet summaries as
out of date so the next Generate rewrites them.

Lines already paid more than their corrected amount are REPORTED and left alone: which
figure is right there is a finance decision, not a script's.

Read-only by default. Pass --apply to write.

    manage.py repair_daily_summary_amounts
    manage.py repair_daily_summary_amounts --date 2026-09-16 --apply
"""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from requisition_management.requisition_summary.models import DailyRequisitionSummaryHeader, DailyRequisitionSummaryLineItem
from requisition_management.requisition_summary.serializer.daily_requisition_summary_line_item_serializer import staged_amount
from requisition_management.requisition_summary.tasks.summary_task import bump_analytics_version

_ZERO = Decimal('0')
_TOLERANCE = Decimal('0.01')


class Command(BaseCommand):
    help = 'Recompute daily site requisition line amounts and dues. Dry-run unless --apply is given.'

    def add_arguments(self, parser):
        parser.add_argument('--date', type=str, help='Limit to one sheet date (YYYY-MM-DD).')
        parser.add_argument('--apply', action='store_true', help='Write the corrections.')

    def handle(self, *args, **options):
        lines = DailyRequisitionSummaryLineItem.objects.select_related(
            'requisition_line__requisition_item', 'summary_header__project',
        ).order_by('summary_header__date', 'summary_header_id', 'id')
        if options['date']:
            lines = lines.filter(summary_header__date=options['date'])

        fixes, conflicts, touched_headers = [], [], set()
        for item in lines.iterator(chunk_size=500):
            line = item.requisition_line
            staged = item.staged_quantity if item.staged_quantity is not None else line.requisition_quantity
            amount = staged_amount(line, staged)
            due = amount - (item.paid or _ZERO)
            if abs(amount - (item.amount or _ZERO)) < _TOLERANCE and abs(due - (item.due or _ZERO)) < _TOLERANCE:
                continue
            label = (
                f"#{item.pk} {item.summary_header.date} {item.summary_header.project.project_name} · "
                f"{line.requisition_item.name if line.requisition_item_id else 'line ' + str(line.pk)}"
            )
            if due < _ZERO:
                conflicts.append(f"{label}: paid {item.paid} exceeds corrected amount {amount}")
                continue
            fixes.append((item, staged, amount, due))
            touched_headers.add(item.summary_header_id)
            self.stdout.write(
                f"{label}: amount {item.amount} -> {amount}, due {item.due} -> {due}"
            )

        for message in conflicts:
            self.stdout.write(self.style.WARNING(f"SKIPPED {message}"))

        if not fixes:
            self.stdout.write(self.style.SUCCESS('Nothing to repair.'))
            return
        if not options['apply']:
            self.stdout.write(self.style.NOTICE(
                f"Dry run: {len(fixes)} line(s) across {len(touched_headers)} sheet(s) would change. Re-run with --apply."
            ))
            return

        with transaction.atomic():
            for item, staged, amount, due in fixes:
                item.staged_quantity, item.amount, item.due = staged, amount, due
            DailyRequisitionSummaryLineItem.objects.bulk_update(
                [f[0] for f in fixes], ['staged_quantity', 'amount', 'due'], batch_size=500,
            )
            now = timezone.now()
            for header in DailyRequisitionSummaryHeader.objects.filter(pk__in=touched_headers):
                totals = header.summary_header.aggregate(amount=Sum('amount'), paid=Sum('paid'), due=Sum('due'))
                header.total_requisition_amount = totals['amount'] or _ZERO
                header.alread_paid_amount = totals['paid'] or _ZERO
                header.total_requisition_due_amount = totals['due'] or _ZERO
                header.lines_updated_at = now
                header.save(update_fields=[
                    'total_requisition_amount', 'alread_paid_amount', 'total_requisition_due_amount',
                    'lines_updated_at', 'updated_at',
                ])
        bump_analytics_version()
        self.stdout.write(self.style.SUCCESS(
            f"Repaired {len(fixes)} line(s) across {len(touched_headers)} sheet(s); their summaries are marked out of date."
        ))
