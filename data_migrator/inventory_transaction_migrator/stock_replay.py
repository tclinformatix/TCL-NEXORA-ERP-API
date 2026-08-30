"""
Wave 11, part 3 — the stock ledger.

The two document migrators write goods receipts and material issues but move no
stock. This does, in **one chronological pass across both**, because the
weighted-average cost an issue is priced at depends on which receipts preceded
it. Running each migrator's postings separately would price every issue against
the whole receipt history rather than the part that had actually happened, and
the ledger's ``running_quantity`` column would be fiction.

Every movement goes through ``StockMovementService`` — the same primitive the
application's own GRN, issue, transfer and adjustment services use — so
``InventoryStockLedger``, ``WarehouseStockBalance`` and the cost layers are
built exactly as a live document would build them. What is *not* done is the
journal posting: wave 6 already migrated all 7 560 vouchers and posting again
would double the book.

**Receipts land in ``AVAILABLE`` as ``PURCHASE_RECEIPT``, not in quarantine.**
Nexora's native receive path books into QUARANTINE for a QC document to release
later. KGeCom has no QC step at all, so routing 480 million of stock into
quarantine would make every migrated item unissuable on day one, and
auto-releasing it would fabricate 2 570 inspections with invented inspectors and
dates. The movement recorded is the one that actually happened.

**Idempotency** is the ledger's own doing: a line that already has an
``InventoryStockLedger`` row pointing at it is skipped. The ledger is
append-only, so this is the only safe guard — re-running without it would double
every balance.
"""
from decimal import Decimal

from django.db import transaction

from ..base.quantities import ZERO as _ZERO

#: Movement types. Receipts are ordinary purchase receipts; issues are
#: consumption against a requisition.
RECEIPT = 'PURCHASE_RECEIPT'
ISSUE = 'MATERIAL_ISSUE_OUT'
AVAILABLE = 'AVAILABLE'


class StockReplay:
    """Replays every migrated receipt and issue into the stock ledger, in order."""

    def __init__(self, config, *, run=None, dry_run=False, stdout=None,
                 batch_size=500, planned=None):
        self.config = config
        self.run = run
        self.dry_run = dry_run
        self.batch_size = batch_size
        #: (date, kind, item, warehouse, quantity) tuples the document migrators
        #: collected. A dry run writes no documents, so reading the database
        #: would report zero movements and say nothing about the wave's main
        #: risk. These are what it simulates instead.
        self.planned = planned or []
        self._stdout = stdout
        self._issues: list[dict] = []
        self.stats = {
            'receipts_posted': 0, 'receipts_skipped': 0,
            'issues_posted': 0, 'issues_short': 0, 'issues_skipped': 0,
            'already_posted': 0, 'failed': 0,
        }

    def log(self, message):
        if self._stdout is not None:
            self._stdout.write(message)
        else:
            print(message)

    # ------------------------------------------------------------------ events

    def _events(self):
        """
        Every posting event from both document types, in the order they happened.

        Receipts sort before issues on the same date: KGeCom records only a date,
        not a time, and goods have to be in the store before they can leave it.
        Within a date the source primary key breaks ties, so the sequence is
        identical on every run.
        """
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem)
        from inventory_management.material_issue.models import MaterialIssueLineItem

        events = []

        receipt_lines = (
            GoodsReceiptNoteLineItem.objects
            .filter(accepted_quantity__gt=0)
            .select_related('grn', 'grn__warehouse', 'grn__received_by',
                            'po_line_item__item', 'item')
            .order_by('grn__receive_date', 'grn__grn_no', 'line_no')
        )
        for line in receipt_lines:
            events.append((
                line.grn.receive_date, 0, str(line.grn.grn_no), line.line_no,
                'IN', line,
            ))

        issue_lines = (
            MaterialIssueLineItem.objects
            .filter(quantity__gt=0)
            .select_related('material_issue', 'material_issue__warehouse',
                            'material_issue__issued_by', 'item')
            .order_by('material_issue__issue_date', 'material_issue__issue_no',
                      'line_no')
        )
        for line in issue_lines:
            events.append((
                line.material_issue.issue_date, 1,
                str(line.material_issue.issue_no), line.line_no, 'OUT', line,
            ))

        events.sort(key=lambda e: (e[0], e[1], e[2], e[3]))
        return events

    def _already_posted(self):
        """Line ids that already carry a ledger row, in two queries."""
        from inventory_management.stock_management.models import InventoryStockLedger

        grn_lines = set(
            InventoryStockLedger.objects.filter(grn_line__isnull=False)
            .values_list('grn_line_id', flat=True))
        issue_lines = set(
            InventoryStockLedger.objects.filter(material_issue_line__isnull=False)
            .values_list('material_issue_line_id', flat=True))
        return grn_lines, issue_lines

    # ------------------------------------------------------------------- run

    def replay(self):
        from inventory_management.stock_management.utils.stock_movement_service import (
            StockMovementService)

        if self.dry_run:
            return self.simulate()

        events = self._events()
        self.log(f"[inventory_transactions.stock_ledger] "
                 f"{'DRY RUN' if self.dry_run else 'LIVE'}: {len(events)} movement(s) "
                 f"to consider")

        posted_grn, posted_issue = self._already_posted()
        short = self._project_shortfalls(events)
        movement = StockMovementService()
        company = self.config.COMPANY

        for index, (date, _order, _doc, _no, kind, line) in enumerate(events, 1):
            try:
                if kind == 'IN':
                    if line.pk in posted_grn:
                        self.stats['already_posted'] += 1
                        continue
                    self._post_receipt(movement, company, line, date)
                else:
                    if line.pk in posted_issue:
                        self.stats['already_posted'] += 1
                        continue
                    if line.pk in short:
                        self._note_short(line, date, short[line.pk])
                        continue
                    self._post_issue(movement, company, line, date)
            except Exception as exc:               # noqa: BLE001 - recorded, not swallowed
                self.stats['failed'] += 1
                self._record(
                    'grn_line_items' if kind == 'IN' else 'issue_line_items',
                    line.pk, 'error',
                    f"{type(exc).__name__}: {str(exc)[:300]}")
            if index % self.batch_size == 0:
                self.log(f"[inventory_transactions.stock_ledger]   "
                         f"{index}/{len(events)} ... {self._summary()}")

        self.flush_issues()
        self.log(f"[inventory_transactions.stock_ledger] done: {self._summary()}")
        return self.stats

    def simulate(self):
        """
        Project the ledger a live run would build, without writing anything.

        Runs the same chronological ordering and the same running-balance
        arithmetic ``apply_out`` enforces, so a dry run reports the real
        movement counts **and names the issue lines that would be refused for
        want of stock** — which is the one thing about this wave worth knowing
        before committing to it.
        """
        from collections import defaultdict

        events = sorted(
            self.planned,
            key=lambda e: (e[0], 0 if e[1] == 'IN' else 1,
                           str(getattr(e[2], 'pk', e[2]))),
        )
        self.log(f"[inventory_transactions.stock_ledger] DRY RUN: "
                 f"{len(events)} movement(s) to consider")

        balance = defaultdict(lambda: _ZERO)
        for date, kind, item, warehouse, quantity in events:
            if item is None or warehouse is None or quantity <= _ZERO:
                key = 'receipts_skipped' if kind == 'IN' else 'issues_skipped'
                self.stats[key] += 1
                continue
            bucket = (str(getattr(item, 'pk', item)),
                      str(getattr(warehouse, 'pk', warehouse)))
            if kind == 'IN':
                balance[bucket] += quantity
                self.stats['receipts_posted'] += 1
                continue
            if balance[bucket] < quantity:
                # A refused withdrawal takes nothing: apply_out raises before it
                # touches the balance. Deducting anyway made the simulation
                # pessimistic — it predicted 3 shortfalls where the live run had
                # 2, because the phantom deduction starved a later line that in
                # reality had stock.
                self.stats['issues_short'] += 1
                self.log(f"[inventory_transactions.stock_ledger]   would be short: "
                         f"{date} item={getattr(item, 'name', bucket[0])} "
                         f"need={quantity} have={balance[bucket]}")
                continue
            self.stats['issues_posted'] += 1
            balance[bucket] -= quantity

        self.log(f"[inventory_transactions.stock_ledger] done: {self._summary()}")
        return self.stats

    def _project_shortfalls(self, events):
        """
        Issue lines whose stock was not there **on the day**, decided from the
        chronological sequence rather than from today's balance.

        This has to be settled before anything is posted. The first version
        asked ``apply_out`` and treated its refusal as the answer — which made
        the outcome depend on what was already in the database: on a re-run
        every movement exists, so the balance reflects the *whole* history
        including receipts dated after the issue, and two withdrawals that the
        chronological pass had correctly refused sailed through and were posted
        against stock that had not yet arrived. Same command, different books.

        Projecting first makes the answer a property of the source data alone,
        so it is identical on every run and on a dry run.
        """
        from collections import defaultdict

        balance = defaultdict(lambda: _ZERO)
        short = {}
        for date, _order, _doc, _no, kind, line in events:
            if kind == 'IN':
                item = line.po_line_item.item if line.po_line_item_id else line.item
                quantity = line.accepted_quantity or _ZERO
                if item is None or quantity <= _ZERO:
                    continue
                balance[(str(item.pk), str(line.grn.warehouse_id))] += quantity
                continue
            quantity = line.quantity or _ZERO
            if line.item_id is None or quantity <= _ZERO:
                continue
            bucket = (str(line.item_id), str(line.material_issue.warehouse_id))
            if balance[bucket] < quantity:
                # A refused withdrawal takes nothing — apply_out raises before
                # it touches the balance — so the projection must not deduct.
                short[line.pk] = balance[bucket]
                continue
            balance[bucket] -= quantity
        return short

    def _note_short(self, line, date, available):
        """
        Record an issue the ledger cannot carry, without failing the wave.

        KGeCom does not check stock on hand at issue time; Nexora does, and
        ``apply_out`` refuses to drive a bucket negative. The document is
        already migrated and stays — only the movement is withheld, and wave
        14's reconciliation against the real RM Stock Report is what finally
        settles the balances.
        """
        self.stats['issues_short'] += 1
        self._record('issue_line_items', line.pk, 'warn',
                     'insufficient stock on hand at the issue date; the issue is '
                     'migrated but books no stock movement',
                     detail={'item': str(line.item_id),
                             'quantity': str(line.quantity),
                             'available': str(available),
                             'issue_no': line.material_issue.issue_no,
                             'issue_date': str(date)})

    def _post_receipt(self, movement, company, line, date):
        item = line.po_line_item.item if line.po_line_item_id else line.item
        quantity = line.accepted_quantity or _ZERO
        if item is None or quantity <= _ZERO:
            self.stats['receipts_skipped'] += 1
            return
        if self.dry_run:
            self.stats['receipts_posted'] += 1
            return
        grn = line.grn
        with transaction.atomic():
            movement.apply_in(
                company=company, item=item, warehouse=grn.warehouse,
                movement_type=RECEIPT, stock_status=AVAILABLE,
                date=date, quantity=quantity,
                unit_cost=self._landed_unit_cost(line),
                source_links={'grn': grn, 'grn_line': line},
                employee=grn.received_by,
            )
        self.stats['receipts_posted'] += 1

    @staticmethod
    def _landed_unit_cost(line):
        """
        Unit cost including this line's share of the receipt's transport charge.

        ``landed_cost_allocation_method`` is BY_VALUE and the GRN migrator has
        already allocated ``transport_cost`` / ``load_unload_cost`` down to each
        line, so the landed cost is just those spread over the quantity. Only 84
        of 2 607 receipts carry any charge at all.
        """
        quantity = line.accepted_quantity or _ZERO
        if quantity <= _ZERO:
            return line.received_unit_cost or _ZERO
        extra = (line.transport_cost or _ZERO) + (line.load_unload_cost or _ZERO)
        base = line.received_unit_cost or _ZERO
        if extra <= _ZERO:
            return base
        return base + (extra / quantity)

    def _post_issue(self, movement, company, line, date):
        from django.core.exceptions import ValidationError

        issue = line.material_issue
        quantity = line.quantity or _ZERO
        if line.item_id is None or quantity <= _ZERO:
            self.stats['issues_skipped'] += 1
            return
        if self.dry_run:
            self.stats['issues_posted'] += 1
            return
        try:
            with transaction.atomic():
                movement.apply_out(
                    company=company, item=line.item, warehouse=issue.warehouse,
                    movement_type=ISSUE, stock_status=AVAILABLE,
                    date=date, quantity=quantity,
                    source_links={'material_issue': issue,
                                  'material_issue_line': line},
                    employee=issue.issued_by,
                )
        except ValidationError as exc:
            # KGeCom does not check stock on hand at issue time; Nexora does, and
            # apply_out refuses to drive a bucket negative. Three of the 91
            # postable issue lines consume more than the receipts before them
            # supplied. The document is already migrated and stays — only the
            # movement is withheld, and wave 14's reconciliation against the
            # real RM Stock Report is what finally settles the balances anyway.
            self.stats['issues_short'] += 1
            self._record('issue_line_items', line.pk, 'warn',
                         'insufficient stock on hand at the issue date; the issue '
                         'is migrated but books no stock movement',
                         detail={'item': str(line.item_id),
                                 'quantity': str(quantity),
                                 'issue_no': issue.issue_no,
                                 'issue_date': str(date),
                                 'reason': str(exc)[:200]})
            return
        self.stats['issues_posted'] += 1

    # ------------------------------------------------------------- reporting

    def _record(self, entity, old_pk, severity, reason, detail=None):
        self._issues.append({
            'module': 'inventory_transactions', 'entity': entity,
            'old_pk': str(old_pk), 'severity': severity,
            'reason': reason, 'detail': detail or {},
        })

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
        return (f"receipts={s['receipts_posted']} issues={s['issues_posted']} "
                f"short={s['issues_short']} already={s['already_posted']} "
                f"failed={s['failed']}")
