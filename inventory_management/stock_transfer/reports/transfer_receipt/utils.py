"""
Builds the printable context for a stock transfer note PDF.

Everything the document asserts is read straight off the record — a transfer's
line ``unit_cost``/``total_cost`` are the valuation snapshot taken at approval
(the source warehouse weighted-average cost), so the receipt cannot disagree with
what was actually posted.
"""

from decimal import Decimal
from html import escape

from django.core.exceptions import ValidationError

from inventory_management.reports.base.document_receipt_pdf_export_utils import Markup
from inventory_management.reports.base.text_safety import pdf_safe
from inventory_management.stock_transfer.models import StockTransfer
from requisition_management.reports.requisition.utils import _attr, _fmt_amount, _fmt_qty
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from .pdf_export_utils import StockTransferReceiptPDFExportUtil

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
    GRN receipt's item cell. Returns :class:`Markup`; each input is escaped here
    so an item called "Bolt <M8> & nut" isn't read as markup."""
    parts = [escape(pdf_safe(name or ''))]
    for line in detail_lines:
        if line:
            parts.append(f'<font size="5.5" color="#6b7280">{escape(pdf_safe(line))}</font>')
    return Markup('<br/>'.join(parts))


class StockTransferReceiptExportUtils:
    """Assembles the stock transfer receipt context and hands it to the PDF renderer."""

    PDF_COLUMN_NAMES = [
        'S/L', 'Item', 'UoM', 'Quantity', 'Unit Cost', 'Total Cost',
        'Source Bin', 'Dest. Bin', 'Batch',
    ]

    def __init__(self, request):
        self.request = request
        self.sub_header = 'Stock Transfer Note — Inter-Warehouse Transfer'
        self.info_table_header = 'Transfer Information'
        self.line_items_table_header = 'Transferred Items'
        self.signatory_header = 'Signatories'

    # ── record fetch ────────────────────────────────────────────────────────

    def _get_transfer(self, transfer_id):
        try:
            return StockTransfer.objects.select_related(
                'company', 'source_warehouse', 'destination_warehouse', 'transferred_by',
                'approved_by', 'rejected_by', 'created_by', 'last_updated_by',
                'requisition', 'journal_entry', 'reversal_of',
            ).prefetch_related(
                'line_items__item__sub_category__category',
                'line_items__item__base_uom',
                'line_items__source_bin', 'line_items__destination_bin',
                'line_items__batch',
            ).get(pk=transfer_id)
        except (StockTransfer.DoesNotExist, ValueError, TypeError):
            raise ValidationError(f'Stock Transfer {transfer_id} does not exist.')

    # ── signatories ─────────────────────────────────────────────────────────

    def _signatories(self, transfer):
        """A signature box for every approver in the transfer's signatory layers.

        Every layer is printed, not just the actioned ones — see the identical
        rationale in the GRN receipt's ``_signatories``.
        """
        try:
            details = ERPSignatoryApprovalUtils.get_signatory_details(
                self.request, transfer, all_false=True,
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
    def _warehouse_label(warehouse):
        if not warehouse:
            return ''
        code = _attr(warehouse, 'code')
        name = _attr(warehouse, 'name')
        return f'{name} ({code})' if code else name

    def _build_context(self, transfer_id):
        transfer = self._get_transfer(transfer_id)
        company = transfer.company

        lines = list(transfer.line_items.all().order_by('line_no'))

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

            source_bin = _attr(line, 'source_bin', 'code') or _attr(line, 'source_bin', 'name')
            destination_bin = (_attr(line, 'destination_bin', 'code')
                               or _attr(line, 'destination_bin', 'name'))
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
                    'Source Bin': source_bin or '—',
                    'Dest. Bin': destination_bin or '—',
                    'Batch': batch_no or '—',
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
            'transfer': transfer,
            'company': company,
            'title': _attr(company, 'company_name') or 'Stock Transfer Note',
            'company_reference_id': _attr(company, 'reference_id'),
            'document_title': f'Stock Transfer Note {transfer.transfer_no}',
            'info_data': self._info_data(transfer, company),
            'info_table_header': self.info_table_header,
            'column_names': self.PDF_COLUMN_NAMES,
            'line_items': pdf_rows,
            'line_items_table_header': self.line_items_table_header,
            'line_totals': line_totals,
            'totals_rows': self._totals_rows(transfer, total_cost),
            'signatory_header': self.signatory_header,
            'notes': self._notes(transfer, uom_uniform),
            'file_name': (f'Stock-Transfer-{transfer.transfer_no}' if transfer.transfer_no
                         else f'Stock-Transfer-{transfer_id}'),
        }

    def _info_data(self, transfer, company):
        info = {
            'transfer_no': transfer.transfer_no or '',
            'status': (transfer.get_status_display() or '').upper(),
            'transfer_date': (transfer.transfer_date.strftime('%d-%m-%Y')
                             if transfer.transfer_date else ''),
            'company': _attr(company, 'company_name'),
            'source_warehouse': self._warehouse_label(transfer.source_warehouse),
            'destination_warehouse': self._warehouse_label(transfer.destination_warehouse),
        }
        if transfer.is_reversed:
            info['reversed'] = 'YES'

        info['transferred_by'] = _attr(transfer, 'transferred_by', 'employee_full_name')
        if transfer.requisition_id:
            info['requisition_no'] = _attr(transfer, 'requisition', 'requisition_no')

        info['created_by'] = _attr(transfer, 'created_by', 'employee_full_name')
        info['created_at'] = transfer.created_at.strftime('%d-%m-%Y') if transfer.created_at else ''

        if transfer.approved_at:
            info['approved_by'] = _attr(transfer, 'approved_by', 'employee_full_name')
            info['approved_at'] = transfer.approved_at.strftime('%d-%m-%Y %I:%M %p')
        if transfer.rejected_at:
            info['rejected_by'] = _attr(transfer, 'rejected_by', 'employee_full_name')
            info['rejected_at'] = transfer.rejected_at.strftime('%d-%m-%Y %I:%M %p')

        if transfer.journal_entry_id:
            # A voucher only gets its doc_no when it is posted, so an unposted
            # one has to be described rather than printed as a bare "(DRAFT)".
            voucher = _attr(transfer, 'journal_entry', 'doc_no') or 'Not yet numbered'
            voucher_status = _attr(transfer, 'journal_entry', 'status')
            info['accounting_voucher'] = (
                f'{voucher} ({voucher_status})' if voucher_status else voucher)

        if transfer.reversal_of_id:
            info['reversal_note'] = f'Reversal of {_attr(transfer, "reversal_of", "transfer_no")}'
        if transfer.rejection_reason:
            info['rejection_reason'] = transfer.rejection_reason
        if transfer.reason:
            info['reason'] = transfer.reason
        if transfer.remarks:
            info['remarks'] = transfer.remarks

        return info

    def _totals_rows(self, transfer, total_cost):
        rows = [('TOTAL VALUE TRANSFERRED (BASE)', _fmt_amount(total_cost), True)]

        # `transfer_value_base` is what was actually posted at approval. Print it
        # alongside rather than instead of the computed total only when it
        # diverges — a difference is a real finding and must not be hidden by
        # silently preferring one figure, but repeating an identical number in
        # both rows is just noise.
        posted = _dec(transfer.transfer_value_base)
        if posted > _ZERO and abs(posted - total_cost) > _THREE:
            rows.append(('Posted to GL on Approval (Base)', _fmt_amount(posted), False))
        return rows

    @staticmethod
    def _notes(transfer, uom_uniform):
        notes = [
            'Value is preserved at the source warehouse weighted-average cost — this '
            'transfer has no net impact on the company inventory account; only the '
            'per-warehouse subledger shifts.'
        ]
        if not uom_uniform:
            notes.append(
                'Quantity totals are omitted: the lines use more than one unit of measure.'
            )
        if transfer.is_reversed:
            notes.append(
                'This transfer has been reversed. Its stock and accounting effects have '
                'been unwound; the record is retained for audit.'
            )
        return notes

    # ── entry point ─────────────────────────────────────────────────────────

    def generate_pdf(self, transfer_id):
        context = self._build_context(transfer_id)
        context['signature_boxes'] = self._signatories(context['transfer'])

        pdf_util = StockTransferReceiptPDFExportUtil(
            request=self.request,
            title=context['title'],
            sub_header=self.sub_header,
            company_reference_id=context['company_reference_id'],
        )
        return pdf_util.generate_receipt_pdf(
            file_name=context['file_name'],
            context=context,
        )
