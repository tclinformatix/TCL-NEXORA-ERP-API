from decimal import Decimal, ROUND_HALF_UP
from html import escape

from django.core.exceptions import ValidationError

from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderStatusChoices
from requisition_management.reports.requisition.utils import _attr, _fmt_amount, _fmt_qty
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from .excel_export_utils import PurchaseOrderExcelExportUtil
from .pdf_export_utils import PurchaseOrderPDFExportUtil, _strip_tags

_ZERO = Decimal('0.000')
_THREE = Decimal('0.001')


def _dec(value):
    if value is None:
        return _ZERO
    try:
        return Decimal(str(value))
    except Exception:
        return _ZERO


def _item_cell(name, classification):
    """Item name with its category / sub-category set quietly beneath it.

    This is ReportLab mini-markup, so the values have to be escaped — an item called
    "Bolt <M8> & nut" would otherwise be read as markup and break the cell.
    """
    label = escape(str(name or ''))
    if not classification:
        return label
    return (
        f'{label}<br/>'
        f'<font size="6" color="#6b7280">{escape(classification)}</font>'
    )


class ExportPurchaseOrderUtils:
    """Builds the shared context for the PO PDF and Excel exports."""

    # Portrait A4 has ~7.27in of usable width, so the tax *percentages* are kept out
    # of the grid and reported in the totals block instead. The Excel export, which
    # has no such constraint, carries them as real columns.
    PDF_COLUMN_NAMES = [
        'S/L', 'Item', 'Description', 'UoM', 'Quantity', 'Unit Price', 'Total',
        'VAT Amt', 'AIT Amt', 'Discount', 'Line Total',
    ]

    def __init__(self, request):
        self.request = request
        self.sub_header = 'Purchase Order'
        self.info_table_header = 'Purchase Order Information'
        self.line_items_table_header = 'Purchase Order Details'
        self.erp_signatory_approval_util = ERPSignatoryApprovalUtils(self.request)

    def _get_po(self, purchase_order_id):
        try:
            return PurchaseOrder.objects.select_related(
                'supplier',
                'purchaser',
                'purchase_currency',
                'purchase_currency__company',
                'exchange_currency',
                'delivery_contact_person',
                'terms_and_conditions',
                'requisition',
                'requisition__requisition_no',
                'source_rfq',
            ).prefetch_related(
                'line_items__item__sub_category__category',
                'line_items__order_unit',
                'line_items__tagged_requisition_line__requisition',
            ).get(pk=purchase_order_id)
        except PurchaseOrder.DoesNotExist:
            raise ValidationError(f'Purchase Order {purchase_order_id} does not exist.')

    @staticmethod
    def _resolve_requisition_no(po):
        """The requisition this PO originated from, or '' for a direct PO.

        The `requisition` FK only points at a RequisitionRaisedForPO and is only set
        for the from_raised_po flow. Every other flow has to be traced through the
        line items' tagged requisition line — same resolution the detail serializer uses.
        """
        if po.po_creation_mode == 'from_raised_po' and po.requisition_id:
            return _attr(po, 'requisition', 'requisition_no', 'requisition_no')

        line = next(
            (l for l in po.line_items.all() if l.tagged_requisition_line_id), None
        )
        if line:
            return _attr(line, 'tagged_requisition_line', 'requisition', 'requisition_no')

        return ''  # direct PO — no source requisition

    def _build_context(self, purchase_order_id):
        po = self._get_po(purchase_order_id)

        # Defence in depth behind the frontend's export gating: a draft PO is not a
        # document anyone should be circulating.
        if po.status == PurchaseOrderStatusChoices.DRAFT:
            raise ValidationError(
                'This purchase order is still a draft. Submit it before exporting.'
            )

        company = _attr(po, 'purchase_currency', 'company', default=None)
        currency_code = _attr(po, 'purchase_currency', 'code') or ''

        lines = list(po.line_items.all().order_by('line_no'))

        pdf_rows = []
        excel_rows = []
        total_qty = _ZERO
        total_gross = _ZERO
        total_vat = _ZERO
        total_ait = _ZERO
        total_discount = _ZERO
        total_line = _ZERO
        uoms = set()

        for idx, line in enumerate(lines, start=1):
            item_name = _attr(line, 'item', 'name')
            uom = _attr(line, 'order_unit', 'symbol') or _attr(line, 'order_unit', 'name')
            uoms.add(uom or '')

            # Classification, shown quietly under the item name.
            category = _attr(line, 'item', 'sub_category', 'category', 'name')
            sub_category = _attr(line, 'item', 'sub_category', 'name')
            classification = ' / '.join(p for p in (category, sub_category) if p)

            # Gross before tax — same `base` the backend computes in recalculate_po_totals.
            gross = (_dec(line.unit_price) * _dec(line.ordered_quantity)).quantize(
                _THREE, rounding=ROUND_HALF_UP
            )

            pdf_rows.append({
                f'{idx}': {
                    'S/L': idx,
                    'Item': _item_cell(item_name, classification),
                    'Description': line.description or '',
                    'UoM': uom,
                    'Quantity': _fmt_qty(line.ordered_quantity),
                    'Unit Price': _fmt_amount(line.unit_price),
                    'Total': _fmt_amount(gross),
                    'VAT Amt': _fmt_amount(line.value_added_tax_amount),
                    'AIT Amt': _fmt_amount(line.advance_income_tax_amount),
                    'Discount': _fmt_amount(line.discount_amount),
                    'Line Total': _fmt_amount(line.line_total),
                }
            })

            excel_rows.append({
                'item_name': f'{item_name}\n{classification}' if classification else item_name,
                'description': line.description or '',
                'uom': uom,
                'ordered_quantity': float(_dec(line.ordered_quantity)),
                'unit_price': float(_dec(line.unit_price)),
                'vat_percentage': float(_dec(line.value_added_tax_percentage)),
                'ait_percentage': float(_dec(line.advance_income_tax_percentage)),
                'discount_amount': float(_dec(line.discount_amount)),
            })

            total_qty += _dec(line.ordered_quantity)
            total_gross += gross
            total_vat += _dec(line.value_added_tax_amount)
            total_ait += _dec(line.advance_income_tax_amount)
            total_discount += _dec(line.discount_amount)
            total_line += _dec(line.line_total)

        # Summing quantities across mixed units of measure would produce a meaningless
        # number (5 tonnes + 3 litres), so the quantity total is only reported when every
        # line shares one UoM.
        uom_uniform = len(uoms) == 1

        # Source is the originating requisition; a directly-raised PO has none and
        # the field is left blank rather than padded with a placeholder.
        source_no = self._resolve_requisition_no(po)

        supplier_name = _attr(po, 'supplier', 'supplier_name')
        supplier_code = _attr(po, 'supplier', 'supplier_code')
        supplier = f'{supplier_name} ({supplier_code})' if supplier_code else supplier_name

        contact_name = _attr(po, 'delivery_contact_person', 'employee_full_name')

        exchange_code = _attr(po, 'exchange_currency', 'code') or ''
        info_data = {
            'po_no': po.po_no or '',
            'status': (po.get_status_display() or '').upper(),
            'po_date': po.created_at.strftime('%d-%m-%Y') if po.created_at else '',
            'expected_delivery_date': (
                po.expected_delivery_date.strftime('%d-%m-%Y') if po.expected_delivery_date else ''
            ),
            'supplier': supplier,
            'purchaser': _attr(po, 'purchaser', 'employee_full_name'),
            'source_requisition': source_no,
            'currency': (
                f'{currency_code} (1 {currency_code} = {_fmt_amount(po.exchange_rate)} {exchange_code})'
                if exchange_code else currency_code
            ),
            # These three sit side by side on one row; the contact number gets its own
            # field rather than being tacked onto the name, where it went missing when
            # either half was blank.
            'contact_person': contact_name,
            'contact_no': po.delivery_contact_person_contact_no or '',
            'delivery_address': po.delivery_address or '',
            # Last, spanning the full width.
            'remarks': po.remarks or '',
        }

        # PO-level adjustments, each applied once after tax. (label, signed amount)
        adjustments = [
            (f"{'Add' if a.direction == 'ADD' else 'Less'}: {a.name}",
             a.amount if a.direction == 'ADD' else -a.amount)
            for a in po.adjustments.all()
        ]

        # Mirrors recalculate_po_totals: AIT is withheld, so it is subtracted, and every
        # addition or deduction appears exactly once.
        # Taxable value and subtotal after VAT are running figures (VAT is charged on
        # the discounted value); net payable is the stored grand_total.
        taxable = po.subtotal - po.discount_amount
        totals_rows = [
            ('Subtotal', f'{currency_code} {_fmt_amount(po.subtotal)}', False),
            ('Less: Line Discounts', f'{currency_code} {_fmt_amount(po.discount_amount)}', False),
            ('Taxable Value', f'{currency_code} {_fmt_amount(taxable)}', False),
            ('Add: VAT', f'{currency_code} {_fmt_amount(po.value_added_tax_amount)}', False),
            ('Subtotal after VAT', f'{currency_code} {_fmt_amount(taxable + po.value_added_tax_amount)}', False),
            ('Less: AIT (Withheld)', f'{currency_code} {_fmt_amount(po.advance_income_tax_amount)}', False),
        ] + [
            (label, f'{currency_code} {_fmt_amount(abs(signed))}', False)
            for label, signed in adjustments
        ] + [
            ('NET PAYABLE', f'{currency_code} {_fmt_amount(po.grand_total)}', True),
        ]

        # Totals row inside the line-items grid. The keys must match the column names
        # exactly or the values silently never render.
        line_totals = {
            'Total': _fmt_amount(total_gross),
            'VAT Amt': _fmt_amount(total_vat),
            'AIT Amt': _fmt_amount(total_ait),
            'Discount': _fmt_amount(total_discount),
            'Line Total': _fmt_amount(total_line),
        }
        if uom_uniform:
            line_totals['Quantity'] = _fmt_qty(total_qty)

        signatory_approval_details = self.erp_signatory_approval_util.get_signatory_details(
            self.request, po, all_false=True
        )
        signatory_data = {}
        for sequence, approvals in (signatory_approval_details or {}).items():
            approved = [
                {
                    'id': a['action_by_information'].get('id'),
                    'full_name': a['action_by_information'].get('full_name'),
                    'department_name': a['action_by_information'].get('department_name'),
                    'designation_title': a['action_by_information'].get('designation_title'),
                    'comments': a['sequence_approver_informtion'].get('comments'),
                    'action_at': a['action_at'],
                }
                for a in approvals
                if a['status'] == 'Approved' and a['action_by_information']
            ]
            if approved:
                signatory_data[sequence] = approved

        return {
            'po': po,
            'title': _attr(company, 'company_name') or 'Purchase Order',
            'company_reference_id': _attr(company, 'reference_id'),
            'info_data': info_data,
            'pdf_column_names': self.PDF_COLUMN_NAMES,
            'pdf_rows': pdf_rows,
            'excel_rows': excel_rows,
            'line_totals': line_totals,
            'totals_rows': totals_rows,
            'terms_html': po.terms_and_conditions_text or '',
            'adjustments': [(label, float(signed)) for label, signed in adjustments],
            'uom_uniform': uom_uniform,
            'signatory_data': signatory_data,
            'file_name': f'Purchase-Order-{po.po_no}' if po.po_no else f'Purchase-Order-{purchase_order_id}',
        }

    def generate_pdf(self, purchase_order_id):
        context = self._build_context(purchase_order_id)

        pdf_util = PurchaseOrderPDFExportUtil(
            request=self.request,
            title=context['title'],
            sub_header=self.sub_header,
            company_reference_id=context['company_reference_id'],
        )
        return pdf_util.generate_purchase_order_pdf(
            file_name=context['file_name'],
            info_data=context['info_data'],
            info_table_header=self.info_table_header,
            column_names=context['pdf_column_names'],
            line_items=context['pdf_rows'],
            line_items_table_header=self.line_items_table_header,
            totals_rows=context['totals_rows'],
            terms_html=context['terms_html'],
            signatory_data=context['signatory_data'],
            totals=context['line_totals'],
        )

    def generate_excel(self, purchase_order_id):
        context = self._build_context(purchase_order_id)

        util = PurchaseOrderExcelExportUtil(
            title=context['title'],
            sub_header=self.sub_header,
        )
        util.build(
            info_data=context['info_data'],
            info_table_header=self.info_table_header,
            line_items=context['excel_rows'],
            line_items_table_header=self.line_items_table_header,
            adjustments=context['adjustments'],
            terms_text=_strip_tags(context['terms_html']),
            sum_quantity=context['uom_uniform'],
        )
        return util.generate_excel(file_name=context['file_name'])
