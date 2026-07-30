"""
Shared reference loaders, code resolvers and code allocators for the master specs.

Two jobs here, both about making a per-row operation cheap enough to run thousands
of times:

**Resolving a code to an object.** Every reference list is loaded once per job and
held in `SpecContext.cache` as a `{lowercased code: object}` map, so a row lookup is
a dict hit rather than a query. Company scoping is applied in the queryset, not
afterwards — a code from another company must be indistinguishable from a typo.

**Allocating sequential codes.** `ItemCategory.generate_code()`,
`ItemSubCategory.generate_code()` and `Item.generate_sku()` each scan their siblings
in Python on *every* save. That is fine for one record from a form and quadratic for
an import. So the committer allocates the code itself — seeded by one query per
bucket, then incremented in memory — and passes it through
`serializer.save(code=…)`. DRF forwards unknown `save()` kwargs into `create()`, so
the model receives a code, `save()` skips generation entirely, and **no validation
is bypassed**.

Correctness note: allocation only needs to be unique, and the specs that use it set
`needs_sequence_lock = True`, so the committer holds a per-company advisory lock for
the whole run. That closes the gap between two concurrent imports picking the same
number — a gap that exists in the current model code too, and which
`ItemSubCategory.generate_code()` in particular does nothing about (it has no
uniqueness retry loop, and there is no DB constraint on its code).
"""
from accounting.models import Account
from accounting.tax_management.models import TaxCode

from ....models import Item, ItemCategory, ItemSubCategory, UnitOfMeasure
from ....warehouse_management.models import Warehouse


# ── Reference loaders (template dropdowns) ───────────────────────────────────

def load_categories(ctx):
    return [
        {'code': code, 'name': name}
        for code, name in ItemCategory.objects
        .filter(company_id=ctx.company_id, is_active=True)
        .order_by('code')
        .values_list('code', 'name')
    ]


def load_subcategories(ctx):
    """Carries `category_code` so the dependent dropdown can narrow by parent."""
    return [
        {'code': code, 'name': name, 'category_code': parent_code}
        for code, name, parent_code in ItemSubCategory.objects
        .filter(category__company_id=ctx.company_id)
        .order_by('category__code', 'code')
        .values_list('code', 'name', 'category__code')
    ]


def load_uoms(ctx):
    return [
        {'code': symbol, 'name': name}
        for symbol, name in UnitOfMeasure.objects
        .filter(company_id=ctx.company_id)
        .order_by('symbol')
        .values_list('symbol', 'name')
    ]


def load_accounts(ctx):
    return [
        {'code': code, 'name': name}
        for code, name in Account.objects
        .filter(company_id=ctx.company_id, is_active=True)
        .order_by('code')
        .values_list('code', 'name')
    ]


def load_tax_codes(ctx):
    return [
        {'code': code, 'name': name}
        for code, name in TaxCode.objects
        .filter(company_id=ctx.company_id)
        .order_by('code')
        .values_list('code', 'name')
    ]


def load_warehouses(ctx):
    """Scoped the same way the Item screen's own dropdown is scoped."""
    return [
        {'code': code, 'name': name}
        for code, name in Warehouse.objects
        .filter(project__project_type__company_id=ctx.company_id, is_active=True)
        .order_by('code')
        .values_list('code', 'name')
    ]


# ── Code → object resolution ─────────────────────────────────────────────────

def _map(ctx, key, queryset, field='code'):
    cache = ctx.cache.setdefault('_code_maps', {})
    if key not in cache:
        cache[key] = {
            str(getattr(obj, field) or '').strip().lower(): obj
            for obj in queryset
        }
    return cache[key]


def category_map(ctx):
    return _map(ctx, 'categories', ItemCategory.objects.filter(
        company_id=ctx.company_id,
    ))


def subcategory_map(ctx):
    return _map(ctx, 'subcategories', ItemSubCategory.objects.select_related(
        'category',
    ).filter(category__company_id=ctx.company_id))


def uom_map(ctx):
    return _map(ctx, 'uoms', UnitOfMeasure.objects.filter(
        company_id=ctx.company_id,
    ), field='symbol')


def account_map(ctx):
    return _map(ctx, 'accounts', Account.objects.filter(
        company_id=ctx.company_id,
    ))


def tax_code_map(ctx):
    return _map(ctx, 'tax_codes', TaxCode.objects.filter(
        company_id=ctx.company_id,
    ))


def warehouse_map(ctx):
    return _map(ctx, 'warehouses', Warehouse.objects.filter(
        project__project_type__company_id=ctx.company_id,
    ))


def resolve(mapping, code, label, errors, field, required=False):
    """
    Look one code up, recording a readable error instead of raising.

    Returns `None` both when the value was blank and when it was not found; the
    caller distinguishes those cases via `required`.
    """
    token = str(code or '').strip()
    if not token:
        if required:
            errors.add(f'{label} is required.', field)
        return None
    obj = mapping.get(token.lower())
    if obj is None:
        errors.add(
            f'{label} "{token}" was not found for this company. '
            f'Pick a value from the dropdown / reference list.',
            field,
        )
    return obj


# ── Sequential code allocation ───────────────────────────────────────────────

def _next_number(existing_codes, prefix):
    """
    Highest `{prefix}{digits}` already in use, plus one.

    Anything whose suffix is not purely numeric is ignored, which is what keeps a
    grandchild (`IC-001-002-001`) from being counted as a sibling of `IC-001-002`.
    """
    highest = 0
    for code in existing_codes:
        text = str(code or '')
        if text.startswith(prefix):
            suffix = text[len(prefix):]
            if suffix.isdigit():
                highest = max(highest, int(suffix))
    return highest + 1


def allocate(ctx, bucket, prefix, existing_codes_factory, exists=None):
    """
    Next `{prefix}{nnn}` for a bucket, seeded once then incremented in memory.

    `existing_codes_factory` must return every code the new one has to be unique
    *against* — that means the scope of the uniqueness constraint, not the set of
    "siblings". Seeding from siblings alone is a trap: `ItemCategory`'s constraint
    is `(company, code)`, so a code created under a different parent still collides,
    and the model's own `generate_code()` only survives that because it retries.

    `exists` is that retry, kept as a cheap backstop for anything the seed query
    cannot see. It is called only on collision, so the happy path stays O(1) per row.
    """
    counters = ctx.cache.setdefault('_code_counters', {})
    if bucket not in counters:
        counters[bucket] = _next_number(existing_codes_factory(), prefix)

    number = counters[bucket]
    candidate = f'{prefix}{number:03d}'
    if exists is not None:
        guard = 0
        while exists(candidate):
            number += 1
            candidate = f'{prefix}{number:03d}'
            guard += 1
            if guard > 10000:
                raise ValueError(
                    f'Could not allocate a free code for prefix "{prefix}".'
                )
    counters[bucket] = number + 1
    return candidate


def allocate_category_code(ctx, company_id, parent):
    """
    `IC-001` for a root category, `<parent code>-001` for a child.

    Seeded across the whole company because the unique constraint is
    `(company, code)` — see `allocate`.
    """
    prefix = f'{parent.code}-' if parent is not None else 'IC-'
    bucket = f'cat:{parent.pk}' if parent is not None else f'cat-root:{company_id}'
    return allocate(
        ctx, bucket, prefix,
        lambda: ItemCategory.objects.filter(
            company_id=company_id, code__startswith=prefix,
        ).values_list('code', flat=True),
        exists=lambda code: ItemCategory.objects.filter(
            company_id=company_id, code=code,
        ).exists(),
    )


def allocate_subcategory_code(ctx, category):
    """
    `<category code>-IS-001`.

    There is no DB constraint on sub-category codes at all, so nothing would stop a
    duplicate from being written — which is exactly why this allocates centrally and
    the spec sets `needs_sequence_lock`.
    """
    prefix = f'{category.code}-IS-'
    return allocate(
        ctx, f'subcat:{category.pk}', prefix,
        lambda: ItemSubCategory.objects.filter(
            category=category, code__startswith=prefix,
        ).values_list('code', flat=True),
        exists=lambda code: ItemSubCategory.objects.filter(
            category=category, code=code,
        ).exists(),
    )


def allocate_item_sku(ctx, sub_category):
    """
    `<sub-category code>-001`, unique per company.

    Seeded company-wide on the prefix rather than per sub-category: two
    sub-category codes can be prefixes of one another, and the constraint is
    `(company, sku)`.
    """
    prefix = f'{sub_category.code}-'
    company_id = sub_category.category.company_id
    return allocate(
        ctx, f'item:{sub_category.pk}', prefix,
        lambda: Item.objects.filter(
            company_id=company_id, sku__startswith=prefix,
        ).values_list('sku', flat=True),
        exists=lambda sku: Item.objects.filter(
            company_id=company_id, sku=sku,
        ).exists(),
    )
