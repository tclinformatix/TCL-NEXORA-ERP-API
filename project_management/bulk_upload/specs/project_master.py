"""
Bulk upload spec: Project Master — Works, BOQ Items and Budget Items in one file.

Three sheets, always scoped to one project (`ctx.params['project_code']`, set
by the Project Details page that is this spec's only entry point):

  1. Works         — Work Key* | Work Name* | Parent Work Key | Status | Expected Delivery
  2. BOQ Items      — Work Key* | BOQ Title | Item Ref* | Work Breakdown | Client BOQ Ref |
                       Item Name | Description | Unit | Qty | Rate | Est. Cost
  3. Budget Items   — Work Key* | Item Ref* | Budget Item | Type | Planned Qty | Unit |
                       Planned Rate | Planned Cost | Consumption

`Work Key` and `Item Ref` are handles the user invents to wire the sheets
together; neither is stored anywhere. All three sheets share `document_key_column
= 'work_key'`, so **one Project Work and everything under it — its BOQ header,
every BOQ item, and each item's auto-created Budget Header + Version 1 — commits
as a single transaction**: a mistake anywhere in a work's rows fails only that
work, and every other work in the file still lands.

Creating a BOQ item auto-creates its Budget Header (Draft, Version 1), the same
way `boq_item.py`'s single-sheet spec does and the same way the BOQ Items
screen does on first click — see that module for why this is not a signal.

Sub-work parent linking (`Parent Work Key`) is deliberately not wired up: two
sibling Works are two separate documents, committed independently and in no
guaranteed order, so a parent named on one cannot reliably be resolved while
building the other within the same run. Link parents afterwards from the
Project Works screen.
"""
from decimal import Decimal

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_CHOICE,
    KIND_DATE,
    KIND_DECIMAL,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
    RowErrors,
    SectionSpec,
)

from ...models import ProjectWorks
from . import _lookups

COST_TOLERANCE = Decimal('0.005')
BOQ_ITEM_TYPE_CHOICES = ('raw_material', 'service', 'overhead')


class ProjectMasterBulkUploadSpec(BulkUploadSpec):
    key = 'project-master'
    feature = 'project'
    label = 'Project Master (Works, BOQ Items, Budget Items)'
    description = (
        'Create Project Works, their BOQ headers and items, and each item\'s '
        'budget lines from one workbook.'
    )

    instructions = (
        'Fill the sheets in order: Works, then BOQ Items, then Budget Items.',
        'Work Key and Item Ref are labels you invent to link rows across '
        'sheets — they are not stored.',
        'One Work Key groups its BOQ Items and Budget Items into a single '
        'unit: if anything under a Work fails, none of that Work is created, '
        'but other Works in the file are unaffected.',
        'Creating a BOQ Item also creates its Budget Header (Draft, Version 1).',
        'Estimated Cost / Planned Cost are optional — leave them blank and '
        'they are computed as Quantity x Rate.',
    )

    needs_sequence_lock = True

    sections = (
        SectionSpec(
            key='works', title='Works', document_key_column='work_key', noun='work',
            columns=(
                ColumnSpec('work_key', 'Work Key', KIND_TEXT, required=True, width=14),
                ColumnSpec('work_name', 'Work Name', KIND_TEXT, required=True, width=28),
                ColumnSpec(
                    'parent_work_key', 'Parent Work Key', KIND_TEXT, width=14,
                    cross_sheet_source=('works', 'work_key'),
                    help_text='Informational only — not linked automatically. See instructions.',
                ),
                ColumnSpec(
                    'status', 'Status', KIND_CHOICE, width=16,
                    choices=tuple(v for v, _l in ProjectWorks.PROJECT_WORK_STATUS_CHOICES),
                    default='pending',
                ),
                ColumnSpec('expected_delivery_date', 'Expected Delivery Date', KIND_DATE, width=18),
            ),
            unique_within_file=(('work_key',),),
        ),
        SectionSpec(
            key='boq_items', title='BOQ Items', document_key_column='work_key', noun='BOQ item',
            columns=(
                ColumnSpec(
                    'work_key', 'Work Key', KIND_TEXT, required=True, width=14,
                    cross_sheet_source=('works', 'work_key'),
                ),
                ColumnSpec('boq_title', 'BOQ Title', KIND_TEXT, width=24,
                           help_text='Only the first row of a Work needs this.'),
                ColumnSpec('item_ref', 'Item Ref', KIND_TEXT, required=True, width=14),
                ColumnSpec('work_breakdown_code', 'Work Breakdown', KIND_LOOKUP,
                           reference='work_breakdowns'),
                ColumnSpec('reference_to_client_BOQ', 'Client BOQ Reference', KIND_TEXT,
                           required=True, width=20),
                ColumnSpec('item_name', 'Item Name', KIND_TEXT, required=True, width=26),
                ColumnSpec('description', 'Description', KIND_TEXT, required=True, width=32),
                ColumnSpec('unit_code', 'Unit', KIND_LOOKUP, required=True, reference='uoms'),
                ColumnSpec('quantity', 'Quantity', KIND_DECIMAL, required=True, width=14),
                ColumnSpec('rate', 'Rate', KIND_DECIMAL, required=True, width=14),
                ColumnSpec('estimated_cost', 'Estimated Cost', KIND_DECIMAL, width=16),
                ColumnSpec(
                    'estimated_cost_check', 'Check (Qty x Rate)', computed=True, width=18,
                    formula='=IF(AND(ISNUMBER(I{row}),ISNUMBER(J{row})),I{row}*J{row},"")',
                ),
            ),
            unique_within_file=(('item_ref',),),
        ),
        SectionSpec(
            key='budget_items', title='Budget Items', document_key_column='work_key', noun='budget item',
            columns=(
                ColumnSpec(
                    'work_key', 'Work Key', KIND_TEXT, required=True, width=14,
                    cross_sheet_source=('works', 'work_key'),
                ),
                ColumnSpec(
                    'item_ref', 'Item Ref', KIND_TEXT, required=True, width=14,
                    cross_sheet_source=('boq_items', 'item_ref'),
                    help_text='The BOQ Item this budget line is planned against.',
                ),
                ColumnSpec('boq_item_sku', 'Budget Item (SKU)', KIND_LOOKUP, required=True,
                           reference='items'),
                ColumnSpec('boq_item_type', 'Type', KIND_CHOICE, required=True,
                           choices=BOQ_ITEM_TYPE_CHOICES, width=16),
                ColumnSpec('planned_quantity', 'Planned Quantity', KIND_DECIMAL,
                           required=True, width=16),
                ColumnSpec('unit_code', 'Unit', KIND_LOOKUP, required=True, reference='uoms'),
                ColumnSpec('planned_rate', 'Planned Rate', KIND_DECIMAL, required=True, width=14),
                ColumnSpec('planned_cost', 'Planned Cost', KIND_DECIMAL, width=16),
                ColumnSpec(
                    'planned_cost_check', 'Check (Qty x Rate)', computed=True, width=18,
                    formula='=IF(AND(ISNUMBER(E{row}),ISNUMBER(G{row})),E{row}*G{row},"")',
                ),
                ColumnSpec('consumption', 'Consumption', KIND_DECIMAL, default=Decimal('0'), width=14),
            ),
            unique_within_file=(('item_ref', 'boq_item_sku'),),
        ),
    )

    references = (
        ReferenceSpec('work_breakdowns', 'Ref - Work Breakdowns', _lookups.load_work_breakdowns),
        ReferenceSpec('uoms', 'Ref - UoM', _lookups.load_uoms),
        ReferenceSpec('items', 'Ref - Items', _lookups.load_items),
    )

    def sample_row(self, ctx):
        return {}

    # ── Per-row validation ───────────────────────────────────────────────────

    def _validate_work_row(self, ctx, row, errors):
        name = str(row.get('work_name') or '').strip()
        if len(name) < 2:
            errors.add('Work Name must be at least 2 characters.', 'work_name')
        status = row.get('status') or 'pending'
        if status not in dict(ProjectWorks.PROJECT_WORK_STATUS_CHOICES):
            errors.add(f'"{status}" is not an allowed Status.', 'status')
        return row

    def _validate_boq_item_row(self, ctx, row, errors):
        _lookups.resolve(
            _lookups.work_breakdown_map(ctx), row.get('work_breakdown_code'),
            'Work Breakdown', errors, 'work_breakdown_code', required=False,
        )
        _lookups.resolve(
            _lookups.uom_map(ctx), row.get('unit_code'),
            'Unit', errors, 'unit_code', required=True,
        )
        quantity = row.get('quantity')
        rate = row.get('rate')
        if quantity is not None and quantity <= 0:
            errors.add('Quantity must be greater than zero.', 'quantity')
        if rate is not None and rate <= 0:
            errors.add('Rate must be greater than zero.', 'rate')
        cost = row.get('estimated_cost')
        if quantity is not None and rate is not None and cost is not None:
            expected = (quantity * rate).quantize(Decimal('0.001'))
            if abs(cost - expected) > COST_TOLERANCE:
                errors.add(
                    f'Estimated Cost ({cost}) does not match Quantity x Rate '
                    f'({expected}).', 'estimated_cost',
                )
        return row

    def _validate_budget_item_row(self, ctx, row, errors):
        _lookups.resolve(
            _lookups.item_map(ctx), row.get('boq_item_sku'),
            'Budget Item', errors, 'boq_item_sku', required=True,
        )
        _lookups.resolve(
            _lookups.uom_map(ctx), row.get('unit_code'),
            'Unit', errors, 'unit_code', required=True,
        )
        quantity = row.get('planned_quantity')
        rate = row.get('planned_rate')
        if quantity is not None and quantity <= 0:
            errors.add('Planned Quantity must be greater than zero.', 'planned_quantity')
        if rate is not None and rate <= 0:
            errors.add('Planned Rate must be greater than zero.', 'planned_rate')
        cost = row.get('planned_cost')
        if quantity is not None and rate is not None and cost is not None:
            expected = (quantity * rate).quantize(Decimal('0.001'))
            if abs(cost - expected) > COST_TOLERANCE:
                errors.add(
                    f'Planned Cost ({cost}) does not match Planned Quantity x '
                    f'Planned Rate ({expected}).', 'planned_cost',
                )
        boq_item_type = row.get('boq_item_type')
        if boq_item_type and boq_item_type not in BOQ_ITEM_TYPE_CHOICES:
            errors.add(f'"{boq_item_type}" is not an allowed Type.', 'boq_item_type')
        return row

    def validate_section_row(self, ctx, section_key, row, errors):
        if section_key == 'works':
            return self._validate_work_row(ctx, row, errors)
        if section_key == 'boq_items':
            return self._validate_boq_item_row(ctx, row, errors)
        if section_key == 'budget_items':
            return self._validate_budget_item_row(ctx, row, errors)
        return row

    # ── Whole-file validation ────────────────────────────────────────────────

    def cross_validate_sections(self, ctx, rows_by_section):
        super().cross_validate_sections(ctx, rows_by_section)

        work_keys = {
            str(normalized.get('work_key') or '').strip()
            for _number, normalized, _errors in rows_by_section.get('works', [])
        }
        item_ref_work_keys = {}
        for _number, normalized, errors in rows_by_section.get('boq_items', []):
            work_key = str(normalized.get('work_key') or '').strip()
            item_ref = str(normalized.get('item_ref') or '').strip()
            if work_key and work_key not in work_keys:
                errors.add(
                    f'Work Key "{work_key}" was not found on the Works sheet.',
                    'work_key',
                )
            if item_ref:
                item_ref_work_keys[item_ref] = work_key

        for _number, normalized, errors in rows_by_section.get('budget_items', []):
            work_key = str(normalized.get('work_key') or '').strip()
            item_ref = str(normalized.get('item_ref') or '').strip()
            if work_key and work_key not in work_keys:
                errors.add(
                    f'Work Key "{work_key}" was not found on the Works sheet.',
                    'work_key',
                )
            if item_ref and item_ref not in item_ref_work_keys:
                errors.add(
                    f'Item Ref "{item_ref}" was not found on the BOQ Items sheet.',
                    'item_ref',
                )
            elif item_ref and work_key and item_ref_work_keys.get(item_ref) != work_key:
                errors.add(
                    f'Item Ref "{item_ref}" belongs to Work Key '
                    f'"{item_ref_work_keys.get(item_ref)}" on the BOQ Items sheet, '
                    f'not "{work_key}".',
                    'item_ref',
                )

    # ── Commit ───────────────────────────────────────────────────────────────

    def commit_document_sections(self, ctx, document_key, rows_by_section):
        from bulk_operations.utils.audit import log_bulk_action

        from ...boq_management.models import BOQHeader  # noqa: F401 (documents the model committed here)
        from ...boq_management.serializers.boq_header_lineitem_serializer import (
            BOQHeaderLineItemsCreateSerializer,
        )
        from ...boq_management.serializers.boq_header_serializer import BOQHeaderCreateSerializer
        from ...budgeting_and_estimation.models import BOQBudgetVersion
        from ...budgeting_and_estimation.serializers.boq_budgeting_header_serializer import (
            BOQBudgetingHeaderCreateSerializer,
        )
        from ...budgeting_and_estimation.serializers.boq_budgeting_line_serializer import (
            BOQBudgetingLineCreateSerializer,
        )
        from ...serializers.project_work_serializers import ProjectWorksCreateSerializer

        project_code = ctx.params.get('project_code')
        project = _lookups.project_map(ctx).get(str(project_code or '').strip().lower())
        if project is None:
            raise ValueError('The Project for this upload was not found.')
        if ctx.employee is None:
            raise ValueError(
                'Could not determine who is creating Budget Headers — no acting '
                'employee is resolved for this upload.'
            )

        work_rows = rows_by_section.get('works') or []
        if not work_rows:
            raise ValueError(f'Work "{document_key}" has no row on the Works sheet.')
        work_row = work_rows[0]

        # 1. Project Work.
        work_payload = {
            'project': project.pk,
            'project_work_name': work_row.get('work_name'),
            'project_work_status': work_row.get('status') or 'pending',
        }
        if work_row.get('expected_delivery_date') not in (None, ''):
            work_payload['expected_delivery_date'] = work_row.get('expected_delivery_date')
        work_serializer = ProjectWorksCreateSerializer(data=work_payload)
        work_serializer.is_valid(raise_exception=True)
        project_work = work_serializer.save()
        log_bulk_action(
            ctx.job, 'CREATE', project_work,
            operation='Project work created via master bulk upload',
        )

        # 2. BOQ Header — one per work.
        boq_title = next(
            (row.get('boq_title') for row in rows_by_section.get('boq_items') or []
             if row.get('boq_title')),
            None,
        )
        header_serializer = BOQHeaderCreateSerializer(data={
            'project': project.pk,
            'project_work': project_work.pk,
            'title': boq_title or f'{project_work.project_work_name} BOQ',
        })
        header_serializer.is_valid(raise_exception=True)
        boq_header = header_serializer.save()
        log_bulk_action(
            ctx.job, 'CREATE', boq_header,
            operation='BOQ header created via master bulk upload',
        )

        # 3. BOQ Items, each with its own auto-created Budget Header + Version 1
        # — same as `boq_item.py`'s single-sheet spec.
        boq_item_count = 0
        targets_by_ref = {}   # item_ref -> (boq_item, budget_header, budget_version)
        for row in rows_by_section.get('boq_items') or []:
            item_ref = str(row.get('item_ref') or '').strip()

            errors = RowErrors()
            work_breakdown = _lookups.resolve(
                _lookups.work_breakdown_map(ctx), row.get('work_breakdown_code'),
                'Work Breakdown', errors, 'work_breakdown_code', required=False,
            )
            unit = _lookups.resolve(
                _lookups.uom_map(ctx), row.get('unit_code'),
                'Unit', errors, 'unit_code', required=True,
            )
            if errors:
                raise ValueError(f'Item Ref "{item_ref}": {errors[0]["message"]}')

            line_payload = {
                'boq_header': boq_header.pk,
                'work_breakdown': work_breakdown.pk if work_breakdown else None,
                'reference_to_client_BOQ': row.get('reference_to_client_BOQ'),
                'item_name': row.get('item_name'),
                'description': row.get('description'),
                'unit': unit.pk if unit else None,
                'quantity': row.get('quantity'),
                'rate': row.get('rate'),
            }
            if row.get('estimated_cost') not in (None, ''):
                line_payload['estimated_cost'] = row.get('estimated_cost')
            line_serializer = BOQHeaderLineItemsCreateSerializer(data=line_payload)
            line_serializer.is_valid(raise_exception=True)
            boq_item = line_serializer.save()
            boq_item_count += 1
            log_bulk_action(
                ctx.job, 'CREATE', boq_item,
                operation='BOQ item created via master bulk upload',
            )

            budget_header_serializer = BOQBudgetingHeaderCreateSerializer(data={
                'title': boq_item.item_name or boq_item.code,
                'boq_header_line': str(boq_item.pk),
                'vat': Decimal('0'),
                'created_by': ctx.employee.employee_id,
            })
            budget_header_serializer.is_valid(raise_exception=True)
            budget_header = budget_header_serializer.save()
            budget_version = BOQBudgetVersion.objects.create(
                budget_header=budget_header, version_no=1, created_by=ctx.employee,
            )
            targets_by_ref[item_ref] = (boq_item, budget_header, budget_version)

        # 4. Budget Items, against the header/version each BOQ item just got.
        budget_line_count = 0
        for row in rows_by_section.get('budget_items') or []:
            item_ref = str(row.get('item_ref') or '').strip()
            target = targets_by_ref.get(item_ref)
            if target is None:
                raise ValueError(
                    f'Item Ref "{item_ref}" was not created on this document.'
                )
            _boq_item, budget_header, budget_version = target

            errors = RowErrors()
            item = _lookups.resolve(
                _lookups.item_map(ctx), row.get('boq_item_sku'),
                'Budget Item', errors, 'boq_item_sku', required=True,
            )
            unit = _lookups.resolve(
                _lookups.uom_map(ctx), row.get('unit_code'),
                'Unit', errors, 'unit_code', required=True,
            )
            if errors:
                raise ValueError(f'Item Ref "{item_ref}": {errors[0]["message"]}')

            budget_payload = {
                'boq_budgeting_header': str(budget_header.pk),
                'version_id': str(budget_version.pk),
                'boq_item': item.pk if item else None,
                'unit': unit.pk if unit else None,
                'planned_quantity': row.get('planned_quantity'),
                'planned_rate': row.get('planned_rate'),
                'boq_item_type': row.get('boq_item_type'),
                'consumption': (
                    row.get('consumption') if row.get('consumption') not in (None, '')
                    else Decimal('0')
                ),
            }
            if row.get('planned_cost') not in (None, ''):
                budget_payload['planned_cost'] = row.get('planned_cost')
            budget_serializer = BOQBudgetingLineCreateSerializer(data=budget_payload)
            budget_serializer.is_valid(raise_exception=True)
            budget_line = budget_serializer.save()
            budget_line_count += 1
            log_bulk_action(
                ctx.job, 'CREATE', budget_line,
                operation='Budget item created via master bulk upload',
            )

        label = (
            f'{project_work.project_work_name} — {boq_item_count} BOQ item(s), '
            f'{budget_line_count} budget line(s)'
        )
        return project_work, label


project_master_bulk_spec = register_spec(ProjectMasterBulkUploadSpec())
