"""
Bulk upload spec: Item Category.

Codes are system-generated (`IC-001`, or `<parent>-001` for a child), so the
template does not offer a Code column at all — offering one would invite users to
fight the generator. The committer allocates the code itself and hands it to
`serializer.save(code=…)`; see `_lookups.allocate` for why.
"""
from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_BOOL,
    KIND_CHOICE,
    KIND_INT,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
)

from ....models import ItemCategory, ValuationMethods
from ...serializers import ItemCategoryCreateSerializer, ItemCategoryListSerializer
from . import _lookups

ACCOUNT_COLUMNS = (
    ('inventory_account_code', 'Inventory Account Code', 'Inventory Account'),
    ('cogs_account_code', 'COGS Account Code', 'COGS Account'),
    ('adjustment_account_code', 'Adjustment Account Code', 'Adjustment Account'),
    ('wip_account_code', 'WIP Account Code', 'WIP Account'),
    ('direct_cost_account_code', 'Direct Cost Account Code', 'Direct Cost Account'),
)


class ItemCategoryBulkUploadSpec(BulkUploadSpec):
    key = 'item-category'
    feature = 'item-category'
    label = 'Item Category'
    description = 'Create item categories, optionally nested under a parent.'

    instructions = (
        'One row per category. The Code is generated automatically.',
        'Leave Parent Code blank for a top-level category.',
        'A parent must already exist — to build a hierarchy, upload the parents first.',
    )

    needs_sequence_lock = True

    columns = (
        ColumnSpec('name', 'Name', KIND_TEXT, required=True, width=30),
        ColumnSpec(
            'parent_code', 'Parent Code', KIND_LOOKUP, reference='categories', width=18,
            help_text='Blank for a top-level category.',
        ),
        ColumnSpec(
            'valuation_method', 'Valuation Method', KIND_CHOICE,
            choices=tuple(value for value, _label in ValuationMethods.choices),
            width=20, default=ValuationMethods.WEIGHTED_AVG,
            help_text='Defaults to WEIGHTED_AVG when blank.',
        ),
        *(
            ColumnSpec(key, header, KIND_LOOKUP, reference='accounts', width=24,
                       help_text=f'GL account code for {label.lower()}.')
            for key, header, label in ACCOUNT_COLUMNS
        ),
        ColumnSpec(
            'category_priority', 'Priority', KIND_INT, width=12, default=0,
            help_text='Higher numbers sort first. Defaults to 0.',
        ),
        ColumnSpec(
            'is_active', 'Active', KIND_BOOL, width=12, default=True,
            help_text='Yes / No. Defaults to Yes.',
        ),
    )

    references = (
        ReferenceSpec('categories', 'Ref - Categories', _lookups.load_categories),
        ReferenceSpec('accounts', 'Ref - Accounts', _lookups.load_accounts),
    )

    unique_within_file = (('name', 'parent_code'),)

    def sample_row(self, ctx):
        return {
            'name': 'Electrical',
            'valuation_method': ValuationMethods.WEIGHTED_AVG,
            'category_priority': 0,
            'is_active': True,
        }

    # ── Validation ───────────────────────────────────────────────────────────

    def _resolve(self, ctx, row, errors):
        """Codes → objects. Returns the serializer payload, or None if unresolved."""
        parent = _lookups.resolve(
            _lookups.category_map(ctx), row.get('parent_code'),
            'Parent Code', errors, 'parent_code',
        )

        payload = {
            'company': str(ctx.company_id),
            'name': row.get('name'),
            'parent': str(parent.pk) if parent else None,
            'valuation_method': row.get('valuation_method') or ValuationMethods.WEIGHTED_AVG,
            'category_priority': row.get('category_priority') or 0,
            'is_active': True if row.get('is_active') is None else row.get('is_active'),
        }

        accounts = _lookups.account_map(ctx)
        for key, header, _label in ACCOUNT_COLUMNS:
            account = _lookups.resolve(accounts, row.get(key), header, errors, key)
            payload[key.replace('_code', '')] = str(account.pk) if account else None

        return payload, parent

    def validate_row(self, ctx, row, errors):
        payload, _parent = self._resolve(ctx, row, errors)
        if errors:
            return row

        serializer = ItemCategoryCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
            return row

        # Not enforced by the DB or the serializer, but a duplicate name under the
        # same parent is almost always a mistake worth surfacing before import.
        duplicate = ItemCategory.objects.filter(
            company_id=ctx.company_id,
            parent=_parent,
            name__iexact=str(row.get('name') or '').strip(),
        ).exists()
        if duplicate:
            where = f'under "{_parent.code}"' if _parent else 'at the top level'
            errors.add(
                f'A category named "{row.get("name")}" already exists {where}.',
                'name',
            )
        return row

    # ── Commit ───────────────────────────────────────────────────────────────

    def commit_row(self, ctx, normalized):
        from bulk_operations.spec import RowErrors

        errors = RowErrors()
        payload, parent = self._resolve(ctx, normalized, errors)
        if errors:
            raise ValueError(errors[0]['message'])

        serializer = ItemCategoryCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)

        # Allocate the code here rather than letting the model scan its siblings on
        # every save. DRF passes unknown save() kwargs through to create().
        code = _lookups.allocate_category_code(ctx, ctx.company_id, parent)
        instance = serializer.save(code=code)

        from bulk_operations.utils.audit import log_bulk_action

        log_bulk_action(
            ctx.job, 'CREATE', instance,
            changes={'created': ItemCategoryListSerializer(instance).data},
            operation='Item Category created via bulk upload',
        )
        return instance, f'{instance.code} — {instance.name}'


item_category_bulk_spec = register_spec(ItemCategoryBulkUploadSpec())
