"""
Wave 14, part 1 — where the stock actually stands, and whether it hangs together.

Runs on every invocation of the wave, with or without a count file, because the
position is the thing anyone reading this migration will want to see and because
a balance that has drifted from its own ledger is the one defect a stock
migration can hide indefinitely.

Two questions are answered:

* **Does every bucket still agree with its own ledger rows?** Wave 11 proved it
  did on the day; this re-proves it after two further waves have run.
* **How much of what was received is still shown on hand?** 88% of it, because
  KGeCom recorded 2,607 goods receipts against 48 material issues. That is not a
  migration defect — the old system says exactly the same — but it is the number
  that tells the client they need a stocktake, so it is reported rather than
  buried.
"""
from decimal import Decimal

from django.db.models import Sum

_ZERO = Decimal('0')

#: Per-row cost is quantity x a rate rounded to three decimals, so re-deriving a
#: bucket's value by summing that column can miss by a paisa or two on an item
#: whose weighted average does not divide evenly. One bucket in this data does
#: (Rebar-28mm, 0.020). Anything beyond this is a real disagreement.
ROUNDING_TOLERANCE = Decimal('0.050')


class StockVerification:
    """Reports the stock position and reconciles it against the ledger."""

    def __init__(self, *, run=None, stdout=None):
        self.run = run
        self._stdout = stdout
        self._issues: list[dict] = []
        self.stats: dict = {}

    def log(self, message):
        (self._stdout.write if self._stdout is not None else print)(message)

    # Scoped to the migration's company: a database holding another company's
    # stock (staging's demo company since 2026-12) must not move these figures.
    @staticmethod
    def _company():
        from ..config import DataMigratorConfiguration
        return DataMigratorConfiguration.COMPANY

    def _ledger(self):
        from inventory_management.stock_management.models import InventoryStockLedger
        return InventoryStockLedger.objects.filter(company=self._company())

    def _balances(self):
        from inventory_management.stock_management.models import WarehouseStockBalance
        return WarehouseStockBalance.objects.filter(company=self._company())

    # -------------------------------------------------------------------- run

    def verify(self):
        from inventory_management.stock_management.models import (
            InventoryStockLedger, WarehouseStockBalance)

        position = self._balances().aggregate(
            q=Sum('quantity'), v=Sum('total_value'))
        received = self._ledger().aggregate(
            q=Sum('quantity_in'), v=Sum('total_cost'))
        issued = self._ledger().filter(
            quantity_out__gt=0).aggregate(q=Sum('quantity_out'), v=Sum('total_cost'))
        received_value = (received['v'] or _ZERO) - (issued['v'] or _ZERO)

        buckets = self._balances().count()
        qty_off, value_off, worst = self._reconcile_buckets()

        self.stats = {
            'buckets': buckets,
            'quantity_on_hand': str(position['q'] or _ZERO),
            'value_on_hand': str(position['v'] or _ZERO),
            'received_quantity': str(received['q'] or _ZERO),
            'received_value': str(received_value),
            'issued_quantity': str(issued['q'] or _ZERO),
            'issued_value': str(issued['v'] or _ZERO),
            'buckets_quantity_disagreeing': qty_off,
            'buckets_value_disagreeing': value_off,
        }

        on_hand = position['q'] or _ZERO
        got = received['q'] or _ZERO
        share = (on_hand / got * 100) if got else _ZERO

        self.log('[stock_reconciliation.verify] '
                 f'{buckets} buckets, {position["q"]} units, {position["v"]} on hand')
        self.log(f'[stock_reconciliation.verify]   received {received["q"]}, '
                 f'issued {issued["q"]} — {share:.1f}% of receipts still on hand')

        if qty_off or value_off:
            self.log('[stock_reconciliation.verify]   '
                     f'DISAGREEMENT: {qty_off} buckets on quantity, '
                     f'{value_off} on value')
            for item_id, warehouse_id, diff in worst[:10]:
                self._record('balance disagrees with its own ledger rows',
                             item=item_id, warehouse=warehouse_id, difference=diff)
        else:
            self.log('[stock_reconciliation.verify]   '
                     'every bucket agrees with its own ledger rows')

        # Not a defect, but the number that decides whether a stocktake is needed.
        if got and share > 50:
            self._record(
                'most of what was ever received is still shown on hand — KGeCom '
                'recorded receipts far more diligently than consumption, so the '
                'book value can only be corrected by a physical count',
                severity='warn',
                on_hand=str(on_hand), received=str(got), percent=f'{share:.1f}')

        self.flush_issues()
        return self.stats

    # ------------------------------------------------------------- the checks

    def _reconcile_buckets(self):
        """
        Every bucket rebuilt from its own ledger rows.

        Quantity must match exactly. Value is allowed the rounding tolerance
        above, because a movement's ``total_cost`` is quantity x a three-decimal
        rate and the running value the service maintains is the authority.
        """
        from inventory_management.stock_management.models import (
            InventoryStockLedger, WarehouseStockBalance)

        signed: dict = {}
        for row in self._ledger().values(
                'item_id', 'warehouse_id', 'stock_status', 'movement_type'
        ).annotate(cost=Sum('total_cost'), qin=Sum('quantity_in'),
                   qout=Sum('quantity_out')):
            key = (str(row['item_id']), str(row['warehouse_id']), row['stock_status'])
            bucket = signed.setdefault(key, {'cost': _ZERO, 'quantity': _ZERO})
            if (row['qin'] or _ZERO) > _ZERO:
                bucket['cost'] += row['cost'] or _ZERO
                bucket['quantity'] += row['qin'] or _ZERO
            else:
                bucket['cost'] -= row['cost'] or _ZERO
                bucket['quantity'] -= row['qout'] or _ZERO

        qty_off = value_off = 0
        worst = []
        for balance in self._balances():
            key = (str(balance.item_id), str(balance.warehouse_id),
                   balance.stock_status)
            expected = signed.get(key, {'cost': _ZERO, 'quantity': _ZERO})
            if (balance.quantity or _ZERO) != expected['quantity']:
                qty_off += 1
                worst.append((str(balance.item_id), str(balance.warehouse_id),
                              str((balance.quantity or _ZERO) - expected['quantity'])))
            difference = (balance.total_value or _ZERO) - expected['cost']
            if abs(difference) > ROUNDING_TOLERANCE:
                value_off += 1
                worst.append((str(balance.item_id), str(balance.warehouse_id),
                              str(difference)))
        return qty_off, value_off, worst

    # -------------------------------------------------------------- reporting

    def _record(self, reason, severity='error', **detail):
        self._issues.append({
            'module': 'stock_reconciliation', 'entity': 'verification',
            'old_pk': '-', 'severity': severity, 'reason': reason, 'detail': detail,
        })

    def flush_issues(self):
        if not self._issues or self.run is None:
            self._issues.clear()
            return
        from ..models import MigrationIssue

        MigrationIssue.objects.bulk_create(
            [MigrationIssue(run=self.run, **issue) for issue in self._issues])
        self._issues.clear()
