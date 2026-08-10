"""
A5 — Purchase Commitment.

Financial commitment made via approved purchase orders before invoicing.
Committed = sum of base-currency line value on POs whose status is in
``COMMITTED_PO_STATES``. Invoiced = sum of ``VendorBillLineItem.line_total``
tagged back to those PO lines. Open commitment (not yet invoiced) and GR-IR
(received but not yet invoiced) both fall out of the same three numbers.
"""

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Coalesce

from ..base import (
    FMT_MONEY, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section,
)
from ..base.domain import COMMITTED_PO_STATES, DIRECT_PO_LABEL


class CommitmentReport(BaseProcurementReport):

    REPORT_NAME = 'Purchase Commitment'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Commitment'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        project = ctx.resolve_project(params, company)
        item_category = ctx.resolve_item_category(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        basis = ctx.po_date_basis(params)

        lines = ctx.base_po_line_queryset(company).filter(
            purchase_order__status__in=COMMITTED_PO_STATES)
        basis_field = f"purchase_order__{ctx.po_date_basis_field(basis)}"
        lines = lines.filter(**{f'{basis_field}__gte': date_from, f'{basis_field}__lte': date_to})
        if vendor:
            lines = lines.filter(purchase_order__supplier=vendor)
        if project:
            lines = lines.filter(tagged_requisition_line__requisition__project=project)
        if item_category:
            lines = lines.filter(item__sub_category__category=item_category)

        committed_expr = ExpressionWrapper(
            F('ordered_quantity') * F('unit_price') * F('purchase_order__exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        received_expr = ExpressionWrapper(
            F('received_quantity') * F('unit_price') * F('purchase_order__exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        billed_expr = ExpressionWrapper(
            F('billed_quantity') * F('unit_price') * F('purchase_order__exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        lines = lines.annotate(committed=committed_expr, received=received_expr, billed=billed_expr)

        totals = lines.aggregate(
            committed=Coalesce(Sum(committed_expr), Value(ZERO)),
            received=Coalesce(Sum(received_expr), Value(ZERO)),
            billed=Coalesce(Sum(billed_expr), Value(ZERO)),
            po_count=Count('purchase_order', distinct=True),
        )
        open_commitment = totals['committed'] - totals['billed']
        gr_ir = totals['received'] - totals['billed']

        by_vendor_raw = (
            lines.values('purchase_order__supplier__supplier_name')
            .annotate(
                committed=Coalesce(Sum(committed_expr), Value(ZERO)),
                billed=Coalesce(Sum(billed_expr), Value(ZERO)),
            ).order_by('-committed')
        )
        by_vendor = []
        for row in by_vendor_raw:
            name = row['purchase_order__supplier__supplier_name'] or '— (vendor unassigned)'
            by_vendor.append({
                'vendor': name, 'committed': row['committed'], 'billed': row['billed'],
                'open': row['committed'] - row['billed'],
            })

        by_category_raw = (
            lines.values('item__sub_category__category__name')
            .annotate(committed=Coalesce(Sum(committed_expr), Value(ZERO)))
            .order_by('-committed')
        )
        by_category = [
            {'category': row['item__sub_category__category__name'] or 'Uncategorised',
             'committed': row['committed']}
            for row in by_category_raw
        ]

        by_project_raw = (
            lines.values('tagged_requisition_line__requisition__project__project_name',
                        'tagged_requisition_line__requisition__project__short_name')
            .annotate(committed=Coalesce(Sum(committed_expr), Value(ZERO)))
            .order_by('-committed')
        )
        by_project = []
        for row in by_project_raw:
            name = row['tagged_requisition_line__requisition__project__short_name'] \
                or row['tagged_requisition_line__requisition__project__project_name'] \
                or DIRECT_PO_LABEL
            by_project.append({'project': name, 'committed': row['committed']})

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.replace("_", " ").title()} Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'item_category': item_category.name if item_category else 'All Categories',
            'committed_po_states': ', '.join(COMMITTED_PO_STATES),
        }

        sections = [
            cards_section([
                card('Committed POs', fmt_int(totals['po_count']), color='primary', fmt='int'),
                card('Total Committed Value', fmt_number(totals['committed']), color='info',
                     excel_sum='committed'),
                card('Received, Not Invoiced (GR-IR)', fmt_number(gr_ir), color='warning'),
                card('Open Commitment (Not Invoiced)', fmt_number(open_commitment), color='danger'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Vendor',
                rows=by_vendor,
                columns=[
                    column('vendor', 'Vendor', width=1.6, excel_width=26),
                    column('committed', 'Committed', FMT_MONEY, width=1.1),
                    column('billed', 'Invoiced', FMT_MONEY, width=1.1),
                    column('open', 'Open', FMT_MONEY, width=1.1),
                ],
                chart=chart('donut', 'vendor', 'committed', title='Committed Value by Vendor'),
                share_column='committed',
                totals={'committed': 'sum', 'billed': 'sum', 'open': 'sum'},
            ),
            breakdown_section(
                header='By Project',
                rows=by_project,
                columns=[
                    column('project', 'Project', width=1.6, excel_width=26),
                    column('committed', 'Committed', FMT_MONEY, width=1.2),
                ],
                chart=chart('bar', 'project', 'committed', title='Committed Value by Project'),
                totals={'committed': 'sum'},
            ),
            breakdown_section(
                header='By Item Category',
                rows=by_category,
                columns=[
                    column('category', 'Category', width=1.6, excel_width=26),
                    column('committed', 'Committed', FMT_MONEY, width=1.2),
                ],
                chart=chart('donut', 'category', 'committed', title='Committed Value by Category'),
                share_column='committed',
                totals={'committed': 'sum'},
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
