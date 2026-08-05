"""
D3 — Pending Procurement (Not Yet Ordered).

Approved lines still short of ``order_status == 'FULLY_ORDERED'`` — what
buying still owes. Pending qty x unit price gives the estimated commitment
still to be placed.
"""

from datetime import date

from requisition_management.models import RequisitionLineItem

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.3, excel_width=22),
    column('project', 'Project', width=1.4, excel_width=22),
    column('item', 'Item', width=1.5, excel_width=26),
    column('category', 'Category', width=1.1, excel_width=18),
    column('pending_qty', 'Pending Qty', FMT_NUMBER, width=1.0),
    column('unit_price', 'Unit Price', FMT_MONEY, width=1.0),
    column('estimated_value', 'Estimated Value', FMT_MONEY, width=1.1),
    column('days_pending', 'Days Pending', FMT_INT, width=1.0),
]


class PendingProcurementReport(BaseRequisitionReport):

    REPORT_NAME = 'Pending Procurement (Not Yet Ordered)'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Pending Procurement'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        item_category = ctx.resolve_item_category(params, company)
        today = date.today()

        requisitions = ctx.base_queryset(company).filter(requisition_status='APPROVED')
        if project:
            requisitions = requisitions.filter(project=project)

        lines = (RequisitionLineItem.objects
                .filter(requisition__in=requisitions)
                .exclude(order_status='FULLY_ORDERED')
                .select_related('requisition', 'requisition__project', 'requisition_item',
                                'requisition_item__sub_category__category'))
        if item_category:
            lines = lines.filter(requisition_item__sub_category__category=item_category)

        rows = []
        total_value = ZERO
        oldest_days = 0
        for line in lines:
            req = line.requisition
            pending_qty = line.get_pending_quantity()
            estimated_value = pending_qty * (line.unit_price or ZERO)
            total_value += estimated_value
            reference_date = (req.requisition_approval_date.date()
                              if req.requisition_approval_date else req.created_at.date())
            days_pending = (today - reference_date).days
            oldest_days = max(oldest_days, days_pending)
            sub_category = line.requisition_item.sub_category
            category = sub_category.category if sub_category else None
            rows.append({
                'requisition_no': req.requisition_no,
                'project': req.project.short_name or req.project.project_name,
                'item': line.requisition_item.name,
                'category': category.name if category else 'Uncategorised',
                'pending_qty': pending_qty,
                'unit_price': line.unit_price,
                'estimated_value': estimated_value,
                'days_pending': days_pending,
            })
        rows.sort(key=lambda r: -r['days_pending'])

        by_project = {}
        for row in rows:
            entry = by_project.setdefault(row['project'], {'project': row['project'], 'lines': 0, 'value': ZERO})
            entry['lines'] += 1
            entry['value'] += row['estimated_value']

        info = {
            'company': company.company_name,
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'item_category': item_category.name if item_category else 'All Categories',
            'as_of': fmt_date(today),
        }

        sections = [
            cards_section([
                card('Lines Pending', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Estimated Value', fmt_number(total_value), color='warning', excel_sum='estimated_value'),
                card('Oldest Pending (Days)', fmt_int(oldest_days), color='danger', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='By Project',
                rows=sorted(by_project.values(), key=lambda r: -r['value']),
                columns=[column('project', 'Project', width=1.6, excel_width=24),
                        column('lines', 'Lines', FMT_INT, width=0.8),
                        column('value', 'Estimated Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'project', 'value', title='Estimated Value by Project'),
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Pending Procurement — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'pending_qty': 'sum', 'estimated_value': 'sum'},
                empty_text='Nothing is currently pending procurement.',
            ),
        ]

        return {'company': company, 'sub_title': 'As at ' + fmt_date(today), 'sections': sections}
