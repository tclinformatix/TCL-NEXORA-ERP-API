"""
Bulk upload spec: Budget Item (BOQ Budgeting Line).

A job here is always scoped to one Budget Header (`params['budget_header_id']`)
and one `params['mode']`:

* **update** — the header must be `draft`. Lines are applied to its current
  (latest) version: a row naming an item already on that version UPDATEs it, a
  new item CREATEs a line. Nothing on the version is deleted — a line simply
  absent from the sheet is left alone.
* **revision** — the header must be `approved`. This runs the same header-level
  step `BOQBudgetingHeaderUtils.resubmit_after_approved()` performs for a single
  click: the approved version is superseded, the header drops back to draft, a
  new version is created carrying every line forward — and *then* the uploaded
  rows are applied to that new version with the same create-or-update rule.

Because the whole upload is one document (one header), and creating that new
version must happen exactly once rather than once per row, the spec is
document-shaped with every row forced into the same document key — see
`validate_row`.
"""
from decimal import Decimal

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_CHOICE,
    KIND_DECIMAL,
    KIND_LOOKUP,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
    RowErrors,
)

from project_management.bulk_upload.specs import _lookups

from ...models import BOQBudgetingLine, BOQBudgetVersion
from ...serializers.boq_budgeting_line_serializer import (
    BOQBudgetingLineCreateSerializer,
    BOQBudgetingLineUpdateSerializer,
)

BOQ_ITEM_TYPE_CHOICES = ('raw_material', 'service', 'overhead')
COST_TOLERANCE = Decimal('0.005')


class BudgetItemBulkUploadSpec(BulkUploadSpec):
    key = 'budget-item'
    feature = 'budget-items'
    label = 'Budget Item'
    description = 'Add or update budget lines on one budget header.'

    instructions = (
        'Every row applies to the one Budget Header this upload was started for.',
        'Planned Cost is optional — leave it blank and it is computed as '
        'Planned Quantity x Planned Rate; if filled in it must agree with that figure.',
        'A line already on the target version is UPDATED when its Budget Item '
        'matches a row here; a new Budget Item is CREATED. Lines not mentioned '
        'in this file are left untouched.',
        'Do not change the Budget Item on a pre-filled row — it is what '
        'identifies which line to update. To replace an item, add a new row '
        'instead of editing this one.',
    )

    prepopulates = True
    needs_sequence_lock = True

    #: Every row is forced into this one key in `validate_row` — the whole
    #: upload is one document because it is scoped to one budget header.
    document_key_column = 'budget_header_ref'
    document_noun = 'budget'

    columns = (
        ColumnSpec('boq_item_sku', 'Budget Item (SKU)', KIND_LOOKUP, required=True,
                   reference='items'),
        ColumnSpec('boq_item_type', 'Type', KIND_CHOICE, required=True,
                   choices=BOQ_ITEM_TYPE_CHOICES, width=16),
        ColumnSpec('planned_quantity', 'Planned Quantity', KIND_DECIMAL,
                   required=True, width=16),
        ColumnSpec('unit_code', 'Unit', KIND_LOOKUP, required=True, reference='uoms'),
        ColumnSpec('planned_rate', 'Planned Rate', KIND_DECIMAL, required=True, width=14),
        ColumnSpec(
            'planned_cost', 'Planned Cost', KIND_DECIMAL, width=16,
            help_text='Leave blank to compute as Planned Quantity x Planned Rate.',
        ),
        ColumnSpec(
            'planned_cost_check', 'Check (Qty x Rate)', computed=True, width=18,
            formula='=IF(AND(ISNUMBER(C{row}),ISNUMBER(E{row})),C{row}*E{row},"")',
        ),
        ColumnSpec('consumption', 'Consumption', KIND_DECIMAL, default=Decimal('0'), width=14,
                   help_text='Actual material consumed so far against this line.'),
    )

    references = (
        ReferenceSpec('items', 'Ref - Items', _lookups.load_items),
        ReferenceSpec('uoms', 'Ref - UoM', _lookups.load_uoms),
    )

    unique_within_file = (('boq_item_sku',),)

    def sample_row(self, ctx):
        items = _lookups.load_items(ctx)
        uoms = _lookups.load_uoms(ctx)
        return {
            'boq_item_sku': items[0]['code'] if items else '',
            'boq_item_type': 'raw_material',
            'planned_quantity': 20,
            'unit_code': uoms[0]['code'] if uoms else 'KG',
            'planned_rate': 400,
        }

    # ── Prepopulation ────────────────────────────────────────────────────────

    def prepopulate(self, ctx):
        header = _lookups.budget_header(ctx)
        if header is None:
            return []
        mode = str(ctx.params.get('mode') or 'update').strip().lower()
        if mode == 'update':
            version = (
                BOQBudgetVersion.objects.filter(budget_header=header)
                .order_by('-version_no').first()
            )
        elif mode == 'revision':
            version = (
                BOQBudgetVersion.objects
                .filter(budget_header=header, version_status='approved')
                .order_by('-version_no').first()
            )
        else:
            version = None
        if version is None:
            return []

        rows = []
        for line in BOQBudgetingLine.objects.select_related('boq_item', 'unit').filter(
            boq_budgeting_header=header, version_id=version,
        ).order_by('boq_item__sku'):
            rows.append({
                'boq_item_sku': line.boq_item.sku,
                'boq_item_type': line.boq_item_type or '',
                'planned_quantity': line.planned_quantity,
                'unit_code': line.unit.symbol,
                'planned_rate': line.planned_rate,
                'planned_cost': line.planned_cost,
                'consumption': line.consumption,
            })
        return rows

    # ── Validation ───────────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        header = _lookups.budget_header(ctx)
        if header is None:
            errors.add('The Budget Header for this upload was not found.')
            return row

        mode = str(ctx.params.get('mode') or 'update').strip().lower()
        if mode == 'update' and header.status != 'draft':
            errors.add(
                f'Budget Header "{header.title}" is {header.get_status_display()}, '
                f'not Draft. Choose "Create a new version" instead.'
            )
        elif mode == 'revision' and header.status != 'approved':
            errors.add(
                f'Budget Header "{header.title}" is {header.get_status_display()}, '
                f'not Approved. Choose "Update existing budget" instead.'
            )
        elif mode not in ('update', 'revision'):
            errors.add(f'Unknown mode "{mode}". Use "update" or "revision".')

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

        consumption = row.get('consumption')
        if consumption is not None and consumption < 0:
            errors.add('Consumption cannot be negative.', 'consumption')

        # Forces every row into one document — see the module docstring.
        row['budget_header_ref'] = str(ctx.params.get('budget_header_id') or header.pk)
        return row

    # ── Commit ───────────────────────────────────────────────────────────────

    def _prepare_target_version(self, ctx, header):
        """
        Resolve the version bulk lines apply to, running the mode's header-level
        step first when needed. Runs once per commit, inside the document's own
        transaction — see `bulk_operations/engine/committer.py::_commit_documents`.
        """
        mode = str(ctx.params.get('mode') or 'update').strip().lower()

        if mode == 'update':
            if header.status != 'draft':
                raise ValueError(
                    f'Budget Header "{header.title}" is no longer Draft — it '
                    f'may have been submitted since this file was checked. '
                    f'Refresh and try again.'
                )
            version = (
                BOQBudgetVersion.objects.filter(budget_header=header)
                .order_by('-version_no').first()
            )
            if version is None:
                raise ValueError('This Budget Header has no version to update.')
            return version

        if mode == 'revision':
            if header.status != 'approved':
                raise ValueError(
                    f'Budget Header "{header.title}" is no longer Approved — it '
                    f'may have changed since this file was checked. Refresh and '
                    f'try again.'
                )
            approved_version = (
                BOQBudgetVersion.objects
                .filter(budget_header=header, version_status='approved')
                .order_by('-version_no').first()
            )
            if approved_version is None:
                raise ValueError('No approved version was found to revise.')
            if BOQBudgetVersion.objects.filter(
                budget_header=header, version_status='draft',
            ).exists():
                raise ValueError(
                    'A draft version already exists for this header. Submit or '
                    'discard it before creating a new revision.'
                )

            approved_version.version_status = 'superseded'
            approved_version.save(update_fields=['version_status'])
            header.status = 'draft'
            header.save(update_fields=['status'])

            new_version = BOQBudgetVersion.objects.create(
                budget_header=header,
                version_no=approved_version.version_no + 1,
                version_status='draft',
                created_by=ctx.employee,
            )
            for line in BOQBudgetingLine.objects.filter(
                boq_budgeting_header=header, version_id=approved_version,
            ):
                BOQBudgetingLine.objects.create(
                    boq_budgeting_header=header, version_id=new_version,
                    boq_item=line.boq_item, planned_quantity=line.planned_quantity,
                    unit=line.unit, planned_rate=line.planned_rate,
                    planned_cost=line.planned_cost, consumption=line.consumption,
                    boq_item_type=line.boq_item_type,
                )
            return new_version

        raise ValueError(f'Unknown mode "{mode}". Use "update" or "revision".')

    def _line_payload(self, ctx, row, errors, header, version):
        item = _lookups.resolve(
            _lookups.item_map(ctx), row.get('boq_item_sku'),
            'Budget Item', errors, 'boq_item_sku', required=True,
        )
        unit = _lookups.resolve(
            _lookups.uom_map(ctx), row.get('unit_code'),
            'Unit', errors, 'unit_code', required=True,
        )
        payload = {
            'boq_budgeting_header': str(header.pk),
            'version_id': str(version.pk),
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
            payload['planned_cost'] = row.get('planned_cost')
        return item, payload

    def commit_document(self, ctx, document_key, normalized_rows):
        header = _lookups.budget_header(ctx)
        if header is None:
            raise ValueError('The Budget Header for this upload was not found.')

        version = self._prepare_target_version(ctx, header)
        existing_lines = {
            line.boq_item_id: line
            for line in BOQBudgetingLine.objects.filter(
                boq_budgeting_header=header, version_id=version,
            )
        }

        from bulk_operations.utils.audit import log_bulk_action

        created = updated = 0
        for row in normalized_rows:
            errors = RowErrors()
            item, payload = self._line_payload(ctx, row, errors, header, version)
            if errors:
                raise ValueError(errors[0]['message'])

            existing = existing_lines.get(item.pk)
            if existing is not None:
                serializer = BOQBudgetingLineUpdateSerializer(
                    existing, data=payload, partial=True,
                    context={'request': ctx.request_stub},
                )
                serializer.is_valid(raise_exception=True)
                instance = serializer.save()
                updated += 1
                log_bulk_action(
                    ctx.job, 'UPDATE', instance,
                    operation='Budget item updated via bulk upload',
                )
            else:
                serializer = BOQBudgetingLineCreateSerializer(data=payload)
                serializer.is_valid(raise_exception=True)
                instance = serializer.save()
                existing_lines[item.pk] = instance
                created += 1
                log_bulk_action(
                    ctx.job, 'CREATE', instance,
                    operation='Budget item created via bulk upload',
                )

        label = (
            f'{header.title} — v{version.version_no} '
            f'({created} created, {updated} updated)'
        )
        return version, label


budget_item_bulk_spec = register_spec(BudgetItemBulkUploadSpec())
