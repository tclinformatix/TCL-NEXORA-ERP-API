import logging
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q
from django.db.models.functions import Coalesce

from procurement.purchase_order.models import (
    PurchaseOrder,
    PurchaseOrderLineItems,
    PurchaseOrderStatusChoices,
)
from project_management.budgeting_and_estimation.utils.utils import BudgetUtils
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

logger = logging.getLogger(__name__)

_THREE = Decimal('0.001')
_ZERO = Decimal('0.000')

# Statuses that represent a real, committed purchase. DRAFT / PENDING_APPROVAL /
# REJECTED / CANCELLED are not evidence of a price anyone actually agreed to.
COMMITTED_PO_STATES = (
    PurchaseOrderStatusChoices.APPROVED,
    PurchaseOrderStatusChoices.SENT_TO_VENDOR,
    PurchaseOrderStatusChoices.PARTIALLY_RECEIVED,
    PurchaseOrderStatusChoices.FULLY_RECEIVED,
    PurchaseOrderStatusChoices.PARTIALLY_BILLED,
    PurchaseOrderStatusChoices.FULLY_BILLED,
    PurchaseOrderStatusChoices.CLOSED,
)


def _q3(value):
    if value is None:
        return _ZERO
    try:
        return Decimal(str(value)).quantize(_THREE, rounding=ROUND_HALF_UP)
    except Exception:
        return _ZERO


def _to_base(unit_price, exchange_rate):
    """Line prices are stored in the PO's purchase_currency, un-normalised.

    Comparing raw unit_price across POs is unsafe the moment one of them is in a
    different currency, so everything comparable is converted with the same formula
    the GRN and vendor-bill posting services use: price x the PO's exchange_rate.
    """
    rate = exchange_rate or Decimal('1')
    return _q3(Decimal(str(unit_price or 0)) * Decimal(str(rate)))


def _po_vendor_label(po):
    """The seller to print for a whole PO — null-safe for employee purchases."""
    if po.supplier_id:
        return po.supplier.supplier_name
    names = list(dict.fromkeys(
        b.supplier.supplier_name for b in po.shop_bills.all()
    ))
    if not names:
        return ''
    if len(names) <= 2:
        return ' + '.join(names)
    return f'{len(names)} local shops'


def _f(value):
    return float(_q3(value))


class PurchaseOrderAnalyticsUtils:
    """Read-only decision support for the PO detail page."""

    def __init__(self, request):
        self.request = request
        self.user_access_service_utils = UserAccessServiceUtils(request)
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    # ── Budget planned rate vs actual purchase rate ─────────────────────────

    def budget_comparison(self, purchase_order_id):
        po = PurchaseOrder.objects.select_related('purchase_currency').prefetch_related(
            'line_items__item',
            'line_items__order_unit',
            'line_items__tagged_requisition_line__boq_budgeting_line__unit',
            'line_items__tagged_requisition_line__project_work',
        ).filter(pk=purchase_order_id).first()

        if not po:
            return {'lines': [], 'summary': self._empty_budget_summary(), 'has_any_budget': False}

        currency_code = getattr(po.purchase_currency, 'code', '') or ''
        exchange_rate = po.exchange_rate or Decimal('1')

        lines = []
        budgeted_count = 0
        total_planned = _ZERO
        total_actual = _ZERO
        over_budget_lines = 0

        for line in po.line_items.all().order_by('line_no'):
            actual_rate = _to_base(line.unit_price, exchange_rate)
            budget_line = self._resolve_budget_line(line)

            entry = {
                'line_id': str(line.id),
                'line_no': line.line_no,
                'item_id': line.item_id,
                'item_name': getattr(line.item, 'name', '') or '',
                'ordered_quantity': _f(line.ordered_quantity),
                'order_uom': getattr(line.order_unit, 'symbol', '') or '',
                'unit_price': _f(line.unit_price),
                'unit_price_base': _f(actual_rate),
                'currency_code': currency_code,
                'has_budget': False,
                'uom_mismatch': False,
                'planned_rate': None,
                'planned_quantity': None,
                'budget_uom': None,
                'variance': None,
                'variance_pct': None,
                'is_over_budget': False,
            }

            # A planned_rate of 0 is not a baseline — reporting it as one would render
            # every line as infinitely over budget.
            if budget_line is not None and _q3(budget_line.planned_rate) > 0:
                planned_rate = _q3(budget_line.planned_rate)
                budget_uom = getattr(budget_line.unit, 'symbol', '') or ''
                order_uom = entry['order_uom']

                entry['has_budget'] = True
                entry['planned_rate'] = _f(planned_rate)
                entry['planned_quantity'] = _f(budget_line.planned_quantity)
                entry['budget_uom'] = budget_uom
                # The budget's UoM and the PO's order UoM are independent FKs with
                # nothing tying them together, so flag a mismatch rather than
                # silently comparing a rate-per-tonne against a rate-per-kg.
                entry['uom_mismatch'] = bool(budget_uom and order_uom and budget_uom != order_uom)

                variance = _q3(actual_rate - planned_rate)
                entry['variance'] = _f(variance)
                if planned_rate > 0:
                    entry['variance_pct'] = _f(variance / planned_rate * Decimal('100'))
                entry['is_over_budget'] = variance > 0

                budgeted_count += 1
                qty = Decimal(str(line.ordered_quantity or 0))
                total_planned += _q3(planned_rate * qty)
                total_actual += _q3(actual_rate * qty)
                if variance > 0:
                    over_budget_lines += 1

            lines.append(entry)

        total_variance = _q3(total_actual - total_planned)
        variance_pct = (
            _f(total_variance / total_planned * Decimal('100')) if total_planned > 0 else None
        )

        return {
            'currency_code': currency_code,
            'lines': lines,
            'has_any_budget': budgeted_count > 0,
            'summary': {
                'budgeted_line_count': budgeted_count,
                'unbudgeted_line_count': len(lines) - budgeted_count,
                'over_budget_line_count': over_budget_lines,
                'planned_value': _f(total_planned),
                'actual_value': _f(total_actual),
                'variance': _f(total_variance),
                'variance_pct': variance_pct,
            },
        }

    @staticmethod
    def _empty_budget_summary():
        return {
            'budgeted_line_count': 0,
            'unbudgeted_line_count': 0,
            'over_budget_line_count': 0,
            'planned_value': 0.0,
            'actual_value': 0.0,
            'variance': 0.0,
            'variance_pct': None,
        }

    @staticmethod
    def _resolve_budget_line(po_line):
        """Planned rate for a PO line, or None when the line has no budget baseline.

        Direct POs and GENERAL_ITEMS requisition lines legitimately have no budget —
        that is a real answer, not an error, and must not be faked as a zero rate.
        """
        req_line = po_line.tagged_requisition_line
        if req_line is None:
            return None

        if req_line.boq_budgeting_line_id:
            return req_line.boq_budgeting_line

        if req_line.project_work_id and po_line.item_id:
            try:
                return BudgetUtils.get_budget_line_for_item(req_line.project_work, po_line.item)
            except Exception as e:
                logger.warning(f'Budget line lookup failed for PO line {po_line.id}: {e}')
                return None

        return None

    # ── Item price history across suppliers ─────────────────────────────────

    def item_price_history(self, item_id, exclude_po_id=None, limit=10):
        if not item_id:
            return self._empty_price_history()

        from django.db.models import Q as _Q

        qs = PurchaseOrderLineItems.objects.filter(
            item_id=item_id,
            purchase_order__status__in=COMMITTED_PO_STATES,
            # Either the PO names a supplier, or the line names the shop it was
            # bought from (an employee cash purchase) — both are real prices from
            # a real seller, and a local shop's price history is the point of the
            # feature. A line with neither has no seller to attribute it to.
            unit_price__gt=0,
        ).filter(
            _Q(purchase_order__supplier__isnull=False) | _Q(challan__isnull=False),
        )
        if self.user_companies:
            qs = qs.filter(purchase_order__purchase_currency__company__in=self.user_companies)
        if exclude_po_id:
            qs = qs.exclude(purchase_order_id=exclude_po_id)

        qs = qs.select_related(
            'purchase_order__supplier',
            'challan__supplier',
            'purchase_order__purchase_currency',
            'order_unit',
        ).annotate(
            # approved_at is nullable, so fall back to created_at for the trend axis.
            purchased_at=Coalesce('purchase_order__approved_at', 'purchase_order__created_at')
        ).order_by('-purchased_at')

        rows = list(qs[: max(int(limit or 10), 1) * 5])  # headroom for per-supplier grouping

        if not rows:
            return self._empty_price_history()

        points = []
        by_supplier = {}

        for line in rows:
            po = line.purchase_order
            price_base = _to_base(line.unit_price, po.exchange_rate)
            # The seller is the shop on this line's bill when the buyer paid cash,
            # otherwise the PO's own supplier.
            seller = line.challan.supplier if line.challan_id else po.supplier
            supplier_id = str(getattr(seller, 'pk', '') or '')
            supplier_name = getattr(seller, 'supplier_name', '') or 'Unknown'

            points.append({
                'po_id': str(po.id),
                'po_no': po.po_no,
                'supplier_id': supplier_id,
                'supplier_name': supplier_name,
                'purchased_at': line.purchased_at.isoformat() if line.purchased_at else None,
                'quantity': _f(line.ordered_quantity),
                'uom': getattr(line.order_unit, 'symbol', '') or '',
                'unit_price': _f(line.unit_price),
                'currency_code': getattr(po.purchase_currency, 'code', '') or '',
                'unit_price_base': _f(price_base),
            })

            bucket = by_supplier.setdefault(supplier_id, {
                'supplier_id': supplier_id,
                'supplier_name': supplier_name,
                'purchase_count': 0,
                'prices': [],
                'last_price_base': None,
                'last_purchased_at': None,
            })
            bucket['purchase_count'] += 1
            bucket['prices'].append(price_base)
            if bucket['last_purchased_at'] is None and line.purchased_at:
                bucket['last_price_base'] = _f(price_base)
                bucket['last_purchased_at'] = line.purchased_at.isoformat()

        suppliers = []
        for bucket in by_supplier.values():
            prices = bucket.pop('prices')
            bucket['min_price_base'] = _f(min(prices))
            bucket['max_price_base'] = _f(max(prices))
            bucket['avg_price_base'] = _f(sum(prices) / len(prices))
            if bucket['last_price_base'] is None:
                bucket['last_price_base'] = _f(prices[0])
            suppliers.append(bucket)

        suppliers.sort(key=lambda s: s['last_price_base'])

        all_prices = [Decimal(str(p['unit_price_base'])) for p in points]
        best = min(all_prices)
        worst = max(all_prices)
        avg = sum(all_prices) / len(all_prices)

        return {
            'points': list(reversed(points)),  # chronological, for the trend chart
            'by_supplier': suppliers,
            'summary': {
                'purchase_count': len(points),
                'supplier_count': len(suppliers),
                'best_price_base': _f(best),
                'worst_price_base': _f(worst),
                'avg_price_base': _f(avg),
            },
        }

    @staticmethod
    def _empty_price_history():
        return {
            'points': [],
            'by_supplier': [],
            'summary': {
                'purchase_count': 0,
                'supplier_count': 0,
                'best_price_base': 0.0,
                'worst_price_base': 0.0,
                'avg_price_base': 0.0,
            },
        }

    # ── Accounting linkage summary (GRNs / Bills / vouchers / payment progress) ──
    def accounting_summary(self, purchase_order_id):
        """
        The PO's full procurement→accounting trail: each GRN and its (draft/posted)
        voucher, each Vendor Bill and its posted voucher, and the aggregate payment
        progress derived from the PO's payable records. Powers the PO detail
        "Accounting" panel so a buyer can click straight through to the GL.
        """
        from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus

        po = PurchaseOrder.objects.select_related('supplier').filter(pk=purchase_order_id).first()
        if not po:
            return {'grns': [], 'vendor_bills': [], 'payment_progress': None}

        grns = []
        for grn in po.goods_receipt_notes.select_related('journal_entry').all():
            je = grn.journal_entry
            grns.append({
                'grn_id': str(grn.pk),
                'grn_no': grn.grn_no,
                'status': grn.status,
                'receive_date': grn.receive_date.isoformat() if grn.receive_date else None,
                'grn_value_base': _f(grn.grn_value_base),
                'journal_entry_id': str(je.pk) if je else None,
                'journal_doc_no': getattr(je, 'doc_no', None),
                'journal_status': getattr(je, 'status', None),
            })

        bills = []
        for bill in po.vendor_bills.select_related('journal_entry').all():
            je = bill.journal_entry
            bills.append({
                'bill_id': str(bill.pk),
                'bill_no': bill.bill_no,
                'supplier_invoice_no': bill.supplier_invoice_no,
                'status': bill.status,
                'payment_status': bill.payment_status,
                'total_payable_base': _f(bill.total_payable_base),
                'settled_amount': _f(bill.settled_amount),
                'journal_entry_id': str(je.pk) if je else None,
                'journal_doc_no': getattr(je, 'doc_no', None),
            })

        # Payment progress from payable records (GR-IR → billed → settled).
        records = PurchasePayableRecord.objects.filter(
            purchase_order=po,
        ).exclude(status=PayableStatus.REVERSED)
        # What is owed = posted bills (goods, VAT, AIT, adjustments) + goods received not yet billed.
        # Paid = payments, supplier credits and advances adjusted on those bills.
        total = _ZERO
        billed = _ZERO
        settled = _ZERO
        for bill in po.vendor_bills.filter(status='POSTED'):
            rate = bill.exchange_rate or 1
            billed += (bill.total_payable or _ZERO) * rate
            settled += ((bill.settled_amount or _ZERO) + (bill.credited_amount or _ZERO)
                        + (bill.advance_adjusted_amount or _ZERO)) * rate
        total = billed
        for r in records:
            total += max(_ZERO, (r.clearing_amount or _ZERO) - (r.billed_amount or _ZERO)) \
                + max(_ZERO, (r.landed_cost_amount or _ZERO) - (r.billed_landed_amount or _ZERO))

        return {
            'po_no': po.po_no,
            'supplier_name': _po_vendor_label(po),
            'settlement_mode': po.settlement_mode,
            'grns': grns,
            'vendor_bills': bills,
            'payment_progress': {
                'total_payable_base': _f(total),
                'billed_amount': _f(billed),
                'settled_amount': _f(settled),
                'outstanding': _f(total - settled),
            },
        }
