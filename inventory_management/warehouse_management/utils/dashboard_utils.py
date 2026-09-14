"""
Inventory Dashboard Utils
=========================
Read-only, company-scoped aggregates that power the inventory dashboards:

  - company_summary(params)   : the company-wide inventory overview rendered above
                                the warehouse list (KPIs, status split, warnings,
                                distributions, movement trend, recent activity,
                                action queue, GL-recon flag).
  - warehouse_summary(params) : a single warehouse's decision panel (KPIs, status
                                split, low-stock / quarantine alerts, bin usage,
                                recent movements, pending docs touching it).

Everything reads the stock subledger (WarehouseStockBalance / InventoryStockLedger)
and reuses the existing low-stock and GL-reconciliation logic so numbers tie out
with the Stock Analytics tab. No stock is mutated.
"""

from decimal import Decimal
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db.models import Sum, Count, F, Q, Value, DecimalField
from django.db.models.functions import Coalesce, TruncMonth

from inventory_management.stock_management.models import (
    InventoryStockLedger, WarehouseStockBalance, StockStatus,
)
from inventory_management.warehouse_management.models import Warehouse, BinLocation
from inventory_management.warehouse_management.utils.warehouse_scope import WarehouseScope
from inventory_management.stock_management.utils.analytics_utils import InventoryAnalyticsUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

_ZERO = Decimal('0')
_DEC = DecimalField(max_digits=18, decimal_places=3)


class WarehouseDashboardUtils:

    def __init__(self, request):
        self.request = request

    # ── helpers ──────────────────────────────────────────────────────────────

    def _company_id(self, params):
        """
        The requested company, checked against the caller's own grant.

        The check was missing entirely: `company_id` came off the query string
        and went straight into `filter(company__id=...)`, so anyone holding
        `warehouse-management:view` could read any company's stock position,
        valuation and movement history by editing one parameter. Verified
        against a live deployment before this was added -- a user granted one
        company got HTTP 200 for the other one's summary.

        `_check_user_company_permission` is the idiom the rest of this service
        uses (661 call sites resolve scope through `UserAccessServiceUtils`);
        it raises `ValidationError`, which the viewset already turns into a 400.
        """
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        SystemManager._check_user_company_permission(user_companies, company_id)
        return company_id

    def _scope(self, company_id):
        """
        The warehouses this caller may see in `company_id`, resolved once.

        Ownership (project, cost centre, or holding the company's stock) and
        location (the project's location is granted, or there is no project) --
        see `warehouse_scope`. Memoised per company so `company_summary` pays
        for the lookup once however many blocks narrow by it.
        """
        scopes = self.__dict__.setdefault('_scopes', {})
        key = str(company_id)
        if key not in scopes:
            scopes[key] = WarehouseScope.for_request(self.request, [company_id])
        return scopes[key]

    def _assert_warehouse_in_company(self, company_id, warehouse_id):
        """
        A warehouse the requested company owns AND this caller may see.

        Checking the company alone is not enough here: the movement ledger, the
        recent-movement list and the bin count were all keyed on `warehouse_id`
        with no company filter, so a caller could pass their OWN company with
        somebody else's warehouse and read its ledger. Checking ownership alone
        is not enough either -- a warehouse in a location the caller was never
        granted is still the company's.
        """
        if not self._scope(company_id).contains(warehouse_id):
            raise ValidationError('This warehouse does not belong to the selected company')

    def _company_warehouse_ids(self, company_id):
        """The company's warehouses this caller may see."""
        return self._scope(company_id).ids()

    def _status_breakdown(self, qs):
        rows = qs.values('stock_status').annotate(
            value=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
            quantity=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC),
            lines=Count('id'),
        ).order_by('stock_status')
        # Ensure every status is present (front-end renders a fixed set).
        present = {r['stock_status']: r for r in rows}
        return [
            present.get(key, {'stock_status': key, 'value': _ZERO, 'quantity': _ZERO, 'lines': 0})
            for key, _ in StockStatus.choices
        ]

    def _recent_movements(self, qs, limit=10):
        rows = qs.select_related(
            'item', 'warehouse', 'grn', 'material_issue', 'stock_transfer',
            'stock_adjustment', 'opening_stock',
        ).order_by('-date', '-created_at')[:limit]
        out = []
        for m in rows:
            out.append({
                'id': str(m.id),
                'date': str(m.date),
                'movement_type': m.movement_type,
                'movement_type_display': m.get_movement_type_display(),
                'item_name': getattr(m.item, 'name', None),
                'item_sku': getattr(m.item, 'sku', None),
                'warehouse_name': getattr(m.warehouse, 'name', None),
                'quantity_in': m.quantity_in,
                'quantity_out': m.quantity_out,
                'total_cost': m.total_cost,
                'is_reversal': m.is_reversal,
                # Source-document references so the movement row can deep-link into
                # the originating voucher (mirrors InventoryStockLedgerSerializer).
                'grn': str(m.grn_id) if m.grn_id else None,
                'grn_no': getattr(m.grn, 'grn_no', None),
                'material_issue': str(m.material_issue_id) if m.material_issue_id else None,
                'material_issue_no': getattr(m.material_issue, 'issue_no', None),
                'stock_transfer': str(m.stock_transfer_id) if m.stock_transfer_id else None,
                'stock_transfer_no': getattr(m.stock_transfer, 'transfer_no', None),
                'stock_adjustment': str(m.stock_adjustment_id) if m.stock_adjustment_id else None,
                'stock_adjustment_no': getattr(m.stock_adjustment, 'adjustment_no', None),
                'opening_stock': str(m.opening_stock_id) if m.opening_stock_id else None,
                'opening_stock_no': getattr(m.opening_stock, 'opening_no', None),
            })
        return out

    def _movement_trend(self, ledger_qs, months=6):
        """Monthly inbound vs outbound value/qty over the trailing N months."""
        start = (date.today().replace(day=1) - timedelta(days=31 * (months - 1))).replace(day=1)
        qs = ledger_qs.filter(date__gte=start, is_reversal=False)
        rows = qs.annotate(m=TruncMonth('date')).values('m').annotate(
            in_qty=Coalesce(Sum('quantity_in'), Value(_ZERO), output_field=_DEC),
            out_qty=Coalesce(Sum('quantity_out'), Value(_ZERO), output_field=_DEC),
            in_value=Coalesce(Sum('total_cost', filter=Q(quantity_in__gt=0)), Value(_ZERO), output_field=_DEC),
            out_value=Coalesce(Sum('total_cost', filter=Q(quantity_out__gt=0)), Value(_ZERO), output_field=_DEC),
        ).order_by('m')
        return [{
            'month': r['m'].strftime('%Y-%m') if r['m'] else None,
            'in_qty': r['in_qty'], 'out_qty': r['out_qty'],
            'in_value': r['in_value'], 'out_value': r['out_value'],
        } for r in rows]

    # ── 1. Company-wide summary ──────────────────────────────────────────────

    def company_summary(self, params):
        company_id = self._company_id(params)
        scope = self._scope(company_id)

        balances = scope.narrow(WarehouseStockBalance.objects.filter(company__id=company_id))
        in_stock = balances.filter(quantity__gt=0)

        totals = balances.aggregate(
            v=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
            q=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC),
        )
        total_value, total_qty = totals['v'], totals['q']
        distinct_items = in_stock.values('item_id').distinct().count()

        by_status = self._status_breakdown(balances)
        quarantine = next((r for r in by_status if r['stock_status'] == StockStatus.QUARANTINE), {})
        rejected = next((r for r in by_status if r['stock_status'] == StockStatus.REJECTED), {})

        # Warehouses attributable to the company, within the caller's locations
        wh_ids = self._company_warehouse_ids(company_id)
        counts = Warehouse.objects.filter(id__in=wh_ids).aggregate(
            total=Count('id'), active=Count('id', filter=Q(is_active=True)))
        warehouse_total, warehouse_active = counts['total'], counts['active']

        # Warnings. The live low-stock rule (AVAILABLE on hand <= min level),
        # read off the caller's visible balances rather than the whole company.
        low_stock_rows = self._company_low_stock(company_id, balances)
        reorder_rows = [r for r in low_stock_rows if r['suggested_order_qty'] > 0]
        out_of_stock = [r for r in low_stock_rows if (r.get('available_qty') or _ZERO) <= _ZERO]

        # Distributions
        top_warehouses = list(in_stock.values(
            'warehouse_id', warehouse_name=F('warehouse__name'),
        ).annotate(
            value=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
            quantity=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC),
        ).order_by('-value')[:8])

        top_categories = list(in_stock.values(
            category=F('item__sub_category__category__name'),
        ).annotate(
            value=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
        ).order_by('-value')[:8])

        by_warehouse_type = list(in_stock.values(
            warehouse_type=F('warehouse__warehouse_type'),
        ).annotate(
            value=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
        ).order_by('-value'))

        ledger_qs = scope.narrow(InventoryStockLedger.objects.filter(company__id=company_id))
        trend = self._movement_trend(ledger_qs)
        recent = self._recent_movements(ledger_qs)

        # GL reconciliation flag. Summary depth only — the dashboard must stay cheap,
        # so per-document enumeration is skipped; the drill-down lives on the
        # reconciliation page this block links to.
        gl = self._gl_reconciliation_summary(company_id)

        return {
            'kpis': {
                'total_value': total_value,
                'total_quantity': total_qty,
                'distinct_items': distinct_items,
                'warehouse_total': warehouse_total,
                'warehouse_active': warehouse_active,
                'warehouse_inactive': warehouse_total - warehouse_active,
                'low_stock_count': len(low_stock_rows),
                'out_of_stock_count': len(out_of_stock),
                'reorder_count': len(reorder_rows),
                'quarantine_value': quarantine.get('value', _ZERO),
                'quarantine_lines': quarantine.get('lines', 0),
                'rejected_value': rejected.get('value', _ZERO),
                'rejected_lines': rejected.get('lines', 0),
            },
            'by_status': by_status,
            'top_warehouses': top_warehouses,
            'top_categories': top_categories,
            'by_warehouse_type': by_warehouse_type,
            'movement_trend': trend,
            'recent_movements': recent,
            'low_stock_preview': low_stock_rows[:8],
            'action_queue': self._action_queue(company_id, wh_ids),
            'gl_reconciliation': gl,
        }

    def _gl_reconciliation_summary(self, company_id, warehouse_id=None):
        """
        The dashboard's reconciliation block.

        Keeps the legacy keys (`subledger_value`, `gl_inventory_value`, `difference`,
        `reconciled`) so nothing downstream breaks, and adds what actually tells a user
        whether to act: the unexplained residual, the named biggest cause, and the
        in-flight reconciliation to open. A gross difference that is fully attributed
        is a normal month-end position, not an alarm — `reconciled` therefore tracks
        the residual and the drift, not the raw gap.

        Guarded end to end: a company with no control accounts registered yet must get
        a quiet dashboard, not a broken one.
        """
        try:
            from inventory_management.gl_reconciliation.models import (
                MATERIALITY, InventoryGLReconciliation, ReconciliationStatus,
            )
            from inventory_management.gl_reconciliation.utils.variance_decomposition_service import (
                VarianceDecompositionService,
            )

            result = VarianceDecompositionService().decompose(
                company_id, warehouse_id=warehouse_id, detailed=False)
            figures = result['figures']

            open_recon = InventoryGLReconciliation.objects.filter(
                company__id=company_id,
                status__in=[ReconciliationStatus.DRAFT, ReconciliationStatus.IN_PROGRESS,
                            ReconciliationStatus.PENDING_APPROVAL, ReconciliationStatus.REOPENED],
            ).order_by('-as_of_date').first()
            last_closed = InventoryGLReconciliation.objects.filter(
                company__id=company_id, status=ReconciliationStatus.CLOSED,
            ).order_by('-as_of_date').first()

            top = figures.get('top_bucket')
            return {
                # Legacy keys — the existing dashboard component reads these.
                'subledger_value': figures['ledger_value'],
                'gl_inventory_value': figures['gl_value'],
                'difference': figures['gross_variance'],
                'reconciled': figures['is_reconciled'],
                # What makes the banner actionable.
                'residual_variance': figures['residual_variance'],
                'explained_total': figures['explained_total'],
                'subledger_drift': figures.get('subledger_drift') or _ZERO,
                'balance_value': figures.get('balance_value'),
                'top_bucket': top['bucket'] if top else None,
                'top_bucket_label': top['label'] if top else None,
                'top_bucket_amount': top['amount'] if top else None,
                'control_account_count': figures.get('control_account_count', 0),
                'open_reconciliation_id': str(open_recon.pk) if open_recon else None,
                'open_reconciliation_no': open_recon.reconciliation_no if open_recon else None,
                'open_reconciliation_status': open_recon.status if open_recon else None,
                'last_closed_period': (
                    last_closed.period.name if last_closed and last_closed.period_id else None),
                'last_closed_as_of': str(last_closed.as_of_date) if last_closed else None,
            }
        except Exception:
            return None

    def _action_queue(self, company_id, wh_ids):
        """Counts of unapproved documents needing attention, in the warehouses the
        caller may see. Each block is guarded so a missing/renamed status never
        breaks the whole dashboard."""
        pending = ['DRAFT', 'PENDING_APPROVAL', 'PENDING_INSPECTION']
        counts = {'pending_grn': 0, 'pending_qc': 0, 'pending_transfer': 0,
                  'pending_adjustment': 0, 'pending_issue': 0,
                  'open_reconciliations': 0}
        try:
            from inventory_management.manage_material_recieve.models import GoodsReceiptNote
            counts['pending_grn'] = GoodsReceiptNote.objects.filter(
                warehouse_id__in=wh_ids, status__in=pending).count()
        except Exception:
            pass
        try:
            from inventory_management.quality_control.models import QCInspection
            counts['pending_qc'] = QCInspection.objects.filter(
                company__id=company_id, grn__warehouse_id__in=wh_ids,
                status__in=pending).count()
        except Exception:
            pass
        try:
            from inventory_management.stock_transfer.models import StockTransfer
            counts['pending_transfer'] = StockTransfer.objects.filter(
                Q(source_warehouse_id__in=wh_ids) | Q(destination_warehouse_id__in=wh_ids),
                company__id=company_id, status__in=pending).count()
        except Exception:
            pass
        try:
            from inventory_management.stock_adjustment.models import StockAdjustment
            counts['pending_adjustment'] = StockAdjustment.objects.filter(
                company__id=company_id, warehouse_id__in=wh_ids, status__in=pending).count()
        except Exception:
            pass
        try:
            from inventory_management.material_issue.models import MaterialIssue
            counts['pending_issue'] = MaterialIssue.objects.filter(
                company__id=company_id, warehouse_id__in=wh_ids, status__in=pending).count()
        except Exception:
            pass
        try:
            from inventory_management.gl_reconciliation.models import (
                InventoryGLReconciliation, ReconciliationStatus,
            )
            counts['open_reconciliations'] = InventoryGLReconciliation.objects.filter(
                company__id=company_id,
                status__in=[ReconciliationStatus.DRAFT, ReconciliationStatus.IN_PROGRESS,
                            ReconciliationStatus.PENDING_APPROVAL, ReconciliationStatus.REOPENED],
            ).count()
        except Exception:
            pass
        return counts

    # ── 2. Single-warehouse summary ──────────────────────────────────────────

    def warehouse_summary(self, params):
        company_id = self._company_id(params)
        warehouse_id = params.get('warehouse_id')
        if not warehouse_id:
            raise ValidationError('warehouse_id is required')
        self._assert_warehouse_in_company(company_id, warehouse_id)

        balances = WarehouseStockBalance.objects.filter(
            company__id=company_id, warehouse_id=warehouse_id)
        in_stock = balances.filter(quantity__gt=0)

        totals = balances.aggregate(
            v=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
            q=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC),
        )
        total_value, total_qty = totals['v'], totals['q']
        distinct_items = in_stock.values('item_id').distinct().count()

        by_status = self._status_breakdown(balances)

        # Bin utilization
        bin_total = BinLocation.objects.filter(warehouse_id=warehouse_id).count()
        bins_with_stock = in_stock.exclude(bin__isnull=True).values('bin_id').distinct().count()

        # Low-stock scoped to this warehouse (AVAILABLE on-hand vs item min level)
        low_stock = self._warehouse_low_stock(company_id, warehouse_id)

        # Quarantine / rejected items held here
        held = list(balances.filter(
            stock_status__in=[StockStatus.QUARANTINE, StockStatus.REJECTED], quantity__gt=0,
        ).values(
            'stock_status', item_name=F('item__name'), item_sku=F('item__sku'),
        ).annotate(
            quantity=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC),
            value=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
        ).order_by('-value'))

        # Top items by value in this warehouse
        top_items = list(in_stock.values(
            item_name=F('item__name'), item_sku=F('item__sku'),
        ).annotate(
            quantity=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC),
            value=Coalesce(Sum('total_value'), Value(_ZERO), output_field=_DEC),
        ).order_by('-value')[:10])

        ledger_qs = InventoryStockLedger.objects.filter(
            company__id=company_id, warehouse_id=warehouse_id)
        recent = self._recent_movements(ledger_qs)
        trend = self._movement_trend(ledger_qs)

        return {
            'kpis': {
                'total_value': total_value,
                'total_quantity': total_qty,
                'distinct_items': distinct_items,
                'bin_total': bin_total,
                'bins_with_stock': bins_with_stock,
                'low_stock_count': len(low_stock),
                'quarantine_lines': sum(1 for h in held if h['stock_status'] == StockStatus.QUARANTINE),
                'rejected_lines': sum(1 for h in held if h['stock_status'] == StockStatus.REJECTED),
            },
            'by_status': by_status,
            'low_stock': low_stock,
            'held_items': held,
            'top_items': top_items,
            'recent_movements': recent,
            'movement_trend': trend,
            'pending_docs': self._warehouse_pending_docs(warehouse_id),
            'gl_reconciliation': self._warehouse_gl_position(company_id, warehouse_id),
        }

    def _warehouse_gl_position(self, company_id, warehouse_id):
        """
        This warehouse's slice of the GL control accounts.

        Only possible because every inventory journal service tags its inventory leg
        with a WAREHOUSE `SubsidiaryEntity` (`_get_warehouse_subsidiary` in the GRN,
        Material Issue, Transfer, Adjustment and Opening Stock posting services). A
        stock transfer posts a reclassification voucher between two warehouse
        subsidiaries, so the per-warehouse figures are meaningful even though they net
        to zero at company level.

        Untagged lines are reported rather than dropped — otherwise the warehouse
        figures would silently stop summing to the company figure.
        """
        try:
            from inventory_management.gl_reconciliation.utils.subledger_valuation_service import (
                SubledgerValuationService,
            )
            valuation = SubledgerValuationService()
            ledger_value = valuation.ledger_value(company_id, warehouse_id=warehouse_id)
            balance_value = valuation.balance_value(company_id, warehouse_id=warehouse_id)

            warehouse = Warehouse.objects.filter(pk=warehouse_id).first()
            gl_value, untagged = _ZERO, _ZERO
            matched = False
            for row in valuation.gl_value_by_warehouse(company_id):
                if row.get('subsidiary_entity_id') is None:
                    untagged += row['value']
                    continue
                if warehouse and self._is_same_warehouse(row, warehouse):
                    gl_value += row['value']
                    matched = True

            drift = ledger_value - balance_value
            variance = ledger_value - gl_value
            return {
                'ledger_value': ledger_value,
                'balance_value': balance_value,
                'gl_value': gl_value,
                'gross_variance': variance,
                'subledger_drift': drift,
                'has_gl_tag': matched,
                'untagged_company_value': untagged,
                'note': ('GL value is this warehouse\'s share of the inventory control '
                         'accounts, read off the warehouse sub-ledger tag on each posting.'),
            }
        except Exception:
            return None

    @staticmethod
    def _is_same_warehouse(gl_row, warehouse):
        """Match a sub-ledger row to a warehouse by code first, then display name."""
        code = (gl_row.get('subsidiary_code') or '').strip().lower()
        name = (gl_row.get('subsidiary_name') or '').strip().lower()
        wh_code = (getattr(warehouse, 'code', '') or '').strip().lower()
        wh_name = (getattr(warehouse, 'name', '') or '').strip().lower()
        if code and wh_code and code.endswith(wh_code):
            return True
        return bool(name and wh_name and wh_name in name)

    def _company_low_stock(self, company_id, balances):
        """
        `InventoryUtils._low_stock_rows`, over already-scoped balances.

        Same rule and the same row shape the warehouse page reads -- AVAILABLE
        on hand summed across warehouses, at or below the item's minimum -- but
        summed only across the warehouses this caller may see. The util it
        replaces summed every warehouse in the company, so a location-restricted
        user was shown quantities held in locations they were never granted.
        """
        from inventory_management.models import Item

        available_map = {
            r['item_id']: r['qty']
            for r in balances.filter(stock_status=StockStatus.AVAILABLE)
            .values('item_id').annotate(
                qty=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC))
        }
        items = Item.objects.select_related(
            'sub_category', 'sub_category__category', 'base_uom',
        ).filter(company__id=company_id, is_stock_item=True, is_active=True,
                 min_stock_level__gt=0)
        rows = []
        for item in items:
            available = available_map.get(item.id, _ZERO)
            if available > item.min_stock_level:
                continue
            shortfall = item.min_stock_level - available
            rows.append({
                'item_id': str(item.id), 'sku': item.sku, 'name': item.name,
                'category_name': getattr(getattr(item.sub_category, 'category', None), 'name', None),
                'sub_category_name': getattr(item.sub_category, 'name', None),
                'base_uom_symbol': getattr(item.base_uom, 'symbol', None),
                'available_qty': available, 'min_stock_level': item.min_stock_level,
                'reorder_qty': item.reorder_qty, 'shortfall': shortfall,
                'suggested_order_qty': (item.reorder_qty if item.reorder_qty and item.reorder_qty > 0
                                        else shortfall),
            })
        return rows

    def _warehouse_low_stock(self, company_id, warehouse_id):
        from inventory_management.models import Item
        available_map = {
            r['item_id']: r['qty']
            for r in WarehouseStockBalance.objects.filter(
                company__id=company_id, warehouse_id=warehouse_id,
                stock_status=StockStatus.AVAILABLE,
            ).values('item_id').annotate(
                qty=Coalesce(Sum('quantity'), Value(_ZERO), output_field=_DEC))
        }
        if not available_map:
            return []
        items = Item.objects.select_related(
            'sub_category', 'sub_category__category', 'base_uom',
        ).filter(id__in=list(available_map.keys()), min_stock_level__gt=0)
        rows = []
        for item in items:
            available = available_map.get(item.id, _ZERO)
            if available <= item.min_stock_level:
                shortfall = item.min_stock_level - available
                rows.append({
                    'item_id': str(item.id), 'sku': item.sku, 'name': item.name,
                    'base_uom_symbol': getattr(item.base_uom, 'symbol', None),
                    'available_qty': available, 'min_stock_level': item.min_stock_level,
                    'reorder_qty': item.reorder_qty, 'shortfall': shortfall,
                })
        rows.sort(key=lambda r: r['shortfall'], reverse=True)
        return rows

    def _warehouse_pending_docs(self, warehouse_id):
        pending = ['DRAFT', 'PENDING_APPROVAL', 'PENDING_INSPECTION']
        counts = {'pending_grn': 0, 'pending_transfer_in': 0, 'pending_transfer_out': 0,
                  'pending_adjustment': 0, 'pending_issue': 0}
        try:
            from inventory_management.manage_material_recieve.models import GoodsReceiptNote
            counts['pending_grn'] = GoodsReceiptNote.objects.filter(
                warehouse_id=warehouse_id, status__in=pending).count()
        except Exception:
            pass
        try:
            from inventory_management.stock_transfer.models import StockTransfer
            counts['pending_transfer_in'] = StockTransfer.objects.filter(
                destination_warehouse_id=warehouse_id, status__in=pending).count()
            counts['pending_transfer_out'] = StockTransfer.objects.filter(
                source_warehouse_id=warehouse_id, status__in=pending).count()
        except Exception:
            pass
        try:
            from inventory_management.stock_adjustment.models import StockAdjustment
            counts['pending_adjustment'] = StockAdjustment.objects.filter(
                warehouse_id=warehouse_id, status__in=pending).count()
        except Exception:
            pass
        try:
            from inventory_management.material_issue.models import MaterialIssue
            counts['pending_issue'] = MaterialIssue.objects.filter(
                warehouse_id=warehouse_id, status__in=pending).count()
        except Exception:
            pass
        return counts
