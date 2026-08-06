"""
Shared reference loaders and code resolvers for every project-management bulk spec.

Same shape as `inventory_management/manage_inventory/bulk_upload/specs/_lookups.py`:
a loader for the template's dropdown, a `_map`-backed resolver for validation and
commit, both scoped to the job's company (or a narrower scope — a project, a work
type, a BOQ header — carried in `ctx.params` or resolved from an already-picked
parent row).

Kept in `project_management/bulk_upload/` and imported from `boq_management` and
`budgeting_and_estimation`'s own bulk specs — one shared module, not three copies.
"""
from inventory_management.manage_inventory.bulk_upload.specs._lookups import (
    load_uoms,  # noqa: F401 — re-exported for specs that only need this one
)
from inventory_management.models import Item, UnitOfMeasure
from snapshot.models import EmployeeModelSnapshot, LocationModelSnapshot

from ...boq_management.models import BOQHeader, BOQHeaderLineItem
from ...budgeting_and_estimation.models import BOQBudgetingHeader
from ...models import Project, ProjectType, ProjectWorks, WorkBreakdown, WorkType


# ── Reference loaders (template dropdowns) ───────────────────────────────────

def load_project_types(ctx):
    return [
        {'code': str(pk), 'name': name}
        for pk, name in ProjectType.objects
        .filter(company_id=ctx.company_id)
        .order_by('type_name')
        .values_list('id', 'type_name')
    ]


def load_projects(ctx):
    """
    Narrowed to `ctx.params['project_code']` when set — a bulk upload opened
    from inside a project's own page effectively locks this to one row, since
    that is the only project the record being created can belong to.
    """
    queryset = Project.objects.filter(project_type__company_id=ctx.company_id)
    project_code = ctx.params.get('project_code')
    if project_code:
        queryset = queryset.filter(project_code=project_code)
    return [
        {'code': code, 'name': name}
        for code, name in queryset.order_by('project_code')
        .values_list('project_code', 'project_name')
    ]


def load_project_works(ctx):
    """
    Scoped to `ctx.params['project_code']` when set — the case for both
    embedded-in-project placements and the BOQ/Budget specs, which only ever
    care about works under one project.
    """
    queryset = ProjectWorks.objects.filter(
        project__project_type__company_id=ctx.company_id,
    )
    project_code = ctx.params.get('project_code')
    if project_code:
        queryset = queryset.filter(project__project_code=project_code)
    return [
        {'code': code, 'name': name}
        for code, name in queryset.order_by('project_work_id')
        .values_list('project_work_id', 'project_work_name')
    ]


def load_work_types(ctx):
    """
    Code is the numeric id — WorkType has no human code of its own. Carries
    `project_code` so a spec that has both a Project and a Work Type column can
    narrow the latter by the former with a dependent dropdown.
    """
    queryset = WorkType.objects.select_related('project').filter(
        company_id=ctx.company_id,
    )
    project_code = ctx.params.get('project_code')
    if project_code:
        queryset = queryset.filter(project__project_code=project_code)
    return [
        {'code': str(pk), 'name': name, 'project_code': project_code_value or ''}
        for pk, name, project_code_value in queryset.order_by('work_type')
        .values_list('id', 'work_type', 'project__project_code')
    ]


def load_work_breakdowns(ctx):
    """Carries `work_type_code` so the dependent dropdown can narrow by parent."""
    queryset = WorkBreakdown.objects.filter(
        work_type__company_id=ctx.company_id,
    )
    project_code = ctx.params.get('project_code')
    if project_code:
        queryset = queryset.filter(work_type__project__project_code=project_code)
    return [
        {'code': code, 'name': name, 'work_type_code': str(work_type_id)}
        for code, name, work_type_id in queryset.order_by('work_type_id', 'code')
        .values_list('code', 'name', 'work_type_id')
    ]


def load_boq_headers(ctx):
    queryset = BOQHeader.objects.filter(
        project__project_type__company_id=ctx.company_id,
    )
    project_code = ctx.params.get('project_code')
    if project_code:
        queryset = queryset.filter(project__project_code=project_code)
    boq_header_id = ctx.params.get('boq_header_id')
    if boq_header_id:
        queryset = queryset.filter(pk=boq_header_id)
    return [
        {'code': code, 'name': title}
        for code, title in queryset.order_by('code')
        .values_list('code', 'title')
    ]


def load_boq_line_items(ctx):
    queryset = BOQHeaderLineItem.objects.filter(
        boq_header__project__project_type__company_id=ctx.company_id,
    )
    boq_header_id = ctx.params.get('boq_header_id')
    if boq_header_id:
        queryset = queryset.filter(boq_header_id=boq_header_id)
    return [
        {'code': code, 'name': (item_name or description or '')[:60]}
        for code, item_name, description in queryset.order_by('code')
        .values_list('code', 'item_name', 'description')
    ]


def load_items(ctx):
    return [
        {'code': sku, 'name': name}
        for sku, name in Item.objects
        .filter(company_id=ctx.company_id, is_active=True)
        .order_by('sku')
        .values_list('sku', 'name')
    ]


def load_locations(ctx):
    company = ctx.company
    reference_id = getattr(company, 'reference_id', None)
    queryset = LocationModelSnapshot.objects.filter(health='active')
    if reference_id:
        queryset = queryset.filter(company_reference_id=reference_id)
    return [
        {'code': code, 'name': name}
        for code, name in queryset.order_by('location_name')
        .values_list('location_code', 'location_name')
        if code
    ]


def load_managers(ctx):
    """Active employees of this company — the same pool `search_employees()` uses."""
    company = ctx.company
    reference_id = getattr(company, 'reference_id', None)
    queryset = EmployeeModelSnapshot.objects.filter(
        health='active', employee_status__in=['active', 'Active'],
    )
    if reference_id:
        queryset = queryset.filter(company_reference_id=reference_id)
    return [
        {'code': employee_id, 'name': name}
        for employee_id, name in queryset.order_by('employee_full_name')
        .values_list('employee_id', 'employee_full_name')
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


def project_type_map(ctx):
    return _map(
        ctx, 'project_types',
        ProjectType.objects.filter(company_id=ctx.company_id),
        field='id',
    )


def project_map(ctx):
    return _map(
        ctx, 'projects',
        Project.objects.filter(project_type__company_id=ctx.company_id),
        field='project_code',
    )


def project_work_map(ctx):
    queryset = ProjectWorks.objects.filter(
        project__project_type__company_id=ctx.company_id,
    )
    project_code = ctx.params.get('project_code')
    if project_code:
        queryset = queryset.filter(project__project_code=project_code)
    return _map(ctx, f'project_works:{project_code}', queryset, field='project_work_id')


def work_type_map(ctx):
    queryset = WorkType.objects.filter(company_id=ctx.company_id)
    project_code = ctx.params.get('project_code')
    if project_code:
        queryset = queryset.filter(project__project_code=project_code)
    return _map(ctx, f'work_types:{project_code}', queryset, field='id')


def work_breakdown_map(ctx):
    queryset = WorkBreakdown.objects.select_related('work_type').filter(
        work_type__company_id=ctx.company_id,
    )
    project_code = ctx.params.get('project_code')
    if project_code:
        queryset = queryset.filter(work_type__project__project_code=project_code)
    return _map(ctx, f'work_breakdowns:{project_code}', queryset, field='code')


def boq_header_map(ctx):
    queryset = BOQHeader.objects.select_related('project').filter(
        project__project_type__company_id=ctx.company_id,
    )
    project_code = ctx.params.get('project_code')
    if project_code:
        queryset = queryset.filter(project__project_code=project_code)
    return _map(ctx, f'boq_headers:{project_code}', queryset, field='code')


def boq_line_item_map(ctx):
    boq_header_id = ctx.params.get('boq_header_id')
    queryset = BOQHeaderLineItem.objects.filter(
        boq_header__project__project_type__company_id=ctx.company_id,
    )
    if boq_header_id:
        queryset = queryset.filter(boq_header_id=boq_header_id)
    return _map(ctx, f'boq_line_items:{boq_header_id}', queryset, field='code')


def item_map(ctx):
    return _map(
        ctx, 'items',
        Item.objects.filter(company_id=ctx.company_id, is_active=True),
        field='sku',
    )


def uom_map(ctx):
    return _map(
        ctx, 'uoms', UnitOfMeasure.objects.filter(company_id=ctx.company_id),
        field='symbol',
    )


def location_map(ctx):
    company = ctx.company
    reference_id = getattr(company, 'reference_id', None)
    queryset = LocationModelSnapshot.objects.filter(health='active')
    if reference_id:
        queryset = queryset.filter(company_reference_id=reference_id)
    return _map(ctx, 'locations', queryset, field='location_code')


def manager_map(ctx):
    company = ctx.company
    reference_id = getattr(company, 'reference_id', None)
    queryset = EmployeeModelSnapshot.objects.filter(
        health='active', employee_status__in=['active', 'Active'],
    )
    if reference_id:
        queryset = queryset.filter(company_reference_id=reference_id)
    return _map(ctx, 'managers', queryset, field='employee_id')


def budget_header(ctx):
    """The one `BOQBudgetingHeader` a budget-item job is scoped to."""
    budget_header_id = ctx.params.get('budget_header_id')
    if not budget_header_id:
        return None
    cache = ctx.cache.setdefault('_budget_header', {})
    if 'obj' not in cache:
        cache['obj'] = BOQBudgetingHeader.objects.select_related(
            'boq_header_line__boq_header__project__project_type__company',
        ).filter(
            pk=budget_header_id,
            boq_header_line__boq_header__project__project_type__company_id=ctx.company_id,
        ).first()
    return cache['obj']


def resolve(mapping, code, label, errors, field, required=False):
    """Look one code up, recording a readable error instead of raising."""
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
