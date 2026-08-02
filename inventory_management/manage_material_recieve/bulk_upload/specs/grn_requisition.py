"""
Bulk upload spec: general (non-budget) requisition items received straight into stock.

No PO, no supplier, no payable and no challan — the receipt is against a
requisition's GENERAL_ITEMS lines and lands directly in AVAILABLE stock. Because
there is no purchase price to value it at, `Received Unit Cost` matters here in a
way it never does for a PO receipt: leave it blank and the service falls back to
the requisition line's price and then to the live moving-average, and fails the row
if neither yields a positive cost.

Shape and dropdown chain mirror `grn_po`: rows sharing `GRN Ref` become one
receipt, Requisition → Item narrows, Warehouse → Bin narrows.
"""
from decimal import Decimal

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_DATE,
    KIND_DECIMAL,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
)

from ...models import GoodsReceiptNote, GoodsReceiptNoteStatus
from ...utils.grn_creation_service import GRNCreationService
from . import _grn_common as common

_ZERO = Decimal('0')

REQUISITION_SHEET = 'Ref - Requisitions'
REQ_LINE_SHEET = 'Ref - Requisition Items'
WAREHOUSE_SHEET = 'Ref - Warehouses'
BIN_SHEET = 'Ref - Bins'

HEADER_KEYS = ('requisition_no', 'warehouse_code', 'receive_date', 'header_remarks')


class GRNRequisitionBulkUploadSpec(BulkUploadSpec):
    key = 'grn-requisition'
    feature = 'manage-meterials-received'
    label = 'Goods Received (General Items from Requisition)'
    description = (
        'Receive a requisition\'s general, non-budget items straight into stock — '
        'no purchase order involved.'
    )

    document_key_column = common.DOCUMENT_KEY
    document_header_columns = HEADER_KEYS
    document_noun = 'receipt'

    instructions = (
        'One row per received item. Rows sharing the same GRN Ref become ONE receipt.',
        'Only GENERAL_ITEMS requisition lines can be received this way — budgeted '
        'items must go through a purchase order.',
        'Pick the Requisition first: the Item dropdown then shows only that '
        'requisition\'s outstanding general items.',
        'Received Unit Cost may be left blank — the requisition price, then the live '
        'average stock cost, are used. A row is rejected if neither gives a cost.',
        'Everything is created as DRAFT. Submit for approval afterwards.',
    )

    needs_sequence_lock = True

    columns = (
        ColumnSpec(
            'grn_ref', 'GRN Ref', KIND_TEXT, required=True, width=14,
            help_text='Your grouping label. Rows with the same value become one receipt.',
        ),
        ColumnSpec(
            'requisition_no', 'Requisition No', KIND_LOOKUP, required=True,
            reference='requisitions', width=22,
            help_text='An approved requisition with general items still to receive.',
        ),
        ColumnSpec(
            'warehouse_code', 'Warehouse Code', KIND_LOOKUP, required=True,
            reference='warehouses', width=18,
        ),
        ColumnSpec(
            'receive_date', 'Receive Date', KIND_DATE, required=True, width=14,
            help_text='YYYY-MM-DD. Cannot be in the future.',
        ),
        ColumnSpec('header_remarks', 'Receipt Remarks', KIND_TEXT, width=24),

        # ── per line ──
        ColumnSpec(
            'item_sku', 'Item SKU', KIND_LOOKUP, required=True,
            reference='requisition_lines', depends_on='requisition_no', width=22,
            help_text='Pick the requisition first.',
        ),
        ColumnSpec(
            'received_quantity', 'Received Qty', KIND_DECIMAL, required=True, width=14,
        ),
        ColumnSpec(
            'received_unit_cost', 'Received Unit Cost', KIND_DECIMAL, width=17,
            help_text='Base currency. Blank = use the requisition price / average cost.',
        ),
        ColumnSpec(
            'bin_code', 'Bin', KIND_LOOKUP, reference='bins',
            depends_on='warehouse_code', width=14,
            help_text='Optional put-away bin. Blank = warehouse level.',
        ),
        ColumnSpec('line_remarks', 'Line Remarks', KIND_TEXT, width=22),
    )

    references = (
        ReferenceSpec('requisitions', REQUISITION_SHEET, common.load_requisitions),
        ReferenceSpec(
            'requisition_lines', REQ_LINE_SHEET, common.load_requisition_lines,
            columns=('code', 'name', 'requisition_no'), parent_field='requisition_no',
        ),
        ReferenceSpec('warehouses', WAREHOUSE_SHEET, common.load_warehouses),
        ReferenceSpec(
            'bins', BIN_SHEET, common.load_bins,
            columns=('code', 'name', 'warehouse_code'), parent_field='warehouse_code',
        ),
    )

    def sample_row(self, ctx):
        requisitions = common.load_requisitions(ctx)
        warehouses = common.load_warehouses(ctx)
        return {
            'grn_ref': 'GRN-1',
            'requisition_no': requisitions[0]['code'] if requisitions else '',
            'warehouse_code': warehouses[0]['code'] if warehouses else '',
            'received_quantity': 5,
        }

    # ── Validation ───────────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        requisition = self._resolve_requisition(ctx, row.get('requisition_no'), errors)
        warehouse = common.resolve_warehouse(ctx, row.get('warehouse_code'), errors)
        location = common.resolve_bin(ctx, warehouse, row.get('bin_code'), errors)

        try:
            GRNCreationService.parse_receive_date(row.get('receive_date'))
        except Exception as exc:
            errors.add(_text(exc), 'receive_date')

        quantity = _decimal(row.get('received_quantity'))
        if quantity is None or quantity <= _ZERO:
            errors.add('Received Qty must be greater than 0.', 'received_quantity')

        req_line = None
        if requisition is not None:
            req_line, error = GRNCreationService.resolve_requisition_line_by_item(
                requisition, row.get('item_sku'),
            )
            if error:
                errors.add(error, 'item_sku')
            elif quantity is not None and quantity > _ZERO:
                # The same rule the screen enforces, minus the sibling-draft term:
                # this receipt does not exist yet, and file-wide totals are handled
                # in cross_validate.
                _resolved, message = (
                    GRNCreationService.resolve_requisition_receipt_line(
                        requisition, req_line.pk, quantity,
                    )
                )
                if message:
                    errors.add(message, 'received_quantity')

        unit_cost = _decimal(row.get('received_unit_cost'))
        if unit_cost is not None and unit_cost < _ZERO:
            errors.add(
                'Received Unit Cost cannot be negative.', 'received_unit_cost',
            )

        row['_requisition_id'] = str(requisition.pk) if requisition else None
        row['_requisition_line_id'] = str(req_line.pk) if req_line else None
        row['_warehouse_id'] = str(warehouse.pk) if warehouse else None
        row['_bin_id'] = str(location.pk) if location else None
        return row

    def _resolve_requisition(self, ctx, requisition_no, errors):
        cache = ctx.cache.setdefault('_requisition_by_no', {})
        token = str(requisition_no or '').strip()
        if not token:
            errors.add('Requisition No is required.', 'requisition_no')
            return None
        if token not in cache:
            try:
                requisition = GRNCreationService.resolve_requisition_by_no(
                    token, company_id=ctx.company_id,
                )
                GRNCreationService.ensure_requisition_receivable(requisition)
                cache[token] = requisition
            except Exception as exc:
                cache[token] = _text(exc)
        entry = cache[token]
        if isinstance(entry, str):
            errors.add(entry, 'requisition_no')
            return None
        return entry

    def cross_validate(self, ctx, rows):
        super().cross_validate(ctx, rows)
        self._check_file_wide_quantities(rows)

    def _check_file_wide_quantities(self, rows):
        """
        Total up each requisition line across the file.

        Unlike a PO line, the same requisition line may legitimately appear twice in
        one receipt (two put-away bins), so this only guards the total.
        """
        from requisition_management.models import RequisitionLineItem

        line_ids = {
            normalized.get('_requisition_line_id')
            for _n, normalized, _e in rows
            if normalized.get('_requisition_line_id')
        }
        if not line_ids:
            return
        lines = {
            str(line.pk): line
            for line in RequisitionLineItem.objects
            .select_related('requisition_item').filter(pk__in=line_ids)
        }

        def remaining_for(key):
            line = lines.get(key)
            if line is None:
                return None
            return (
                (line.requisition_quantity or _ZERO) - (line.received_quantity or _ZERO)
            )

        budget = common.LineBudget(remaining_for)
        for _row_number, normalized, errors in rows:
            if errors:
                continue
            key = normalized.get('_requisition_line_id')
            quantity = _decimal(normalized.get('received_quantity'))
            line = lines.get(key)
            if key is None or quantity is None or line is None:
                continue
            budget.take(
                key, quantity,
                getattr(line.requisition_item, 'name', 'Item'),
                errors, 'received_quantity',
            )

    # ── Commit ───────────────────────────────────────────────────────────────

    def commit_document(self, ctx, document_key, normalized_rows):
        from requisition_management.models import Requisition

        header = normalized_rows[0]
        requisition = Requisition.objects.get(pk=header['_requisition_id'])

        lines = [
            {
                'requisition_line_id': row['_requisition_line_id'],
                'received_quantity': row.get('received_quantity'),
                'received_unit_cost': row.get('received_unit_cost'),
                'bin_id': row.get('_bin_id'),
                'remarks': row.get('line_remarks') or '',
            }
            for row in normalized_rows
        ]

        service = GRNCreationService(
            employee=ctx.employee, audit_request=ctx.request_stub,
        )
        grn, _errors = service.create_requisition_grn(
            requisition=requisition,
            warehouse_id=header['_warehouse_id'],
            receive_date=header.get('receive_date'),
            lines=lines,
            remarks=header.get('header_remarks') or '',
            strict=True,
        )
        return grn, f'{grn.grn_no} (Requisition {requisition.requisition_no})'

    # ── Bulk submit ──────────────────────────────────────────────────────────

    def submittable_queryset(self, ctx):
        """
        Every draft receipt of this company, not only the general-items ones.

        Submission is source-independent — one `GRNApprovalService` handles both —
        and a user ticking rows in the list does not think in terms of which spec
        would have created them. Deliberately identical to `grn-po`'s, so whichever
        spec key the caller passes behaves the same.
        """
        return GoodsReceiptNote.objects.filter(
            status=GoodsReceiptNoteStatus.DRAFT,
            warehouse__project__project_type__company_id=ctx.company_id,
        )

    def submit_one(self, ctx, object_id):
        from ...utils.grn_approval_service import GRNApprovalService

        grn = self.submittable_queryset(ctx).filter(pk=object_id).first()
        if grn is None:
            raise ValueError(
                'This goods receipt is no longer a draft for the selected company, '
                'so it cannot be submitted.'
            )
        GRNApprovalService().submit_for_approval(grn, ctx.employee)
        return f'{grn.grn_no} submitted for approval'


def _decimal(value):
    if value in (None, ''):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _text(exc):
    try:
        from system_manager.error_flattener import flatten_error

        return str(flatten_error(exc))
    except Exception:
        return str(exc)


grn_requisition_bulk_spec = register_spec(GRNRequisitionBulkUploadSpec())
