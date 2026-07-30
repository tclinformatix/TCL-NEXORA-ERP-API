"""
Bulk upload spec: QC inspection results.

This spec is shaped differently from every other one in the framework, and the
difference is worth understanding before changing it.

**The template arrives full, not empty.** Every approved, unreversed goods receipt
has lines sitting in QUARANTINE waiting for a verdict, so `prepopulate` writes all
of them out with their identity columns locked. The user only overwrites the outcome
columns where reality differed from "accepted in full".

**Uploading is an upsert, not a create.** A receipt's DRAFT QC is opened if nobody
has opened one yet, and the row's outcome is recorded into it — the same two calls
the screen makes, in the same order. That means a file can be uploaded twice: the
second run finds the existing DRAFT and overwrites the same lines. Idempotent by
construction, which matters because these files get corrected and re-uploaded.

**Defaults are pre-filled from wherever the truth already is.** If a DRAFT QC
already exists for a receipt — somebody started it on screen — its line values are
what the template ships, not the seeded full-accept defaults. Downloading and
re-uploading unchanged must never silently discard work already recorded.

**Deleting a row means "leave that line alone", not "skip it".** An unlisted line
keeps whatever the DRAFT holds, which for a QC opened by this import is the seeded
full acceptance. There is no way to express "do not inspect this" — a receipt is
dispositioned in full or not at all, by design.

Nothing is approved here. The disposition cascade (stock released from quarantine,
supplier debit notes) fires on signatory approval, so the companion action is
Bulk Submit.
"""
from decimal import Decimal

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_CHOICE,
    KIND_DECIMAL,
    KIND_INT,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
)

from ...models import (
    QCInspection,
    QCInspectionLine,
    QCInspectionStatus,
    QCInspectionType,
    QCLineDisposition,
)
from ...utils.qc_inspection_service import QCInspectionService

_ZERO = Decimal('0')

DOCUMENT_KEY = 'grn_no'

#: QC statuses that close a receipt to further result entry. A DRAFT is fair game
#: (that is the whole upsert story) and a REJECTED one is history — the receipt can
#: be inspected again.
LOCKED_QC_STATUSES = (
    QCInspectionStatus.PENDING_APPROVAL,
    QCInspectionStatus.APPROVED,
)

REJECT_DISPOSITIONS = (
    QCLineDisposition.REJECT_RETURN,
    QCLineDisposition.REJECT_SCRAP,
)

HEADER_KEYS = ('inspection_type', 'overall_remarks')


class QCResultsBulkUploadSpec(BulkUploadSpec):
    key = 'qc-results'
    feature = 'qc-inspection'
    label = 'Quality Control Inspection Results'
    description = (
        'Record accept / reject outcomes for every goods receipt line awaiting '
        'inspection. The template comes pre-filled.'
    )

    document_key_column = DOCUMENT_KEY
    document_header_columns = HEADER_KEYS
    document_noun = 'inspection'

    prepopulates = True

    #: One inspection line per receipt line — a row that repeats a line is a
    #: mistake, not a second put-away.
    unique_within_file = (('grn_no', 'grn_line_no'),)

    #: `QCInspection._generate_qc_no` derives its serial by reading the last
    #: `qc_no` and adding one, so two concurrent imports can pick the same number
    #: against a unique column.
    needs_sequence_lock = True

    instructions = (
        'This template is PRE-FILLED with every goods receipt line awaiting '
        'inspection. Do not add rows.',
        'The blue columns identify the line — leave them exactly as they are.',
        'Defaults accept everything in full. Change only the lines where something '
        'was rejected or only part was inspected.',
        'Accepted + Rejected can never exceed Received. A Rejected quantity above '
        'zero needs both a Defect Reason and a reject Disposition.',
        'Price Adjustment applies to CONDITIONAL acceptance only.',
        'Deleting a row leaves that line at its current value — it does not skip '
        'inspection. Everything is saved as DRAFT; submit for approval afterwards.',
    )

    columns = (
        # ── identity: pre-filled and locked ──
        ColumnSpec(
            'grn_no', 'GRN No', KIND_TEXT, required=True, locked=True, width=20,
            help_text='Pre-filled. Rows sharing this value form one inspection.',
        ),
        ColumnSpec(
            'grn_line_no', 'GRN Line', KIND_INT, required=True, locked=True, width=10,
            help_text='Pre-filled. The receipt line being inspected.',
        ),
        ColumnSpec(
            'item_sku', 'Item', KIND_TEXT, locked=True, width=24,
            help_text='Pre-filled, for your reference.',
        ),
        ColumnSpec(
            'received_quantity', 'Received Qty', KIND_DECIMAL, locked=True, width=14,
            help_text='Pre-filled. The quantity in quarantine — your ceiling.',
        ),

        # ── the outcome: what the user fills in ──
        ColumnSpec(
            'inspected_quantity', 'Inspected Qty', KIND_DECIMAL, required=True,
            width=14, help_text='How much was actually examined. Cannot exceed Received.',
        ),
        ColumnSpec(
            'accepted_quantity', 'Accepted Qty', KIND_DECIMAL, required=True, width=14,
            help_text='Released to available stock on approval.',
        ),
        ColumnSpec(
            'rejected_quantity', 'Rejected Qty', KIND_DECIMAL, width=14, default=_ZERO,
            help_text='Handled per Disposition. Needs a Defect Reason when above zero.',
        ),
        ColumnSpec(
            'disposition', 'Disposition', KIND_CHOICE, required=True, width=20,
            choices=tuple(choice.value for choice in QCLineDisposition),
            default=QCLineDisposition.ACCEPT.value,
            help_text='How the rejected quantity is handled.',
        ),
        ColumnSpec(
            'defect_reason', 'Defect Reason', KIND_TEXT, width=26,
            help_text='Required whenever Rejected Qty is above zero.',
        ),
        ColumnSpec(
            'price_adjustment', 'Price Adjustment', KIND_DECIMAL, width=16,
            default=_ZERO,
            help_text='Base currency. CONDITIONAL disposition only — raises a debit note.',
        ),
        ColumnSpec('line_remarks', 'Line Remarks', KIND_TEXT, width=24),

        # ── header: repeated on every row of one inspection ──
        ColumnSpec(
            'inspection_type', 'Inspection Type', KIND_CHOICE, width=18,
            choices=tuple(choice.value for choice in QCInspectionType),
            default=QCInspectionType.FULL.value,
            help_text='Same value on every row of one GRN.',
        ),
        ColumnSpec(
            'overall_remarks', 'Inspection Remarks', KIND_TEXT, width=26,
            help_text='Same value on every row of one GRN.',
        ),
    )

    #: No reference sheets. Every value a user may legitimately enter is either a
    #: fixed choice (rendered inline) or already written into the row, so a lookup
    #: list would be dead weight in all three formats.
    references = ()

    # ── Template ─────────────────────────────────────────────────────────────

    def prepopulate(self, ctx):
        """One row per receipt line awaiting inspection, defaults filled in."""
        receipts = list(_inspectable_receipts(ctx.company_id))
        if not receipts:
            return []

        receipt_ids = [receipt.pk for receipt in receipts]
        existing = _draft_line_values(receipt_ids)

        rows = []
        for receipt in receipts:
            lines = (
                receipt.line_items
                .select_related('po_line_item__item', 'item')
                .order_by('line_no')
            )
            for line in lines:
                received = line.received_quantity or _ZERO
                item = line.resolved_item
                current = existing.get(line.pk)
                rows.append({
                    'grn_no': receipt.grn_no,
                    'grn_line_no': line.line_no,
                    'item_sku': getattr(item, 'sku', '') or '',
                    'received_quantity': received,
                    # An in-progress DRAFT wins over the defaults: a download must
                    # never hand back a file that undoes what was already recorded.
                    'inspected_quantity': (
                        current['inspected'] if current else received
                    ),
                    'accepted_quantity': (
                        current['accepted'] if current else received
                    ),
                    'rejected_quantity': (
                        current['rejected'] if current else _ZERO
                    ),
                    'disposition': (
                        current['disposition'] if current
                        else QCLineDisposition.ACCEPT.value
                    ),
                    'defect_reason': (current['defect_reason'] if current else '') or '',
                    'price_adjustment': (
                        current['price_adjustment'] if current else _ZERO
                    ),
                    'line_remarks': (current['remarks'] if current else '') or '',
                    'inspection_type': QCInspectionType.FULL.value,
                })
        return rows

    def sample_row(self, ctx):
        """
        Never used in practice.

        The JSON builder only falls back to a sample when `prepopulate` is empty,
        which for this spec means there is nothing awaiting inspection at all — and
        then an invented GRN number would be worse than an empty rows array.
        """
        return {}

    # ── Validation ───────────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        receipt = self._resolve_receipt(ctx, row.get('grn_no'), errors)
        line = None
        if receipt is not None:
            line = self._resolve_line(ctx, receipt, row.get('grn_line_no'), errors)

        received = (line.received_quantity or _ZERO) if line is not None else None
        if line is not None:
            self._check_identity(row, line, received, errors)
            self._check_quantities(row, received, errors)
        self._check_disposition(row, errors)

        row['_grn_id'] = str(receipt.pk) if receipt is not None else None
        row['_grn_line_id'] = str(line.pk) if line is not None else None
        return row

    # ── Validation: resolution ───────────────────────────────────────────────

    def _resolve_receipt(self, ctx, grn_no, errors):
        """
        The receipt for a `GRN No`, or None with an error explaining why not.

        Cached per run because a receipt has as many rows as it has lines, and the
        eligibility check behind this costs a query.
        """
        cache = ctx.cache.setdefault('_qc_receipt_by_no', {})
        token = str(grn_no or '').strip()
        if not token:
            errors.add('GRN No is required.', 'grn_no')
            return None

        if token not in cache:
            cache[token] = _load_inspectable_receipt(ctx.company_id, token)

        entry = cache[token]
        if isinstance(entry, str):
            errors.add(entry, 'grn_no')
            return None
        return entry

    def _resolve_line(self, ctx, receipt, line_no, errors):
        cache = ctx.cache.setdefault('_qc_lines_by_receipt', {})
        if receipt.pk not in cache:
            cache[receipt.pk] = {
                line.line_no: line
                for line in receipt.line_items
                .select_related('po_line_item__item', 'item')
                .all()
            }
        lines = cache[receipt.pk]

        if line_no is None:
            errors.add('GRN Line is required.', 'grn_line_no')
            return None
        line = lines.get(int(line_no))
        if line is None:
            available = ', '.join(str(n) for n in sorted(lines)) or 'none'
            errors.add(
                f'{receipt.grn_no} has no line {line_no}. Its lines are: {available}. '
                f'Do not edit the pre-filled columns.',
                'grn_line_no',
            )
        return line

    # ── Validation: rules ────────────────────────────────────────────────────

    def _check_identity(self, row, line, received, errors):
        """
        Cross-check the two display-only columns against the database.

        They are locked in the template, so a disagreement means the file was
        edited or hand-built — and then the row's outcome would be recorded
        against a line the user did not think they were editing. Better to refuse.
        """
        sku = str(row.get('item_sku') or '').strip()
        actual_sku = str(getattr(line.resolved_item, 'sku', '') or '').strip()
        if sku and actual_sku and sku.lower() != actual_sku.lower():
            errors.add(
                f'Item "{sku}" is not what line {line.line_no} received '
                f'({actual_sku}). Do not edit the pre-filled columns.',
                'item_sku',
            )

        stated = _decimal(row.get('received_quantity'))
        if stated is not None and stated != received:
            errors.add(
                f'Received Qty says {stated:g} but line {line.line_no} received '
                f'{received:g}. Do not edit the pre-filled columns.',
                'received_quantity',
            )

    def _check_quantities(self, row, received, errors):
        """
        Quantity rules, `received` being the ceiling for all of them.

        These mirror `QCInspectionLine.clean` so a spreadsheet is never held to a
        stricter standard than the screen, with one addition: `inspected` above
        `received` is caught here. The model does not check it and the screen shows
        the received quantity beside the field, but a spreadsheet shows nothing —
        and inspecting more than arrived is arithmetic, not judgement.
        """
        inspected = _decimal(row.get('inspected_quantity'))
        accepted = _decimal(row.get('accepted_quantity'))
        rejected = _decimal(row.get('rejected_quantity')) or _ZERO

        for value, field, label in (
            (inspected, 'inspected_quantity', 'Inspected Qty'),
            (accepted, 'accepted_quantity', 'Accepted Qty'),
            (rejected, 'rejected_quantity', 'Rejected Qty'),
        ):
            if value is not None and value < _ZERO:
                errors.add(f'{label} cannot be negative.', field)

        if inspected is not None and inspected > received:
            errors.add(
                f'Inspected Qty ({inspected:g}) is more than was received '
                f'({received:g}).',
                'inspected_quantity',
            )

        if accepted is not None and accepted >= _ZERO and rejected >= _ZERO:
            if accepted + rejected > received:
                errors.add(
                    f'Accepted ({accepted:g}) + Rejected ({rejected:g}) is more than '
                    f'was received ({received:g}).',
                    'accepted_quantity',
                )

    def _check_disposition(self, row, errors):
        rejected = _decimal(row.get('rejected_quantity')) or _ZERO
        disposition = str(row.get('disposition') or '').strip()
        adjustment = _decimal(row.get('price_adjustment')) or _ZERO

        if rejected > _ZERO and not str(row.get('defect_reason') or '').strip():
            errors.add(
                'A Defect Reason is required when Rejected Qty is above zero.',
                'defect_reason',
            )
        if disposition in REJECT_DISPOSITIONS and rejected <= _ZERO:
            errors.add(
                f'Disposition {disposition} needs a Rejected Qty above zero. '
                f'Use ACCEPT if nothing was rejected.',
                'disposition',
            )
        if adjustment < _ZERO:
            errors.add('Price Adjustment cannot be negative.', 'price_adjustment')
        elif adjustment > _ZERO and disposition != QCLineDisposition.CONDITIONAL:
            # The disposition cascade only raises a price-adjustment debit note for
            # CONDITIONAL, so accepting this row would quietly discard the amount.
            errors.add(
                f'Price Adjustment only applies to '
                f'{QCLineDisposition.CONDITIONAL.value} disposition. Clear it or '
                f'change the Disposition.',
                'price_adjustment',
            )

    # ── Commit ───────────────────────────────────────────────────────────────

    def commit_document(self, ctx, document_key, normalized_rows):
        """
        Open (or reuse) the DRAFT inspection for this receipt and record its lines.

        Runs inside the committer's per-document transaction, so a bad line rolls
        back the whole inspection — including a QC this import had just created.
        """
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote

        header = normalized_rows[0]
        receipt = GoodsReceiptNote.objects.select_related(
            'purchase_order__purchaser',
            'purchase_order__requisition__requisition_no__project__project_type__company',
            'requisition__project__project_type__company',
        ).get(pk=header['_grn_id'])

        service = QCInspectionService()
        qc, _created = service.ensure_draft_for_grn(receipt, ctx.employee)

        # Line identity travels as the *GRN* line; the QC line is whatever points
        # at it. A QC opened just now has one per receipt line; a pre-existing
        # DRAFT normally does too, but a mismatch must be reported rather than
        # guessed at.
        qc_line_by_grn_line = {
            str(qc_line.grn_line_id): qc_line
            for qc_line in QCInspectionLine.objects.filter(qc=qc)
        }

        lines = []
        for row in normalized_rows:
            qc_line = qc_line_by_grn_line.get(str(row.get('_grn_line_id')))
            if qc_line is None:
                raise ValueError(
                    f'{qc.qc_no} has no inspection line for GRN line '
                    f'{row.get("grn_line_no")}. Re-download the template.'
                )
            lines.append({
                'line_id': qc_line.pk,
                'inspected_quantity': row.get('inspected_quantity') or 0,
                'accepted_quantity': row.get('accepted_quantity') or 0,
                'rejected_quantity': row.get('rejected_quantity') or 0,
                'price_adjustment': row.get('price_adjustment') or 0,
                'disposition': row.get('disposition') or QCLineDisposition.ACCEPT,
                'defect_reason': row.get('defect_reason') or '',
                'remarks': row.get('line_remarks') or '',
            })

        service.record_line_results(
            qc,
            {
                'inspection_type': header.get('inspection_type'),
                'overall_remarks': header.get('overall_remarks') or '',
                'lines': lines,
            },
            ctx.employee,
        )

        return qc, f'{qc.qc_no} (GRN {receipt.grn_no}, {len(lines)} lines)'

    # ── Bulk submit ──────────────────────────────────────────────────────────

    def submittable_queryset(self, ctx):
        return QCInspection.objects.filter(
            status=QCInspectionStatus.DRAFT,
            company_id=ctx.company_id,
        )

    def submit_one(self, ctx, object_id):
        qc = self.submittable_queryset(ctx).filter(pk=object_id).first()
        if qc is None:
            raise ValueError(
                'This QC inspection is no longer a draft for the selected company, '
                'so it cannot be submitted.'
            )
        QCInspectionService().submit_for_approval(qc, ctx.employee)
        return f'{qc.qc_no} submitted for approval'


# ── Receipt eligibility ──────────────────────────────────────────────────────

def _inspectable_base(company_id):
    """
    Approved receipts of this company that are still open to inspection results.

    Scoped through the warehouse's project rather than the source document,
    because that one chain covers both a PO receipt and a requisition-general one.
    """
    from inventory_management.manage_material_recieve.models import (
        GoodsReceiptNote,
        GoodsReceiptNoteStatus,
    )

    return (
        GoodsReceiptNote.objects
        .filter(
            status=GoodsReceiptNoteStatus.APPROVED,
            is_reversed=False,
            warehouse__project__project_type__company_id=company_id,
        )
        .exclude(qc_inspections__status__in=LOCKED_QC_STATUSES)
    )


def _inspectable_receipts(company_id):
    return (
        _inspectable_base(company_id)
        .select_related(
            'purchase_order__purchaser',
            'requisition__project__project_type__company',
        )
        .order_by('grn_no')
        .distinct()
    )


def _load_inspectable_receipt(company_id, grn_no):
    """The receipt, or a message saying precisely why it cannot be inspected."""
    from inventory_management.manage_material_recieve.models import (
        GoodsReceiptNote,
        GoodsReceiptNoteStatus,
    )

    receipt = _inspectable_base(company_id).filter(grn_no=grn_no).first()
    if receipt is not None:
        return receipt

    # Not eligible — say which of the reasons applies rather than "not found".
    existing = GoodsReceiptNote.objects.filter(grn_no=grn_no).first()
    if existing is None:
        return f'Goods receipt "{grn_no}" does not exist.'
    if _receipt_company_id(existing) != company_id:
        # Covers the unprojected-warehouse case too: a receipt the scope query
        # cannot place is not one this company may inspect.
        return f'Goods receipt "{grn_no}" is not available to this company.'
    if existing.status != GoodsReceiptNoteStatus.APPROVED:
        return (
            f'Goods receipt "{grn_no}" is {existing.get_status_display()}. Only an '
            f'APPROVED receipt has stock in quarantine to inspect.'
        )
    if existing.is_reversed:
        return f'Goods receipt "{grn_no}" has been reversed; it cannot be inspected.'

    locked = (
        QCInspection.objects
        .filter(grn=existing, status__in=LOCKED_QC_STATUSES)
        .first()
    )
    if locked is not None:
        return (
            f'QC inspection {locked.qc_no} for "{grn_no}" is '
            f'{locked.get_status_display()} and can no longer be edited.'
        )
    return f'Goods receipt "{grn_no}" is not open for inspection results.'


def _receipt_company_id(receipt):
    """
    Company id via the same warehouse chain `_inspectable_base` scopes on.

    `Warehouse.project` is nullable, so this can legitimately be None — and a
    receipt whose warehouse has no project matches no company's scope query.
    """
    try:
        return receipt.warehouse.project.project_type.company_id
    except AttributeError:
        return None


def _draft_line_values(receipt_ids):
    """
    Current DRAFT inspection values, keyed by GRN line id.

    Used so the template ships what a part-finished inspection already holds
    instead of resetting it to the full-accept defaults.
    """
    return {
        line.grn_line_id: {
            'inspected': line.inspected_quantity or _ZERO,
            'accepted': line.accepted_quantity or _ZERO,
            'rejected': line.rejected_quantity or _ZERO,
            'disposition': line.disposition,
            'defect_reason': line.defect_reason,
            'price_adjustment': line.price_adjustment or _ZERO,
            'remarks': line.remarks,
        }
        for line in QCInspectionLine.objects.filter(
            qc__grn_id__in=receipt_ids,
            qc__status=QCInspectionStatus.DRAFT,
        )
    }


def _decimal(value):
    if value in (None, ''):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


qc_results_bulk_spec = register_spec(QCResultsBulkUploadSpec())
