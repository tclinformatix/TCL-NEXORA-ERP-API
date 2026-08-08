"""
Builds the printable context for a Budget Version receipt PDF.

Renders whichever ``BOQBudgetVersion`` is requested (``version`` query param —
the version_no the user currently has open on screen), defaulting to the
latest version when omitted. Signatories are the current approval round only
(``ERPSignatoryApprovalUtils.get_signatory_details``, not the multi-round
history) — the same data the on-screen ``BudgetingSignatoryCard`` renders from,
reshaped into the house's per-layer signature-box shape exactly the way the
Goods Receipt Note receipt reshapes it.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError

from project_management.budgeting_and_estimation.models import BOQBudgetingHeader, BOQBudgetingLine, BOQBudgetVersion
from project_management.budgeting_and_estimation.serializers.boq_budgeting_line_serializer import (
    _committed_quantity,
)
from requisition_management.reports.requisition.utils import _attr, _fmt_amount, _fmt_employee, _fmt_qty
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from .pdf_export_utils import BudgetReceiptPDFExportUtil

_ZERO = Decimal('0.000')
_THREE = Decimal('0.001')

_ITEM_TYPE_LABELS = {'raw_material': 'Raw Material', 'service': 'Service', 'overhead': 'Overhead'}


def _dec(value):
    if value is None:
        return _ZERO
    try:
        return Decimal(str(value))
    except Exception:
        return _ZERO


def _q3(value):
    return _dec(value).quantize(_THREE, rounding=ROUND_HALF_UP)


class BudgetReceiptExportUtils:
    """Assembles the budget version receipt context and hands it to the PDF renderer."""

    PDF_COLUMN_NAMES = [
        'S/L', 'Item', 'Type', 'Unit', 'Planned Qty', 'Planned Rate',
        'Planned Cost', 'Consumption', 'Committed', 'Available',
    ]

    def __init__(self, request):
        self.request = request
        self.sub_header = 'Budget Version — Budget Item Receipt'
        self.info_table_header = 'Budget Information'
        self.line_items_table_header = 'Budget Items'
        self.signatory_header = 'Signatories'

    # ── record fetch ────────────────────────────────────────────────────────

    def _get_budget_header(self, budget_header_id):
        try:
            return BOQBudgetingHeader.objects.select_related(
                'boq_header_line', 'boq_header_line__boq_header',
                'boq_header_line__boq_header__project',
                'boq_header_line__boq_header__project__project_type',
                'boq_header_line__boq_header__project__project_type__company',
                'boq_header_line__boq_header__project_work',
                'created_by',
            ).get(pk=budget_header_id)
        except (BOQBudgetingHeader.DoesNotExist, ValueError, TypeError):
            raise ValidationError(f'Budget Header {budget_header_id} does not exist.')

    def _get_version(self, budget_header, version_no):
        versions = BOQBudgetVersion.objects.filter(budget_header=budget_header)
        version = (versions.filter(version_no=version_no).first() if version_no
                   else versions.order_by('-version_no').first())
        if not version:
            raise ValidationError(f'No budget version found for budget header {budget_header.pk}.')
        return version

    # ── signatories — current round only ────────────────────────────────────

    def _signatories(self, version):
        try:
            details = ERPSignatoryApprovalUtils.get_signatory_details(
                self.request, version, all_false=True,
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

    def _info_data(self, budget_header, version, company):
        boq_header_line = budget_header.boq_header_line
        boq_header = boq_header_line.boq_header
        project = boq_header.project

        info = {
            'title': budget_header.title,
            'status': (budget_header.get_status_display() or '').upper(),
            'version_no': version.version_no,
            'version_status': (version.get_version_status_display() or '').upper(),
            'boq_no': boq_header.code,
            'boq_item': boq_header_line.item_name or boq_header_line.description,
            'project': f'{project.project_name} ({project.project_code})',
            'work': boq_header.project_work.project_work_name,
            'company': _attr(company, 'company_name'),
            'vat': _fmt_amount(budget_header.vat),
            'created_by': _fmt_employee(budget_header.created_by),
        }
        if version.description:
            info['remarks'] = version.description
        return info

    def _build_context(self, budget_header_id, version_no=None):
        budget_header = self._get_budget_header(budget_header_id)
        version = self._get_version(budget_header, version_no)
        company = _attr(budget_header.boq_header_line, 'boq_header', 'project', 'project_type', 'company')

        lines = list(
            BOQBudgetingLine.objects.select_related('boq_item', 'unit')
            .filter(boq_budgeting_header=budget_header, version_id=version)
            .order_by('-boq_item__sub_category__category__category_priority', 'boq_item__name')
        )

        pdf_rows = []
        total_cost = _ZERO
        total_qty = _ZERO
        units = set()

        for idx, line in enumerate(lines, start=1):
            planned_qty = _dec(line.planned_quantity)
            planned_rate = _dec(line.planned_rate)
            planned_cost = _q3(line.planned_cost)
            consumption = _dec(line.consumption)
            committed = _dec(_committed_quantity(line))
            available = planned_qty - committed
            units.add(line.unit.symbol if line.unit else '')

            pdf_rows.append({
                f'{idx}': {
                    'S/L': idx,
                    'Item': line.boq_item.name if line.boq_item else '—',
                    'Type': _ITEM_TYPE_LABELS.get(line.boq_item_type, line.boq_item_type or '—'),
                    'Unit': line.unit.symbol if line.unit else '—',
                    'Planned Qty': _fmt_qty(planned_qty),
                    'Planned Rate': _fmt_amount(planned_rate),
                    'Planned Cost': _fmt_amount(planned_cost),
                    'Consumption': _fmt_qty(consumption),
                    'Committed': _fmt_qty(committed),
                    'Available': _fmt_qty(available),
                }
            })

            total_qty += planned_qty
            total_cost += planned_cost

        uom_uniform = len(units) == 1
        line_totals = {'Planned Cost': _fmt_amount(total_cost)}
        if uom_uniform:
            line_totals['Planned Qty'] = _fmt_qty(total_qty)

        vat_amount = _q3(total_cost * _dec(budget_header.vat) / Decimal('100')) \
            if budget_header.vat else _ZERO
        grand_total = total_cost + vat_amount

        totals_rows = [('Total Planned Cost', _fmt_amount(total_cost), False)]
        if budget_header.vat:
            totals_rows.append((f'VAT ({_fmt_amount(budget_header.vat)}%)', _fmt_amount(vat_amount), False))
        totals_rows.append(('GRAND TOTAL', _fmt_amount(grand_total), True))

        notes = [
            f"This receipt reflects Version {version.version_no} "
            f"({version.get_version_status_display()}) — not necessarily the latest version.",
        ]
        if not uom_uniform:
            notes.append('Quantity total is omitted: the budget items use more than one unit of measure.')

        return {
            'budget_header': budget_header,
            'version': version,
            'title': _attr(company, 'company_name') or 'Budget Version',
            'company_reference_id': _attr(company, 'reference_id'),
            'document_title': f'Budget Version {version.version_no} — {budget_header.title}',
            'info_data': self._info_data(budget_header, version, company),
            'info_table_header': self.info_table_header,
            'column_names': self.PDF_COLUMN_NAMES,
            'line_items': pdf_rows,
            'line_items_table_header': self.line_items_table_header,
            'line_totals': line_totals,
            'totals_rows': totals_rows,
            'signatory_header': self.signatory_header,
            'signature_boxes': self._signatories(version),
            'notes': notes,
            'file_name': f'Budget-{budget_header.title}-v{version.version_no}'.replace(' ', '-'),
        }

    def generate_pdf(self, budget_header_id, version_no=None):
        context = self._build_context(budget_header_id, version_no)

        pdf_util = BudgetReceiptPDFExportUtil(
            request=self.request,
            title=context['title'],
            sub_header=self.sub_header,
            company_reference_id=context['company_reference_id'],
        )
        return pdf_util.generate_receipt_pdf(
            file_name=context['file_name'],
            context=context,
        )
