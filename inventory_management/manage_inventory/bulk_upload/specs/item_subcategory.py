"""
Bulk upload spec: Item Sub-Category.

The first spec with a dependency: a sub-category cannot exist without a category.
So the template ships the company's categories as a reference sheet and turns the
Category Code column into a dropdown — the user picks rather than types, which is
the whole point of the exercise.

The `Category Name (auto)` column is a locked `VLOOKUP` so the picked code is
human-verifiable in place. It is marked `computed`, so the parser drops it on the
way back in and nobody has to keep it consistent.
"""
from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
)

from ...serializers import ItemSubCategoryCreateSerializer, ItemSubCategoryListSerializer
from . import _lookups

CATEGORY_SHEET = 'Ref - Categories'


class ItemSubCategoryBulkUploadSpec(BulkUploadSpec):
    key = 'item-subcategory'
    feature = 'item-sub-category'
    label = 'Item Sub-Category'
    description = 'Create sub-categories under existing item categories.'

    instructions = (
        'One row per sub-category. The Code is generated automatically.',
        'Pick the Category Code from the dropdown — the categories are listed on '
        'the "Ref - Categories" sheet.',
        'A sub-category name must be unique within its category.',
    )

    needs_sequence_lock = True

    columns = (
        ColumnSpec(
            'category_code', 'Category Code', KIND_LOOKUP, required=True,
            reference='categories', width=20,
            help_text='Pick an existing category.',
        ),
        ColumnSpec(
            # The dropdown value already reads "IC-001 — Electrical", so this is no
            # longer about revealing the name: it stays because it goes blank when
            # the code beside it does not resolve, which is the one signal a typed
            # or pasted value gives you before upload. Column C of the reference
            # sheet is the name — A is the label the dropdown inserts.
            'category_name_display', 'Category Name (auto)', computed=True, width=26,
            formula=(
                f"=IFERROR(VLOOKUP(A{{row}},'{CATEGORY_SHEET}'!$A:$C,3,FALSE),\"\")"
            ),
        ),
        ColumnSpec('name', 'Name', KIND_TEXT, required=True, width=30),
    )

    references = (
        ReferenceSpec('categories', CATEGORY_SHEET, _lookups.load_categories),
    )

    # Two rows creating the same name under the same category would each pass their
    # own DB check, because neither exists yet.
    unique_within_file = (('category_code', 'name'),)

    def sample_row(self, ctx):
        categories = _lookups.load_categories(ctx)
        return {
            'category_code': categories[0]['code'] if categories else 'IC-001',
            'name': 'Cables',
        }

    def _resolve(self, ctx, row, errors):
        category = _lookups.resolve(
            _lookups.category_map(ctx), row.get('category_code'),
            'Category Code', errors, 'category_code', required=True,
        )
        if category is None:
            return None, None
        return {
            'category': str(category.pk),
            'name': row.get('name'),
        }, category

    def validate_row(self, ctx, row, errors):
        payload, _category = self._resolve(ctx, row, errors)
        if errors or payload is None:
            return row
        serializer = ItemSubCategoryCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
        return row

    def commit_row(self, ctx, normalized):
        from bulk_operations.spec import RowErrors

        errors = RowErrors()
        payload, category = self._resolve(ctx, normalized, errors)
        if errors or payload is None:
            raise ValueError(errors[0]['message'] if errors else 'Category could not be resolved.')

        serializer = ItemSubCategoryCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)

        # Allocated here rather than in the model, which would re-scan every sibling
        # per save. Note `ItemSubCategory.generate_code()` has no uniqueness retry
        # and there is no DB constraint on its code, so the committer's advisory
        # lock (needs_sequence_lock) is what keeps concurrent imports apart.
        code = _lookups.allocate_subcategory_code(ctx, category)
        instance = serializer.save(code=code)

        from bulk_operations.utils.audit import log_bulk_action

        log_bulk_action(
            ctx.job, 'CREATE', instance,
            changes={'created': ItemSubCategoryListSerializer(instance).data},
            operation='Item Sub-Category created via bulk upload',
        )
        return instance, f'{instance.code} — {instance.name}'


item_subcategory_bulk_spec = register_spec(ItemSubCategoryBulkUploadSpec())
