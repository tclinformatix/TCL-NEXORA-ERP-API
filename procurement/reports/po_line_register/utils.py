"""
A2 — PO Line Item Register.

One row per ``PurchaseOrderLineItems`` — the Excel pivot workhorse. Optional
grouped mode (Vendor ▸ PO ▸ Item / Project ▸ Item / PO only) via
``?group_by=``. Project is reached through
``tagged_requisition_line__requisition__project`` (nullable — a direct PO has
none) and unattributed lines are bucketed under
``domain.DIRECT_PO_LABEL`` rather than dropped.
"""

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum, Value
from django.db.models.functions import Coalesce

from ..base import (
    FMT_MONEY, FMT_NUMBER, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, group_row, info_section, subtotal_row, table_section,
)
from ..base.domain import DIRECT_PO_LABEL, line_vendor_name, vendor_line_filter, vendor_name

MAX_ROWS = 6000

DETAIL_COLUMNS = [
    column('po_no', 'PO No', width=1.2, excel_width=20),
    column('vendor', 'Vendor', width=1.4, excel_width=24),
    column('project', 'Project', width=1.2, excel_width=20),
    column('item_name', 'Item', width=1.6, excel_width=28),
    column('category', 'Category', width=1.1, excel_width=18),
    column('ordered_qty', 'Ordered Qty', FMT_NUMBER, width=0.9),
    column('received_qty', 'Received Qty', FMT_NUMBER, width=0.9),
    column('billed_qty', 'Billed Qty', FMT_NUMBER, width=0.9),
    column('pending_qty', 'Pending Qty', FMT_NUMBER, width=0.9,
           formula='={ordered_qty}-{received_qty}'),
    column('unit_price_base', 'Unit Price (Base)', FMT_MONEY, width=1.0),
    column('line_value', 'Line Value (Base)', FMT_MONEY, width=1.2),
]

VALUE_KEYS = ('ordered_qty', 'received_qty', 'billed_qty', 'line_value')

_GROUP_FIELD_LABELS = {
    'vendor-po-item': ['Vendor', 'PO'],
    'project-item': ['Project'],
    'po': ['PO'],
}


def _grouped_rows(rows, level_labels):
    """
    Control-break grouping: ``rows`` must already be sorted by the same key
    tuple used in each row's ``_group``. Emits ``group_row``/``subtotal_row``
    markers around the detail rows, deepest level flushed first, plus a grand
    total — the same shape ``requisition_management``'s grouped registers use.
    """
    if not level_labels:
        return rows

    depth = len(level_labels)
    out = []
    current = [None] * depth
    group_totals = [dict.fromkeys(VALUE_KEYS, ZERO) for _ in range(depth)]
    grand_totals = dict.fromkeys(VALUE_KEYS, ZERO)

    def flush(from_level):
        for lvl in range(depth - 1, from_level - 1, -1):
            if current[lvl] is not None:
                out.append(subtotal_row(
                    f'{level_labels[lvl]} Total — {current[lvl]}',
                    dict(group_totals[lvl]), level=lvl))
                group_totals[lvl] = dict.fromkeys(VALUE_KEYS, ZERO)

    for row in rows:
        keys = row['_group']
        change_level = next((lvl for lvl in range(depth) if keys[lvl] != current[lvl]), None)
        if change_level is not None:
            flush(change_level)
            for lvl in range(change_level, depth):
                current[lvl] = keys[lvl]
                out.append(group_row(str(keys[lvl]), level=lvl))
        out.append(row)
        for lvl in range(depth):
            for k in VALUE_KEYS:
                group_totals[lvl][k] += row.get(k) or ZERO
        for k in VALUE_KEYS:
            grand_totals[k] += row.get(k) or ZERO

    flush(0)
    out.append(subtotal_row('Grand Total', grand_totals, level=0, grand=True))
    return out


class POLineRegisterReport(BaseProcurementReport):

    REPORT_NAME = 'PO Line Item Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'PO Line Register'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        project = ctx.resolve_project(params, company)
        item_category = ctx.resolve_item_category(params, company)
        item_subcategory = ctx.resolve_item_subcategory(params, company)
        item = ctx.resolve_item(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        basis = ctx.po_date_basis(params)
        statuses = ctx.po_status_filter(params)
        group_by = (params.get('group_by') or '').strip().lower()
        search = (params.get('search') or '').strip()

        lines = ctx.base_po_line_queryset(company).filter(
            purchase_order__status__in=statuses)
        basis_field = f"purchase_order__{ctx.po_date_basis_field(basis)}"
        lines = lines.filter(**{f'{basis_field}__gte': date_from, f'{basis_field}__lte': date_to})
        if vendor:
            lines = lines.filter(vendor_line_filter(vendor))
        if project:
            lines = lines.filter(tagged_requisition_line__requisition__project=project)
        if item_category:
            lines = lines.filter(item__sub_category__category=item_category)
        if item_subcategory:
            lines = lines.filter(item__sub_category=item_subcategory)
        if item:
            lines = lines.filter(item=item)
        if search:
            lines = lines.filter(
                Q(purchase_order__po_no__icontains=search) | Q(item__name__icontains=search)
                | Q(item__sku__icontains=search))

        value_expr = ExpressionWrapper(
            F('ordered_quantity') * F('unit_price') * F('purchase_order__exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        lines = lines.annotate(line_value=value_expr)

        totals_full = lines.aggregate(
            line_count=Count('id'),
            ordered_qty=Coalesce(Sum('ordered_quantity'), Value(ZERO)),
            received_qty=Coalesce(Sum('received_quantity'), Value(ZERO)),
            billed_qty=Coalesce(Sum('billed_quantity'), Value(ZERO)),
            line_value=Coalesce(Sum(value_expr), Value(ZERO)),
        )

        by_category = list(
            lines.values('item__sub_category__category__name')
            .annotate(value=Coalesce(Sum(value_expr), Value(ZERO)), qty=Coalesce(Sum('ordered_quantity'), Value(ZERO)))
            .order_by('-value')
        )
        for row in by_category:
            row['category'] = row.pop('item__sub_category__category__name') or 'Uncategorised'

        total_count = lines.count()
        ordered_lines = lines.select_related(
            'purchase_order__supplier', 'challan__supplier', 'item__sub_category__category',
            'tagged_requisition_line__requisition__project',
        ).order_by(
            'purchase_order__supplier__supplier_name', 'purchase_order__po_no', 'item__name',
        )[:MAX_ROWS]

        level_labels = _GROUP_FIELD_LABELS.get(group_by)
        rows = []
        for line in ordered_lines:
            po = line.purchase_order
            req = line.tagged_requisition_line
            req_project = getattr(getattr(req, 'requisition', None), 'project', None) if req else None
            project_label = (req_project.short_name or req_project.project_name) if req_project else DIRECT_PO_LABEL
            row = {
                'po_no': po.po_no,
                'vendor': line_vendor_name(line),
                'project': project_label,
                'item_name': line.item.name,
                'category': getattr(getattr(line.item.sub_category, 'category', None), 'name', None) or '—',
                'ordered_qty': line.ordered_quantity or ZERO,
                'received_qty': line.received_quantity or ZERO,
                'billed_qty': line.billed_quantity or ZERO,
                'pending_qty': (line.ordered_quantity or ZERO) - (line.received_quantity or ZERO),
                'unit_price_base': (line.unit_price or ZERO) * (po.exchange_rate or 1),
                'line_value': line.line_value or ZERO,
            }
            if level_labels:
                if group_by == 'vendor-po-item':
                    row['_group'] = (row['vendor'], row['po_no'])
                elif group_by == 'project-item':
                    row['_group'] = (row['project'],)
                elif group_by == 'po':
                    row['_group'] = (row['po_no'],)
            rows.append(row)
        truncated = total_count > len(rows)

        if level_labels:
            rows.sort(key=lambda r: r['_group'])
            table_rows = _grouped_rows(rows, level_labels)
        else:
            table_rows = rows

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'item_category': item_category.name if item_category else 'All Categories',
            'grouping': level_labels and ' ▸ '.join(level_labels) or 'None (flat)',
            'lines': fmt_int(len(rows)),
        }
        if truncated:
            info['note'] = f'Showing the first {MAX_ROWS:,} of {total_count:,} matching lines.'

        sections = [
            cards_section([
                card('PO Lines', fmt_int(totals_full['line_count'] or 0), color='primary', fmt='int'),
                card('Ordered Qty', fmt_number(totals_full['ordered_qty']), color='info', excel_sum='ordered_qty'),
                card('Total Line Value', fmt_number(totals_full['line_value']), color='success',
                     excel_sum='line_value'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Item Category',
                rows=by_category,
                columns=[
                    column('category', 'Category', width=1.5, excel_width=24),
                    column('qty', 'Ordered Qty', FMT_NUMBER, width=1.0),
                    column('value', 'Value', FMT_MONEY, width=1.2),
                ],
                chart=chart('donut', 'category', 'value', title='Value by Category'),
                share_column='value',
                totals={'qty': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='PO Line Item Register — Detail',
                columns=DETAIL_COLUMNS,
                rows=table_rows,
                totals={'ordered_qty': 'sum', 'received_qty': 'sum', 'billed_qty': 'sum', 'line_value': 'sum'},
                empty_text='No purchase order lines match the selected filters.',
                grouped=bool(level_labels),
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
