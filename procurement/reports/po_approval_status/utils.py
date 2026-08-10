"""
B4 — PO Approval Status & TAT.

``ERPSignatoryApproval`` over ``PurchaseOrder`` via the GenericFK helper
(``domain.po_signatory_approvals_for``) — current layer, approver and days
pending for every PO awaiting a decision, plus submission-to-approval
turnaround time by approver. Mirrors the pattern of
``requisition_management/reports/approval_status`` and ``approval_tat``, but
for POs rather than requisitions — this view does not exist anywhere else in
the ERP today.
"""

from django.utils.timezone import localtime, now

from ..base import (
    FMT_DATE, FMT_NUMBER, BaseProcurementReport,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.domain import po_signatory_approvals_for, scope_to_company, vendor_name

MAX_ROWS = 4000

PENDING_COLUMNS = [
    column('po_no', 'PO No', width=1.3, excel_width=22),
    column('vendor', 'Vendor', width=1.4, excel_width=24),
    column('layer', 'Current Layer', width=1.3, excel_width=22),
    column('approver', 'Awaiting Approver', width=1.4, excel_width=24),
    column('submitted_at', 'PO Created', FMT_DATE, width=0.9),
    column('days_pending', 'Days Pending', FMT_NUMBER, width=1.0),
]


class POApprovalStatusReport(BaseProcurementReport):

    REPORT_NAME = 'PO Approval Status & TAT'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'PO Approval Status'

    def build(self, params):
        from procurement.purchase_order.models import PurchaseOrder

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        approver = ctx.resolve_employee(params, company, key='approver')
        date_from, date_to = ctx.date_range(params, default_days=90)

        pos = scope_to_company(PurchaseOrder.objects.all(), company).filter(
            created_at__date__gte=date_from, created_at__date__lte=date_to,
        ).select_related('supplier')
        if vendor:
            pos = pos.filter(supplier=vendor)

        approvals = po_signatory_approvals_for(pos).select_related('layer', 'action_by')
        if approver:
            approvals = approvals.filter(role_approvers=approver)

        # ``task_object_id`` is a plain CharField holding the stringified PK —
        # key the lookup map by string form to match it.
        po_map = {str(po.pk): po for po in pos}
        today = localtime(now()).date()

        # ── Pending: current layer, still Pending ───────────────────────────
        pending = approvals.filter(status='Pending').order_by('sequence')
        total_pending = pending.count()
        rows = []
        for a in pending[:MAX_ROWS]:
            po = po_map.get(a.task_object_id)
            if not po:
                continue
            rows.append({
                'po_no': po.po_no,
                'vendor': vendor_name(po),
                'layer': getattr(a.layer, 'name', a.role_type or '—'),
                'approver': a.approver_name or '—',
                'submitted_at': po.created_at,
                'days_pending': (today - po.created_at.date()).days,
            })
        truncated = total_pending > len(rows)

        by_approver = {}
        for row in rows:
            entry = by_approver.setdefault(row['approver'], {'approver': row['approver'], 'pending': 0})
            entry['pending'] += 1
        by_approver_rows = sorted(by_approver.values(), key=lambda r: -r['pending'])

        # ── TAT: decided approvals (Approved/Rejected) with an action date ─
        decided = approvals.filter(status__in=('Approved', 'Rejected'), action_at__isnull=False)
        tat_by_approver = {}
        tat_total_days = 0
        tat_count = 0
        for a in decided.select_related('action_by')[:MAX_ROWS]:
            po = po_map.get(a.task_object_id)
            if not po:
                continue
            days = (a.action_at.date() - po.created_at.date()).days
            name = a.action_by_name or getattr(a.action_by, 'employee_full_name', None) or '—'
            entry = tat_by_approver.setdefault(name, {'approver': name, 'decisions': 0, 'total_days': 0})
            entry['decisions'] += 1
            entry['total_days'] += days
            tat_total_days += days
            tat_count += 1
        tat_rows = []
        for entry in tat_by_approver.values():
            tat_rows.append({
                'approver': entry['approver'],
                'decisions': entry['decisions'],
                'avg_days': round(entry['total_days'] / entry['decisions'], 1) if entry['decisions'] else 0,
            })
        tat_rows.sort(key=lambda r: -r['avg_days'])
        avg_tat = round(tat_total_days / tat_count, 1) if tat_count else 0

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (PO Created Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'approver': approver.employee_full_name if approver else 'All Approvers',
        }
        if truncated:
            info['note'] = f'Showing the first {MAX_ROWS:,} of {total_pending:,} pending approvals.'

        sections = [
            cards_section([
                card('POs Pending Approval', fmt_int(total_pending), color='warning', fmt='int'),
                card('Average Approval TAT (Days)', fmt_number(avg_tat), color='info', fmt=FMT_NUMBER),
                card('Decisions in Period', fmt_int(tat_count), color='primary', fmt='int'),
            ]),
            info_section(info),
            breakdown_section(
                header='Pending — By Approver',
                rows=by_approver_rows,
                columns=[
                    column('approver', 'Approver', width=1.6, excel_width=26),
                    column('pending', 'Pending', FMT_NUMBER, width=1.0),
                ],
                chart=chart('bar', 'approver', 'pending', title='Pending by Approver'),
                totals={'pending': 'sum'},
            ),
            breakdown_section(
                header='Approval Turnaround — By Approver',
                rows=tat_rows,
                columns=[
                    column('approver', 'Approver', width=1.6, excel_width=26),
                    column('decisions', 'Decisions', FMT_NUMBER, width=1.0),
                    column('avg_days', 'Avg Days', FMT_NUMBER, width=1.0),
                ],
                totals={'decisions': 'sum'},
            ),
            table_section(
                header='Pending PO Approvals — Detail',
                columns=PENDING_COLUMNS,
                rows=rows,
                totals={'days_pending': 'sum'},
                empty_text='No purchase orders are currently pending approval for the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
