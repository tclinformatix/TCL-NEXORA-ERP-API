"""
Builds the printable context for a material issue receipt PDF.

Line ``unit_cost``/``total_cost`` are the weighted-average valuation snapshot
taken at approval (mirrors the GRN receipt's stance on its own line values) —
never recomputed here.
"""

from decimal import Decimal
from html import escape

from django.core.exceptions import ValidationError

from inventory_management.material_issue.models import MaterialIssue
from inventory_management.reports.base.document_receipt_pdf_export_utils import Markup
from inventory_management.reports.base.text_safety import pdf_safe
from requisition_management.reports.requisition.utils import _attr, _fmt_amount, _fmt_qty
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from .pdf_export_utils import MaterialIssueReceiptPDFExportUtil

_ZERO = Decimal('0.000')
_THREE = Decimal('0.001')


def _dec(value):
    if value is None:
        return _ZERO
    try:
        return Decimal(str(value))
    except Exception:
        return _ZERO


def _item_cell(name, *detail_lines):
    """Item name with its classification set quietly beneath it — mirrors the
    GRN receipt's item cell."""
    parts = [escape(pdf_safe(name or ''))]
    for line in detail_lines:
        if line:
            parts.append(f'<font size="5.5" color="#6b7280">{escape(pdf_safe(line))}</font>')
    return Markup('<br/>'.join(parts))


class MaterialIssueReceiptExportUtils:
    """Assembles the material issue receipt context and hands it to the PDF renderer."""

    PDF_COLUMN_NAMES = [
        'S/L', 'Item', 'UoM', 'Quantity', 'Unit Cost', 'Total Cost',
        'Bin', 'Batch', 'Source',
    ]

    def __init__(self, request):
        self.request = request
        self.sub_header = 'Material Issue Receipt — Outbound Consumption'
        self.info_table_header = 'Issue Information'
        self.line_items_table_header = 'Issued Items'
        self.signatory_header = 'Signatories'

    # ── record fetch ────────────────────────────────────────────────────────

    def _get_issue(self, issue_id):
        try:
            return MaterialIssue.objects.select_related(
                'company', 'warehouse', 'project', 'cost_center', 'requisition',
                'issued_by', 'approved_by', 'rejected_by', 'created_by',
                'last_updated_by', 'journal_entry', 'purchase_order', 'source_grn',
                'reversal_of',
            ).prefetch_related(
                'line_items__item__sub_category__category',
                'line_items__item__base_uom',
                'line_items__bin', 'line_items__batch',
                'line_items__grn_line__grn',
                'line_items__purchase_order_line__purchase_order',
            ).get(pk=issue_id)
        except (MaterialIssue.DoesNotExist, ValueError, TypeError):
            raise ValidationError(f'Material Issue {issue_id} does not exist.')

    # ── signatories ─────────────────────────────────────────────────────────

    def _signatories(self, issue):
        """A signature box for every approver in the issue's signatory layers —
        see the identical rationale in the GRN receipt's ``_signatories``."""
        try:
            details = ERPSignatoryApprovalUtils.get_signatory_details(
                self.request, issue, all_false=True,
            ) or {}
        except Exception:
            return []

        boxes = []
        for sequence in sorted(details.keys()):
            for approval in details[sequence]:
                approver = approval.get('sequence_approver_informtion') or {}
                actioner = approval.get('action_by_information') or {}
                status = approval.get('status') or 'Pending'
                signer = actioner if (status != 'Pending' and actioner) else approver

                boxes.append({
                    'status': status,
                    'full_name': signer.get('full_name') or '',
                    'id': signer.get('id') or '',
                    'designation_title': signer.get('designation_title') or '',
                    'department_name': signer.get('department_name') or '',
                    'comments': approver.get('comments') or '',
                    'action_at': approval.get('action_at') or '',
                })

        boxes.reverse()
        return boxes

    # ── context ─────────────────────────────────────────────────────────────

    @staticmethod
    def _line_source(line):
        """Which receipt/order a line's stock is traceable to, if any.

        Commingled weighted-average stock is UNTRACEABLE by design (see the model
        docstring on `source_link_basis`) — printing nothing is the honest
        answer, not a guess.
        """
        if line.grn_line_id:
            grn_no = _attr(line, 'grn_line', 'grn', 'grn_no')
            if grn_no:
                return f'GRN {grn_no}'
        if line.purchase_order_line_id:
            po_no = _attr(line, 'purchase_order_line', 'purchase_order', 'po_no')
            if po_no:
                return f'PO {po_no}'
        return '—'

    def _build_context(self, issue_id):
        issue = self._get_issue(issue_id)
        company = issue.company

        lines = list(issue.line_items.all().order_by('line_no'))

        pdf_rows = []
        total_cost = _ZERO
        total_quantity = _ZERO
        uoms = set()

        for idx, line in enumerate(lines, start=1):
            item = line.item
            quantity = _dec(line.quantity)
            unit_cost = _dec(line.unit_cost)
            line_total = _dec(line.total_cost)

            uom = _attr(item, 'base_uom', 'symbol')
            uoms.add(uom or '')

            category = _attr(item, 'sub_category', 'category', 'name')
            sub_category = _attr(item, 'sub_category', 'name')
            classification = ' / '.join(p for p in (category, sub_category) if p)
            sku = _attr(item, 'sku')

            bin_label = _attr(line, 'bin', 'code') or _attr(line, 'bin', 'name')
            batch_no = _attr(line, 'batch', 'batch_number')

            pdf_rows.append({
                f'{idx}': {
                    'S/L': idx,
                    'Item': _item_cell(
                        _attr(item, 'name'),
                        f'SKU: {sku}' if sku else '',
                        classification,
                    ),
                    'UoM': uom,
                    'Quantity': _fmt_qty(quantity),
                    'Unit Cost': _fmt_amount(unit_cost),
                    'Total Cost': _fmt_amount(line_total),
                    'Bin': bin_label or '—',
                    'Batch': batch_no or '—',
                    'Source': self._line_source(line),
                }
            })

            total_cost += line_total
            total_quantity += quantity

        # Adding quantities across mixed units of measure produces a meaningless
        # number, so the quantity total is only reported when every line shares
        # one unit — same rule the GRN receipt uses.
        uom_uniform = len(uoms) == 1

        line_totals = {'Total Cost': _fmt_amount(total_cost)}
        if uom_uniform:
            line_totals['Quantity'] = _fmt_qty(total_quantity)

        return {
            'issue': issue,
            'company': company,
            'title': _attr(company, 'company_name') or 'Material Issue Receipt',
            'company_reference_id': _attr(company, 'reference_id'),
            'document_title': f'Material Issue Receipt {issue.issue_no}',
            'info_data': self._info_data(issue, company),
            'info_table_header': self.info_table_header,
            'column_names': self.PDF_COLUMN_NAMES,
            'line_items': pdf_rows,
            'line_items_table_header': self.line_items_table_header,
            'line_totals': line_totals,
            'totals_rows': self._totals_rows(issue, total_cost),
            'signatory_header': self.signatory_header,
            'notes': self._notes(issue, uom_uniform),
            'file_name': (f'Material-Issue-{issue.issue_no}' if issue.issue_no
                         else f'Material-Issue-{issue_id}'),
        }

    def _info_data(self, issue, company):
        warehouse_code = _attr(issue, 'warehouse', 'code')
        warehouse_name = _attr(issue, 'warehouse', 'name')

        info = {
            'issue_no': issue.issue_no or '',
            'status': (issue.get_status_display() or '').upper(),
            'issue_date': issue.issue_date.strftime('%d-%m-%Y') if issue.issue_date else '',
            'company': _attr(company, 'company_name'),
            'warehouse': f'{warehouse_name} ({warehouse_code})' if warehouse_code else warehouse_name,
        }
        if issue.is_reversed:
            info['reversed'] = 'YES'

        info['project'] = _attr(issue, 'project', 'project_name')
        info['cost_center'] = _attr(issue, 'cost_center', 'cost_center_name')

        if issue.requisition_id:
            info['requisition_no'] = _attr(issue, 'requisition', 'requisition_no')
        if issue.source_grn_id:
            info['source_grn_no'] = _attr(issue, 'source_grn', 'grn_no')
        if issue.purchase_order_id:
            info['purchase_order_no'] = _attr(issue, 'purchase_order', 'po_no')

        info['issued_by'] = _attr(issue, 'issued_by', 'employee_full_name')
        info['created_by'] = _attr(issue, 'created_by', 'employee_full_name')
        info['created_at'] = issue.created_at.strftime('%d-%m-%Y') if issue.created_at else ''

        if issue.approved_at:
            info['approved_by'] = _attr(issue, 'approved_by', 'employee_full_name')
            info['approved_at'] = issue.approved_at.strftime('%d-%m-%Y %I:%M %p')
        if issue.rejected_at:
            info['rejected_by'] = _attr(issue, 'rejected_by', 'employee_full_name')
            info['rejected_at'] = issue.rejected_at.strftime('%d-%m-%Y %I:%M %p')

        if issue.journal_entry_id:
            voucher = _attr(issue, 'journal_entry', 'doc_no') or 'Not yet numbered'
            voucher_status = _attr(issue, 'journal_entry', 'status')
            info['accounting_voucher'] = (
                f'{voucher} ({voucher_status})' if voucher_status else voucher)

        if issue.reversal_of_id:
            info['reversal_note'] = f'Reversal of {_attr(issue, "reversal_of", "issue_no")}'
        if issue.rejection_reason:
            info['rejection_reason'] = issue.rejection_reason
        if issue.purpose:
            info['purpose'] = issue.purpose
        if issue.remarks:
            info['remarks'] = issue.remarks

        return info

    def _totals_rows(self, issue, total_cost):
        rows = [('TOTAL VALUE ISSUED (BASE)', _fmt_amount(total_cost), True)]

        posted = _dec(issue.issue_value_base)
        if posted > _ZERO and abs(posted - total_cost) > _THREE:
            rows.append(('Posted to GL on Approval (Base)', _fmt_amount(posted), False))
        return rows

    @staticmethod
    def _notes(issue, uom_uniform):
        notes = [
            'Consumption is valued at the warehouse weighted-average cost at approval and '
            'posted Dr COGS/expense (by cost center) / Cr Inventory.'
        ]
        if not uom_uniform:
            notes.append(
                'Quantity totals are omitted: the lines use more than one unit of measure.'
            )
        if issue.is_reversed:
            notes.append(
                'This issue has been reversed. Its stock and accounting effects have been '
                'unwound; the record is retained for audit.'
            )
        return notes

    # ── entry point ─────────────────────────────────────────────────────────

    def generate_pdf(self, issue_id):
        context = self._build_context(issue_id)
        context['signature_boxes'] = self._signatories(context['issue'])

        pdf_util = MaterialIssueReceiptPDFExportUtil(
            request=self.request,
            title=context['title'],
            sub_header=self.sub_header,
            company_reference_id=context['company_reference_id'],
        )
        return pdf_util.generate_receipt_pdf(
            file_name=context['file_name'],
            context=context,
        )
