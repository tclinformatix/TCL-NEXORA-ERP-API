"""
E4 — Item Requisition History.

One item across every project and time: every requisition line for it, with
project, date, quantity, rate, value, status and fulfilment. The engine
version of the existing hand-rolled ``item_requisition_history`` export —
that endpoint stays in place for the details-page modal that already calls
it; this is the filter-driven, exportable version for the reports hub.
"""

from django.core.exceptions import ValidationError

from requisition_management.models import RequisitionLineItem
from requisition_management.utils.fulfilment_sync import line_is_delivered

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.9),
    column('requisition_no', 'Requisition No', width=1.3, excel_width=22),
    column('project', 'Project', width=1.3, excel_width=22),
    column('requester', 'Requester', width=1.1, excel_width=18),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('req_qty', 'Req. Qty', FMT_NUMBER, width=0.9),
    column('unit_price', 'Unit Price', FMT_MONEY, width=1.0),
    column('value', 'Value', FMT_MONEY, width=1.0),
    column('delivered', 'Delivered', width=0.8, align='center', excel_width=12),
]


class ItemHistoryReport(BaseRequisitionReport):

    REPORT_NAME = 'Item Requisition History'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Item History'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        item = ctx.resolve_item(params, company)
        if not item:
            raise ValidationError('An item must be selected for this report.')
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(params, default_days=window_days('item-history'))

        requisitions = ctx.base_queryset(company).filter(
            created_at__date__gte=date_from, created_at__date__lte=date_to)
        if project:
            requisitions = requisitions.filter(project=project)

        lines = (RequisitionLineItem.objects
                .filter(requisition__in=requisitions, requisition_item=item)
                .select_related('requisition', 'requisition__project', 'requisition__requested_by')
                .order_by('requisition__created_at'))

        rows = []
        total_qty = ZERO
        total_value = ZERO
        for line in lines:
            req = line.requisition
            total_qty += line.requisition_quantity or ZERO
            total_value += line.line_total or ZERO
            rows.append({
                'date': req.created_at.date() if req.created_at else None,
                'requisition_no': req.requisition_no,
                'project': req.project.short_name or req.project.project_name,
                'requester': getattr(req.requested_by, 'employee_full_name', None) or '—',
                'status': req.get_requisition_status_display(),
                'req_qty': line.requisition_quantity,
                'unit_price': line.unit_price,
                'value': line.line_total,
                'delivered': 'Yes' if line_is_delivered(line) else 'No',
            })

        by_project = {}
        for row in rows:
            entry = by_project.setdefault(row['project'], {'project': row['project'], 'qty': ZERO, 'value': ZERO})
            entry['qty'] += row['req_qty'] or ZERO
            entry['value'] += row['value'] or ZERO

        info = {
            'company': company.company_name,
            'item': f'{item.name} ({item.sku})',
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Created Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
        }

        sections = [
            cards_section([
                card('Requisitions', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Total Qty Requisitioned', fmt_number(total_qty), color='info'),
                card('Total Value', fmt_number(total_value), color='success', excel_sum='value'),
                card('Projects', fmt_int(len(by_project)), color='secondary', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='By Project',
                rows=sorted(by_project.values(), key=lambda r: -r['value']),
                columns=[column('project', 'Project', width=1.6, excel_width=24),
                        column('qty', 'Qty', FMT_NUMBER, width=1.0),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'project', 'value', title='Value by Project'),
                totals={'qty': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Item Requisition History — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'req_qty': 'sum', 'value': 'sum'},
                empty_text='This item has not been requisitioned in the selected period.',
            ),
        ]

        sub_title = f'{item.name} — {fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
