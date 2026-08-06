"""
Bulk upload spec: BOQ Header Line Item ("BOQ Item").

Every BOQ item created here also gets a Budget Header + Version 1, the same
way clicking a budget-less BOQ item in the UI does
(`BoqItemsSection.jsx::handleAutoCreateBudget`, which POSTs
`create-boq-budgeting-header`). That endpoint is not itself a signal — nothing
in `project_management` is — so this spec replicates its two writes directly:
create the header, then create version 1, exactly as
`BOQBudgetingHeaderUtils.create_boq_budgeting_header` does for a single record.
"""
from decimal import Decimal

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_DECIMAL,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
    RowErrors,
)

from project_management.bulk_upload.specs import _lookups

from ...models import BOQHeaderLineItem
from ...serializers.boq_header_lineitem_serializer import (
    BOQHeaderLineItemsCreateSerializer,
    BOQHeaderLineItemsDetailSerializer,
)


class BOQItemBulkUploadSpec(BulkUploadSpec):
    key = 'boq-item'
    feature = 'boq-items'
    label = 'BOQ Item'
    description = 'Create line items under a BOQ header.'

    instructions = (
        'One row per BOQ item. The Code is generated automatically.',
        'Estimated Cost is optional — leave it blank and it is computed as '
        'Quantity x Rate; if you fill it in it must agree with that figure.',
        'Creating a BOQ item also creates its Budget Header (Draft, Version 1), '
        'same as clicking a budget-less item on the BOQ Items screen.',
    )

    needs_sequence_lock = True

    columns = (
        ColumnSpec('boq_header_code', 'BOQ Header Code', KIND_LOOKUP, required=True,
                   reference='boq_headers'),
        ColumnSpec('work_breakdown_code', 'Work Breakdown', KIND_LOOKUP,
                   reference='work_breakdowns'),
        ColumnSpec('reference_to_client_BOQ', 'Client BOQ Reference', KIND_TEXT,
                   required=True, width=22),
        ColumnSpec('item_name', 'Item Name', KIND_TEXT, required=True, width=28),
        ColumnSpec('description', 'Description', KIND_TEXT, required=True, width=36),
        ColumnSpec('unit_code', 'Unit', KIND_LOOKUP, required=True, reference='uoms'),
        ColumnSpec('quantity', 'Quantity', KIND_DECIMAL, required=True, width=14),
        ColumnSpec('rate', 'Rate', KIND_DECIMAL, required=True, width=14),
        ColumnSpec(
            'estimated_cost', 'Estimated Cost', KIND_DECIMAL, width=16,
            help_text='Leave blank to compute as Quantity x Rate.',
        ),
        ColumnSpec(
            'estimated_cost_check', 'Check (Qty x Rate)', computed=True, width=18,
            formula='=IF(AND(ISNUMBER(G{row}),ISNUMBER(H{row})),G{row}*H{row},"")',
        ),
    )

    references = (
        ReferenceSpec('boq_headers', 'Ref - BOQ Headers', _lookups.load_boq_headers),
        ReferenceSpec('work_breakdowns', 'Ref - Work Breakdowns', _lookups.load_work_breakdowns),
        ReferenceSpec('uoms', 'Ref - UoM', _lookups.load_uoms),
    )

    unique_within_file = (('boq_header_code', 'reference_to_client_BOQ'),)

    def sample_row(self, ctx):
        headers = _lookups.load_boq_headers(ctx)
        uoms = _lookups.load_uoms(ctx)
        return {
            'boq_header_code': headers[0]['code'] if headers else '',
            'reference_to_client_BOQ': 'CL-001',
            'item_name': 'Excavation',
            'description': 'Bulk excavation for foundation',
            'unit_code': uoms[0]['code'] if uoms else 'M3',
            'quantity': 100,
            'rate': 50,
        }

    def _resolve(self, ctx, row, errors):
        boq_header = _lookups.resolve(
            _lookups.boq_header_map(ctx), row.get('boq_header_code'),
            'BOQ Header Code', errors, 'boq_header_code', required=True,
        )
        work_breakdown = _lookups.resolve(
            _lookups.work_breakdown_map(ctx), row.get('work_breakdown_code'),
            'Work Breakdown', errors, 'work_breakdown_code', required=False,
        )
        unit = _lookups.resolve(
            _lookups.uom_map(ctx), row.get('unit_code'),
            'Unit', errors, 'unit_code', required=True,
        )
        payload = {
            'boq_header': boq_header.pk if boq_header else None,
            'work_breakdown': work_breakdown.pk if work_breakdown else None,
            'reference_to_client_BOQ': row.get('reference_to_client_BOQ'),
            'item_name': row.get('item_name'),
            'description': row.get('description'),
            'unit': unit.pk if unit else None,
            'quantity': row.get('quantity'),
            'rate': row.get('rate'),
        }
        if row.get('estimated_cost') not in (None, ''):
            payload['estimated_cost'] = row.get('estimated_cost')
        return payload

    def validate_row(self, ctx, row, errors):
        payload = self._resolve(ctx, row, errors)
        if errors:
            return row
        serializer = BOQHeaderLineItemsCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
        return row

    def commit_row(self, ctx, normalized):
        errors = RowErrors()
        payload = self._resolve(ctx, normalized, errors)
        if errors:
            raise ValueError(errors[0]['message'])

        serializer = BOQHeaderLineItemsCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        self._create_budget_header(ctx, instance)

        from bulk_operations.utils.audit import log_bulk_action

        log_bulk_action(
            ctx.job, 'CREATE', instance,
            changes={'created': BOQHeaderLineItemsDetailSerializer(instance).data},
            operation='BOQ item created via bulk upload',
        )
        label = instance.item_name or instance.description[:40]
        return instance, f'{instance.code} — {label}'

    def _create_budget_header(self, ctx, boq_line_item):
        """Header + Version 1 — mirrors `BoqItemsSection.jsx::handleAutoCreateBudget`
        and `BOQBudgetingHeaderUtils.create_boq_budgeting_header`."""
        from ....budgeting_and_estimation.models import BOQBudgetVersion
        from ....budgeting_and_estimation.serializers.boq_budgeting_header_serializer import (
            BOQBudgetingHeaderCreateSerializer,
        )

        if ctx.employee is None:
            raise ValueError(
                'Could not determine who is creating this Budget Header — no '
                'acting employee is resolved for this upload.'
            )

        header_serializer = BOQBudgetingHeaderCreateSerializer(data={
            'title': boq_line_item.item_name or boq_line_item.code,
            'boq_header_line': str(boq_line_item.pk),
            'vat': Decimal('0'),
            'created_by': ctx.employee.employee_id,
        })
        header_serializer.is_valid(raise_exception=True)
        header = header_serializer.save()
        BOQBudgetVersion.objects.create(
            budget_header=header, version_no=1, created_by=ctx.employee,
        )
        return header


boq_item_bulk_spec = register_spec(BOQItemBulkUploadSpec())
