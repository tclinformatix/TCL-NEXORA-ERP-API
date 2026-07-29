"""
Variance Decomposition Service
==============================
Turns "these two numbers differ" into "here is exactly why, document by document".

Two independent comparisons are decomposed:

  leg A  ledger_value − balance_value  → LEDGER_VS_BALANCE, ZERO_QTY_RESIDUAL
  leg B  ledger_value − gl_value       → the GL_VARIANCE_BUCKETS, then RESIDUAL

Leg B buckets are evaluated in a fixed order and each *claims* the ledger rows and
journal lines it accounts for, so a later bucket can never re-count the same value.
That claiming is what makes `explained_total + residual == gross_variance` hold by
construction rather than by luck.

Nothing here writes. Persisting the result is the reconciliation service's job, which
keeps this callable as a cheap read-only preview from a dashboard.
"""

import logging
from decimal import Decimal

from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce

from inventory_management.gl_reconciliation.models import (
    MATERIALITY, VarianceBucket,
)
from inventory_management.gl_reconciliation.utils.constants import (
    BALANCE_STATUSES, UNPOSTED_STATUSES, inventory_source_content_type_ids,
)
from inventory_management.gl_reconciliation.utils.control_account_registry import (
    ControlAccountRegistry,
)
from inventory_management.gl_reconciliation.utils.subledger_valuation_service import (
    SubledgerValuationService, signed_value_expression,
)
from inventory_management.stock_management.models import StockStatus

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_DEC = DecimalField(max_digits=18, decimal_places=3)

# Cap on how many individual documents a bucket lists. Beyond this the bucket still
# reports its full amount but stops enumerating — a reconciliation with 40k orphan
# rows needs the total and a sample, not 40k rows rendered into a browser.
_MAX_LINES_PER_BUCKET = 200


class VarianceDecompositionService:
    """Stateless — instantiate per run."""

    def __init__(self):
        self._valuation = SubledgerValuationService()
        self._registry = ControlAccountRegistry()

    # ── entry point ────────────────────────────────────────────────────────────

    def decompose(self, company_id, as_of=None, warehouse_id=None, detailed=True):
        """
        Returns the full decomposition:

            {
              'figures':  <three_way() output, plus explained/residual>,
              'buckets':  [ {bucket, label, amount, is_diagnostic, count, lines[]}, ... ],
            }

        `detailed=False` skips per-document enumeration — that is the mode the
        dashboards use, where only the headline amounts and the top bucket matter.
        """
        figures = self._valuation.three_way(company_id, as_of, warehouse_id)
        account_ids = self._registry.account_ids(company_id)

        buckets = []
        # Claimed sets keep the leg-B buckets mutually exclusive.
        claimed_ledger_ids = set()
        claimed_line_ids = set()

        buckets.append(self._unposted_voucher(
            company_id, as_of, warehouse_id, claimed_ledger_ids, detailed))
        buckets.append(self._stock_without_voucher(
            company_id, as_of, warehouse_id, claimed_ledger_ids, detailed))
        buckets.append(self._period_cutoff(
            company_id, as_of, warehouse_id, claimed_ledger_ids, detailed))
        buckets.append(self._out_of_registry_account(
            company_id, as_of, claimed_line_ids, detailed))
        buckets.append(self._voucher_without_stock(
            company_id, as_of, account_ids, claimed_line_ids, detailed))

        explained_total = sum(
            (b['amount'] for b in buckets if not b['is_diagnostic']), _ZERO,
        )
        residual = (figures['gross_variance'] or _ZERO) - explained_total

        buckets.append({
            'bucket': VarianceBucket.RESIDUAL,
            'label': VarianceBucket.RESIDUAL.label,
            'amount': residual,
            'is_diagnostic': False,
            'is_residual': True,
            'count': 0,
            'lines': [],
            'note': ('Nothing accounts for this. Investigate before closing the period — '
                     'a non-zero residual means a posting path is broken, not that a '
                     'number needs adjusting.'),
        })

        # Leg A + context, appended after the residual so the leg-B waterfall reads
        # top to bottom without diagnostic rows breaking the running total.
        buckets.append(self._ledger_vs_balance(company_id, as_of, warehouse_id, detailed))
        buckets.append(self._zero_qty_residual(company_id, warehouse_id, detailed))
        buckets.append(self._non_available_status(company_id, warehouse_id))

        figures = dict(figures)
        figures['explained_total'] = explained_total
        figures['residual_variance'] = residual
        figures['is_reconciled'] = (
            abs(residual) < MATERIALITY
            and abs(figures.get('subledger_drift') or _ZERO) < MATERIALITY
        )

        top = max(
            (b for b in buckets if not b.get('is_residual') and abs(b['amount']) >= MATERIALITY),
            key=lambda b: abs(b['amount']), default=None,
        )
        figures['top_bucket'] = (
            {'bucket': top['bucket'], 'label': top['label'], 'amount': top['amount']}
            if top else None
        )

        return {'figures': figures, 'buckets': buckets}

    # ── leg B buckets ──────────────────────────────────────────────────────────

    def _unposted_voucher(self, company_id, as_of, warehouse_id, claimed, detailed):
        """
        Stock moved and a voucher exists, but it never reached POSTED. The ledger
        carries the value; the GL does not. A pure timing difference — until it is not,
        which is why every one of these is listed with its document.
        """
        qs = self._valuation.ledger_queryset(company_id, as_of, warehouse_id).filter(
            journal_entry__isnull=False,
            journal_entry__status__in=UNPOSTED_STATUSES,
        ).exclude(id__in=claimed)
        return self._ledger_bucket(
            VarianceBucket.UNPOSTED_VOUCHER, qs, claimed, detailed,
            note='Approve or post these vouchers and the gap closes on its own.',
        )

    def _stock_without_voucher(self, company_id, as_of, warehouse_id, claimed, detailed):
        """
        Ledger rows carrying value with no journal entry at all.

        Value-neutral movements are excluded: a QC release and an inter-warehouse
        transfer each write an OUT row and a matching IN row at the same cost, so the
        pair nets to zero in the ledger and correctly produces no GL movement. Counting
        their legs individually would invent a variance that does not exist.
        """
        from inventory_management.stock_management.models import StockMovementType

        value_neutral = [
            StockMovementType.QC_RELEASE_OUT, StockMovementType.QC_RELEASE_IN,
            StockMovementType.INTERNAL_TRANSFER_OUT, StockMovementType.INTERNAL_TRANSFER_IN,
            StockMovementType.QC_RECEIPT_QUARANTINE,
        ]
        qs = self._valuation.ledger_queryset(company_id, as_of, warehouse_id).filter(
            journal_entry__isnull=True,
        ).exclude(movement_type__in=value_neutral).exclude(id__in=claimed)
        return self._ledger_bucket(
            VarianceBucket.STOCK_WITHOUT_VOUCHER, qs, claimed, detailed,
            note=('Stock moved without any GL effect. Each of these needs its voucher '
                  'raised — the inventory asset is misstated until then.'),
        )

    def _period_cutoff(self, company_id, as_of, warehouse_id, claimed, detailed):
        """
        The movement is on or before the cut-off but its posted voucher is dated after
        it (or the reverse). Both sides are correct in isolation; they simply land in
        different periods. Only meaningful with an explicit cut-off.
        """
        if as_of is None:
            return self._empty_bucket(VarianceBucket.PERIOD_CUTOFF)

        qs = self._valuation.ledger_queryset(company_id, as_of, warehouse_id).filter(
            journal_entry__isnull=False,
            journal_entry__status__in=BALANCE_STATUSES,
            journal_entry__date__gt=as_of,
        ).exclude(id__in=claimed)
        return self._ledger_bucket(
            VarianceBucket.PERIOD_CUTOFF, qs, claimed, detailed,
            note=('Movement inside the period, voucher dated after it. Correct the '
                  'voucher date or accept it as a genuine cut-off item.'),
        )

    def _out_of_registry_account(self, company_id, as_of, claimed_lines, detailed):
        """
        Inventory-sourced postings sitting on an account that is not in the registry —
        typically the fossil left behind when a category's `inventory_account` was
        re-pointed. The GL total excludes them, so the variance is inflated by exactly
        their net value.
        """
        from accounting.models import JournalLine
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType

        unregistered = self._registry.unregistered_account_ids(company_id)
        if not unregistered:
            return self._empty_bucket(VarianceBucket.OUT_OF_REGISTRY_ACCOUNT)

        # Warehouse-tagged lines are inventory legs by construction; inventory-sourced
        # vouchers cover the few services that do not tag (the supplier Debit Note's
        # inventory credit). The union catches both without pulling in AP or COGS legs.
        source_ct_ids = inventory_source_content_type_ids()
        is_inventory_leg = Q(subsidiary_entity_type=SubsidiaryEntityType.WAREHOUSE)
        if source_ct_ids:
            is_inventory_leg |= Q(entry__external_model_content_type_id__in=source_ct_ids)

        qs = JournalLine.objects.filter(
            is_inventory_leg,
            entry__company__id=company_id,
            entry__status__in=BALANCE_STATUSES,
            account_id__in=unregistered,
        ).exclude(id__in=claimed_lines)
        if as_of is not None:
            qs = qs.filter(entry__date__lte=as_of)

        # Excluded from the GL side, so the variance carries their full net value.
        return self._journal_bucket(
            VarianceBucket.OUT_OF_REGISTRY_ACCOUNT, qs, claimed_lines, detailed, sign=1,
            note=('Inventory value posted to an account the registry does not cover. '
                  'Register the account (Control Accounts tab) to bring it into scope.'),
        )

    def _voucher_without_stock(self, company_id, as_of, account_ids, claimed_lines, detailed):
        """
        Postings to a registered control account from something that is not an
        inventory document — manual JVs, other modules. The GL moved, no stock did.
        In practice this is the most common real cause of a persistent gap.
        """
        from accounting.models import JournalLine
        from inventory_management.stock_management.models import InventoryStockLedger

        if not account_ids:
            return self._empty_bucket(VarianceBucket.VOUCHER_WITHOUT_STOCK)

        qs = JournalLine.objects.filter(
            entry__company__id=company_id,
            entry__status__in=BALANCE_STATUSES,
            account_id__in=account_ids,
        ).exclude(id__in=claimed_lines)
        if as_of is not None:
            qs = qs.filter(entry__date__lte=as_of)

        # A voucher is backed by stock if EITHER a ledger row points at it, OR it names
        # an inventory document as its source. The ledger back-link is the stronger
        # signal and is checked first: it is direct evidence that stock moved for this
        # voucher, whereas the content type only says which module raised it. Relying on
        # the content type alone would brand a legitimate receipt as a manual JV whenever
        # a service posts without setting it.
        backed_entry_ids = InventoryStockLedger.objects.filter(
            company__id=company_id, journal_entry__isnull=False,
        ).values_list('journal_entry_id', flat=True).distinct()
        qs = qs.exclude(entry_id__in=backed_entry_ids)

        source_ct_ids = inventory_source_content_type_ids()
        if source_ct_ids:
            qs = qs.exclude(entry__external_model_content_type_id__in=source_ct_ids)

        # These sit in the GL total, so they push (ledger − GL) down by their net value:
        # removing them from the gap means adding that value back.
        return self._journal_bucket(
            VarianceBucket.VOUCHER_WITHOUT_STOCK, qs, claimed_lines, detailed, sign=-1,
            note=('Non-inventory postings on an inventory control account. Either they '
                  'belong elsewhere, or the matching stock movement was never recorded.'),
        )

    # ── leg A + context buckets ────────────────────────────────────────────────

    def _ledger_vs_balance(self, company_id, as_of, warehouse_id, detailed):
        """
        Per-bucket comparison of the append-only ledger against the cached balance.
        Any difference means a balance row no longer reflects its own history — the
        `apply_out` value clamp and quantize dust are the known producers.
        """
        ledger = self._valuation.ledger_value_by_bucket(company_id, as_of, warehouse_id)
        balance = self._valuation.balance_value_by_bucket(company_id, warehouse_id)

        lines, total = [], _ZERO
        for key in set(ledger) | set(balance):
            l_val = (ledger.get(key) or {}).get('value') or _ZERO
            b_val = (balance.get(key) or {}).get('value') or _ZERO
            diff = l_val - b_val
            if abs(diff) < MATERIALITY:
                continue
            total += diff
            if detailed and len(lines) < _MAX_LINES_PER_BUCKET:
                item_id, warehouse_id_, bin_id, batch_id, status = key
                lines.append({
                    'item_id': str(item_id) if item_id else None,
                    'warehouse_id': str(warehouse_id_) if warehouse_id_ else None,
                    'bin_id': str(bin_id) if bin_id else None,
                    'batch_id': str(batch_id) if batch_id else None,
                    'stock_status': status,
                    'ledger_value': l_val,
                    'balance_value': b_val,
                    'amount': diff,
                })
        return self._bucket(
            VarianceBucket.LEDGER_VS_BALANCE, total, lines, is_diagnostic=True,
            note=('The balance cache disagrees with its own ledger history. Raise a '
                  'Stock Adjustment to bring the balance back in line — this is stock-'
                  'side drift, not a GL problem.'),
        )

    def _zero_qty_residual(self, company_id, warehouse_id, detailed):
        """Balance rows holding value with no quantity behind it."""
        qs = self._valuation.balance_queryset(company_id, warehouse_id).filter(
            quantity=0,
        ).exclude(total_value=0)

        total = qs.aggregate(
            v=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC))['v'] or _ZERO
        lines = []
        if detailed:
            for b in qs.select_related('item', 'warehouse')[:_MAX_LINES_PER_BUCKET]:
                lines.append({
                    'item_id': str(b.item_id),
                    'item_name': getattr(b.item, 'name', ''),
                    'warehouse_id': str(b.warehouse_id),
                    'warehouse_name': getattr(b.warehouse, 'name', ''),
                    'stock_status': b.stock_status,
                    'amount': b.total_value,
                })
        return self._bucket(
            VarianceBucket.ZERO_QTY_RESIDUAL, total, lines, is_diagnostic=True,
            note=('Value with nothing to carry it — rounding dust left after a bucket '
                  'was emptied. Write it off through a Stock Adjustment.'),
        )

    def _non_available_status(self, company_id, warehouse_id):
        """QUARANTINE / REJECTED split. Both are in the GL; finance wants them named."""
        by_status = self._valuation.balance_value_by_status(company_id, warehouse_id)
        lines, total = [], _ZERO
        for status in (StockStatus.QUARANTINE, StockStatus.REJECTED):
            row = by_status.get(status)
            if not row:
                continue
            value = row.get('value') or _ZERO
            total += value
            lines.append({
                'stock_status': status,
                'quantity': row.get('quantity') or _ZERO,
                'amount': value,
            })
        return self._bucket(
            VarianceBucket.NON_AVAILABLE_STATUS, total, lines, is_diagnostic=True,
            note=('Held stock — already inside both totals above. Shown so the asset '
                  'figure is not read as all sellable.'),
        )

    # ── shared shaping ─────────────────────────────────────────────────────────

    def _ledger_bucket(self, bucket, qs, claimed, detailed, note=''):
        """Total + per-document rollup for a bucket sourced from the stock ledger."""
        total = qs.aggregate(
            v=Coalesce(Sum(signed_value_expression()), Value(_ZERO), output_field=_DEC),
        )['v'] or _ZERO
        claimed.update(qs.values_list('id', flat=True))

        lines = []
        if detailed and abs(total) >= MATERIALITY:
            rows = qs.values(
                'movement_type', 'date', 'item_id', 'warehouse_id', 'journal_entry_id',
                item_name=F('item__name'),
                warehouse_name=F('warehouse__name'),
                voucher_no=F('journal_entry__doc_no'),
                voucher_status=F('journal_entry__status'),
            ).annotate(
                amount=Coalesce(Sum(signed_value_expression()), Value(_ZERO), output_field=_DEC),
            ).order_by('date')[:_MAX_LINES_PER_BUCKET]
            lines = [self._stringify_ids(r) for r in rows]
        return self._bucket(bucket, total, lines, is_diagnostic=False, note=note)

    def _journal_bucket(self, bucket, qs, claimed, detailed, sign, note=''):
        """Total + per-voucher rollup for a bucket sourced from journal lines."""
        agg = qs.aggregate(
            debit=Coalesce(Sum('debit'), Value(_ZERO), output_field=_DEC),
            credit=Coalesce(Sum('credit'), Value(_ZERO), output_field=_DEC),
        )
        net = (agg['debit'] or _ZERO) - (agg['credit'] or _ZERO)
        total = net * sign
        claimed.update(qs.values_list('id', flat=True))

        lines = []
        if detailed and abs(total) >= MATERIALITY:
            rows = qs.values(
                'entry_id', 'account_id',
                voucher_no=F('entry__doc_no'), voucher_date=F('entry__date'),
                voucher_status=F('entry__status'), narration=F('entry__narration'),
                account_code=F('account__code'), account_name=F('account__name'),
                system_source=F('entry__system_source'),
            ).annotate(
                debit=Coalesce(Sum('debit'), Value(_ZERO), output_field=_DEC),
                credit=Coalesce(Sum('credit'), Value(_ZERO), output_field=_DEC),
            ).order_by('voucher_date')[:_MAX_LINES_PER_BUCKET]
            for r in rows:
                r['amount'] = ((r['debit'] or _ZERO) - (r['credit'] or _ZERO)) * sign
                lines.append(self._stringify_ids(r))
        return self._bucket(bucket, total, lines, is_diagnostic=False, note=note)

    @staticmethod
    def _stringify_ids(row):
        """UUID primary keys are not JSON-serialisable; the drill-down needs strings."""
        return {
            k: (str(v) if k.endswith('_id') and v is not None else v)
            for k, v in row.items()
        }

    @staticmethod
    def _bucket(bucket, amount, lines, is_diagnostic, note=''):
        # Multiplying a zero aggregate by the bucket sign yields Decimal('-0.000'),
        # which renders as "-0.000" in the UI and reads like a real negative.
        if amount == _ZERO:
            amount = _ZERO
        return {
            'bucket': bucket,
            'label': VarianceBucket(bucket).label,
            'amount': amount,
            'is_diagnostic': is_diagnostic,
            'is_residual': False,
            'count': len(lines),
            'truncated': len(lines) >= _MAX_LINES_PER_BUCKET,
            'lines': lines,
            'note': note,
        }

    def _empty_bucket(self, bucket, note=''):
        return self._bucket(bucket, _ZERO, [], is_diagnostic=False, note=note)
