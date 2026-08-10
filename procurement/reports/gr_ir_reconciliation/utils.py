"""
B5 — GR-IR Reconciliation.

A section-report wrapper around ``procurement.reports.payables.utils
.PayablesReportUtils.gr_ir_reconciliation`` — per vendor and PO, goods/landed
value received vs billed and the outstanding GR-IR clearing balance. Reuses
the existing computation rather than recomputing it, same as
``vendor_outstanding``.
"""

from ..base import (
    FMT_MONEY, BaseProcurementReport, ZERO,
    card, cards_section, column, fmt_int, fmt_number, info_section, table_section,
)

DETAIL_COLUMNS = [
    column('supplier_name', 'Vendor', width=1.6, excel_width=26),
    column('po_no', 'PO No', width=1.2, excel_width=20),
    column('grn_no', 'GRN No', width=1.2, excel_width=20),
    column('received', 'Received (Goods + Landed)', FMT_MONEY, width=1.2),
    column('billed', 'Billed', FMT_MONEY, width=1.1),
    column('outstanding', 'Outstanding (GR-IR)', FMT_MONEY, width=1.2,
           formula='={received}-{billed}'),
    column('status', 'Payable Status', width=1.0, align='center', excel_width=16),
]


class GRIRReconciliationReport(BaseProcurementReport):

    REPORT_NAME = 'GR-IR Reconciliation'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'GR-IR Reconciliation'

    def build(self, params):
        from procurement.reports.payables.utils import PayablesReportUtils

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        project = ctx.resolve_project(params, company)

        data = PayablesReportUtils(self.request).gr_ir_reconciliation(
            supplier_id=str(vendor.pk) if vendor else None)

        rows = data['rows']
        totals = data['totals']
        if project:
            from procurement.purchase_order.models import PurchaseOrder
            po_nos_in_project = set(
                PurchaseOrder.objects.filter(
                    company=company,
                    line_items__tagged_requisition_line__requisition__project=project,
                ).values_list('po_no', flat=True)
            )
            rows = [r for r in rows if r['po_no'] in po_nos_in_project]
            totals = {
                'received': sum((r['received'] for r in rows), ZERO),
                'billed': sum((r['billed'] for r in rows), ZERO),
                'outstanding': sum((r['outstanding'] for r in rows), ZERO),
            }

        info = {
            'company': company.company_name,
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
        }

        sections = [
            cards_section([
                card('PO/GRN Pairs with GR-IR Activity', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Total Received', fmt_number(totals['received']), color='info', excel_sum='received'),
                card('Total Billed', fmt_number(totals['billed']), color='success', excel_sum='billed'),
                card('Outstanding GR-IR', fmt_number(totals['outstanding']), color='warning',
                     excel_sum='outstanding'),
            ]),
            info_section(info),
            table_section(
                header='GR-IR Reconciliation — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'received': 'sum', 'billed': 'sum', 'outstanding': 'sum'},
                empty_text='No GR-IR activity matches the selected filters.',
            ),
        ]

        return {'company': company, 'sub_title': 'Goods Received vs Invoiced', 'sections': sections}
