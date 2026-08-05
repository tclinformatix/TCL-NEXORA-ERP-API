"""
One place that knows how the requisition domain is actually shaped.

Mirrors ``inventory_management.reports.base.domain`` — see that module's
docstring for the pattern. Three facts here are traps that produce *silently
wrong numbers* rather than errors:

1. **``Project.project_type`` is nullable, and it is the only route from a
   project to its owning company** (``Project`` carries no direct ``company``
   FK). Every model that reaches a company through a project therefore
   inherits that single nullable hop — a project created without a
   project_type is invisible to every report scoped through it. Unlike the
   ``Warehouse`` trap in inventory, there is no second route to union against;
   :func:`validate_company_lookups` reports this honestly rather than
   papering over it, and the regression test carries an explicit allow-list
   naming exactly which models accept the gap (see
   ``requisition_management/reports/tests.py``).

2. **``ERPSignatoryApproval`` is a GenericFK** (``task_content_type`` /
   ``task_object_id``) — it cannot be scoped by a lookup path at all, only by
   filtering on the content type plus a list of object ids. Use
   :func:`signatory_approvals_for` rather than reinventing the ContentType
   lookup in each approval-related report; its default manager
   (``ERPSignatoryApproval.objects``) already returns current-round rows only,
   so a superseded round from a rejected-then-resubmitted requisition never
   double-counts.

3. **``Requisition.purchase_order_no`` is a known-stale denormalisation**
   (documented at ``requisition_management/utils/procurement_link.py:16``):
   written only on some creation paths and routinely NULL even for
   requisitions that demonstrably have a PO. Reports must resolve purchase
   orders through ``PurchaseOrderLineItems.tagged_requisition_line`` (see
   ``procurement_link.purchase_order_nos_for_requisition`` /
   ``purchase_orders_for_requisition``), never the header field.

Reports must scope with :func:`scope_to_company` rather than
``filter(project__project_type__company=…)`` by hand: an unregistered model
raises instead of guessing.
"""

from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db.models import Q

from cost_center.models import CostCenter
from inventory_management.models import Item, ItemCategory
from inventory_management.warehouse_management.models import Warehouse
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, RequisitionRaisedForPO,
)
from project_management.budgeting_and_estimation.models import BOQBudgetingLine
from project_management.models import Project, ProjectWorks
from requisition_management.models import Requisition, RequisitionLineItem

DIRECT = ('company',)


def via(lookups, relation):
    """The same scope reached through a relation: ``via(PROJECT, 'project')``."""
    return tuple(f'{relation}__{lookup}' for lookup in lookups)


# The sole route from a Project to its company — see trap (1) above.
PROJECT = ('project_type__company',)
REQUISITION = via(PROJECT, 'project')

# A cost centre belongs to a company either directly (nullable) or through the
# project it was raised for (also nullable) — union both rather than trust one.
COST_CENTER = DIRECT + via(PROJECT, 'cost_center_project')

# Same union as inventory_management.reports.base.domain.WAREHOUSE — a
# warehouse's two ownership routes (project, cost centre) are both nullable.
WAREHOUSE = ('project__project_type__company', 'cost_center__company')

# BOQBudgetingLine -> BOQBudgetingHeader -> BOQHeaderLineItem -> BOQHeader -> Project.
# Every hop from BOQBudgetingHeader down to BOQHeader is mandatory; only the
# final project_type hop is nullable (trap (1)).
BOQ_BUDGETING_LINE = via(PROJECT, 'boq_budgeting_header__boq_header_line__boq_header__project')

#: model -> the lookups whose union scopes it to a company.
COMPANY_LOOKUPS = {
    Requisition: REQUISITION,
    RequisitionLineItem: via(REQUISITION, 'requisition'),
    Project: PROJECT,
    ProjectWorks: via(PROJECT, 'project'),
    CostCenter: COST_CENTER,
    Warehouse: WAREHOUSE,
    BOQBudgetingLine: BOQ_BUDGETING_LINE,
    Item: DIRECT,
    ItemCategory: DIRECT,
    RequisitionRaisedForPO: via(REQUISITION, 'requisition_no'),
    PurchaseOrder: DIRECT,
    PurchaseOrderLineItems: ('purchase_order__company',),
}


def company_lookups(model):
    lookups = COMPANY_LOOKUPS.get(model)
    if lookups is None:
        raise ImproperlyConfigured(
            f'{model._meta.label} has no company scope registered in '
            f'requisition_management.reports.base.domain.COMPANY_LOOKUPS. Add '
            f'one (and confirm it is not a nullable route) before reporting on it.')
    return lookups


def company_q(model, company, prefix=''):
    """
    The ``Q`` that scopes ``model`` to ``company``, optionally reached through a
    relation prefix (``company_q(BOQBudgetingLine, c, 'boq_budgeting_line')``
    from a requisition line).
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

    Deliberately takes no relation prefix — see
    ``inventory_management.reports.base.domain.scope_to_company`` for why.
    Every registered lookup is a forward many-to-one traversal, so the OR
    cannot fan a row out into duplicates and no ``distinct()`` is needed.
    """
    return queryset.filter(company_q(queryset.model, company))


# ── GenericFK approvals (trap (2)) ──────────────────────────────────────────

def signatory_approvals_for(requisitions, current_round_only=True):
    """
    The ``ERPSignatoryApproval`` rows for a queryset (or iterable) of
    requisitions.

    ``ERPSignatoryApproval`` cannot be scoped by a lookup path — it is reached
    only by filtering on ``(task_content_type, task_object_id)``, where
    ``task_object_id`` is a ``CharField`` holding the stringified UUID. Pass
    ``current_round_only=False`` (the rejected-register / TAT reports need
    this) to see every historical submission round via ``all_objects``,
    e.g. to detect that a rejected requisition was later resubmitted.
    """
    from django.contrib.contenttypes.models import ContentType

    from system_manager.signatory_layer.models import ERPSignatoryApproval

    content_type = ContentType.objects.get_for_model(Requisition)
    ids = [str(pk) for pk in requisitions.values_list('pk', flat=True)]
    manager = ERPSignatoryApproval.objects if current_round_only else ERPSignatoryApproval.all_objects
    return manager.filter(task_content_type=content_type, task_object_id__in=ids)


# ── self-check (called by the report-engine regression test) ────────────────

def validate_company_lookups():
    """
    Prove every registered lookup still resolves against the live model
    metadata, and that no route silently depends on a nullable FK unless the
    model has an alternative route. Returns a list of human-readable problems;
    the regression test compares this against a documented allow-list rather
    than requiring it to be empty — see trap (1) above.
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
