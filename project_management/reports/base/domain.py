"""
One place that knows how the project_management domain is scoped to a company.

Unlike inventory's masters, almost nothing here carries a direct ``company`` FK —
``WorkType`` and ``ProjectType`` do; everything else (``Project``, ``WorkBreakdown``,
``ProjectWorks``, the BOQ and budgeting models) reaches it through a chain of
relations. Getting that chain wrong silently drops rows rather than erroring, so
every route is declared once here and reports must use :func:`scope_to_company`
rather than hand-rolling the join.

Mirrors ``inventory_management/reports/base/domain.py``.
"""

from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db.models import Q

from project_management.models import Project, ProjectType, ProjectWorks, WorkBreakdown, WorkType
from project_management.boq_management.models import BOQHeader, BOQHeaderLineItem
from project_management.budgeting_and_estimation.models import (
    BOQBudgetingHeader, BOQBudgetingLine, BOQBudgetVersion,
)

DIRECT = ('company',)


def via(lookups, relation):
    """The same scope reached through a relation: ``via(PROJECT, 'project')``."""
    return tuple(f'{relation}__{lookup}' for lookup in lookups)


# Project has no direct company FK — it is reached via project_type.
PROJECT = via(DIRECT, 'project_type')
# WorkBreakdown has no direct company FK — it is reached via work_type.
WORK_BREAKDOWN = via(DIRECT, 'work_type')
# ProjectWorks has no direct company FK — it is reached via project.
PROJECT_WORKS = via(PROJECT, 'project')
# BOQHeader has no direct company FK — it is reached via project.
BOQ_HEADER = via(PROJECT, 'project')
# BOQBudgetingHeader has no direct company FK — it is reached via its BOQ line's header's project.
BUDGET_HEADER = via(BOQ_HEADER, 'boq_header_line__boq_header')

#: model -> the lookups whose union scopes it to a company.
COMPANY_LOOKUPS = {
    WorkType: DIRECT,
    ProjectType: DIRECT,
    Project: PROJECT,
    WorkBreakdown: WORK_BREAKDOWN,
    ProjectWorks: PROJECT_WORKS,
    BOQHeader: BOQ_HEADER,
    BOQHeaderLineItem: via(BOQ_HEADER, 'boq_header'),
    BOQBudgetingHeader: BUDGET_HEADER,
    BOQBudgetVersion: via(BUDGET_HEADER, 'budget_header'),
    BOQBudgetingLine: via(BUDGET_HEADER, 'boq_budgeting_header'),
}


def company_lookups(model):
    lookups = COMPANY_LOOKUPS.get(model)
    if lookups is None:
        raise ImproperlyConfigured(
            f'{model._meta.label} has no company scope registered in '
            f'project_management.reports.base.domain.COMPANY_LOOKUPS. Add one '
            f'(and confirm it is not a nullable route) before reporting on it.')
    return lookups


def company_q(model, company, prefix=''):
    """
    The ``Q`` that scopes ``model`` to ``company``, optionally reached through a
    relation prefix (``company_q(BOQHeader, c, 'boq_header')`` from a line).
    """
    if prefix and not prefix.endswith('__'):
        prefix = f'{prefix}__'
    condition = Q()
    for lookup in company_lookups(model):
        condition |= Q(**{f'{prefix}{lookup}': company})
    return condition


def scope_to_company(queryset, company):
    """
    Scope a queryset to a company using the registered rule for its model.

    Deliberately takes no relation prefix: the rule registered for a model is
    already expressed relative to that model, so a prefix here would double the
    traversal. Reach for :func:`company_q` with an explicit model and prefix when
    you genuinely need to scope across a relation.
    """
    return queryset.filter(company_q(queryset.model, company))


# ── self-check (called by the report-engine regression test) ────────────────

def validate_company_lookups():
    """
    Prove every registered lookup still resolves against the live model
    metadata, and that no route silently depends on a nullable FK unless the
    model has an alternative route. Returns a list of human-readable problems;
    empty means the map is sound.
    """
    problems = []
    for model, lookups in COMPANY_LOOKUPS.items():
        if not lookups:
            problems.append(f'{model._meta.label}: no lookups declared')
            continue
        for lookup in lookups:
            nullable_hops = []
            current = model
            for part in lookup.split('__'):
                try:
                    field = current._meta.get_field(part)
                except FieldDoesNotExist:
                    problems.append(
                        f'{model._meta.label}: "{lookup}" breaks at "{part}" '
                        f'(no such field on {current._meta.label})')
                    break
                if getattr(field, 'null', False):
                    nullable_hops.append(part)
                related = getattr(field, 'related_model', None)
                if related is None:
                    break
                current = related
            else:
                if current.__name__ != 'CompanyModelSnapShot':
                    problems.append(
                        f'{model._meta.label}: "{lookup}" ends at '
                        f'{current._meta.label}, not CompanyModelSnapShot')
                elif nullable_hops and len(lookups) == 1:
                    problems.append(
                        f'{model._meta.label}: sole route "{lookup}" passes through '
                        f'nullable {nullable_hops} — rows will be dropped silently')
    return problems
