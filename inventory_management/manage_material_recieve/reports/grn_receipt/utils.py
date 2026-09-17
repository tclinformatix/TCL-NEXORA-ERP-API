"""
Builds the printable context for a material-receive receipt (GRN) PDF.

Everything the document asserts is read from the record or from the service that
owns the calculation — never recomputed here:

* a PO line's values come from the cost snapshot written when the receipt was
  approved (po_costing) — the numbers the stock ledger and GR-IR voucher used —
  or, before approval, from the same costing function as a preview. Goods value
  is net of the PO discount share and includes item-cost PO adjustments;
* a receipt approved before snapshots existed keeps the PO-price formula with
  :meth:`GRNStockPostingService.compute_line_landed_base`;
* the receipt's company comes from
  :meth:`GRNCreationService.resolve_grn_company`, which walks both source chains
  (a requisition-general receipt has no purchase order at all);
* QC state is read off the ``QCInspection`` documents raised against the receipt
  rather than from the legacy inline ``accepted_quantity`` columns on the GRN
  line, which the receive-to-quarantine flow no longer populates.
"""

from decimal import Decimal, ROUND_HALF_UP
from html import escape

from django.core.exceptions import ValidationError

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteSource, GoodsReceiptNoteStatus,
)
from inventory_management.manage_material_recieve.utils.grn_creation_service import (
    GRNCreationService,
)
from inventory_management.manage_material_recieve.utils.grn_stock_posting_service import (
    GRNStockPostingService,
)
from inventory_management.quality_control.models import QCInspection, QCInspectionStatus
from inventory_management.reports.base.text_safety import pdf_safe
from requisition_management.reports.requisition.utils import _attr, _fmt_amount, _fmt_employee, _fmt_qty
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from .pdf_export_utils import GRNReceiptPDFExportUtil, Markup

_ZERO = Decimal('0.000')
_THREE = Decimal('0.001')

#: QC roll-up state -> the label printed in the information grid. Keys are the
#: states :meth:`GRNReceiptExportUtils._qc_state` produces.
QC_STATE_LABELS = {
    'NOT_APPLICABLE': 'Not Applicable',
    'NOT_STARTED': 'Not Started',
    'IN_PROGRESS': 'In Progress',
    'PENDING_APPROVAL': 'Awaiting QC Approval',
    'ACCEPTED': 'Accepted',
    'PARTIALLY_ACCEPTED': 'Partially Accepted',
    'REJECTED': 'Rejected',
}


def _dec(value):
    if value is None:
        return _ZERO
    try:
        return Decimal(str(value))
    except Exception:
        return _ZERO


def _q3(value):
    return _dec(value).quantize(_THREE, rounding=ROUND_HALF_UP)


def _item_cell(name, *detail_lines):
    """Item name with its classification / storage detail set quietly beneath it.

    Returns :class:`Markup` — the result *is* ReportLab mini-markup and must not
    be escaped again downstream. Each part is escaped here instead, because an
    item called "Bolt <M8> & nut" would otherwise be read as markup and break the
    cell.
    """
    parts = [escape(pdf_safe(name or ''))]
    for line in detail_lines:
        if line:
            # 5.5pt against the 6.5pt name — enough contrast for the detail to
            # recede without dropping below what a printed A4 page can hold.
            parts.append(
                f'<font size="5.5" color="#6b7280">{escape(pdf_safe(line))}</font>'
            )
    return Markup('<br/>'.join(parts))


class GRNReceiptExportUtils:
    """Assembles the receipt context and hands it to the PDF renderer."""

    PDF_COLUMN_NAMES = [
        'S/L', 'Item', 'UoM', 'Received', 'Unit Cost', 'Goods Value',
        'Transport', 'Load/Unload', 'Inventory Value', 'QC Status',
        'Accepted', 'Rejected',
    ]

    QC_COLUMN_NAMES = [
        'QC No', 'QC Status', 'Type', 'Item', 'Received', 'Inspected',
        'Accepted', 'Rejected', 'Disposition', 'Defect / Remarks',
    ]
    # Points at portrait A4, summing to the 523pt printable width — same basis and
    # same reason as `GRNReceiptPDFExportUtil.COLUMN_WEIGHTS`. Sized off the widest
    # value each column must hold: the QC number ("TCL-QC-260719-6"), the longest
    # status ("Pending Approval") and disposition ("Reject - Scrap") labels, and a
    # seven-figure quantity.
    QC_COLUMN_WEIGHTS = [57, 55, 46, 66, 33, 33, 33, 33, 46, 121]

    def __init__(self, request):
        self.request = request
        self.sub_header = 'Goods Receipt Note — Material Receive Receipt'
        self.info_table_header = 'Receipt Information'
        self.line_items_table_header = 'Received Materials'
        self.qc_table_header = 'Quality Control Inspection'
        self.signatory_header = 'Signatories'
        self._posting_service = GRNStockPostingService()

    # ── record fetch ────────────────────────────────────────────────────────

    def _get_grn(self, grn_id):
        try:
            return GoodsReceiptNote.objects.select_related(
                'purchase_order__supplier',
                'purchase_order__purchaser',
                'purchase_order__purchase_currency',
                'requisition__project__project_type__company',
                'warehouse',
                'transport_cost_currency',
                'received_by', 'inspected_by', 'approved_by', 'rejected_by',
                'created_by', 'last_updated_by',
                'journal_entry', 'purchase_payable', 'reversal_of',
            ).prefetch_related(
                'line_items__po_line_item__item__sub_category__category',
                'line_items__po_line_item__order_unit',
                'line_items__item__sub_category__category',
                'line_items__item__base_uom',
                'line_items__bin', 'line_items__batch',
                'line_items__requisition_line__requisition_item',
            ).get(pk=grn_id)
        except (GoodsReceiptNote.DoesNotExist, ValueError, TypeError):
            raise ValidationError(f'Goods Receipt Note {grn_id} does not exist.')

    # ── QC ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _qc_inspections(grn):
        """Every QC inspection raised against this receipt, newest last.

        Rejected QC documents are kept: they are part of the receipt's quality
        record and dropping them would make a re-inspected receipt look as if it
        had only ever been inspected once.
        """
        return list(
            QCInspection.objects
            .filter(grn=grn)
            .select_related('inspected_by', 'approved_by')
            .prefetch_related('line_items__item', 'line_items__grn_line')
            .order_by('created_at')
        )

    @staticmethod
    def _qc_by_grn_line(inspections):
        """grn_line_id -> {'approved': {...}, 'open': {...}, 'dispositions': [...]}.

        Approved and still-open inspections are kept apart: only an APPROVED QC
        has actually moved stock out of quarantine, so mixing the two would
        report quantities as released that are still sitting in quarantine.
        """
        buckets = {}
        for qc in inspections:
            approved = qc.status == QCInspectionStatus.APPROVED
            if qc.status == QCInspectionStatus.REJECTED:
                continue  # a rejected QC document dispositioned nothing
            for line in qc.line_items.all():
                bucket = buckets.setdefault(line.grn_line_id, {
                    'has_approved': False,
                    'approved': {'inspected': _ZERO, 'accepted': _ZERO, 'rejected': _ZERO},
                    'open': {'inspected': _ZERO, 'accepted': _ZERO, 'rejected': _ZERO},
                    'dispositions': [],
                })
                target = bucket['approved'] if approved else bucket['open']
                bucket['has_approved'] = bucket['has_approved'] or approved
                target['inspected'] += _dec(line.inspected_quantity)
                target['accepted'] += _dec(line.accepted_quantity)
                target['rejected'] += _dec(line.rejected_quantity)
                bucket['dispositions'].append(line.get_disposition_display())
        return buckets

    @staticmethod
    def _qc_applicable(grn, inspections):
        """Whether quality control is part of this receipt's story at all.

        A requisition-general receipt lands straight in AVAILABLE — there is no
        quarantine bucket for QC to disposition (see
        ``GRNStockPostingService.post_requisition_receipt``) — and goods only
        reach quarantine on approval, so nothing is inspectable before it.
        Both rules yield to the data: if a QC inspection was in fact raised
        against the receipt, the document must not claim QC does not apply while
        printing that inspection's results two sections below.
        """
        if inspections:
            return True
        if grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            return False
        return grn.status == GoodsReceiptNoteStatus.APPROVED

    @classmethod
    def _qc_state(cls, grn, inspections, buckets):
        """The receipt-level QC state, as one of :data:`QC_STATE_LABELS`' keys."""
        if not cls._qc_applicable(grn, inspections):
            return 'NOT_APPLICABLE'
        if not inspections:
            return 'NOT_STARTED'

        approved = [qc for qc in inspections if qc.status == QCInspectionStatus.APPROVED]
        if not approved:
            if any(qc.status == QCInspectionStatus.PENDING_APPROVAL for qc in inspections):
                return 'PENDING_APPROVAL'
            if all(qc.status == QCInspectionStatus.REJECTED for qc in inspections):
                return 'NOT_STARTED'
            return 'IN_PROGRESS'

        received = sum((_dec(l.received_quantity) for l in grn.line_items.all()), _ZERO)
        accepted = sum((b['approved']['accepted'] for b in buckets.values()), _ZERO)
        rejected = sum((b['approved']['rejected'] for b in buckets.values()), _ZERO)

        if accepted + rejected < received:
            return 'IN_PROGRESS'
        if rejected <= _ZERO:
            return 'ACCEPTED'
        if accepted <= _ZERO:
            return 'REJECTED'
        return 'PARTIALLY_ACCEPTED'

    @classmethod
    def _line_qc_label(cls, grn, inspections, bucket):
        """The QC column for one received line."""
        if not cls._qc_applicable(grn, inspections):
            return 'N/A'
        if grn.status != GoodsReceiptNoteStatus.APPROVED:
            return 'Pending Receipt'
        if not bucket:
            return 'Not Inspected'
        if not bucket['has_approved']:
            return 'In Progress' if bucket['open']['inspected'] > _ZERO else 'Not Inspected'
        approved = bucket['approved']
        if approved['rejected'] <= _ZERO:
            return 'Accepted'
        if approved['accepted'] <= _ZERO:
            return 'Rejected'
        return 'Partial'

    # ── line valuation ──────────────────────────────────────────────────────

    def _line_values(self, grn, line, received):
        """(goods unit cost, goods value, landed, inventory value), all base currency."""
        snapshot = None
        if line.cost_basis:
            snapshot = {
                'clearing_amount_base': line.clearing_amount_base,
                'landed_cost_base': line.landed_cost_base,
                'stock_value_base': line.stock_value_base,
            }
        elif (line.po_line_item_id and received > _ZERO
              and grn.status != GoodsReceiptNoteStatus.APPROVED):
            from procurement.purchase_order.utils.po_costing import grn_line_cost
            try:
                snapshot = grn_line_cost(line, grn)
            except Exception:
                snapshot = None
        if snapshot is not None:
            goods_value = _q3(snapshot['clearing_amount_base'])
            unit_cost = _q3(goods_value / received) if received > _ZERO else _ZERO
            return unit_cost, goods_value, _q3(snapshot['landed_cost_base']), _q3(snapshot['stock_value_base'])

        unit_cost = self._line_unit_cost_base(grn, line)
        goods_value = _q3(received * unit_cost)
        landed = self._line_landed_base(grn, line)
        return unit_cost, goods_value, landed, _q3(goods_value + landed)

    def _line_unit_cost_base(self, grn, line):
        """Goods unit cost in base currency, before landed cost.

        A PO line is priced in the PO's currency and has to be converted; a
        requisition-general line carries its base-currency cost directly.
        """
        if line.po_line_item_id:
            unit_price = _dec(line.po_line_item.unit_price)
            rate = _dec(getattr(grn.purchase_order, 'exchange_rate', None) or 1)
            return _q3(unit_price * rate)
        return _q3(line.received_unit_cost)

    def _line_landed_base(self, grn, line):
        """Landed cost capitalised onto this line, in base currency.

        Requisition-general receipts are valued purely at ``received_unit_cost``
        (``post_requisition_receipt``), so their transport entries are *not*
        capitalised and reporting one here would overstate the inventory value.
        """
        if grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            return _ZERO
        try:
            return _q3(self._posting_service.compute_line_landed_base(line, grn))
        except Exception:
            # A malformed allocation basis must not take the whole receipt down;
            # the goods value still prints and the totals still reconcile to it.
            return _ZERO

    # ── signatories ─────────────────────────────────────────────────────────

    def _signatories(self, grn):
        """A signature box for every approver in the receipt's signatory layers.

        Every layer is printed, not just the actioned ones — an approval chain
        with a layer missing from the page reads as complete when it is not. An
        untouched layer shows its *assigned* approver under a "Pending" heading,
        so it is legible as an awaited signature rather than a given one; an
        actioned layer shows who actually signed or overrode it.
        """
        try:
            details = ERPSignatoryApprovalUtils.get_signatory_details(
                self.request, grn, all_false=True,
            ) or {}
        except Exception:
            return []

        boxes = []
        for sequence in sorted(details.keys()):
            for approval in details[sequence]:
                approver = approval.get('sequence_approver_informtion') or {}
                actioner = approval.get('action_by_information') or {}
                status = approval.get('status') or 'Pending'
                # Nobody has signed a pending layer, so it carries the assigned
                # approver; an actioned one carries whoever actually actioned it,
                # which is not always the assignee (an override is someone else).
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

        # Highest sequence signs last, so print the top layer first — the same
        # order the requisition and purchase order documents use.
        boxes.reverse()
        return boxes

    # ── context ─────────────────────────────────────────────────────────────

    def _build_context(self, grn_id):
        grn = self._get_grn(grn_id)

        company = GRNCreationService.resolve_grn_company(grn)
        is_general = grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL

        inspections = self._qc_inspections(grn)
        qc_buckets = self._qc_by_grn_line(inspections)
        qc_state = self._qc_state(grn, inspections, qc_buckets)

        transport_currency = _attr(grn, 'transport_cost_currency', 'code') or ''

        lines = list(grn.line_items.all().order_by('line_no'))

        pdf_rows = []
        total_received = _ZERO
        total_goods = _ZERO
        total_transport = _ZERO
        total_load_unload = _ZERO
        total_inventory = _ZERO
        total_accepted = _ZERO
        total_rejected = _ZERO
        any_approved_qc = False
        uoms = set()

        for idx, line in enumerate(lines, start=1):
            item = line.resolved_item
            received = _dec(line.received_quantity)
            unit_cost, goods_value, landed, inventory_value = self._line_values(grn, line, received)

            if line.po_line_item_id and line.po_line_item.order_unit_id:
                uom = line.po_line_item.order_unit.symbol
            else:
                uom = _attr(item, 'base_uom', 'symbol')
            uoms.add(uom or '')

            category = _attr(item, 'sub_category', 'category', 'name')
            sub_category = _attr(item, 'sub_category', 'name')
            classification = ' / '.join(p for p in (category, sub_category) if p)

            sku = _attr(item, 'sku')
            storage = ' • '.join(p for p in (
                f'Bin: {line.bin.code}' if line.bin_id and getattr(line.bin, 'code', None) else '',
                f'Batch: {line.batch.batch_no}' if line.batch_id and getattr(line.batch, 'batch_no', None) else '',
            ) if p)

            # Only an APPROVED QC has actually dispositioned stock, so a line whose
            # only inspection is still a draft reports no accepted/rejected figure
            # rather than a misleading 0.000.
            bucket = qc_buckets.get(line.id)
            approved_qc = bucket['approved'] if bucket and bucket['has_approved'] else None

            pdf_rows.append({
                f'{idx}': {
                    'S/L': idx,
                    'Item': _item_cell(
                        _attr(item, 'name'),
                        classification,
                        f'SKU: {sku}' if sku else '',
                        storage,
                    ),
                    'UoM': uom,
                    'Received': _fmt_qty(received),
                    'Unit Cost': _fmt_amount(unit_cost),
                    'Goods Value': _fmt_amount(goods_value),
                    'Transport': _fmt_amount(line.transport_cost),
                    'Load/Unload': _fmt_amount(line.load_unload_cost),
                    'Inventory Value': _fmt_amount(inventory_value),
                    'QC Status': self._line_qc_label(grn, inspections, bucket),
                    'Accepted': _fmt_qty(approved_qc['accepted']) if approved_qc else '—',
                    'Rejected': _fmt_qty(approved_qc['rejected']) if approved_qc else '—',
                }
            })

            total_received += received
            total_goods += goods_value
            total_transport += _dec(line.transport_cost)
            total_load_unload += _dec(line.load_unload_cost)
            total_inventory += inventory_value
            if approved_qc:
                any_approved_qc = True
                total_accepted += approved_qc['accepted']
                total_rejected += approved_qc['rejected']

        # Adding quantities across mixed units of measure produces a meaningless
        # number (5 tonnes + 3 litres), so quantity totals are only reported when
        # every line shares one unit.
        uom_uniform = len(uoms) == 1

        line_totals = {
            'Goods Value': _fmt_amount(total_goods),
            'Transport': _fmt_amount(total_transport),
            'Load/Unload': _fmt_amount(total_load_unload),
            'Inventory Value': _fmt_amount(total_inventory),
        }
        if uom_uniform:
            line_totals['Received'] = _fmt_qty(total_received)
            # Nothing dispositioned means no QC total to report — a "0.000" here
            # would read as "inspected, none accepted".
            if any_approved_qc:
                line_totals['Accepted'] = _fmt_qty(total_accepted)
                line_totals['Rejected'] = _fmt_qty(total_rejected)

        return {
            'grn': grn,
            'company': company,
            'title': _attr(company, 'company_name') or 'Goods Receipt Note',
            'company_reference_id': _attr(company, 'reference_id'),
            'document_title': f'Goods Receipt Note {grn.grn_no}',
            'info_data': self._info_data(
                grn, company, is_general, transport_currency, qc_state),
            'info_table_header': self.info_table_header,
            'column_names': self.PDF_COLUMN_NAMES,
            'line_items': pdf_rows,
            'line_items_table_header': self.line_items_table_header,
            'line_totals': line_totals,
            'totals_rows': self._totals_rows(
                grn, is_general, transport_currency,
                total_goods, total_transport, total_load_unload, total_inventory,
            ),
            'qc_column_names': self.QC_COLUMN_NAMES,
            'qc_column_weights': self.QC_COLUMN_WEIGHTS,
            'qc_rows': self._qc_rows(inspections),
            'qc_table_header': self.qc_table_header,
            'qc_empty_text': self._qc_empty_text(grn, is_general, qc_state),
            'signatory_header': self.signatory_header,
            'notes': self._notes(grn, is_general, uom_uniform),
            'file_name': f'Goods-Receipt-Note-{grn.grn_no}' if grn.grn_no
                         else f'Goods-Receipt-Note-{grn_id}',
        }

    def _info_data(self, grn, company, is_general, transport_currency, qc_state):
        # Both statuses are ordinary rows in the information grid, alongside the
        # rest of the header — the same treatment the purchase order document
        # gives its status.
        info = {
            'grn_no': grn.grn_no or '',
            'status': (grn.get_status_display() or '').upper(),
            'qc_status': QC_STATE_LABELS.get(qc_state, qc_state).upper(),
            'receipt_source': grn.get_source_type_display() or '',
            'receive_date': grn.receive_date.strftime('%d-%m-%Y') if grn.receive_date else '',
            'company': _attr(company, 'company_name'),
        }
        if grn.is_reversed:
            info['reversed'] = 'YES'

        if is_general:
            info['requisition_no'] = _attr(grn, 'requisition', 'requisition_no')
            info['project'] = _attr(grn, 'requisition', 'project', 'project_code')
        else:
            info['purchase_order_no'] = _attr(grn, 'purchase_order', 'po_no')
            supplier_name = _attr(grn, 'purchase_order', 'supplier', 'supplier_name')
            supplier_code = _attr(grn, 'purchase_order', 'supplier', 'supplier_code')
            info['vendor'] = f'{supplier_name} ({supplier_code})' if supplier_code else supplier_name
            info['challan_no'] = grn.challan_no or ''

            po_requisition = grn.get_po_requisition_detail()
            if po_requisition:
                info['requisition_no'] = po_requisition['requisition_no']
                req_date = po_requisition['requisition_date']
                info['requisition_date'] = req_date.strftime('%d-%m-%Y') if req_date else ''

        warehouse_code = _attr(grn, 'warehouse', 'code')
        warehouse_name = _attr(grn, 'warehouse', 'name')
        info['warehouse'] = (f'{warehouse_name} ({warehouse_code})'
                             if warehouse_code else warehouse_name)
        info['received_by'] = _fmt_employee(grn.received_by)
        info['created_by'] = _fmt_employee(grn.created_by)
        info['created_at'] = grn.created_at.strftime('%d-%m-%Y') if grn.created_at else ''

        if not is_general:
            rate = _dec(grn.transport_cost_exchange_rate)
            info['landing_cost_currency'] = (
                f'{transport_currency} (rate {_fmt_amount(rate)})'
                if transport_currency else ''
            )
            info['cost_allocation'] = grn.get_landed_cost_allocation_method_display() or ''

        if grn.approved_at:
            info['approved_by'] = _fmt_employee(grn.approved_by)
            info['approved_at'] = grn.approved_at.strftime('%d-%m-%Y %I:%M %p')
        if grn.rejected_at:
            info['rejected_by'] = _fmt_employee(grn.rejected_by)
            info['rejected_at'] = grn.rejected_at.strftime('%d-%m-%Y %I:%M %p')

        if grn.journal_entry_id:
            # A voucher only gets its doc_no when it is posted, so an unposted
            # one has to be described rather than printed as a bare "(DRAFT)".
            voucher = _attr(grn, 'journal_entry', 'doc_no') or 'Not yet numbered'
            voucher_status = _attr(grn, 'journal_entry', 'status')
            info['accounting_voucher'] = (f'{voucher} ({voucher_status})'
                                          if voucher_status else voucher)
        if grn.purchase_payable_id:
            info['payable_status'] = _attr(grn, 'purchase_payable', 'status')
            info['payable_total'] = _fmt_amount(
                _attr(grn, 'purchase_payable', 'total_amount_base', default=None))

        if grn.reversal_of_id:
            info['reversal_note'] = f'Reversal of {_attr(grn, "reversal_of", "grn_no")}'
        if grn.rejection_reason:
            info['rejection_reason'] = grn.rejection_reason
        if grn.remarks:
            info['remarks'] = grn.remarks

        return info

    def _totals_rows(self, grn, is_general, transport_currency, total_goods,
                     total_transport, total_load_unload, total_inventory):
        currency_prefix = f'{transport_currency} ' if transport_currency else ''
        rows = [('Goods Value (Base)', _fmt_amount(total_goods), False)]

        if not is_general:
            rows += [
                (f'Add: Transport Cost ({currency_prefix.strip() or "entered"})',
                 f'{currency_prefix}{_fmt_amount(total_transport)}', False),
                (f'Add: Load / Unload Cost ({currency_prefix.strip() or "entered"})',
                 f'{currency_prefix}{_fmt_amount(total_load_unload)}', False),
                ('Landed Cost Capitalised (Base)',
                 _fmt_amount(total_inventory - total_goods), False),
            ]

        rows.append(('TOTAL INVENTORY VALUE (BASE)', _fmt_amount(total_inventory), True))

        # `grn_value_base` is what was actually posted to the GL on approval.
        # Print it alongside rather than instead of the computed total: a
        # divergence is a real finding and must not be hidden by preferring one.
        posted = _dec(grn.grn_value_base)
        if posted > _ZERO:
            rows.append(('Posted to GL on Approval (Base)', _fmt_amount(posted), False))

        return rows

    def _qc_rows(self, inspections):
        rows = []
        for qc in inspections:
            for line in qc.line_items.all().order_by('line_no'):
                remarks = ' | '.join(p for p in (line.defect_reason, line.remarks) if p)
                rows.append([
                    qc.qc_no,
                    qc.get_status_display(),
                    qc.get_inspection_type_display(),
                    _attr(line, 'item', 'name'),
                    _fmt_qty(line.received_quantity),
                    _fmt_qty(line.inspected_quantity),
                    _fmt_qty(line.accepted_quantity),
                    _fmt_qty(line.rejected_quantity),
                    line.get_disposition_display(),
                    remarks,
                ])
        return rows

    @staticmethod
    def _qc_empty_text(grn, is_general, qc_state):
        """Why there is nothing to show — the two NOT_APPLICABLE cases differ.

        A general-items receipt is never inspected; a purchase-order receipt is,
        just not yet, because its goods only reach quarantine on approval.
        """
        if qc_state == 'NOT_APPLICABLE':
            if is_general:
                return ('Quality control does not apply to this receipt — the goods were '
                        'booked straight into available stock without a quarantine hold.')
            return ('No quality control has been carried out: this receipt is '
                    f'{(grn.get_status_display() or "").lower()}, and goods are only received '
                    'into quarantine for inspection once the receipt is approved.')
        if qc_state == 'NOT_STARTED':
            return ('No QC inspection has been raised yet. The received goods are held '
                    'in quarantine until an inspection is approved.')
        return 'No QC inspection lines have been recorded for this receipt.'

    @staticmethod
    def _notes(grn, is_general, uom_uniform):
        notes = []
        if is_general:
            notes.append(
                'General-items receipt: goods are valued at the entered unit cost and '
                'booked directly to available stock. Transport and handling costs '
                'recorded on the lines are not capitalised into the inventory value.'
            )
        else:
            notes.append(
                'Inventory value is the goods value plus transport and handling '
                'capitalised per the receipt\'s cost allocation method (IAS 2 landed cost). '
                'Received goods are held in quarantine until a QC inspection is approved.'
            )
        if not uom_uniform:
            notes.append(
                'Quantity totals are omitted: the lines use more than one unit of measure.'
            )
        if grn.is_reversed:
            notes.append(
                'This receipt has been reversed. Its stock and accounting effects have '
                'been unwound; the record is retained for audit.'
            )
        return notes

    # ── entry point ─────────────────────────────────────────────────────────

    def generate_pdf(self, grn_id):
        context = self._build_context(grn_id)
        context['signature_boxes'] = self._signatories(context['grn'])

        pdf_util = GRNReceiptPDFExportUtil(
            request=self.request,
            title=context['title'],
            sub_header=self.sub_header,
            company_reference_id=context['company_reference_id'],
        )
        return pdf_util.generate_receipt_pdf(
            file_name=context['file_name'],
            context=context,
        )
