"""
B2 — Vendor Performance.

Computed on the fly — there is no stored vendor scorecard anywhere in the
ERP. Three independent SQL-side aggregations (on-time delivery, rejection
rate, fill rate) merged in Python by vendor id:

* **On-time %** — GRN ``receive_date <= purchase_order.expected_delivery_date``.
  This is a *header-level* PO date, not a per-line promised delivery date —
  a vendor delivering one line late on a multi-line PO still counts that
  receipt as on-time or late as a whole. Stated explicitly in the note.
* **Lead time** — days from ``PurchaseOrder.approved_at`` to
  ``GoodsReceiptNote.receive_date``, only over GRNs whose PO was actually
  approved (an unapproved PO has no meaningful "clock start").
* **Rejection %** — ``Σ rejected_quantity / Σ received_quantity`` from GRN
  lines (rejection recorded at receipt; QC disposition detail lives on
  ``QCInspectionLine`` but the GRN-line figure is what Accounts Payable and
  the payable record actually key off).
* **Fill rate** — ``Σ received_quantity / Σ ordered_quantity`` over committed
  PO lines.
"""

from django.db.models import Sum, Value
from django.db.models.functions import Coalesce

from ..base import (
    FMT_NUMBER, FMT_PERCENT, BaseProcurementReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section,
    note_section, table_section,
)
from ..base.domain import COMMITTED_PO_STATES, scope_to_company

DETAIL_COLUMNS = [
    column('vendor', 'Vendor', width=1.8, excel_width=30),
    column('grn_count', 'Receipts', FMT_NUMBER, width=0.9),
    column('on_time_pct', 'On-Time %', FMT_PERCENT, width=1.0,
           formula='=IF({grn_count}=0,0,{on_time_count}/{grn_count}*100)'),
    column('avg_lead_time', 'Avg Lead Time (Days)', FMT_NUMBER, width=1.1),
    column('rejection_pct', 'Rejection %', FMT_PERCENT, width=1.0,
           formula='=IF({received_qty}=0,0,{rejected_qty}/{received_qty}*100)'),
    column('fill_rate_pct', 'Fill Rate %', FMT_PERCENT, width=1.0,
           formula='=IF({ordered_qty}=0,0,{received_fill_qty}/{ordered_qty}*100)'),
]


class VendorPerformanceReport(BaseProcurementReport):

    REPORT_NAME = 'Vendor Performance'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Vendor Performance'

    def build(self, params):
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteSource,
        )

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        item_category = ctx.resolve_item_category(params, company)
        date_from, date_to = ctx.date_range(params, default_days=180)

        # ── On-time % and lead time — GRN header pass (Python bucketing over
        #    a scalar-only queryset; date arithmetic across a Date and a
        #    DateTime doesn't aggregate portably in SQL, so this mirrors the
        #    TAT computation in ``po_approval_status``). ──────────────────────
        grns = scope_to_company(GoodsReceiptNote.objects.all(), company).filter(
            source_type=GoodsReceiptNoteSource.PURCHASE_ORDER,
            purchase_order__isnull=False,
            purchase_order__status__in=COMMITTED_PO_STATES,
            receive_date__gte=date_from, receive_date__lte=date_to,
        )
        if vendor:
            grns = grns.filter(purchase_order__supplier=vendor)
        if item_category:
            grns = grns.filter(line_items__item__sub_category__category=item_category).distinct()

        vendor_stats = {}

        def _bucket(supplier_id, supplier_name):
            return vendor_stats.setdefault(supplier_id, {
                'vendor': supplier_name or '— (vendor unassigned)',
                'grn_count': 0, 'on_time_count': 0, 'lead_time_total': 0, 'lead_time_count': 0,
                'received_qty': ZERO, 'rejected_qty': ZERO, 'ordered_qty': ZERO, 'received_fill_qty': ZERO,
            })

        for row in grns.values(
            'purchase_order__supplier_id', 'purchase_order__supplier__supplier_name',
            'receive_date', 'purchase_order__expected_delivery_date', 'purchase_order__approved_at',
        ):
            entry = _bucket(row['purchase_order__supplier_id'], row['purchase_order__supplier__supplier_name'])
            entry['grn_count'] += 1
            if row['purchase_order__expected_delivery_date'] and row['receive_date'] <= row['purchase_order__expected_delivery_date']:
                entry['on_time_count'] += 1
            approved_at = row['purchase_order__approved_at']
            if approved_at:
                entry['lead_time_total'] += (row['receive_date'] - approved_at.date()).days
                entry['lead_time_count'] += 1

        # ── Rejection % — GRN line pass (SQL grouped sum). ──────────────────
        grn_lines = scope_to_company(GoodsReceiptNoteLineItem.objects.all(), company).filter(
            po_line_item__isnull=False,
            grn__purchase_order__status__in=COMMITTED_PO_STATES,
            grn__receive_date__gte=date_from, grn__receive_date__lte=date_to,
        )
        if vendor:
            grn_lines = grn_lines.filter(po_line_item__purchase_order__supplier=vendor)
        if item_category:
            grn_lines = grn_lines.filter(po_line_item__item__sub_category__category=item_category)
        for row in grn_lines.values('po_line_item__purchase_order__supplier_id',
                                    'po_line_item__purchase_order__supplier__supplier_name').annotate(
            received=Coalesce(Sum('received_quantity'), Value(ZERO)),
            rejected=Coalesce(Sum('rejected_quantity'), Value(ZERO)),
        ):
            entry = _bucket(row['po_line_item__purchase_order__supplier_id'],
                            row['po_line_item__purchase_order__supplier__supplier_name'])
            entry['received_qty'] += row['received']
            entry['rejected_qty'] += row['rejected']

        # ── Fill rate — PO line pass (SQL grouped sum). ─────────────────────
        po_lines = ctx.base_po_line_queryset(company).filter(
            purchase_order__status__in=COMMITTED_PO_STATES,
            purchase_order__created_at__date__gte=date_from,
            purchase_order__created_at__date__lte=date_to,
        )
        if vendor:
            po_lines = po_lines.filter(purchase_order__supplier=vendor)
        if item_category:
            po_lines = po_lines.filter(item__sub_category__category=item_category)
        for row in po_lines.values('purchase_order__supplier_id', 'purchase_order__supplier__supplier_name').annotate(
            ordered=Coalesce(Sum('ordered_quantity'), Value(ZERO)),
            received=Coalesce(Sum('received_quantity'), Value(ZERO)),
        ):
            entry = _bucket(row['purchase_order__supplier_id'], row['purchase_order__supplier__supplier_name'])
            entry['ordered_qty'] += row['ordered']
            entry['received_fill_qty'] += row['received']

        rows = []
        for entry in vendor_stats.values():
            rows.append({
                **entry,
                'avg_lead_time': round(entry['lead_time_total'] / entry['lead_time_count'], 1)
                                if entry['lead_time_count'] else 0,
            })
        rows.sort(key=lambda r: -(r['grn_count'] or 0))

        total_grns = sum(r['grn_count'] for r in rows)
        total_on_time = sum(r['on_time_count'] for r in rows)
        overall_on_time_pct = round(total_on_time / total_grns * 100, 1) if total_grns else 0
        total_received = sum(r['received_qty'] for r in rows)
        total_rejected = sum(r['rejected_qty'] for r in rows)
        overall_rejection_pct = round(float(total_rejected) / float(total_received) * 100, 1) if total_received else 0

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Receive Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'item_category': item_category.name if item_category else 'All Categories',
        }

        sections = [
            cards_section([
                card('Vendors Evaluated', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Overall On-Time %', fmt_number(overall_on_time_pct), color='success', fmt=FMT_PERCENT),
                card('Overall Rejection %', fmt_number(overall_rejection_pct), color='danger', fmt=FMT_PERCENT),
            ]),
            info_section(info),
            table_section(
                header='Vendor Performance — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'grn_count': 'sum', 'received_qty': 'sum', 'rejected_qty': 'sum'},
                empty_text='No receipts match the selected filters.',
            ),
            note_section(
                'On-time % compares the receipt date against the purchase order\'s single header-level '
                'expected delivery date — there is no per-line promised delivery date in this ERP, so a '
                'multi-line PO delivered with one line late still counts as a whole. Rejection % is the '
                'quantity rejected at goods receipt; QC disposition detail is available on the individual '
                'QC Inspection but is not rolled up here.',
                header='How to read this report',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
