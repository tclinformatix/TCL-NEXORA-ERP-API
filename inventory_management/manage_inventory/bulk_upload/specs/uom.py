"""
Bulk upload spec: Unit of Measure.

The simplest possible spec, and therefore the reference for the others. Note that
validation and commit both go through the **existing**
`UnitOfMeasureCreateSerializer` — the bulk path must never grow its own copy of a
business rule, or the two drift and the UI and the import start disagreeing about
what is valid.

One thing to know about this entity: `UnitOfMeasure` has **no database unique
constraint** (see the comment at `inventory_management/models.py:22`) — uniqueness
is enforced only by that serializer. So `unique_within_file` matters more here than
anywhere else: two rows in one file both creating "KG" would each pass their own
per-row DB check, because neither exists yet.
"""
from bulk_operations.registry import register_spec
from bulk_operations.spec import KIND_TEXT, BulkUploadSpec, ColumnSpec

from ...serializers import UnitOfMeasureCreateSerializer, UnitOfMeasureListSerializer


class UomBulkUploadSpec(BulkUploadSpec):
    key = 'uom'
    feature = 'unit-of-measurement'
    label = 'Unit of Measurement'
    description = 'Create units of measure — one row per unit.'

    instructions = (
        'One row per unit of measure.',
        'Name and Symbol must both be unique within the company.',
    )

    columns = (
        ColumnSpec(
            'name', 'Name', KIND_TEXT, required=True, width=28,
            help_text='e.g. Kilogram, Metre, Each',
        ),
        ColumnSpec(
            'symbol', 'Symbol', KIND_TEXT, required=True, width=16,
            help_text='Short form shown on documents, e.g. KG, M, EA',
        ),
    )

    # Catches duplicates *inside the file*, which no per-row DB check can see.
    unique_within_file = (('name',), ('symbol',))

    def sample_row(self, ctx):
        return {'name': 'Kilogram', 'symbol': 'KG'}

    def _serializer(self, ctx, normalized):
        return UnitOfMeasureCreateSerializer(data={
            'company': str(ctx.company_id),
            'name': normalized.get('name'),
            'symbol': normalized.get('symbol'),
        })

    def validate_row(self, ctx, row, errors):
        serializer = self._serializer(ctx, row)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
        return row

    def commit_row(self, ctx, normalized):
        serializer = self._serializer(ctx, normalized)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        from bulk_operations.utils.audit import log_bulk_action

        log_bulk_action(
            ctx.job, 'CREATE', instance,
            changes={'created': UnitOfMeasureListSerializer(instance).data},
            operation='Unit of Measure created via bulk upload',
        )
        return instance, f'{instance.name} ({instance.symbol})'


uom_bulk_spec = register_spec(UomBulkUploadSpec())
