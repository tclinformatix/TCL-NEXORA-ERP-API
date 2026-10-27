"""
Inventory Analytics Utils
=========================
Read-only reporting over the stock subledger:
  - valuation         : on-hand value by item / category / warehouse
  - aging             : days-on-hand buckets for AVAILABLE stock (WAVG approximation)
  - abc_analysis      : classify items by consumption value (A/B/C)
  - gl_reconciliation : Σ subledger value vs GL inventory account balance

All methods are company-scoped (company_id required).
"""

from decimal import Decimal
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Sum, F, DecimalField, Value, Q
from django.db.models.functions import Coalesce

from inventory_management.gl_reconciliation.utils.constants import BALANCE_STATUSES
from inventory_management.stock_management.models import (
    InventoryStockLedger, WarehouseStockBalance, StockStatus, StockMovementType,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from inventory_management.warehouse_management.utils.warehouse_scope import WarehouseScope

_ZERO = Decimal('0')

# Movement types that represent outbound consumption (for ABC). VALUE_ADJUSTMENT_OUT is
# deliberately excluded — it is a revaluation carrying no quantity, so counting it would
# inflate consumption value against zero consumed units.
_CONSUMPTION_TYPES = [
    StockMovementType.MATERIAL_ISSUE_OUT,
    StockMovementType.ADJUSTMENT_OUT,
    StockMovementType.SALES_ISSUE,
    StockMovementType.PRODUCTION_ISSUE,
]
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.system_manager_utils import SystemManager

class InventoryAnalyticsUtils:

    def __init__(self, request):
        self.request = request
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _scope(self, company_id):
        """
        The warehouses this caller may see in `company_id`.

        The company check alone let a location-restricted user read the stock of
        every warehouse in the company. Valuation, ageing and ABC now narrow to
        the caller's locations (and to project-less company stores); GL
        reconciliation does not -- see there.
        """
        return WarehouseScope.for_request(self.request, [company_id])

    def _company_id(self, params):
        """
        The requested company, checked against the caller's own grant.

        `self.user_companies` was already resolved in `__init__` and then used
        only to populate a dropdown -- every analytic below filtered on whatever
        `company_id` arrived in the query string. So `stock-analytics:view` on
        one company was `stock-analytics:view` on all of them: valuation, ageing,
        ABC and the GL reconciliation all answered for a company the caller had
        no grant for. Confirmed against a live deployment before this was added.
        """
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        SystemManager._check_user_company_permission(self.user_companies, company_id)
        return company_id
    
    def utils(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['stock_statuses'] = dict(StockStatus.choices)
            information['comapanies'] = CompanyModelSnapshotListSerializer(self.user_companies, many=True).data
            if company_id:
                # Same check as every analytic below. The list is the shared
                # warehouse scope: owned by this company, and in a granted
                # location unless it has no project (a central store) at all.
                SystemManager._check_user_company_permission(self.user_companies, company_id)
                information['warehouses'] = list(
                    self._scope(company_id).warehouses().order_by('name').values('id', 'code', 'name'))
            return information
        except Exception:
            raise

    # ── 1. Valuation ────────────────────────────────────────────────────────────

    def valuation(self, params):
        """On-hand value by item, with category/warehouse/status rollups."""
        company_id = self._company_id(params)
        qs = self._scope(company_id).narrow(
            WarehouseStockBalance.objects.filter(company__id=company_id))
        if params.get('warehouse'):
            qs = qs.filter(warehouse_id=params['warehouse'])
        if params.get('stock_status'):
            qs = qs.filter(stock_status=params['stock_status'])
        if params.get('has_stock', '').lower() == 'true':
            qs = qs.filter(quantity__gt=0)

        total_value = qs.aggregate(v=Coalesce(Sum('total_value'), Value(_ZERO)))['v']

        by_status = list(qs.values('stock_status').annotate(
            value=Coalesce(Sum('total_value'), Value(_ZERO)),
            quantity=Coalesce(Sum('quantity'), Value(_ZERO)),
        ).order_by('stock_status'))

        by_category = list(qs.values(
            category=F('item__sub_category__category__name'),
        ).annotate(
            value=Coalesce(Sum('total_value'), Value(_ZERO)),
        ).order_by('-value'))

        by_warehouse = list(qs.values(
            warehouse_name=F('warehouse__name'),
        ).annotate(
            value=Coalesce(Sum('total_value'), Value(_ZERO)),
        ).order_by('-value'))

        items_qs = qs
        search = params.get('search')
        if search:
            items_qs = items_qs.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search)
            )

        items_qs = items_qs.values(
            'item_id',
            item_name=F('item__name'), item_sku=F('item__sku'),
            warehouse_name=F('warehouse__name'), stock_status_val=F('stock_status'),
        ).annotate(
            quantity=Coalesce(Sum('quantity'), Value(_ZERO)),
            value=Coalesce(Sum('total_value'), Value(_ZERO)),
        ).order_by('-value')

        try:
            page = int(params.get('page') or 1)
        except ValueError:
            page = 1
        try:
            page_size = int(params.get('page_size') or 20)
        except ValueError:
            page_size = 20

        paginator = Paginator(items_qs, page_size)
        page_obj = paginator.get_page(page)

        items = {
            'results': list(page_obj.object_list),
            'count': paginator.count,
            'page': page_obj.number,
            'page_size': page_size,
            'num_pages': paginator.num_pages,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
        }

        return {
            'total_value': total_value,
            'by_status': by_status,
            'by_category': by_category,
            'by_warehouse': by_warehouse,
            'items': items,
        }

    # ── 2. Aging ─────────────────────────────────────────────────────────────────

    def aging(self, params):
        """
        Days-on-hand buckets for AVAILABLE stock. Approximation: uses the earliest
        inbound ledger date per (item, warehouse) as the on-hand age anchor (no FIFO
        layers under weighted-average). Buckets: 0-30, 31-60, 61-90, 90+.
        """
        company_id = self._company_id(params)
        balances = self._scope(company_id).narrow(WarehouseStockBalance.objects.filter(
            company__id=company_id, stock_status=StockStatus.AVAILABLE, quantity__gt=0,
        )).select_related('item', 'warehouse')
        if params.get('warehouse'):
            balances = balances.filter(warehouse_id=params['warehouse'])

        today = date.today()
        buckets = {'0-30': _ZERO, '31-60': _ZERO, '61-90': _ZERO, '90+': _ZERO}
        rows = []
        balances = list(balances)
        # One grouped query for every (item, warehouse) anchor, instead of a ledger
        # scan per balance row.
        from django.db.models import Min
        earliest_inbound = {}
        if balances:
            anchors = InventoryStockLedger.objects.filter(
                item_id__in={b.item_id for b in balances},
                warehouse_id__in={b.warehouse_id for b in balances},
                quantity_in__gt=0, is_reversal=False,
            ).values('item_id', 'warehouse_id').annotate(earliest=Min('date'))
            earliest_inbound = {(a['item_id'], a['warehouse_id']): a['earliest'] for a in anchors}
        for b in balances:
            earliest = earliest_inbound.get((b.item_id, b.warehouse_id))
            age_days = (today - earliest).days if earliest else 0
            bucket = ('0-30' if age_days <= 30 else '31-60' if age_days <= 60
                      else '61-90' if age_days <= 90 else '90+')
            buckets[bucket] += b.total_value or _ZERO
            rows.append({
                'item_id': str(b.item_id), 'item_name': b.item.name,
                'warehouse_name': b.warehouse.name,
                'quantity': b.quantity, 'value': b.total_value,
                'age_days': age_days, 'bucket': bucket,
            })
        rows.sort(key=lambda r: r['age_days'], reverse=True)
        return {'buckets': buckets, 'items': rows}

    # ── 3. ABC analysis ──────────────────────────────────────────────────────────

    def abc_analysis(self, params):
        """
        Classify items by consumption value over a period (default: last 365 days).
        A = top 80% of cumulative value, B = next 15%, C = last 5%.
        """
        company_id = self._company_id(params)
        date_from = params.get('date_from') or (date.today() - timedelta(days=365))
        date_to = params.get('date_to') or date.today()

        qs = self._scope(company_id).narrow(InventoryStockLedger.objects.filter(
            company__id=company_id, movement_type__in=_CONSUMPTION_TYPES,
            is_reversal=False, date__gte=date_from, date__lte=date_to,
        ))
        if params.get('warehouse'):
            qs = qs.filter(warehouse_id=params['warehouse'])

        rows = list(qs.values(
            'item_id', item_name=F('item__name'), item_sku=F('item__sku'),
        ).annotate(
            consumption_value=Coalesce(Sum('total_cost'), Value(_ZERO)),
            consumption_qty=Coalesce(Sum('quantity_out'), Value(_ZERO)),
        ).order_by('-consumption_value'))

        total = sum((r['consumption_value'] for r in rows), _ZERO)
        cumulative = _ZERO
        for r in rows:
            cumulative += r['consumption_value']
            pct = (cumulative / total * 100) if total > _ZERO else _ZERO
            r['cumulative_pct'] = round(float(pct), 2)
            r['abc_class'] = 'A' if pct <= 80 else 'B' if pct <= 95 else 'C'
        return {'period': {'from': str(date_from), 'to': str(date_to)},
                'total_consumption_value': total, 'items': rows}

    # ── 4. GL reconciliation ─────────────────────────────────────────────────────

    def gl_reconciliation(self, params):
        """
        Compare the inventory subledger value against the GL inventory account balance.
        Subledger = Σ WarehouseStockBalance.total_value (company).
        GL        = Σ (debit − credit) on the categories' inventory_accounts.

        Deliberately NOT narrowed to the caller's warehouse scope. The GL has no
        location dimension, so comparing a location-narrowed subledger against
        the whole-company control account would report a variance that does not
        exist. It is a company-level control, gated as one.
        """
        company_id = self._company_id(params)

        subledger_value = WarehouseStockBalance.objects.filter(
            company__id=company_id,
        ).aggregate(v=Coalesce(Sum('total_value'), Value(_ZERO)))['v']

        # Inventory accounts used by this company's item categories
        from inventory_management.models import ItemCategory
        account_ids = list(ItemCategory.objects.filter(
            company__id=company_id, inventory_account__isnull=False,
        ).values_list('inventory_account_id', flat=True).distinct())

        gl_value = _ZERO
        if account_ids:
            from accounting.models import JournalLine
            # Only POSTED/REVERSED lines carry a GL balance — the same rule every other
            # balance in the system uses (BankAccountService, AccountBalanceUtils,
            # subsidiary_report_utils). A REVERSED entry stays in the ledger offset by its
            # POSTED mirror, so both are counted and net to zero; DRAFT/SUBMITTED are not
            # balances yet. Without this filter the figure below disagrees with the trial
            # balance for the same account and date.
            agg = JournalLine.objects.filter(
                account_id__in=account_ids, entry__company__id=company_id,
                entry__status__in=BALANCE_STATUSES,
            ).aggregate(
                debit=Coalesce(Sum('debit'), Value(_ZERO)),
                credit=Coalesce(Sum('credit'), Value(_ZERO)),
            )
            gl_value = (agg['debit'] or _ZERO) - (agg['credit'] or _ZERO)

        difference = subledger_value - gl_value
        return {
            'subledger_value': subledger_value,
            'gl_inventory_value': gl_value,
            'difference': difference,
            'reconciled': abs(difference) < Decimal('0.01'),
            'inventory_account_count': len(account_ids),
            'note': ('GL value sums POSTED/REVERSED journal lines on the categories\' inventory_accounts '
                     'for the company. Differences can arise from non-inventory postings to those '
                     'accounts, from stock that moved without a voucher, or from subledger drift. Open '
                     'Inventory GL Reconciliation for the itemised breakdown.'),
        }
