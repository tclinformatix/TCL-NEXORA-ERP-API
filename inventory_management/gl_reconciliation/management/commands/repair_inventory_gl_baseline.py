"""
Repair the inventory ↔ GL baseline before any reconciliation is trusted.

Three historical defects left the two sides comparing numbers that never could have
agreed. This command reports them and — only with `--apply` — repairs the one that is
safe to repair automatically.

  1. REPAIRABLE.  Stock Adjustment and Opening Stock vouchers were created SUBMITTED
     and never flipped to POSTED (PostingEngine.post_entry only stamps a doc_no; GRN,
     Material Issue and Stock Transfer each force the flip themselves, those two did
     not). The stock moved, the GL never saw it. Flipping them to POSTED makes the
     voucher say what the approved document always meant.

  2. REPORT ONLY.  Ledger-vs-balance drift, from the `apply_out` value clamp and 3-dp
     quantize dust. NOT auto-fixed: rewriting a balance to match the ledger would move
     value with no document and no approval behind it — the exact thing this feature
     exists to prevent. Route these through a Stock Adjustment.

  3. REPORT ONLY.  Balance rows holding value at zero quantity. Same reasoning.

Usage:
    python manage.py repair_inventory_gl_baseline                     # every company, dry run
    python manage.py repair_inventory_gl_baseline --company <uuid>
    python manage.py repair_inventory_gl_baseline --apply             # perform (1)
"""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from inventory_management.gl_reconciliation.models import MATERIALITY
from inventory_management.gl_reconciliation.utils.constants import UNPOSTED_STATUSES
from inventory_management.gl_reconciliation.utils.subledger_valuation_service import (
    SubledgerValuationService,
)
from snapshot.models import CompanyModelSnapShot

_ZERO = Decimal('0')

# The document types whose vouchers were left SUBMITTED. Deliberately narrow: only
# these two are known to be auto-approved documents with an un-flipped voucher, and a
# broader sweep could post entries that are legitimately still awaiting approval.
_REPAIRABLE_SOURCES = (
    ('stock_adjustment', 'stockadjustment', 'StockAdjustment'),
    ('opening_stock', 'openingstock', 'Opening Stock'),
)


class Command(BaseCommand):
    help = 'Report and repair the inventory/GL baseline defects that predate the reconciliation feature.'

    def add_arguments(self, parser):
        parser.add_argument('--company', dest='company', default=None,
                            help='Company snapshot id. Omit to sweep every company.')
        parser.add_argument('--apply', action='store_true', dest='apply', default=False,
                            help='Perform the repairable fix. Without this the command only reports.')

    def handle(self, *args, **options):
        companies = CompanyModelSnapShot.objects.all()
        if options['company']:
            companies = companies.filter(id=options['company'])
        if not companies.exists():
            self.stderr.write(self.style.ERROR('No matching company.'))
            return

        apply_changes = options['apply']
        if not apply_changes:
            self.stdout.write(self.style.WARNING(
                'DRY RUN - nothing will be written. Re-run with --apply to perform the '
                'voucher repair.\n'))

        for company in companies:
            self.stdout.write(self.style.MIGRATE_HEADING(
                f'\n=== {company.company_name} ({company.pk}) ==='))
            self._report_unposted_vouchers(company, apply_changes)
            self._report_subledger_drift(company)
            self._report_zero_qty_residual(company)

    # ── 1. repairable: vouchers stuck at SUBMITTED ─────────────────────────────

    def _report_unposted_vouchers(self, company, apply_changes):
        from accounting.models import JournalEntry
        from django.contrib.contenttypes.models import ContentType

        self.stdout.write('\n[1] Approved documents whose voucher never reached POSTED')
        total_repaired, total_value = 0, _ZERO

        for app_label, model, label in _REPAIRABLE_SOURCES:
            ct = ContentType.objects.filter(app_label=app_label, model=model).first()
            if ct is None:
                continue
            entries = JournalEntry.objects.filter(
                company=company,
                external_model_content_type=ct,
                status__in=UNPOSTED_STATUSES,
            )
            count = entries.count()
            if not count:
                self.stdout.write(f'    {label}: none')
                continue

            value = sum(
                (line.debit or _ZERO) for e in entries for line in e.lines.all()
            )
            total_value += value
            self.stdout.write(self.style.WARNING(
                f'    {label}: {count} voucher(s), {value} of debit value not in the GL'))
            for e in entries[:10]:
                self.stdout.write(f'        {e.doc_no or e.pk}  {e.date}  [{e.status}]  {e.reference or ""}')
            if count > 10:
                self.stdout.write(f'        ... and {count - 10} more')

            if apply_changes:
                with transaction.atomic():
                    repaired = entries.update(status='POSTED')
                total_repaired += repaired
                self.stdout.write(self.style.SUCCESS(
                    f'        -> {repaired} voucher(s) flipped to POSTED'))

        if apply_changes and total_repaired:
            self.stdout.write(self.style.SUCCESS(
                f'    Repaired {total_repaired} voucher(s), bringing {total_value} into the GL.'))
        elif not apply_changes and total_value:
            self.stdout.write(
                f'    Re-run with --apply to post these and close {total_value} of the gap.')

    # ── 2. report only: ledger vs balance ──────────────────────────────────────

    def _report_subledger_drift(self, company):
        valuation = SubledgerValuationService()
        ledger = valuation.ledger_value_by_bucket(company.pk)
        balance = valuation.balance_value_by_bucket(company.pk)

        self.stdout.write('\n[2] Ledger-vs-balance drift (report only - route to a Stock Adjustment)')
        rows, total = [], _ZERO
        for key in set(ledger) | set(balance):
            l_val = (ledger.get(key) or {}).get('value') or _ZERO
            b_val = (balance.get(key) or {}).get('value') or _ZERO
            diff = l_val - b_val
            if abs(diff) >= MATERIALITY:
                rows.append((key, l_val, b_val, diff))
                total += diff

        if not rows:
            self.stdout.write(self.style.SUCCESS('    Clean - every balance matches its ledger.'))
            return
        self.stdout.write(self.style.WARNING(
            f'    {len(rows)} bucket(s) drifted, net {total}'))
        for key, l_val, b_val, diff in rows[:15]:
            item_id, warehouse_id, _bin, _batch, status = key
            self.stdout.write(
                f'        item={item_id} wh={warehouse_id} {status}: '
                f'ledger={l_val} balance={b_val} diff={diff}')
        if len(rows) > 15:
            self.stdout.write(f'        ... and {len(rows) - 15} more')
        self.stdout.write(
            '    Not auto-repaired: correcting a balance without a document would move '
            'value with nothing approving it.')

    # ── 3. report only: value with no quantity ─────────────────────────────────

    def _report_zero_qty_residual(self, company):
        from inventory_management.stock_management.models import WarehouseStockBalance

        self.stdout.write('\n[3] Value held on zero-quantity balances (report only)')
        qs = WarehouseStockBalance.objects.filter(
            company=company, quantity=0,
        ).exclude(total_value=0).select_related('item', 'warehouse')

        count = qs.count()
        if not count:
            self.stdout.write(self.style.SUCCESS('    Clean - no orphaned value.'))
            return
        total = sum((b.total_value or _ZERO) for b in qs)
        self.stdout.write(self.style.WARNING(f'    {count} row(s), {total} of orphaned value'))
        for b in qs[:15]:
            self.stdout.write(
                f'        {getattr(b.item, "name", b.item_id)} @ '
                f'{getattr(b.warehouse, "name", b.warehouse_id)} [{b.stock_status}]: {b.total_value}')
        if count > 15:
            self.stdout.write(f'        ... and {count - 15} more')
        self.stdout.write('    Write these off through a Stock Adjustment.')
