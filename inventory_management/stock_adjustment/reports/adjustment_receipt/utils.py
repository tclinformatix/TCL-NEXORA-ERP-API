"""
Builds the printable context for a stock adjustment receipt PDF.

Each line's ``total_cost`` is a magnitude, not a signed value — `direction`
(IN/OUT) carries the sign. The net total printed on the receipt mirrors
`StockAdjustment.adjustment_value_base`'s own definition (IN minus OUT) so the
two never disagree.
"""

from decimal import Decimal
from html import escape

from django.core.exceptions import ValidationError

from inventory_management.reports.base.document_receipt_pdf_export_utils import Markup
from inventory_management.reports.base.text_safety import pdf_safe
from inventory_management.stock_adjustment.models import AdjustmentDirection, StockAdjustment
from requisition_management.reports.requisition.utils import _attr, _fmt_amount, _fmt_qty
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from .pdf_export_utils import StockAdjustmentReceiptPDFExportUtil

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


class StockAdjustmentReceiptExportUtils:
    """Assembles the stock adjustment receipt context and hands it to the PDF renderer."""

    PDF_COLUMN_NAMES = [
        'S/L', 'Item', 'UoM', 'Direction', 'Quantity', 'Unit Cost', 'Total Cost',
        'Bin', 'Batch',
    ]

    def __init__(self, request):
        self.request = request
        self.sub_header = 'Stock Adjustment Receipt — On-Hand Correction'
        self.info_table_header = 'Adjustment Information'
        self.line_items_table_header = 'Adjusted Items'
        self.signatory_header = 'Signatories'

    # ── record fetch ────────────────────────────────────────────────────────

    def _get_adjustment(self, adjustment_id):
        try:
            return StockAdjustment.objects.select_related(
                'company', 'warehouse', 'cost_center', 'physical_count',
                'approved_by', 'rejected_by', 'created_by', 'last_updated_by',
                'journal_entry', 'reversal_of',
            ).prefetch_related(
                'line_items__item__sub_category__category',
                'line_items__item__base_uom',
                'line_items__bin', 'line_items__batch',
            ).get(pk=adjustment_id)
        except (StockAdjustment.DoesNotExist, ValueError, TypeError):
            raise ValidationError(f'Stock Adjustment {adjustment_id} does not exist.')

    # ── signatories ─────────────────────────────────────────────────────────

    def _signatories(self, adjustment):
        """A signature box for every approver in the adjustment's signatory
        layers — see the identical rationale in the GRN receipt's ``_signatories``."""
        try:
            details = ERPSignatoryApprovalUtils.get_signatory_details(
                self.request, adjustment, all_false=True,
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

    def _build_context(self, adjustment_id):
        adjustment = self._get_adjustment(adjustment_id)
        company = adjustment.company

        lines = list(adjustment.line_items.all().order_by('line_no'))

        pdf_rows = []
        net_value = _ZERO
        total_in_qty = _ZERO
        total_out_qty = _ZERO
        uoms = set()

        for idx, line in enumerate(lines, start=1):
            item = line.item
            quantity = _dec(line.quantity)
            unit_cost = _dec(line.unit_cost)
            line_total = _dec(line.total_cost)
            is_in = line.direction == AdjustmentDirection.IN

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
                    'Direction': line.get_direction_display(),
                    'Quantity': _fmt_qty(quantity),
                    'Unit Cost': _fmt_amount(unit_cost),
                    'Total Cost': _fmt_amount(line_total),
                    'Bin': bin_label or '—',
                    'Batch': batch_no or '—',
                }
            })

            net_value += line_total if is_in else -line_total
            if is_in:
                total_in_qty += quantity
            else:
                total_out_qty += quantity

        # Adding quantities across mixed units of measure produces a meaningless
        # number, so the quantity total is only reported when every line shares
        # one unit — same rule the GRN receipt uses. IN and OUT are kept apart
        # rather than netted: a "0" net quantity would hide that stock moved in
        # both directions.
        uom_uniform = len(uoms) == 1

        line_totals = {'Total Cost': _fmt_amount(net_value)}

        return {
            'adjustment': adjustment,
            'company': company,
            'title': _attr(company, 'company_name') or 'Stock Adjustment Receipt',
            'company_reference_id': _attr(company, 'reference_id'),
            'document_title': f'Stock Adjustment Receipt {adjustment.adjustment_no}',
            'info_data': self._info_data(adjustment, company),
            'info_table_header': self.info_table_header,
            'column_names': self.PDF_COLUMN_NAMES,
            'line_items': pdf_rows,
            'line_items_table_header': self.line_items_table_header,
            'line_totals': line_totals,
            'totals_rows': self._totals_rows(
                adjustment, net_value, total_in_qty, total_out_qty, uom_uniform),
            'signatory_header': self.signatory_header,
            'notes': self._notes(adjustment),
            'file_name': (f'Stock-Adjustment-{adjustment.adjustment_no}' if adjustment.adjustment_no
                         else f'Stock-Adjustment-{adjustment_id}'),
        }

    def _info_data(self, adjustment, company):
        warehouse_code = _attr(adjustment, 'warehouse', 'code')
        warehouse_name = _attr(adjustment, 'warehouse', 'name')

        info = {
            'adjustment_no': adjustment.adjustment_no or '',
            'status': (adjustment.get_status_display() or '').upper(),
            'adjustment_date': (adjustment.adjustment_date.strftime('%d-%m-%Y')
                                if adjustment.adjustment_date else ''),
            'company': _attr(company, 'company_name'),
            'warehouse': f'{warehouse_name} ({warehouse_code})' if warehouse_code else warehouse_name,
            'reason_code': (adjustment.get_reason_code_display() or '').upper(),
        }
        if adjustment.is_reversed:
            info['reversed'] = 'YES'

        info['cost_center'] = _attr(adjustment, 'cost_center', 'cost_center_name')
        if adjustment.physical_count_id:
            info['physical_count_no'] = _attr(adjustment, 'physical_count', 'count_no')

        info['created_by'] = _attr(adjustment, 'created_by', 'employee_full_name')
        info['created_at'] = (adjustment.created_at.strftime('%d-%m-%Y')
                              if adjustment.created_at else '')

        if adjustment.approved_at:
            info['approved_by'] = _attr(adjustment, 'approved_by', 'employee_full_name')
            info['approved_at'] = adjustment.approved_at.strftime('%d-%m-%Y %I:%M %p')
        if adjustment.rejected_at:
            info['rejected_by'] = _attr(adjustment, 'rejected_by', 'employee_full_name')
            info['rejected_at'] = adjustment.rejected_at.strftime('%d-%m-%Y %I:%M %p')

        if adjustment.journal_entry_id:
            voucher = _attr(adjustment, 'journal_entry', 'doc_no') or 'Not yet numbered'
            voucher_status = _attr(adjustment, 'journal_entry', 'status')
            info['accounting_voucher'] = (
                f'{voucher} ({voucher_status})' if voucher_status else voucher)

        if adjustment.reversal_of_id:
            info['reversal_note'] = (
                f'Reversal of {_attr(adjustment, "reversal_of", "adjustment_no")}')
        if adjustment.rejection_reason:
            info['rejection_reason'] = adjustment.rejection_reason
        if adjustment.reason:
            info['reason'] = adjustment.reason
        if adjustment.remarks:
            info['remarks'] = adjustment.remarks

        return info

    def _totals_rows(self, adjustment, net_value, total_in_qty, total_out_qty, uom_uniform):
        rows = []
        if uom_uniform:
            if total_in_qty > _ZERO:
                rows.append(('Total Written On (IN)', _fmt_qty(total_in_qty), False))
            if total_out_qty > _ZERO:
                rows.append(('Total Written Off (OUT)', _fmt_qty(total_out_qty), False))
        rows.append(('NET VALUE ADJUSTED (BASE)', _fmt_amount(net_value), True))

        posted = _dec(adjustment.adjustment_value_base)
        if abs(posted) > _ZERO and abs(posted - net_value) > _THREE:
            rows.append(('Posted to GL on Approval (Base)', _fmt_amount(posted), False))
        return rows

    @staticmethod
    def _notes(adjustment):
        notes = [
            'Posts Dr/Cr against the item category’s adjustment account, tagged to the '
            'cost center above.',
        ]
        if adjustment.is_loss_reason:
            notes.append(
                'This reason code may only write stock off (loss); a line writing stock on '
                'under this reason would be an accounting inconsistency.'
            )
        if adjustment.is_reversed:
            notes.append(
                'This adjustment has been reversed. Its stock and accounting effects have '
                'been unwound; the record is retained for audit.'
            )
        return notes

    # ── entry point ─────────────────────────────────────────────────────────

    def generate_pdf(self, adjustment_id):
        context = self._build_context(adjustment_id)
        context['signature_boxes'] = self._signatories(context['adjustment'])

        pdf_util = StockAdjustmentReceiptPDFExportUtil(
            request=self.request,
            title=context['title'],
            sub_header=self.sub_header,
            company_reference_id=context['company_reference_id'],
        )
        return pdf_util.generate_receipt_pdf(
            file_name=context['file_name'],
            context=context,
        )
