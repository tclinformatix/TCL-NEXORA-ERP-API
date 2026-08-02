"""
Bulk upload spec: material issues against an approved requisition.

Only **budgeted (BOQ)** requisition lines are issued this way — they draw against the
project budget, which is what the requisition link is for. General items on the same
requisition are deliberately excluded: once received they are ordinary stock and are
consumed free-form. `MaterialIssueService.create_from_requisition` makes the same
distinction, so the dropdown, the validation and the commit all agree about it.

How the commit works, and why
-----------------------------
`create_from_requisition` seeds a line for *every* budgeted requisition line that
still has quantity outstanding, at its full remaining quantity — its docstring calls
this out as intentional, since "the user can trim lines before submitting". This spec
does exactly that trimming, from the file: the listed lines get the file's quantities
and the unlisted ones are removed. Reusing the service rather than building the header
by hand keeps the warehouse/project/cost-centre defaults and the requisition-status
gate in one place.

The consequence to know about: a row for a requisition line that is already fully
issued has no seeded line to trim, and is reported as such rather than quietly
creating one.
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
    'requisition_no', 'warehouse_code', 'cost_center_name', 'issue_date', 'purpose',
)


class MaterialIssueRequisitionBulkUploadSpec(BulkUploadSpec):
    key = 'material-issue-requisition'
    feature = 'material-issue'
    label = 'Material Issue (From Requisition)'
    description = (
        'Issue budgeted BOQ items against an approved requisition, drawing on the '
        'project budget.'
    )

    document_key_column = common.DOCUMENT_KEY
    document_header_columns = HEADER_KEYS
    document_noun = 'issue'

    needs_sequence_lock = True

    #: One row per requisition line. The same line twice would mean two quantities
    #: for one seeded line, and the later one would silently win.
    unique_within_file = (('issue_ref', 'item_sku'),)

    instructions = (
        'One row per requisition line to issue. Rows sharing the same Issue Ref '
        'become ONE issue.',
        'Pick the Requisition first: the Item dropdown then shows only that '
        'requisition\'s budgeted items with quantity still to issue.',
        'Only BUDGETED (BOQ) requisition items appear. General items are issued '
        'free-form instead — use the Free-form template for those.',
        'Quantity cannot exceed what the requisition line still has outstanding.',
        'Warehouse and Cost Center may be left blank to take the requisition\'s own. '
        'An issue with no cost centre cannot be submitted for approval.',
        'Everything is created as DRAFT. Submit for approval afterwards.',
    )

    columns = (
        ColumnSpec(
            'issue_ref', 'Issue Ref', KIND_TEXT, required=True, width=14,
            help_text='Your grouping label. Rows with the same value become one issue.',
        ),
        ColumnSpec(
            'requisition_no', 'Requisition No', KIND_LOOKUP, required=True,
            reference='requisitions', width=22,
            help_text='An approved requisition with budgeted items still to issue.',
        ),
        ColumnSpec(
            'warehouse_code', 'Warehouse Code', KIND_LOOKUP, reference='warehouses',
            width=18,
            help_text='Optional. Blank = the requisition\'s own issuing store.',
        ),
        ColumnSpec(
            'cost_center_name', 'Cost Center', KIND_LOOKUP, reference='cost_centers',
            width=24,
            help_text='Optional. Blank = the requisition\'s own cost centre.',
        ),
        ColumnSpec(
            'issue_date', 'Issue Date', KIND_DATE, width=14,
            help_text='YYYY-MM-DD. Cannot be in the future. Blank = today.',
        ),
        ColumnSpec('purpose', 'Purpose', KIND_TEXT, width=24),

        # ── per line ──
        ColumnSpec(
            'item_sku', 'Item SKU', KIND_LOOKUP, required=True,
            reference='requisition_lines', depends_on='requisition_no', width=22,
            help_text='Pick the requisition first.',
        ),
        ColumnSpec(
            'quantity', 'Quantity', KIND_DECIMAL, required=True, width=14,
            help_text='Base unit. Capped at the line\'s outstanding quantity.',
        ),
    )

    references = (
        ReferenceSpec('requisitions', 'Ref - Requisitions', common.load_requisitions),
        ReferenceSpec(
            'requisition_lines', 'Ref - Requisition Items',
            common.load_requisition_lines,
            columns=('code', 'name', 'requisition_no'), parent_field='requisition_no',
        ),
        ReferenceSpec('warehouses', 'Ref - Warehouses', common.load_warehouses),
        ReferenceSpec('cost_centers', 'Ref - Cost Centers', common.load_cost_centers),
    )

    def sample_row(self, ctx):
        requisitions = common.load_requisitions(ctx)
        if not requisitions:
            return {'issue_ref': 'MI-1', 'quantity': 5}
        requisition_no = requisitions[0]['code']
        # Pick a line of *that* requisition — an SKU from a different one would be a
        # sample that fails validation, which teaches the wrong lesson.
        line = next(
            (
                row for row in common.load_requisition_lines(ctx)
                if row['requisition_no'] == requisition_no
            ),
            None,
        )
        return {
            'issue_ref': 'MI-1',
            'requisition_no': requisition_no,
            'item_sku': line['code'] if line else '',
            'quantity': 5,
        }

    # ── Validation ───────────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        requisition = self._resolve_requisition(ctx, row.get('requisition_no'), errors)
        warehouse = common.resolve_warehouse(
            ctx, row.get('warehouse_code'), errors, required=False,
        )
        project = getattr(requisition, 'project', None) if requisition else None
        cost_center = common.resolve_cost_center(
            ctx, row.get('cost_center_name'), project, errors, required=False,
        )
        common.parse_issue_date(row.get('issue_date'), errors)

        quantity = common.decimal_or_none(row.get('quantity'))
        if quantity is None or quantity <= 0:
            errors.add('Quantity must be greater than 0.', 'quantity')

        line = None
        if requisition is not None:
            line = self._resolve_line(ctx, requisition, row.get('item_sku'), errors)
            if line is not None and quantity is not None and quantity > 0:
                pending = line.get_pending_issue_quantity()
                if quantity > pending:
                    errors.add(
                        f'{getattr(line.requisition_item, "name", "Item")}: only '
                        f'{pending:g} is still outstanding on this requisition line.',
                        'quantity',
                    )

        if requisition is not None and cost_center is None:
            if not (row.get('cost_center_name') or '').strip() \
                    and not requisition.cost_center_id:
                errors.add(
                    'This requisition has no cost centre of its own, so one must be '
                    'given here — an issue cannot be submitted for approval without it.',
                    'cost_center_name',
                )

        row['_requisition_id'] = str(requisition.pk) if requisition else None
        row['_warehouse_id'] = str(warehouse.pk) if warehouse else None
        row['_cost_center_id'] = str(cost_center.pk) if cost_center else None
        row['_requisition_line_id'] = str(line.pk) if line else None
        return row

    def _resolve_requisition(self, ctx, requisition_no, errors):
        cache = ctx.cache.setdefault('_mi_requisition_by_no', {})
        token = str(requisition_no or '').strip()
        if not token:
            errors.add('Requisition No is required.', 'requisition_no')
            return None

        if token not in cache:
            cache[token] = self._load_requisition(ctx, token)

        entry = cache[token]
        if isinstance(entry, str):
            errors.add(entry, 'requisition_no')
            return None
        return entry

    @staticmethod
    def _load_requisition(ctx, requisition_no):
        from requisition_management.models import Requisition

        requisition = (
            Requisition.objects
            .select_related('project', 'cost_center', 'from_store')
            .filter(
                requisition_no=requisition_no,
                project__project_type__company_id=ctx.company_id,
            )
            .first()
        )
        if requisition is None:
            return f'Requisition "{requisition_no}" was not found for this company.'
        if requisition.requisition_status not in common.ISSUABLE_REQUISITION_STATUSES:
            return (
                f'Requisition "{requisition_no}" is '
                f'{requisition.requisition_status}. Material can only be issued '
                f'against an APPROVED requisition.'
            )
        return requisition

    def _resolve_line(self, ctx, requisition, item_sku, errors):
        """The budgeted requisition line for an item SKU, cached per requisition."""
        cache = ctx.cache.setdefault('_mi_requisition_lines', {})
        if requisition.pk not in cache:
            cache[requisition.pk] = {
                str(line.requisition_item.sku).strip().lower(): line
                for line in requisition.line_items
                .select_related('requisition_item')
                .filter(requisition_item_type=common.BUDGETED_LINE_TYPE)
                if line.requisition_item_id
            }
        lines = cache[requisition.pk]

        token = str(item_sku or '').strip()
        if not token:
            errors.add('Item SKU is required.', 'item_sku')
            return None

        line = lines.get(token.lower())
        if line is None:
            errors.add(
                f'Item "{token}" is not a budgeted item on requisition '
                f'{requisition.requisition_no}. Only budgeted BOQ items can be '
                f'issued from a requisition; general items go through the '
                f'free-form template.',
                'item_sku',
            )
            return None
        if line.get_pending_issue_quantity() <= 0:
            errors.add(
                f'Item "{token}" has already been fully issued on requisition '
                f'{requisition.requisition_no}.',
                'item_sku',
            )
            return None
        return line

    # ── Commit ───────────────────────────────────────────────────────────────

    def commit_document(self, ctx, document_key, normalized_rows):
        from requisition_management.models import Requisition

        from ....warehouse_management.models import Warehouse

        header = normalized_rows[0]
        requisition = Requisition.objects.select_related(
            'project', 'cost_center', 'from_store',
        ).get(pk=header['_requisition_id'])

        warehouse = (
            Warehouse.objects.get(pk=header['_warehouse_id'])
            if header.get('_warehouse_id') else None
        )
        cost_center = None
        if header.get('_cost_center_id'):
            from cost_center.models import CostCenter

            cost_center = CostCenter.objects.get(pk=header['_cost_center_id'])

        issue = MaterialIssueService().create_from_requisition(
            requisition, ctx.company, ctx.employee,
            issue_date=header.get('issue_date'),
            warehouse=warehouse,
            cost_center=cost_center,
            purpose=header.get('purpose') or '',
        )

        self._trim_to_file(issue, normalized_rows)
        return issue, f'{issue.issue_no} (Requisition {requisition.requisition_no})'

    def _trim_to_file(self, issue, normalized_rows):
        """
        Reduce the seeded lines to exactly what the file asked for.

        The service seeds every outstanding budgeted line at its full remaining
        quantity, which is the right default for the screen and the wrong one for a
        file that names specific quantities. Lines the file did not mention are
        removed rather than left at their default — a bulk import must not issue
        stock nobody asked it to.
        """
        wanted = {
            str(row['_requisition_line_id']): row['quantity']
            for row in normalized_rows
            if row.get('_requisition_line_id')
        }

        seen = set()
        for line in issue.line_items.select_related('requisition_line').all():
            key = str(line.requisition_line_id) if line.requisition_line_id else None
            if key in wanted:
                line.quantity = wanted[key]
                line.last_updated_by = issue.last_updated_by
                line.save()
                seen.add(key)
            else:
                line.delete()

        missing = set(wanted) - seen
        if missing:
            # Only reachable if a line was fully issued between validation and
            # commit; the service skips those, leaving nothing to trim.
            raise ValueError(
                f'{len(missing)} requisition line(s) had nothing left to issue by the '
                f'time this issue was created. Re-upload to see the current figures.'
            )

        # Line numbers must stay contiguous — `unique_together (issue, line_no)` and
        # the detail screen both read them as a sequence, and deleting seeded lines
        # leaves gaps.
        for number, line in enumerate(
            issue.line_items.order_by('line_no'), start=1,
        ):
            if line.line_no != number:
                line.line_no = number
                line.save()

    # ── Bulk submit ──────────────────────────────────────────────────────────

    def submittable_queryset(self, ctx):
        return common.draft_issues(ctx)

    def submit_one(self, ctx, object_id):
        return common.submit_draft(ctx, object_id)


material_issue_requisition_bulk_spec = register_spec(
    MaterialIssueRequisitionBulkUploadSpec(),
)
