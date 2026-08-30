"""
Wave 14, part 2 — turning a stocktake into a posted variance adjustment.

KGeCom holds no physical count: there is no stocktake table in the 357-table
schema, and its RM Stock Report is computed from the same receipts and issues
wave 11 migrated (`17_WAVE14_STOCK_RECONCILIATION.md` §1). So there is nothing
to import today. What there *will* be is a count sheet handed over on cutover
day, and writing this then — against a deadline, with the client waiting — is
how mistakes get made. It is built and dry-run-proven now instead.

The chain is Nexora's own, in the order its screen performs it:

    PhysicalCount + lines
      -> snapshot system quantities, compute variance per line
      -> StockAdjustment (reason COUNT_VARIANCE) with one line per variance
      -> StockAdjustmentService: stock write-on/off, GL journal, finalise

Two departures from ``PhysicalCountUtils``, both forced and both narrow:

* That class takes a DRF ``request`` for company, employee and audit context, so
  a migrator cannot call it (foundation gap 5). The sequence is reproduced here
  against the models; no business rule is reimplemented.
* ``StockAdjustmentService.submit_for_approval`` fetches an
  ``ERPSignatoryEngine`` and would raise ``DoesNotExist``, because wave 13 was
  instructed to create none. The adjustment is moved to ``PENDING_APPROVAL``
  here and ``_execute_adjustment_cascade`` — the part that actually posts stock
  and the GL, and which needs no engine — is called directly. Approval
  *routing* is skipped; the *posting* is entirely Nexora's.

Unlike wave 11, this **does** post a journal. A count variance is a new economic
event discovered at cutover; it exists in no KGeCom voucher, so wave 6 does not
already carry it.
"""
import csv
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from ..base.quantities import dec

_ZERO = Decimal('0')

REQUIRED_COLUMNS = ('warehouse_code', 'item_code', 'counted_quantity')

#: Optional. A count variance is a gain or a loss, and where it lands is a
#: finance decision, not a property of the shelf it was found on. TCL Central
#: Store issues to Shadhinata Tower 2, HSIA Terminal 3, AWT Tower and Kendua
#: Netrokona — a central store has no single project, so nothing can be derived
#: from the documents. Whoever runs the stocktake names the cost centre; blank
#: falls back to the warehouse's own.
COST_CENTRE_COLUMN = 'cost_center'


class CountFileError(Exception):
    """The count file cannot be read as a stocktake."""


class PhysicalCountImporter:
    """
    Reads a stocktake and posts its variances.

    An item present in a warehouse's balances but **absent from the file is left
    untouched**. A partial count is not evidence that everything uncounted has
    gone, and silently writing off the remainder of a store because someone
    counted one aisle would be catastrophic and very hard to unpick.
    """

    module = 'stock_reconciliation'
    entity = 'physical_counts'

    def __init__(self, config, *, count_file=None, cutover_date=None, run=None,
                 dry_run=False, stdout=None, resolver=None):
        self.config = config
        self.count_file = count_file
        self.cutover_date = cutover_date
        self.run = run
        self.dry_run = dry_run
        self._stdout = stdout
        self.resolver = resolver
        self._issues: list[dict] = []
        self.stats = {
            'count_rows': 0, 'counts_created': 0, 'adjustments_created': 0,
            'lines_written_on': 0, 'lines_written_off': 0,
            'lines_unchanged': 0, 'skipped': 0, 'failed': 0,
        }

    def log(self, message):
        (self._stdout.write if self._stdout is not None else print)(message)

    # -------------------------------------------------------------------- run

    def apply(self):
        if not self.count_file:
            self.log('[stock_reconciliation.count] no --count-file given: '
                     'nothing to adjust. KGeCom holds no physical count, so this '
                     'is the expected state until the client supplies a stocktake.')
            self.stats['skipped'] = 0
            return self.stats

        if self.cutover_date is None:
            # The count has to be booked on a date: it drives the fiscal period
            # the journal lands in and the date the stock moves. Guessing today
            # would post a cutover adjustment into whatever month the migration
            # happened to be run.
            self.log('[stock_reconciliation.count] a count file was given but no '
                     '--cutover-date. The adjustment needs a date to book '
                     'against, so nothing was read.')
            self.stats['skipped'] = 1
            return self.stats

        rows = self._read(self.count_file)
        self.stats['count_rows'] = len(rows)
        mode = 'DRY RUN' if self.dry_run else 'LIVE'
        self.log(f'[stock_reconciliation.count] {mode}: {len(rows)} counted lines '
                 f'from {self.count_file}')

        by_warehouse: dict = {}
        for row in rows:
            by_warehouse.setdefault(row['warehouse_code'], []).append(row)

        for code, lines in sorted(by_warehouse.items()):
            try:
                self._one_warehouse(code, lines)
            except CountFileError as exc:
                self._record(code, str(exc))
                self.stats['skipped'] += len(lines)
            except Exception as exc:                       # noqa: BLE001
                self._record(code, f'{type(exc).__name__}: {exc}', severity='error')
                self.stats['failed'] += len(lines)

        self.flush_issues()
        self.log(f'[stock_reconciliation.count] done: {self._summary()}')
        return self.stats

    # ------------------------------------------------------------- the file

    @staticmethod
    def _read(path):
        try:
            handle = open(path, newline='', encoding='utf-8-sig')
        except OSError as exc:
            raise CountFileError(f'cannot open the count file: {exc}') from exc

        with handle:
            reader = csv.DictReader(handle)
            missing = [c for c in REQUIRED_COLUMNS
                       if c not in (reader.fieldnames or [])]
            if missing:
                raise CountFileError(
                    f"count file is missing required column(s): {', '.join(missing)}. "
                    f"Expected at least {', '.join(REQUIRED_COLUMNS)}.")
            rows = []
            for number, raw in enumerate(reader, start=2):
                warehouse = (raw.get('warehouse_code') or '').strip()
                item = (raw.get('item_code') or '').strip()
                if not warehouse or not item:
                    continue
                try:
                    quantity = dec(raw.get('counted_quantity') or 0)
                except (InvalidOperation, ValueError) as exc:
                    raise CountFileError(
                        f'line {number}: counted_quantity '
                        f'{raw.get("counted_quantity")!r} is not a number') from exc
                if quantity < _ZERO:
                    raise CountFileError(
                        f'line {number}: counted_quantity is negative. A count '
                        f'sheet records what is on the shelf; it cannot be less '
                        f'than nothing.')
                rows.append({
                    'line': number, 'warehouse_code': warehouse,
                    'item_code': item, 'counted_quantity': quantity,
                    'remarks': (raw.get('remarks') or '').strip(),
                    'cost_center': (raw.get(COST_CENTRE_COLUMN) or '').strip(),
                })
        if not rows:
            raise CountFileError('the count file has no usable lines')
        return rows

    # ---------------------------------------------------------- one warehouse

    def _one_warehouse(self, warehouse_code, lines):
        from django.apps import apps
        from inventory_management.models import Item
        from inventory_management.stock_management.models import (
            StockStatus, WarehouseStockBalance)

        warehouse_model = apps.get_model('warehouse_management', 'Warehouse')
        warehouse = warehouse_model.objects.filter(
            code=warehouse_code).select_related('cost_center').first()
        if warehouse is None:
            raise CountFileError(
                f'no warehouse has code {warehouse_code!r}')

        cost_center = self._cost_centre(warehouse, warehouse_code, lines)

        # Items are keyed by SKU in Nexora — wave 3 carried KGeCom's product
        # code into it, so a count sheet exported from the old system matches.
        items = {
            it.sku: it for it in
            Item.objects.filter(sku__in=[l['item_code'] for l in lines])
            .select_related('sub_category__category')
        }
        balances = {
            b.item_id: b for b in WarehouseStockBalance.objects.filter(
                warehouse=warehouse, stock_status=StockStatus.AVAILABLE)
        }

        resolved = []
        for line in lines:
            item = items.get(line['item_code'])
            if item is None:
                self._record(line['item_code'],
                             'no item has this code', warehouse=warehouse_code,
                             line=line['line'])
                self.stats['skipped'] += 1
                continue
            balance = balances.get(item.pk)
            system = (balance.quantity if balance else _ZERO) or _ZERO
            variance = line['counted_quantity'] - system
            if variance == _ZERO:
                self.stats['lines_unchanged'] += 1
            elif variance > _ZERO:
                self.stats['lines_written_on'] += 1
            else:
                self.stats['lines_written_off'] += 1
            resolved.append({
                'item': item, 'system': system,
                'counted': line['counted_quantity'], 'variance': variance,
                'remarks': line['remarks'],
                'average_cost': (balance.average_unit_cost if balance else _ZERO) or _ZERO,
            })

        if not resolved:
            raise CountFileError('no counted line resolved to a known item')

        variances = [r for r in resolved if r['variance'] != _ZERO]
        self.log(f'[stock_reconciliation.count]   {warehouse.name}: '
                 f'{len(resolved)} counted, {len(variances)} with a variance')

        # A write-on has to be valued. Nexora values it at the bucket's current
        # average cost, and refuses when there is none — an item counted into
        # existence at zero cost would understate the balance sheet silently.
        uncosted = [r['item'].name for r in variances
                    if r['variance'] > _ZERO and r['average_cost'] <= _ZERO]
        if uncosted:
            raise CountFileError(
                'these items have a positive variance but no known cost, so the '
                'write-on cannot be valued: ' + ', '.join(sorted(uncosted)[:8]))

        if not variances:
            self.log('[stock_reconciliation.count]   '
                     'counted quantities match the books exactly — nothing to post')
            return

        if self.dry_run:
            self._preview(warehouse, cost_center, variances)
            return

        self._post(warehouse, cost_center, resolved, variances)

    def _cost_centre(self, warehouse, warehouse_code, lines):
        """
        Where the gain or loss books.

        The count file may name a cost centre per line; every line for one
        warehouse must agree, because a single adjustment carries one. Blank
        falls back to the warehouse's own. If neither is set the adjustment is
        refused rather than posted untagged — an untagged variance is a number
        nobody can attribute to a project, and it would fail Nexora's own
        submit-time check anyway.
        """
        from cost_center.models import CostCenter

        named = {l['cost_center'] for l in lines if l.get('cost_center')}
        if len(named) > 1:
            raise CountFileError(
                f'warehouse {warehouse_code} has lines naming different cost '
                f'centres ({", ".join(sorted(named))}). One adjustment carries '
                f'one cost centre — split the count into a file per cost centre.')

        if named:
            wanted = named.pop()
            centre = CostCenter.objects.filter(
                cost_center_name__iexact=wanted,
                company=self.config.COMPANY).first()
            if centre is None:
                raise CountFileError(
                    f'no cost centre is named {wanted!r}')
            return centre

        if warehouse.cost_center_id:
            return warehouse.cost_center

        raise CountFileError(
            f'warehouse {warehouse.name!r} ({warehouse_code}) has no cost centre '
            f'and the count file names none. A count-variance adjustment posts a '
            f'cost-centre-tagged journal, so add a {COST_CENTRE_COLUMN!r} column '
            f'or link the warehouse.')

    def _preview(self, warehouse, cost_center, variances):
        """
        What the live run would do, itemised.

        A dry run that reports only a count is a dry run that told you nothing
        about the thing you were about to book — the defect wave 11 shipped
        twice. Every variance and its value is printed.
        """
        self.stats['counts_created'] += 1
        self.stats['adjustments_created'] += 1
        net = _ZERO
        for row in sorted(variances, key=lambda r: -abs(r['variance'])):
            value = (abs(row['variance']) * row['average_cost']).quantize(
                Decimal('0.001'))
            direction = 'IN ' if row['variance'] > _ZERO else 'OUT'
            net += value if row['variance'] > _ZERO else -value
            self.log(f'[stock_reconciliation.count]     {direction} '
                     f'{row["item"].sku:<18} system={row["system"]} '
                     f'counted={row["counted"]} variance={row["variance"]} '
                     f'value={value}')
        self.log(f'[stock_reconciliation.count]   net value {net} '
                 f'would post to the GL against each category\'s adjustment account')

    # ------------------------------------------------------------- the write

    @transaction.atomic
    def _post(self, warehouse, cost_center, resolved, variances):
        from inventory_management.stock_adjustment.models import (
            AdjustmentDirection, PhysicalCount, PhysicalCountLineItem,
            StockAdjustment, StockAdjustmentLineItem, StockAdjustmentReason,
            StockAdjustmentStatus)
        from inventory_management.stock_adjustment.utils.stock_adjustment_service import (
            StockAdjustmentService)

        employee = self._employee()
        company = self.config.COMPANY
        count_date = self.cutover_date

        count = PhysicalCount(
            company=company, warehouse=warehouse, count_date=count_date,
            counted_by=employee, created_by=employee, last_updated_by=employee,
            remarks=f'Stocktake imported at cutover from {self.count_file}',
        )
        count.save()

        PhysicalCountLineItem.objects.bulk_create([
            PhysicalCountLineItem(
                physical_count=count, line_no=index, item=row['item'],
                system_quantity=row['system'], counted_quantity=row['counted'],
                variance=row['variance'], remarks=row['remarks'] or None,
            )
            for index, row in enumerate(resolved, start=1)
        ])
        PhysicalCount.objects.filter(pk=count.pk).update(status='COUNTED')

        adjustment = StockAdjustment(
            company=company, warehouse=warehouse,
            cost_center=cost_center, physical_count=count,
            status=StockAdjustmentStatus.DRAFT, adjustment_date=count_date,
            reason_code=StockAdjustmentReason.COUNT_VARIANCE,
            reason=f'Physical count variance at cutover — {count.count_no}',
            created_by=employee, last_updated_by=employee,
        )
        adjustment.save()

        StockAdjustmentLineItem.objects.bulk_create([
            StockAdjustmentLineItem(
                stock_adjustment=adjustment, line_no=index, item=row['item'],
                direction=(AdjustmentDirection.IN if row['variance'] > _ZERO
                           else AdjustmentDirection.OUT),
                quantity=abs(row['variance']),
                # Nexora values a write-on at the bucket's current average and
                # lets the stock service price a write-off from the layers.
                unit_cost=row['average_cost'] if row['variance'] > _ZERO else _ZERO,
                remarks=f'Count {count.count_no}',
                created_by=employee, last_updated_by=employee,
            )
            for index, row in enumerate(
                sorted(variances, key=lambda r: r['item'].sku), start=1)
        ])
        PhysicalCount.objects.filter(pk=count.pk).update(status='ADJUSTED')

        # Straight to PENDING_APPROVAL: submit_for_approval() would look up a
        # signatory engine that wave 13 was told not to create. The cascade below
        # is the part that posts, and it needs no engine.
        StockAdjustment.objects.filter(pk=adjustment.pk).update(
            status=StockAdjustmentStatus.PENDING_APPROVAL)
        adjustment.refresh_from_db()

        service = StockAdjustmentService()
        try:
            service._execute_adjustment_cascade(adjustment, employee)
        except ValidationError as exc:
            raise CountFileError(
                f'Nexora refused the adjustment for {warehouse.name}: {exc}') from exc

        adjustment.refresh_from_db()
        # Counted here, not at creation: _post is atomic, so a refusal from the
        # stock or journal service rolls the PhysicalCount back too. Incrementing
        # when the row was written would report a count that no longer exists.
        self.stats['counts_created'] += 1
        self.stats['adjustments_created'] += 1
        self.log(f'[stock_reconciliation.count]   {adjustment.adjustment_no} '
                 f'posted, net value {adjustment.adjustment_value_base}, '
                 f'journal {getattr(adjustment.journal_entry, "doc_no", None)}')

    def _employee(self):
        if self.resolver is not None:
            return self.resolver.system_employee
        from ..context import system_employee
        return system_employee()

    # -------------------------------------------------------------- reporting

    def _record(self, old_pk, reason, severity='skip', **detail):
        self._issues.append({
            'module': self.module, 'entity': self.entity, 'old_pk': str(old_pk),
            'severity': severity, 'reason': reason, 'detail': detail,
        })
        self.log(f'[stock_reconciliation.count]   SKIP {old_pk}: {reason}')

    def flush_issues(self):
        if not self._issues or self.dry_run or self.run is None:
            self._issues.clear()
            return
        from ..models import MigrationIssue

        MigrationIssue.objects.bulk_create(
            [MigrationIssue(run=self.run, **issue) for issue in self._issues])
        self._issues.clear()

    def _summary(self):
        s = self.stats
        return (f"counts={s['counts_created']} adjustments={s['adjustments_created']} "
                f"on={s['lines_written_on']} off={s['lines_written_off']} "
                f"unchanged={s['lines_unchanged']} skipped={s['skipped']} "
                f"failed={s['failed']}")
