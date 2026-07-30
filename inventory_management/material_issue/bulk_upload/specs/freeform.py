"""
Bulk upload spec: free-form material issues.

No source document. This is how general (non-budget) items are consumed — once
received they are ordinary stock, so there is nothing to trace an issue back to and
provenance is derived per line at approval instead of asserted up front.

Quantities are deliberately *not* checked against on-hand stock at validation time.
That is not an oversight: the authoritative guards are the reservation soft-commit at
submit and the hard availability check in `StockMovementService.apply_out`, and stock
moves between validating a file and committing it. Pre-checking would produce
confident errors that are already stale, and confident *passes* that are equally so.
What is checked here is everything that will not have changed: the item exists, the
bin belongs to the warehouse, the entered unit converts to the base unit, and a
serial-tracked item carries exactly as many serials as its quantity.
"""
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

from ...utils.material_issue_service import MaterialIssueService
from . import _mi_common as common

HEADER_KEYS = (
    'warehouse_code', 'project_code', 'cost_center_name', 'issue_date',
    'purpose', 'header_remarks',
)


class MaterialIssueFreeformBulkUploadSpec(BulkUploadSpec):
    key = 'material-issue-freeform'
    feature = 'material-issue'
    label = 'Material Issue (Free-form)'
    description = (
        'Issue items straight out of stock, with no requisition or receipt behind '
        'them — the path for general, non-budget consumption.'
    )

    document_key_column = common.DOCUMENT_KEY
    document_header_columns = HEADER_KEYS
    document_noun = 'issue'

    needs_sequence_lock = True

    instructions = (
        'One row per issued item. Rows sharing the same Issue Ref become ONE issue.',
        'Issue Ref is your own label for grouping (e.g. MI-1) — the real issue '
        'number is generated on import.',
        'Cost Center is required: an issue cannot be submitted for approval without '
        'one, because every journal line needs a cost dimension.',
        'Leave Unit blank to enter the quantity in the item\'s own base unit. Any '
        'other unit needs an active UoM conversion.',
        'Serial numbers go in one cell, comma-separated, and a serial-tracked item '
        'needs exactly as many as its quantity.',
        'Stock availability is NOT checked here — it is enforced when the issue is '
        'submitted and again when it is approved.',
        'Everything is created as DRAFT. Submit for approval afterwards.',
    )

    columns = (
        ColumnSpec(
            'issue_ref', 'Issue Ref', KIND_TEXT, required=True, width=14,
            help_text='Your grouping label. Rows with the same value become one issue.',
        ),
        ColumnSpec(
            'warehouse_code', 'Warehouse Code', KIND_LOOKUP, required=True,
            reference='warehouses', width=18,
            help_text='Stock is withdrawn from this warehouse.',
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
            'item_sku', 'Item SKU', KIND_LOOKUP, required=True, reference='items',
            width=22,
        ),
        ColumnSpec(
            'quantity', 'Quantity', KIND_DECIMAL, required=True, width=14,
            help_text='In the Unit below, or the item\'s base unit when that is blank.',
        ),
        ColumnSpec(
            'uom_symbol', 'Unit', KIND_LOOKUP, reference='uoms', width=12,
            help_text='Optional. Blank = the item\'s base unit.',
        ),
        ColumnSpec(
            'bin_code', 'Bin', KIND_LOOKUP, reference='bins',
            depends_on='warehouse_code', width=14,
            help_text='Optional pick bin. Blank = warehouse level.',
        ),
        ColumnSpec(
            'batch_number', 'Batch', KIND_TEXT, width=16,
            help_text='Optional. Blank lets a batch-tracked item be filled FEFO at approval.',
        ),
        ColumnSpec(
            'serial_numbers', 'Serial Numbers', KIND_TEXT, width=28,
            help_text='Comma-separated. Serial-tracked items only.',
        ),
        ColumnSpec('line_remarks', 'Line Remarks', KIND_TEXT, width=22),
    )

    references = (
        ReferenceSpec('warehouses', 'Ref - Warehouses', common.load_warehouses),
        ReferenceSpec('projects', 'Ref - Projects', common.load_projects),
        ReferenceSpec('cost_centers', 'Ref - Cost Centers', common.load_cost_centers),
        ReferenceSpec('items', 'Ref - Items', common.load_items),
        ReferenceSpec('uoms', 'Ref - Units', common.load_uoms),
        ReferenceSpec(
            'bins', 'Ref - Bins', common.load_bins,
            columns=('code', 'name', 'warehouse_code'), parent_field='warehouse_code',
        ),
    )

    def sample_row(self, ctx):
        warehouses = common.load_warehouses(ctx)
        cost_centers = common.load_cost_centers(ctx)
        items = common.load_items(ctx)
        return {
            'issue_ref': 'MI-1',
            'warehouse_code': warehouses[0]['code'] if warehouses else '',
            'cost_center_name': cost_centers[0]['code'] if cost_centers else '',
            'item_sku': items[0]['code'] if items else '',
            'quantity': 5,
        }

    # ── Validation ───────────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        warehouse = common.resolve_warehouse(ctx, row.get('warehouse_code'), errors)
        project = common.resolve_project(ctx, row.get('project_code'), errors)
        cost_center = common.resolve_cost_center(
            ctx, row.get('cost_center_name'), project, errors,
        )
        location = common.resolve_bin(ctx, warehouse, row.get('bin_code'), errors)
        common.parse_issue_date(row.get('issue_date'), errors)

        item = common.resolve_item(ctx, row.get('item_sku'), errors)
        uom = common.resolve_uom(ctx, row.get('uom_symbol'), errors)
        common.check_uom_convertible(item, uom, errors)
        batch = common.resolve_batch(ctx, item, row.get('batch_number'), errors)

        quantity = common.decimal_or_none(row.get('quantity'))
        if quantity is None or quantity <= 0:
            errors.add('Quantity must be greater than 0.', 'quantity')

        self._check_serials(item, quantity, uom, row, errors)

        row['_warehouse_id'] = str(warehouse.pk) if warehouse else None
        row['_project_code'] = project.pk if project else None
        row['_cost_center_id'] = str(cost_center.pk) if cost_center else None
        row['_bin_id'] = str(location.pk) if location else None
        row['_item_id'] = str(item.pk) if item else None
        row['_uom_id'] = str(uom.pk) if uom else None
        row['_batch_id'] = str(batch.pk) if batch else None
        return row

    def _check_serials(self, item, quantity, uom, row, errors):
        """
        Serial count against the *base* quantity, which is what the line stores.

        Skipped when a non-base unit is in play: the base quantity then depends on a
        conversion, and re-deriving it here to count serials would duplicate
        `resolve_line_quantity` for no benefit — `validate_line_serials` still runs
        at commit.
        """
        from ....stock_management.utils.serial_service import is_serial_tracked

        serials = common.split_serials(row.get('serial_numbers'))
        row['serial_numbers'] = serials

        if item is None:
            return
        if not is_serial_tracked(item):
            if serials:
                errors.add(
                    f'Item {item.sku} is not serial-tracked — remove the serial numbers.',
                    'serial_numbers',
                )
            return
        if len(set(serials)) != len(serials):
            errors.add('The same serial number is listed twice on this row.',
                       'serial_numbers')
        if uom is None and quantity is not None and len(serials) != int(quantity):
            errors.add(
                f'Item {item.sku} is serial-tracked — list exactly {int(quantity)} '
                f'serial number(s), got {len(serials)}.',
                'serial_numbers',
            )

    # ── Commit ───────────────────────────────────────────────────────────────

    def commit_document(self, ctx, document_key, normalized_rows):
        header = normalized_rows[0]

        # `resolve_line_quantity` falls back from `entered_quantity` to `quantity`,
        # but only when the key is *absent* — `dict.get(k, default)` hands back a
        # stored None instead of the default. So `entered_quantity` is never sent and
        # `quantity` carries the figure in both the base-unit and converted cases.
        lines = [
            {
                'item_id': row['_item_id'],
                'quantity': row.get('quantity'),
                'entered_uom_id': row.get('_uom_id'),
                'bin_id': row.get('_bin_id'),
                'batch_id': row.get('_batch_id'),
                'serial_numbers': row.get('serial_numbers') or [],
                'remarks': row.get('line_remarks') or '',
            }
            for row in normalized_rows
        ]

        issue = MaterialIssueService().create_freeform(
            ctx.company,
            ctx.employee,
            {
                'warehouse_id': header['_warehouse_id'],
                'project_code': header.get('_project_code'),
                'cost_center_id': header.get('_cost_center_id'),
                'issue_date': header.get('issue_date'),
                'purpose': header.get('purpose') or '',
                'remarks': header.get('header_remarks') or '',
                'lines': lines,
            },
        )
        return issue, f'{issue.issue_no} ({len(lines)} lines)'

    # ── Bulk submit ──────────────────────────────────────────────────────────

    def submittable_queryset(self, ctx):
        return common.draft_issues(ctx)

    def submit_one(self, ctx, object_id):
        return common.submit_draft(ctx, object_id)


material_issue_freeform_bulk_spec = register_spec(MaterialIssueFreeformBulkUploadSpec())
