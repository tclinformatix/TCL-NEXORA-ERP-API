"""
Builds the printable context for a QC inspection report PDF.

A QC inspection has no monetary total to report — its line-level disposition
(accept / conditional / reject-return / reject-scrap) is the thing being
certified, not a cost. Quantity totals are printed instead, and only when every
inspected line shares one unit of measure, for the same reason the GRN receipt
withholds a mixed-UoM quantity total.
"""

from decimal import Decimal
from html import escape

from django.core.exceptions import ValidationError

from inventory_management.quality_control.models import QCInspection
from inventory_management.reports.base.document_receipt_pdf_export_utils import Markup
from inventory_management.reports.base.text_safety import pdf_safe
from requisition_management.reports.requisition.utils import _attr, _fmt_qty
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from .pdf_export_utils import QCReceiptPDFExportUtil

_ZERO = Decimal('0.000')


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


class QCReceiptExportUtils:
    """Assembles the QC inspection receipt context and hands it to the PDF renderer."""

    PDF_COLUMN_NAMES = [
        'S/L', 'Item', 'UoM', 'Received', 'Inspected', 'Accepted', 'Rejected',
        'Disposition', 'Defect / Remarks',
    ]
    CHECKLIST_TABLE_HEADER = 'Checklist Results'

    def __init__(self, request):
        self.request = request
        self.sub_header = 'QC Inspection Report — Receipt Quality Certification'
        self.info_table_header = 'Inspection Information'
        self.line_items_table_header = 'Inspected Lines'
        self.signatory_header = 'Signatories'

    # ── record fetch ────────────────────────────────────────────────────────

    def _get_qc(self, qc_id):
        try:
            return QCInspection.objects.select_related(
                'company', 'grn__purchase_order__supplier', 'grn__warehouse',
                'grn__requisition',
                'inspected_by', 'approved_by', 'rejected_by',
                'created_by', 'last_updated_by',
            ).prefetch_related(
                'line_items__item__sub_category__category',
                'line_items__item__base_uom',
                'line_items__checklist_results',
            ).get(pk=qc_id)
        except (QCInspection.DoesNotExist, ValueError, TypeError):
            raise ValidationError(f'QC Inspection {qc_id} does not exist.')

    # ── signatories ─────────────────────────────────────────────────────────

    def _signatories(self, qc):
        """A signature box for every approver in the inspection's signatory
        layers — see the identical rationale in the GRN receipt's ``_signatories``."""
        try:
            details = ERPSignatoryApprovalUtils.get_signatory_details(
                self.request, qc, all_false=True,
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

    def _build_context(self, qc_id):
        qc = self._get_qc(qc_id)
        company = qc.company

        lines = list(qc.line_items.all().order_by('line_no'))

        pdf_rows = []
        checklist_rows = []
        total_received = _ZERO
        total_inspected = _ZERO
        total_accepted = _ZERO
        total_rejected = _ZERO
        uoms = set()

        for idx, line in enumerate(lines, start=1):
            item = line.item
            received = _dec(line.received_quantity)
            inspected = _dec(line.inspected_quantity)
            accepted = _dec(line.accepted_quantity)
            rejected = _dec(line.rejected_quantity)

            uom = _attr(item, 'base_uom', 'symbol')
            uoms.add(uom or '')

            category = _attr(item, 'sub_category', 'category', 'name')
            sub_category = _attr(item, 'sub_category', 'name')
            classification = ' / '.join(p for p in (category, sub_category) if p)
            sku = _attr(item, 'sku')

            remarks = ' | '.join(p for p in (line.defect_reason, line.remarks) if p)

            pdf_rows.append({
                f'{idx}': {
                    'S/L': idx,
                    'Item': _item_cell(
                        _attr(item, 'name'),
                        f'SKU: {sku}' if sku else '',
                        classification,
                    ),
                    'UoM': uom,
                    'Received': _fmt_qty(received),
                    'Inspected': _fmt_qty(inspected),
                    'Accepted': _fmt_qty(accepted),
                    'Rejected': _fmt_qty(rejected),
                    'Disposition': line.get_disposition_display(),
                    'Defect / Remarks': remarks or '—',
                }
            })

            total_received += received
            total_inspected += inspected
            total_accepted += accepted
            total_rejected += rejected

            item_name = _attr(item, 'name')
            for result in line.checklist_results.all():
                checklist_rows.append([
                    item_name,
                    result.parameter,
                    result.expected or '—',
                    result.actual or '—',
                    result.get_result_display(),
                ])

        # Adding quantities across mixed units of measure produces a meaningless
        # number, so totals are only reported when every line shares one unit —
        # same rule the GRN receipt uses.
        uom_uniform = len(uoms) == 1

        line_totals = {}
        if uom_uniform:
            line_totals = {
                'Received': _fmt_qty(total_received),
                'Inspected': _fmt_qty(total_inspected),
                'Accepted': _fmt_qty(total_accepted),
                'Rejected': _fmt_qty(total_rejected),
            }

        return {
            'qc': qc,
            'company': company,
            'title': _attr(company, 'company_name') or 'QC Inspection Report',
            'company_reference_id': _attr(company, 'reference_id'),
            'document_title': f'QC Inspection Report {qc.qc_no}',
            'info_data': self._info_data(qc, company),
            'info_table_header': self.info_table_header,
            'column_names': self.PDF_COLUMN_NAMES,
            'line_items': pdf_rows,
            'line_items_table_header': self.line_items_table_header,
            'line_totals': line_totals,
            'checklist_rows': checklist_rows,
            'checklist_table_header': self.CHECKLIST_TABLE_HEADER,
            'checklist_empty_text': 'No checklist parameters were recorded for this inspection.',
            'signatory_header': self.signatory_header,
            'notes': self._notes(qc, uom_uniform),
            'file_name': f'QC-Inspection-{qc.qc_no}' if qc.qc_no else f'QC-Inspection-{qc_id}',
        }

    def _info_data(self, qc, company):
        info = {
            'qc_no': qc.qc_no or '',
            'status': (qc.get_status_display() or '').upper(),
            'inspection_type': qc.get_inspection_type_display() or '',
            'company': _attr(company, 'company_name'),
            'grn_no': _attr(qc, 'grn', 'grn_no'),
            'warehouse': _attr(qc, 'grn', 'warehouse', 'name'),
            'supplier': _attr(qc, 'grn', 'purchase_order', 'supplier', 'supplier_name'),
        }

        info['inspected_by'] = _attr(qc, 'inspected_by', 'employee_full_name')
        info['inspected_at'] = qc.inspected_at.strftime('%d-%m-%Y %I:%M %p') if qc.inspected_at else ''

        info['created_by'] = _attr(qc, 'created_by', 'employee_full_name')
        info['created_at'] = qc.created_at.strftime('%d-%m-%Y') if qc.created_at else ''

        if qc.approved_at:
            info['approved_by'] = _attr(qc, 'approved_by', 'employee_full_name')
            info['approved_at'] = qc.approved_at.strftime('%d-%m-%Y %I:%M %p')
        if qc.rejected_at:
            info['rejected_by'] = _attr(qc, 'rejected_by', 'employee_full_name')
            info['rejected_at'] = qc.rejected_at.strftime('%d-%m-%Y %I:%M %p')

        if qc.rejection_reason:
            info['rejection_reason'] = qc.rejection_reason
        if qc.overall_remarks:
            info['overall_remarks'] = qc.overall_remarks

        return info

    @staticmethod
    def _notes(qc, uom_uniform):
        notes = [
            'On approval, ACCEPT/CONDITIONAL quantities release from QUARANTINE to '
            'AVAILABLE stock; REJECT_RETURN and REJECT_SCRAP quantities are withdrawn '
            'from QUARANTINE per their disposition.'
        ]
        if not uom_uniform:
            notes.append(
                'Quantity totals are omitted: the lines use more than one unit of measure.'
            )
        return notes

    # ── entry point ─────────────────────────────────────────────────────────

    def generate_pdf(self, qc_id):
        context = self._build_context(qc_id)
        context['signature_boxes'] = self._signatories(context['qc'])

        pdf_util = QCReceiptPDFExportUtil(
            request=self.request,
            title=context['title'],
            sub_header=self.sub_header,
            company_reference_id=context['company_reference_id'],
        )
        return pdf_util.generate_receipt_pdf(
            file_name=context['file_name'],
            context=context,
        )
