"""
Subledger Valuation Service
===========================
Produces the three figures a reconciliation ties out, each as at a cut-off date:

    ledger_value   Σ signed InventoryStockLedger value up to `as_of`
    balance_value  Σ WarehouseStockBalance.total_value (live cache)
    gl_value       Σ (debit − credit) on registered control accounts, POSTED/REVERSED

Why rebuild from the ledger at all, when a balance table exists? Because
`WarehouseStockBalance` is *mutable current state* — it has no history. Reconciling a
closed period (the actual month-end use case) needs the subledger as it stood on the
last day of that period, and only the append-only ledger can supply that. The balance
is still read, because comparing the two is exactly how cache drift is detected.

`balance_value` is therefore only meaningful when `as_of` is today; for a historical
cut-off it is reported as None rather than a misleading current figure.
"""

from datetime import date as date_cls
from decimal import Decimal

from django.db.models import Case, DecimalField, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce

from inventory_management.gl_reconciliation.utils.constants import BALANCE_STATUSES
from inventory_management.gl_reconciliation.utils.control_account_registry import (
    ControlAccountRegistry,
)
from inventory_management.stock_management.models import (
    InventoryStockLedger, StockStatus, WarehouseStockBalance,
)

_ZERO = Decimal('0')
_DEC = DecimalField(max_digits=18, decimal_places=3)


def signed_value_expression():
    """
    The one place that decides whether a ledger row adds or removes value.

    Direction cannot be read from `quantity_out` alone: a value-only write-down
    (VALUE_ADJUSTMENT_OUT, from a QC price adjustment) carries `quantity_in == 0` and
    `quantity_out == 0` with the whole movement in `total_cost`. So the rule is
    "inbound iff quantity_in > 0, otherwise outbound" — which classifies the
    value-only rows correctly as decreases without special-casing them.

    Every consumer must use this; hand-rolling the sign is how the two sides of a
    reconciliation start disagreeing with each other.
    """
    return Case(
        When(quantity_in__gt=0, then=F('total_cost')),
        default=-F('total_cost'),
        output_field=_DEC,
    )


class SubledgerValuationService:
    """Stateless — instantiate per operation."""

    def __init__(self):
        self._registry = ControlAccountRegistry()

    # ── leg A source: the append-only ledger ───────────────────────────────────

    def ledger_queryset(self, company_id, as_of=None, warehouse_id=None):
        qs = InventoryStockLedger.objects.filter(company__id=company_id)
        if as_of is not None:
            qs = qs.filter(date__lte=as_of)
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        return qs

    def ledger_value(self, company_id, as_of=None, warehouse_id=None):
        return self.ledger_queryset(company_id, as_of, warehouse_id).aggregate(
            v=Coalesce(Sum(signed_value_expression()), Value(_ZERO), output_field=_DEC),
        )['v'] or _ZERO

    def ledger_value_by_bucket(self, company_id, as_of=None, warehouse_id=None):
        """
        Per (item, warehouse, bin, batch, stock_status) — the same key the balance
        table is unique on, so the two can be compared row for row.
        """
        rows = self.ledger_queryset(company_id, as_of, warehouse_id).values(
            'item_id', 'warehouse_id', 'bin_id', 'batch_id', 'stock_status',
        ).annotate(
            value=Coalesce(Sum(signed_value_expression()), Value(_ZERO), output_field=_DEC),
            quantity=Coalesce(
                Sum(F('quantity_in') - F('quantity_out')), Value(_ZERO), output_field=_DEC,
            ),
        )
        return {
            (r['item_id'], r['warehouse_id'], r['bin_id'], r['batch_id'], r['stock_status']): r
            for r in rows
        }

    # ── leg A target / leg B source: the live balance cache ────────────────────

    def balance_queryset(self, company_id, warehouse_id=None):
        qs = WarehouseStockBalance.objects.filter(company__id=company_id)
        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        return qs

    def balance_value(self, company_id, warehouse_id=None):
        return self.balance_queryset(company_id, warehouse_id).aggregate(
            v=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
        )['v'] or _ZERO

    def balance_value_by_bucket(self, company_id, warehouse_id=None):
        rows = self.balance_queryset(company_id, warehouse_id).values(
            'item_id', 'warehouse_id', 'bin_id', 'batch_id', 'stock_status',
        ).annotate(
            value=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
            quantity=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC),
        )
        return {
            (r['item_id'], r['warehouse_id'], r['bin_id'], r['batch_id'], r['stock_status']): r
            for r in rows
        }

    def balance_value_by_status(self, company_id, warehouse_id=None):
        """AVAILABLE / QUARANTINE / REJECTED split — all three are in the GL."""
        rows = self.balance_queryset(company_id, warehouse_id).values('stock_status').annotate(
            value=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
            quantity=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC),
        )
        return {r['stock_status']: r for r in rows}

    # ── leg B target: the general ledger ───────────────────────────────────────

    def gl_line_queryset(self, company_id, as_of=None, account_ids=None):
        from accounting.models import JournalLine

        if account_ids is None:
            account_ids = self._registry.account_ids(company_id)
        qs = JournalLine.objects.filter(
            entry__company__id=company_id,
            entry__status__in=BALANCE_STATUSES,
            account_id__in=account_ids,
        )
        if as_of is not None:
            qs = qs.filter(entry__date__lte=as_of)
        return qs

    def gl_value(self, company_id, as_of=None, account_ids=None):
        agg = self.gl_line_queryset(company_id, as_of, account_ids).aggregate(
            debit=Coalesce(Sum('debit'), Value(_ZERO), output_field=_DEC),
            credit=Coalesce(Sum('credit'), Value(_ZERO), output_field=_DEC),
        )
        return (agg['debit'] or _ZERO) - (agg['credit'] or _ZERO)

    def gl_value_by_account(self, company_id, as_of=None, account_ids=None):
        rows = self.gl_line_queryset(company_id, as_of, account_ids).values(
            'account_id', account_code=F('account__code'), account_name=F('account__name'),
        ).annotate(
            debit=Coalesce(Sum('debit'), Value(_ZERO), output_field=_DEC),
            credit=Coalesce(Sum('credit'), Value(_ZERO), output_field=_DEC),
        ).order_by('account_code')
        out = []
        for r in rows:
            r['value'] = (r['debit'] or _ZERO) - (r['credit'] or _ZERO)
            out.append(r)
        return out

    def gl_value_by_warehouse(self, company_id, as_of=None, account_ids=None):
        """
        Per-warehouse GL split, using the WAREHOUSE `SubsidiaryEntity` tag that every
        inventory journal service already puts on the inventory leg
        (`_get_warehouse_subsidiary`). Lines with no tag are grouped under None — they
        are legitimately un-attributable, and hiding them would make the parts stop
        summing to the whole.
        """
        rows = self.gl_line_queryset(company_id, as_of, account_ids).values(
            'subsidiary_entity_id', 'subsidiary_code', 'subsidiary_name',
        ).annotate(
            debit=Coalesce(Sum('debit'), Value(_ZERO), output_field=_DEC),
            credit=Coalesce(Sum('credit'), Value(_ZERO), output_field=_DEC),
        )
        out = []
        for r in rows:
            r['value'] = (r['debit'] or _ZERO) - (r['credit'] or _ZERO)
            out.append(r)
        return out

    # ── the headline three-way figure set ──────────────────────────────────────

    def three_way(self, company_id, as_of=None, warehouse_id=None):
        """
        The full tie-out. `as_of=None` means "today", which is the only case where the
        live balance is directly comparable — for a historical cut-off `balance_value`
        is None and only ledger↔GL is meaningful.
        """
        is_current = as_of is None or as_of >= date_cls.today()
        account_ids = self._registry.account_ids(company_id)

        ledger = self.ledger_value(company_id, as_of, warehouse_id)
        balance = self.balance_value(company_id, warehouse_id) if is_current else None
        gl = self.gl_value(company_id, as_of, account_ids)

        return {
            'as_of': as_of,
            'is_current': is_current,
            'ledger_value': ledger,
            'balance_value': balance,
            'gl_value': gl,
            # The variance is measured ledger→GL: the ledger is the append-only truth,
            # so a disagreeing balance cache is itself a finding rather than the baseline.
            'gross_variance': ledger - gl,
            'subledger_drift': (ledger - balance) if balance is not None else None,
            'control_account_count': len(account_ids),
        }
