"""
Bulk upload spec: material issues against a specific goods receipt.

The only creation path with exact, user-asserted provenance: each line is stamped with
its GRN line, purchase order line and requisition line, and
`source_link_basis=EXPLICIT`. The others derive provenance at approval instead.

What "issuable" means here
--------------------------
A receipt line's received quantity is not what can be issued.
`issuable_grn_lines` nets off three separate things — the QC-accepted portion (the
rest is rejected or still in quarantine), quantity already drawn by approved issues,
and the live AVAILABLE balance, since the stock may since have been transferred or
consumed elsewhere. This spec validates against that same figure, and
`MaterialIssueGrnService.create_from_grn` re-validates it at commit; neither is
decoration, because the number moves.

Lines are keyed by the receipt's own line number, not by item SKU, because a receipt
can carry one item on two lines and `resolve_grn_sourced_line` refuses an ambiguous
item for exactly that reason.

Known limitation, inherited not introduced: `issuable_grn_lines` reads the item off
`po_line_item`, so a requisition-general receipt (which has no purchase order lines)
offers nothing to issue. Those items are consumed with the free-form template.
"""
from decimal import Decimal

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_DATE,
    KIND_DECIMAL,
    KIND_INT,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
)

from ...utils.material_issue_grn_service import (
    MaterialIssueGrnService,
    issuable_grn_lines,
)
from . import _mi_common as common

_ZERO = Decimal('0')

HEADER_KEYS = (
    'grn_no', 'project_code', 'cost_center_name', 'issue_date', 'purpose',
    'header_remarks',
)


class MaterialIssueGrnBulkUploadSpec(BulkUploadSpec):
    key = 'material-issue-grn'
    feature = 'material-issue'
    label = 'Material Issue (From Goods Receipt)'
    description = (
        'Issue what a specific receipt delivered, with exact provenance recorded '
        'against each receipt line.'
    )

    document_key_column = common.DOCUMENT_KEY
    document_header_columns = HEADER_KEYS
    document_noun = 'issue'

    needs_sequence_lock = True

    instructions = (
        'One row per receipt line to issue. Rows sharing the same Issue Ref become '
        'ONE issue.',
        'Pick the GRN first: the GRN Line dropdown then shows only that receipt\'s '
        'lines that still have issuable quantity.',
        'Issuable is not the received quantity — it is what QC accepted, less what '
        'earlier issues already drew, capped by the stock actually on hand.',
        'The warehouse is the receipt\'s own and cannot be chosen.',
        'Cost Center is required: an issue cannot be submitted for approval without '
        'one.',
        'Everything is created as DRAFT. Submit for approval afterwards.',
    )

    columns = (
        ColumnSpec(
            'issue_ref', 'Issue Ref', KIND_TEXT, required=True, width=14,
            help_text='Your grouping label. Rows with the same value become one issue.',
        ),
        ColumnSpec(
            'grn_no', 'GRN No', KIND_LOOKUP, required=True, reference='grns', width=20,
            help_text='An approved receipt with lines still issuable.',
        ),
        ColumnSpec(
            'project_code', 'Project Code', KIND_LOOKUP, reference='projects',
            width=18,
            help_text='Optional. When set, the Cost Center must belong to it.',
        ),
        ColumnSpec(
            'cost_center_name', 'Cost Center', KIND_LOOKUP, required=True,
            reference='cost_centers', width=24,
            help_text='Charged with the consumption. Required to submit for approval.',
        ),
        ColumnSpec(
            'issue_date', 'Issue Date', KIND_DATE, width=14,
            help_text='YYYY-MM-DD. Cannot be in the future. Blank = today.',
        ),
        ColumnSpec('purpose', 'Purpose', KIND_TEXT, width=24),
        ColumnSpec('header_remarks', 'Issue Remarks', KIND_TEXT, width=24),

        # ── per line ──
        ColumnSpec(
            'grn_line_no', 'GRN Line', KIND_LOOKUP, required=True, reference='grn_lines',
            depends_on='grn_no', width=12,
            help_text='Pick the GRN first. The receipt\'s own line number.',
        ),
        ColumnSpec(
            'quantity', 'Quantity', KIND_DECIMAL, required=True, width=14,
            help_text='Base unit. Capped at the line\'s issuable quantity.',
        ),
        ColumnSpec(
            'bin_code', 'Bin', KIND_LOOKUP, reference='bins', width=14,
            help_text='Optional. Blank = the bin the receipt put it away in.',
        ),
        ColumnSpec(
            'serial_numbers', 'Serial Numbers', KIND_TEXT, width=28,
            help_text='Comma-separated. Serial-tracked items only.',
        ),
        ColumnSpec('line_remarks', 'Line Remarks', KIND_TEXT, width=22),
    )

    references = (
        ReferenceSpec('grns', 'Ref - Goods Receipts', common.load_issuable_grns),
        ReferenceSpec(
            'grn_lines', 'Ref - Receipt Lines', common.load_issuable_grn_lines,
            columns=('code', 'name', 'grn_no'), parent_field='grn_no',
        ),
        ReferenceSpec('projects', 'Ref - Projects', common.load_projects),
        ReferenceSpec('cost_centers', 'Ref - Cost Centers', common.load_cost_centers),
        #: Not narrowed by warehouse: the warehouse is the receipt's, and is not a
        #: column here, so there is no parent for a dependent list to hang off.
        #: `validate_row` checks bin ownership against the receipt's warehouse.
        ReferenceSpec('bins', 'Ref - Bins', common.load_bins,
                      columns=('code', 'name', 'warehouse_code')),
    )

    def sample_row(self, ctx):
        receipts = common.load_issuable_grns(ctx)
        cost_centers = common.load_cost_centers(ctx)
        return {
            'issue_ref': 'MI-1',
            'grn_no': receipts[0]['code'] if receipts else '',
            'cost_center_name': cost_centers[0]['code'] if cost_centers else '',
            'grn_line_no': 1,
            'quantity': 1,
        }

    # ── Validation ───────────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        receipt = self._resolve_receipt(ctx, row.get('grn_no'), errors)
        project = common.resolve_project(ctx, row.get('project_code'), errors)
        cost_center = common.resolve_cost_center(
            ctx, row.get('cost_center_name'), project, errors,
        )
        common.parse_issue_date(row.get('issue_date'), errors)

        location = common.resolve_bin(
            ctx, getattr(receipt, 'warehouse', None), row.get('bin_code'), errors,
        )

        quantity = common.decimal_or_none(row.get('quantity'))
        if quantity is None or quantity <= _ZERO:
            errors.add('Quantity must be greater than 0.', 'quantity')

        feed_row = None
        if receipt is not None:
            feed_row = self._resolve_line(ctx, receipt, row.get('grn_line_no'), errors)
            if feed_row is not None and quantity is not None and quantity > _ZERO:
                if quantity > feed_row['remaining_issuable']:
                    reason = feed_row.get('unavailable_reason')
                    errors.add(
                        f'{feed_row["item_name"]}: only '
                        f'{feed_row["remaining_issuable"]:g} is issuable from this '
                        f'receipt line'
                        + (f' — {reason}.' if reason else '.'),
                        'quantity',
                    )

        self._check_serials(ctx, feed_row, quantity, row, errors)

        row['_grn_id'] = str(receipt.pk) if receipt is not None else None
        row['_grn_line_id'] = feed_row['grn_line_id'] if feed_row else None
        row['_project_code'] = project.pk if project else None
        row['_cost_center_id'] = str(cost_center.pk) if cost_center else None
        # Only an explicitly named bin travels. `create_from_grn` already falls back
        # to the bin (and batch) the receipt put the goods away in, and duplicating
        # that default here would just give it somewhere to drift out of step.
        row['_bin_id'] = str(location.pk) if location else None
        return row

    def _resolve_receipt(self, ctx, grn_no, errors):
        cache = ctx.cache.setdefault('_mi_receipt_by_no', {})
        token = str(grn_no or '').strip()
        if not token:
            errors.add('GRN No is required.', 'grn_no')
            return None

        if token not in cache:
            cache[token] = self._load_receipt(ctx, token)

        entry = cache[token]
        if isinstance(entry, str):
            errors.add(entry, 'grn_no')
            return None
        return entry

    @staticmethod
    def _load_receipt(ctx, grn_no):
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNote,
            GoodsReceiptNoteStatus,
        )

        receipt = (
            GoodsReceiptNote.objects
            .select_related('warehouse', 'purchase_order')
            .filter(
                grn_no=grn_no,
                warehouse__project__project_type__company_id=ctx.company_id,
            )
            .first()
        )
        if receipt is None:
            return f'Goods receipt "{grn_no}" was not found for this company.'
        if receipt.status != GoodsReceiptNoteStatus.APPROVED:
            return (
                f'Goods receipt "{grn_no}" is {receipt.get_status_display()}. '
                f'Material can only be issued from an APPROVED receipt.'
            )
        if receipt.is_reversed:
            return (
                f'Goods receipt "{grn_no}" has been reversed; it cannot supply an issue.'
            )
        return receipt

    def _resolve_line(self, ctx, receipt, line_no, errors):
        """
        The issuable-feed row for a receipt line number.

        `issuable_grn_lines` is cached per receipt for the whole run: it costs several
        queries and a file typically carries every line of a receipt.
        """
        cache = ctx.cache.setdefault('_mi_grn_feed', {})
        if receipt.pk not in cache:
            cache[receipt.pk] = {
                int(row['line_no']): row for row in issuable_grn_lines(receipt)
            }
        feed = cache[receipt.pk]

        if line_no is None:
            errors.add('GRN Line is required.', 'grn_line_no')
            return None

        try:
            line_no = int(str(line_no).strip())
        except (TypeError, ValueError):
            errors.add(f'"{line_no}" is not a valid GRN line number.', 'grn_line_no')
            return None

        feed_row = feed.get(line_no)
        if feed_row is None:
            available = ', '.join(str(n) for n in sorted(feed)) or 'none'
            errors.add(
                f'{receipt.grn_no} has no issuable line {line_no}. Its issuable '
                f'lines are: {available}.',
                'grn_line_no',
            )
            return None
        if feed_row['remaining_issuable'] <= _ZERO:
            reason = feed_row.get('unavailable_reason') or 'nothing is issuable'
            errors.add(
                f'{receipt.grn_no} line {line_no} ({feed_row["item_name"]}) cannot be '
                f'issued — {reason}.',
                'grn_line_no',
            )
            return None
        return feed_row

    def _check_serials(self, ctx, feed_row, quantity, row, errors):
        from ....models import Item
        from ....stock_management.utils.serial_service import is_serial_tracked

        serials = common.split_serials(row.get('serial_numbers'))
        row['serial_numbers'] = serials

        if feed_row is None:
            return
        item = Item.objects.filter(pk=feed_row['item_id']).first()
        if item is None:
            return
        if not is_serial_tracked(item):
            if serials:
                errors.add(
                    f'Item {feed_row["item_sku"]} is not serial-tracked — remove the '
                    f'serial numbers.',
                    'serial_numbers',
                )
            return
        if len(set(serials)) != len(serials):
            errors.add('The same serial number is listed twice on this row.',
                       'serial_numbers')
        if quantity is not None and len(serials) != int(quantity):
            errors.add(
                f'Item {feed_row["item_sku"]} is serial-tracked — list exactly '
                f'{int(quantity)} serial number(s), got {len(serials)}.',
                'serial_numbers',
            )

    def cross_validate(self, ctx, rows):
        super().cross_validate(ctx, rows)
        self._check_file_wide_quantities(ctx, rows)

    def _check_file_wide_quantities(self, ctx, rows):
        """
        Total each receipt line across the whole file against its issuable quantity.

        `create_from_grn` checks each line against `remaining_issuable` independently,
        so two rows drawing 60 each of a 100 issuable both pass on their own and the
        second one is the surprise. The same receipt line may legitimately appear
        twice in one issue (two bins), so only the total is guarded — and it is
        guarded across the whole file, since separate issues draw on the same stock.
        """
        feed = ctx.cache.get('_mi_grn_feed') or {}
        by_line = {}
        for row in feed.values():
            for entry in row.values():
                by_line[entry['grn_line_id']] = entry

        def remaining_for(key):
            entry = by_line.get(key)
            return entry['remaining_issuable'] if entry else None

        budget = _LineBudget(remaining_for)
        for _row_number, normalized, errors in rows:
            if errors:
                continue
            key = normalized.get('_grn_line_id')
            quantity = common.decimal_or_none(normalized.get('quantity'))
            entry = by_line.get(key)
            if key is None or quantity is None or entry is None:
                continue
            budget.take(key, quantity, entry['item_name'], errors, 'quantity')

    # ── Commit ───────────────────────────────────────────────────────────────

    def commit_document(self, ctx, document_key, normalized_rows):
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote

        header = normalized_rows[0]
        receipt = GoodsReceiptNote.objects.select_related(
            'warehouse', 'purchase_order',
        ).get(pk=header['_grn_id'])

        lines = [
            {
                'grn_line_id': row['_grn_line_id'],
                'quantity': row.get('quantity'),
                'bin_id': row.get('_bin_id'),
                'serial_numbers': row.get('serial_numbers') or [],
                'remarks': row.get('line_remarks') or '',
            }
            for row in normalized_rows
        ]

        issue = MaterialIssueGrnService().create_from_grn(
            receipt, ctx.company, ctx.employee,
            lines=lines,
            issue_date=header.get('issue_date'),
            project_id=header.get('_project_code'),
            cost_center_id=header.get('_cost_center_id'),
            purpose=header.get('purpose') or '',
            remarks=header.get('header_remarks') or '',
        )
        return issue, f'{issue.issue_no} (GRN {receipt.grn_no}, {len(lines)} lines)'

    # ── Bulk submit ──────────────────────────────────────────────────────────

    def submittable_queryset(self, ctx):
        return common.draft_issues(ctx)

    def submit_one(self, ctx, object_id):
        return common.submit_draft(ctx, object_id)


class _LineBudget:
    """
    Tracks how much of each receipt line the *file* has already claimed.

    Same shape as the goods-receipt version, and for the same reason: the per-row
    check only sees what the database knows, and the database does not yet know about
    the other rows of this upload.
    """

    def __init__(self, remaining_for):
        self._remaining_for = remaining_for
        self._claimed = {}

    def take(self, key, quantity, label, errors, field):
        remaining = self._remaining_for(key)
        if remaining is None or quantity is None:
            return False
        already = self._claimed.get(key, _ZERO)
        if quantity > remaining - already:
            left = remaining - already
            if already:
                errors.add(
                    f'{label}: this file already issues {already:g} of the '
                    f'{remaining:g} issuable, so only {left:g} is left. Reduce this '
                    f'row or remove the duplicate.',
                    field,
                )
            else:
                errors.add(f'{label}: only {remaining:g} is issuable.', field)
            return False
        self._claimed[key] = already + quantity
        return True


material_issue_grn_bulk_spec = register_spec(MaterialIssueGrnBulkUploadSpec())
