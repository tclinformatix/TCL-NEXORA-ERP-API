"""
One place that knows how every kind of *fact* reaches a Project.

``domain.py`` answers "how is this model scoped to a company". This module
answers the harder question the analytical reports need: "how does this journal
line / issued material / purchase order reach a **project**". Those routes vary
per module, several are indirect, and getting one wrong drops rows silently
rather than erroring — the same failure mode ``domain.py`` exists to prevent —
so each route is declared once here and reports call these helpers rather than
hand-rolling the join.

Two structural gaps every financial report must state out loud
--------------------------------------------------------------

**1. The GL has no project dimension.** ``JournalLine`` carries no ``project``
FK; its only project reach is ``cost_center → CostCenter.cost_center_project``.
That works because ``JournalLine.cost_center`` is ``null=False`` — every posted
line has one — but ``CostCenter.cost_center_project`` *is* nullable. Spend
booked to a cost center that was never bound to a project is therefore
**untaggable**, not absent. :func:`unassigned_gl_lines` exists so a report can
show it in an "Unassigned" bucket; dropping it would make a cost report quietly
under-state the company's spend and never tie back to the trial balance.

**2. Procurement has no project FK at all.** A PO reaches a project only through
``requisition → RequisitionRaisedForPO → requisition_no → Requisition.project``.
A free-form PO raised without a requisition (``requisition=None``) cannot be
attributed to any project. :func:`unattributed_purchase_orders` surfaces those
for the same reason.

Every helper takes ``(company, project=None, …)``. Passing ``project=None``
returns the company-wide set, which is what the portfolio-level reports
(ranking, scorecard across projects) want.
"""

from decimal import Decimal

from django.db.models import Q

from .domain import scope_to_company

ZERO = Decimal('0')

#: Journal statuses that count as real. A DRAFT/SUBMITTED voucher is not yet a
#: cost; including it would overstate every financial report. Reports may widen
#: this via ``include_unposted``, and must label the column when they do.
POSTED_STATUSES = ('POSTED',)

#: Material issue statuses that count as consumption. A reversed issue is undone
#: by its reversal entry, so it is excluded rather than netted twice.
ISSUED_STATUSES = ('APPROVED',)

#: IPC statuses at which the certificate is a real receivable. 'draft' and
#: 'submitted' are not yet certified by the engineer, and 'rejected' never will
#: be — counting either would report revenue the client has not accepted.
CERTIFIED_IPC_STATUSES = ('certified', 'invoiced', 'received')

#: Revenue-recognition runs that have hit the ledger.
POSTED_RUN_STATUSES = ('posted',)

#: WIP entry directions.
WIP_CAPITALIZE = 'CAPITALIZE'
WIP_RELIEVE = 'RELIEVE'

#: PO statuses under which a line's quantity/amount counts as ordered. Mirrors
#: ``requisition_management.utils.fulfilment_sync._ORDERED_PO_STATUSES`` so the
#: commitment figures here stay on the same basis as
#: ``RequisitionLineItem.ordered_quantity``.
ORDERED_PO_STATUSES = (
    'APPROVED', 'SENT_TO_VENDOR', 'PARTIALLY_RECEIVED', 'FULLY_RECEIVED',
    'PARTIALLY_BILLED', 'FULLY_BILLED', 'CLOSED',
)


# ── the financial bridge ─────────────────────────────────────────────────────

def project_cost_centers(company, project=None, active_only=True):
    """
    The cost centers whose spend belongs to ``project``.

    Scoped through :func:`~.domain.scope_to_company`, which unions
    ``CostCenter.company`` with its project's — both FKs are nullable, and a
    cost center bound to a project but never given a company would otherwise
    drop out of every cost report while its journal lines stayed in the trial
    balance.
    """
    from cost_center.models import CostCenter

    queryset = scope_to_company(CostCenter.objects.all(), company)
    if active_only:
        queryset = queryset.filter(is_active=True)
    if project is not None:
        queryset = queryset.filter(cost_center_project=project)
    else:
        queryset = queryset.filter(cost_center_project__isnull=False)
    return queryset.select_related('cost_center_project', 'cost_center_type')


def gl_lines(company, project=None, date_from=None, date_to=None,
             cost_center=None, account_types=None, include_unposted=False):
    """
    Every journal line attributable to ``project``, through its cost centers.

    This is *the* cost query — the P&L, the cost ledger and the cost summary all
    start here, which is what makes them tie out to each other and to the trial
    balance.
    """
    from accounting.models import JournalLine

    statuses = list(POSTED_STATUSES)
    if include_unposted:
        statuses += ['DRAFT', 'SUBMITTED', 'RESUBMITTED']

    queryset = scope_to_company(JournalLine.objects.all(), company).filter(
        entry__status__in=statuses,
    ).select_related(
        'entry', 'entry__journal', 'account', 'cost_center',
        'cost_center__cost_center_project', 'subsidiary_entity',
    )
    if project is not None:
        queryset = queryset.filter(cost_center__cost_center_project=project)
    else:
        queryset = queryset.filter(cost_center__cost_center_project__isnull=False)
    if cost_center is not None:
        queryset = queryset.filter(cost_center=cost_center)
    if date_from:
        queryset = queryset.filter(entry__date__gte=date_from)
    if date_to:
        queryset = queryset.filter(entry__date__lte=date_to)
    if account_types:
        queryset = queryset.filter(account__account_type__in=account_types)
    return queryset


def unassigned_gl_lines(company, date_from=None, date_to=None, include_unposted=False):
    """Posted spend on a cost center with no project — see gap 1 above."""
    from accounting.models import JournalLine

    statuses = list(POSTED_STATUSES)
    if include_unposted:
        statuses += ['DRAFT', 'SUBMITTED', 'RESUBMITTED']
    queryset = scope_to_company(JournalLine.objects.all(), company).filter(
        entry__status__in=statuses,
        cost_center__cost_center_project__isnull=True,
    ).select_related('entry', 'account', 'cost_center')
    if date_from:
        queryset = queryset.filter(entry__date__gte=date_from)
    if date_to:
        queryset = queryset.filter(entry__date__lte=date_to)
    return queryset


def cheques(company, project=None, date_from=None, date_to=None):
    """``Cheque.project`` is a rare direct, mandatory project FK on a finance
    document — no cost-center hop needed."""
    from accounting.cheque_management.models import Cheque

    queryset = scope_to_company(Cheque.objects.all(), company).select_related(
        'project', 'cost_center', 'account', 'bank_account')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(cheque_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(cheque_date__lte=date_to)
    return queryset


# ── materials ────────────────────────────────────────────────────────────────

def material_issues(company, project=None, date_from=None, date_to=None,
                    statuses=ISSUED_STATUSES):
    """``MaterialIssue.project`` is a direct FK — the cleanest consumption route."""
    from inventory_management.material_issue.models import MaterialIssue

    queryset = scope_to_company(MaterialIssue.objects.all(), company).filter(
        status__in=statuses, is_reversed=False,
    ).select_related('project', 'cost_center', 'journal_entry')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(issue_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(issue_date__lte=date_to)
    return queryset


def material_issue_lines(company, project=None, date_from=None, date_to=None,
                         item=None, item_category=None):
    from inventory_management.material_issue.models import MaterialIssueLineItem

    headers = material_issues(company, project, date_from, date_to)
    queryset = MaterialIssueLineItem.objects.filter(
        material_issue__in=headers,
    ).select_related(
        'material_issue', 'material_issue__project', 'material_issue__cost_center',
        'item', 'item__base_uom', 'item__sub_category__category',
    )
    if item is not None:
        queryset = queryset.filter(item=item)
    if item_category is not None:
        queryset = queryset.filter(item__sub_category__category=item_category)
    return queryset


# ── demand and procurement ───────────────────────────────────────────────────

def requisitions(company, project=None, date_from=None, date_to=None, statuses=None):
    """``Requisition.project`` is direct and ``null=False`` — every requisition
    belongs to exactly one project."""
    from requisition_management.models import Requisition

    queryset = scope_to_company(Requisition.objects.all(), company)
    if project is not None:
        queryset = queryset.filter(project=project)
    if statuses:
        queryset = queryset.filter(requisition_status__in=statuses)
    if date_from:
        queryset = queryset.filter(created_at__date__gte=date_from)
    if date_to:
        queryset = queryset.filter(created_at__date__lte=date_to)
    return queryset.select_related('project', 'cost_center', 'requested_by')


def requisition_lines(company, project=None, project_work_ids=None, **kwargs):
    from requisition_management.models import RequisitionLineItem

    queryset = RequisitionLineItem.objects.filter(
        requisition__in=requisitions(company, project, **kwargs),
    ).select_related(
        'requisition', 'requisition__project', 'project_work', 'unit',
        'requisition_item', 'boq_budgeting_line', 'boq_budgeting_line__boq_item',
    )
    if project_work_ids is not None:
        queryset = queryset.filter(project_work_id__in=project_work_ids)
    return queryset


def purchase_orders(company, project=None, date_from=None, date_to=None,
                    statuses=ORDERED_PO_STATUSES, vendor=None):
    """PO → project runs through the requisition — see gap 2 above."""
    from procurement.purchase_order.models import PurchaseOrder

    queryset = scope_to_company(PurchaseOrder.objects.all(), company).select_related(
        'supplier', 'requisition', 'requisition__requisition_no',
        'requisition__requisition_no__project',
    )
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    if project is not None:
        queryset = queryset.filter(requisition__requisition_no__project=project)
    else:
        queryset = queryset.filter(requisition__isnull=False)
    if vendor is not None:
        queryset = queryset.filter(supplier=vendor)
    if date_from:
        queryset = queryset.filter(created_at__date__gte=date_from)
    if date_to:
        queryset = queryset.filter(created_at__date__lte=date_to)
    return queryset


def unattributed_purchase_orders(company, date_from=None, date_to=None):
    """POs raised without a requisition — see gap 2 above."""
    from procurement.purchase_order.models import PurchaseOrder

    queryset = scope_to_company(PurchaseOrder.objects.all(), company).filter(
        requisition__isnull=True,
    ).select_related('supplier')
    if date_from:
        queryset = queryset.filter(created_at__date__gte=date_from)
    if date_to:
        queryset = queryset.filter(created_at__date__lte=date_to)
    return queryset


def purchase_order_lines(company, project=None, **kwargs):
    from procurement.purchase_order.models import PurchaseOrderLineItems

    return PurchaseOrderLineItems.objects.filter(
        purchase_order__in=purchase_orders(company, project, **kwargs),
    ).select_related(
        'purchase_order', 'purchase_order__supplier', 'item',
        'tagged_requisition_line', 'tagged_requisition_line__project_work',
        'tagged_requisition_line__boq_budgeting_line',
    )


def vendor_bills(company, project=None, date_from=None, date_to=None):
    from procurement.vendor_bill.models import VendorBill

    queryset = scope_to_company(VendorBill.objects.all(), company).select_related(
        'supplier', 'purchase_order', 'journal_entry',
        'purchase_order__requisition__requisition_no__project',
    )
    if project is not None:
        queryset = queryset.filter(
            purchase_order__requisition__requisition_no__project=project)
    if date_from:
        queryset = queryset.filter(supplier_invoice_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(supplier_invoice_date__lte=date_to)
    return queryset


# ── budget ───────────────────────────────────────────────────────────────────

def boq_budget_lines(company, project=None, project_work_ids=None, wbs_ids=None,
                     latest_version_only=True):
    """
    BOQ budget lines for a project, reached
    ``BOQBudgetingLine → header → boq_header_line → boq_header → project``.

    ``latest_version_only`` applies the same "highest version_no per (header,
    item)" tie-break as ``BudgetUtils.get_budget_line_for_item`` — anything else
    double-counts every revised line. Draft / rejected / deleted budgeting
    headers are excluded: they are not committed budget.
    """
    from project_management.budgeting_and_estimation.models import BOQBudgetingLine

    queryset = scope_to_company(BOQBudgetingLine.objects.all(), company).exclude(
        boq_budgeting_header__status__in=('draft', 'rejected', 'deleted'),
    ).select_related(
        'boq_budgeting_header',
        'boq_budgeting_header__boq_header_line',
        'boq_budgeting_header__boq_header_line__work_breakdown',
        'boq_budgeting_header__boq_header_line__boq_header',
        'boq_budgeting_header__boq_header_line__boq_header__project',
        'boq_budgeting_header__boq_header_line__boq_header__project_work',
        'version_id', 'boq_item', 'boq_item__sub_category__category', 'unit',
    )
    if project is not None:
        queryset = queryset.filter(
            boq_budgeting_header__boq_header_line__boq_header__project=project)
    if project_work_ids is not None:
        queryset = queryset.filter(
            boq_budgeting_header__boq_header_line__boq_header__project_work_id__in=project_work_ids)
    if wbs_ids is not None:
        queryset = queryset.filter(
            boq_budgeting_header__boq_header_line__work_breakdown_id__in=wbs_ids)
    if not latest_version_only:
        return queryset
    return _latest_versions(queryset)


def _latest_versions(lines):
    """Highest ``version_no`` per (budget header, item). Materialises the
    queryset — the version number lives on a related row, so this cannot be
    expressed as a filter without a window function the ORM won't emit here."""
    best = {}
    for line in lines:
        key = (line.boq_budgeting_header_id, line.boq_item_id)
        current = best.get(key)
        if current is None or line.version_id.version_no > current.version_id.version_no:
            best[key] = line
    return list(best.values())


def boq_header_lines(company, project=None, project_work_ids=None, wbs_ids=None):
    """The client-facing estimate (``BOQHeaderLineItem``), one level above the
    internal budget — this is what an IPC bills against."""
    from project_management.boq_management.models import BOQHeaderLineItem

    queryset = scope_to_company(BOQHeaderLineItem.objects.all(), company).select_related(
        'boq_header', 'boq_header__project', 'boq_header__project_work',
        'work_breakdown', 'work_breakdown__work_type', 'unit',
    )
    if project is not None:
        queryset = queryset.filter(boq_header__project=project)
    if project_work_ids is not None:
        queryset = queryset.filter(boq_header__project_work_id__in=project_work_ids)
    if wbs_ids is not None:
        queryset = queryset.filter(work_breakdown_id__in=wbs_ids)
    return queryset


def pf_budget_lines(company, project=None, current_version_only=True):
    """Planning & Forecasting budget lines — the cost-type / cost-center grain
    the variance and cashflow reports work on."""
    from project_management.planning_and_forecasting.models import BudgetLine

    queryset = scope_to_company(BudgetLine.objects.all(), company).select_related(
        'version', 'version__budget', 'version__budget__project',
        'category', 'cost_center', 'profit_center', 'gl_account',
        'boq_budget_line', 'schedule_task', 'unit',
    )
    if project is not None:
        queryset = queryset.filter(version__budget__project=project)
    if current_version_only:
        queryset = queryset.filter(version__is_current=True)
    return queryset


def budget_variances(company, project=None, as_of=None):
    """The materialised variance fact. Preferred over recomputing planned vs
    actual — ``engine_core.budget.variance`` owns that math."""
    from project_management.planning_and_forecasting.models import BudgetVariance

    queryset = scope_to_company(BudgetVariance.objects.all(), company).select_related(
        'version', 'version__budget', 'version__budget__project', 'cost_center')
    if project is not None:
        queryset = queryset.filter(version__budget__project=project)
    if as_of:
        queryset = queryset.filter(as_of_date__lte=as_of)
    return queryset


def cashflow_buckets(company, project=None, date_from=None, date_to=None):
    from project_management.planning_and_forecasting.models import CashflowBucket

    queryset = scope_to_company(CashflowBucket.objects.all(), company).select_related(
        'plan', 'plan__budget', 'plan__budget__project')
    if project is not None:
        queryset = queryset.filter(plan__budget__project=project)
    if date_from:
        queryset = queryset.filter(bucket_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(bucket_date__lte=date_to)
    return queryset


def rolling_forecasts(company, project=None, as_of=None):
    from project_management.planning_and_forecasting.models import RollingForecast

    queryset = scope_to_company(RollingForecast.objects.all(), company).select_related(
        'budget', 'budget__project', 'version')
    if project is not None:
        queryset = queryset.filter(budget__project=project)
    if as_of:
        queryset = queryset.filter(as_of_date__lte=as_of)
    return queryset.order_by('-as_of_date')


# ── contract, billing and revenue ────────────────────────────────────────────

def contracts(company, project=None, statuses=None):
    from project_management.planning_and_forecasting.models import Contract

    queryset = scope_to_company(Contract.objects.all(), company).select_related(
        'project', 'cost_center', 'currency')
    if project is not None:
        queryset = queryset.filter(project=project)
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    return queryset


def variation_orders(company, project=None, statuses=('approved',)):
    from project_management.planning_and_forecasting.models import VariationOrder

    queryset = scope_to_company(VariationOrder.objects.all(), company).select_related(
        'contract', 'contract__project', 'project')
    if project is not None:
        queryset = queryset.filter(Q(project=project) | Q(contract__project=project))
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    return queryset


def ipcs(company, project=None, date_from=None, date_to=None,
         statuses=CERTIFIED_IPC_STATUSES):
    """Interim Payment Certificates — the customer-invoice equivalent. Defaults
    to the certified-and-beyond statuses; pass ``statuses=None`` for the full
    register including drafts."""
    from project_management.planning_and_forecasting.models import InterimPaymentCertificate

    queryset = scope_to_company(InterimPaymentCertificate.objects.all(), company).select_related(
        'contract', 'contract__project', 'journal_entry')
    if project is not None:
        queryset = queryset.filter(contract__project=project)
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    if date_from:
        queryset = queryset.filter(period_to__gte=date_from)
    if date_to:
        queryset = queryset.filter(period_to__lte=date_to)
    return queryset


def revenue_runs(company, project=None, as_of=None, statuses=('posted',)):
    """``RevenueRecognitionRun`` already holds percent-complete, recognised
    revenue and cost, billed, unbilled and deferred — a ready-made P&L fact
    row. Read it rather than recomputing POC."""
    from project_management.planning_and_forecasting.models import RevenueRecognitionRun

    queryset = scope_to_company(RevenueRecognitionRun.objects.all(), company).select_related(
        'contract', 'contract__project', 'project', 'journal_entry')
    if project is not None:
        queryset = queryset.filter(Q(project=project) | Q(contract__project=project))
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    if as_of:
        queryset = queryset.filter(as_of_date__lte=as_of)
    return queryset.order_by('-as_of_date')


def latest_revenue_run(company, project, as_of=None):
    return revenue_runs(company, project, as_of).first()


def work_measurements(company, project=None, date_from=None, date_to=None):
    from project_management.planning_and_forecasting.models import WorkMeasurement

    queryset = scope_to_company(WorkMeasurement.objects.all(), company).select_related(
        'project', 'boq_line', 'boq_line__work_breakdown', 'schedule_task')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(period_to__gte=date_from)
    if date_to:
        queryset = queryset.filter(period_to__lte=date_to)
    return queryset


# ── WIP ──────────────────────────────────────────────────────────────────────

def wip_entries(company, project=None, date_from=None, date_to=None):
    from project_management.planning_and_forecasting.models import WIPEntry

    queryset = scope_to_company(WIPEntry.objects.all(), company).select_related(
        'project', 'cost_center', 'item_category', 'boq_budgeting_line', 'journal_entry')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(entry_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(entry_date__lte=date_to)
    return queryset


def wip_balances(company, project=None):
    from project_management.planning_and_forecasting.models import WIPBalance

    queryset = scope_to_company(WIPBalance.objects.all(), company).select_related(
        'project', 'cost_center', 'item_category', 'boq_budgeting_line')
    if project is not None:
        queryset = queryset.filter(project=project)
    return queryset


def wip_relief_documents(company, project=None, date_from=None, date_to=None):
    from project_management.planning_and_forecasting.models import WIPReliefDocument

    queryset = scope_to_company(WIPReliefDocument.objects.all(), company).select_related(
        'project', 'contract', 'journal_entry')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(relief_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(relief_date__lte=date_to)
    return queryset


# ── subcontract, retention and advances ──────────────────────────────────────

def subcontract_packages(company, project=None):
    from project_management.planning_and_forecasting.models import SubcontractPackage

    queryset = scope_to_company(SubcontractPackage.objects.all(), company).select_related(
        'project', 'subcontractor')
    if project is not None:
        queryset = queryset.filter(project=project)
    return queryset


def work_orders(company, project=None, statuses=None):
    from project_management.planning_and_forecasting.models import WorkOrder

    queryset = scope_to_company(WorkOrder.objects.all(), company).select_related(
        'project', 'package', 'subcontractor', 'team', 'schedule_task')
    if project is not None:
        queryset = queryset.filter(project=project)
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    return queryset


def subcontractor_ra_bills(company, project=None, date_from=None, date_to=None,
                           statuses=None):
    from project_management.planning_and_forecasting.models import SubcontractorRABill

    queryset = scope_to_company(SubcontractorRABill.objects.all(), company).select_related(
        'package', 'package__project', 'work_order', 'subcontractor', 'journal_entry')
    if project is not None:
        queryset = queryset.filter(package__project=project)
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    if date_from:
        queryset = queryset.filter(period_to__gte=date_from)
    if date_to:
        queryset = queryset.filter(period_to__lte=date_to)
    return queryset


def retention_ledger(company, project=None):
    from project_management.planning_and_forecasting.models import RetentionLedger

    queryset = scope_to_company(RetentionLedger.objects.all(), company).select_related('contract', 'contract__project', 'package', 'package__project')
    if project is not None:
        queryset = queryset.filter(
            Q(contract__project=project) | Q(package__project=project))
    return queryset


def advances(company, project=None):
    from project_management.planning_and_forecasting.models import AdvancePayment

    queryset = scope_to_company(AdvancePayment.objects.all(), company).select_related('contract', 'contract__project', 'package', 'package__project')
    if project is not None:
        queryset = queryset.filter(
            Q(contract__project=project) | Q(package__project=project))
    return queryset


def advance_recoveries(company, project=None):
    from project_management.planning_and_forecasting.models import AdvanceRecoverySchedule

    return AdvanceRecoverySchedule.objects.filter(
        advance__in=advances(company, project),
    ).select_related('advance', 'advance__contract', 'advance__package')


def price_escalations(company, project=None):
    from project_management.planning_and_forecasting.models import PriceEscalation

    queryset = scope_to_company(PriceEscalation.objects.all(), company).select_related(
        'contract', 'contract__project')
    if project is not None:
        queryset = queryset.filter(contract__project=project)
    return queryset


# ── assets and equipment ─────────────────────────────────────────────────────

def asset_assignments(company, project=None):
    """``AssetAssignment.asset`` is nullable, so the scope unions the asset's
    company with the project's — otherwise an assignment recorded against a
    project before its asset existed is invisible here."""
    from asset_management.models import AssetAssignment

    queryset = scope_to_company(AssetAssignment.objects.all(), company).select_related(
        'asset', 'project')
    if project is not None:
        queryset = queryset.filter(project=project)
    return queryset


def asset_work_logs(company, project=None, date_from=None, date_to=None):
    from asset_management.models import AssetWorkLog

    queryset = scope_to_company(AssetWorkLog.objects.all(), company).select_related(
        'asset', 'project', 'cost_center', 'operator')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(work_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(work_date__lte=date_to)
    return queryset


def asset_work_orders(company, project=None, date_from=None, date_to=None):
    """Dated on ``scheduled_date`` rather than ``created_at``: a work order is a
    cost of the period it was raised for, not of the day someone keyed it in.
    ``scheduled_date`` is nullable, so undated orders fall outside every window
    — deliberate, since assigning them to "now" would move cost between periods."""
    from asset_management.models import AssetWorkOrder

    queryset = scope_to_company(AssetWorkOrder.objects.all(), company).select_related(
        'asset', 'project', 'cost_center')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(scheduled_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(scheduled_date__lte=date_to)
    return queryset


def equipment_logs(company, project=None, date_from=None, date_to=None):
    from project_management.planning_and_forecasting.models import EquipmentLog

    queryset = scope_to_company(EquipmentLog.objects.all(), company).select_related(
        'project', 'resource')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(log_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(log_date__lte=date_to)
    return queryset


def material_reconciliations(company, project=None, date_from=None, date_to=None):
    from project_management.planning_and_forecasting.models import MaterialReconciliation

    queryset = scope_to_company(MaterialReconciliation.objects.all(), company).select_related(
        'project', 'boq_line')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(period_to__gte=date_from)
    if date_to:
        queryset = queryset.filter(period_to__lte=date_to)
    return queryset


# ── schedule and progress ────────────────────────────────────────────────────

def current_schedule(company, project):
    from project_management.planning_and_forecasting.models import ProjectSchedule

    return scope_to_company(ProjectSchedule.objects.all(), company).filter(
        project=project,
    ).exclude(status='archived').order_by('-version').first()


def forecast_snapshots(company, project, as_of=None):
    from project_management.planning_and_forecasting.models import ForecastSnapshot

    queryset = scope_to_company(ForecastSnapshot.objects.all(), company).filter(
        schedule__project=project,
    ).select_related('schedule')
    if as_of:
        queryset = queryset.filter(snapshot_date__lte=as_of)
    return queryset.order_by('-snapshot_date')


def milestones(company, project, statuses=None):
    from project_management.planning_and_forecasting.models import Milestone

    queryset = scope_to_company(Milestone.objects.all(), company).filter(
        schedule__project=project,
    ).select_related('schedule', 'task')
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    return queryset


def daily_progress_reports(company, project=None, date_from=None, date_to=None):
    from project_management.planning_and_forecasting.models import DailyProgressReport

    queryset = scope_to_company(DailyProgressReport.objects.all(), company).select_related('project')
    if project is not None:
        queryset = queryset.filter(project=project)
    if date_from:
        queryset = queryset.filter(report_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(report_date__lte=date_to)
    return queryset


def risks(company, project, statuses=None):
    from project_management.planning_and_forecasting.models import Risk

    queryset = scope_to_company(Risk.objects.all(), company).filter(
        project=project,
    ).select_related('project', 'category')
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    return queryset


# ── the one-project financial snapshot ───────────────────────────────────────

def financial_snapshot(company, project, date_from=None, date_to=None,
                       include_unposted=False):
    """
    Every headline financial figure for one project, in one dict.

    Shared by the Portfolio Profitability Ranking (which calls it once per
    project) and the Project Scorecard (once, for one). Having a single
    implementation is what stops the two disagreeing about a project's margin —
    which, being the number a manager acts on, is the worst possible thing for
    two reports to differ about.

    Note the cost basis: the general ledger, exactly as the Project P&L and the
    Project Cost Ledger use it. WIP balance is reported alongside but never
    added to cost — capitalised cost is already in the ledger, and adding it
    again would double-count.
    """
    from decimal import Decimal as _D

    from .metrics import COST_ACCOUNT_TYPES, dec as _dec, pct as _pct

    zero = _D('0')

    contracts_qs = contracts(company, project)
    contract_value = sum((_dec(c.contract_value) for c in contracts_qs), zero)
    original_value = sum((_dec(c.original_value) for c in contracts_qs), zero)
    vo_impact = sum((_dec(v.contract_value_impact)
                     for v in variation_orders(company, project)), zero)
    revised_value = contract_value + vo_impact

    ipc_qs = ipcs(company, project, date_from, date_to)
    certified = sum((_dec(i.net_certified_amount) for i in ipc_qs), zero)
    retention_held = sum((_dec(i.retention_amount) for i in ipc_qs), zero)

    run = revenue_runs(company, project, as_of=date_to).first()
    recognised = _dec(run.recognised_revenue_to_date) if run else zero
    percent_complete = _dec(run.percent_complete) if run else zero
    unbilled = _dec(run.unbilled_amount) if run else zero

    cost_lines = gl_lines(company, project, date_from, date_to,
                          account_types=COST_ACCOUNT_TYPES,
                          include_unposted=include_unposted)
    cost = sum((_dec(row['debit']) - _dec(row['credit'])
                for row in cost_lines.values('debit', 'credit')), zero)

    balances = wip_balances(company, project)
    wip = sum((_dec(b.capitalized_base) - _dec(b.relieved_base) for b in balances), zero)

    commitment_lines = purchase_order_lines(company, project)
    committed = sum((_dec(line.line_total) for line in commitment_lines), zero)

    revenue = recognised if run else certified
    margin = revenue - cost

    forecast = rolling_forecasts(company, project, as_of=date_to).first()
    eac = _dec(forecast.eac_base) if forecast else zero
    cpi = _dec(forecast.cpi) if forecast else zero

    return {
        'project': project,
        'project_code': project.project_code,
        'project_name': project.project_name,
        'contract_value': contract_value,
        'original_value': original_value or contract_value,
        'vo_impact': vo_impact,
        'revised_value': revised_value,
        'certified': certified,
        'retention_held': retention_held,
        'recognised': recognised,
        'unbilled': unbilled,
        'revenue': revenue,
        'revenue_basis': 'poc' if run else 'certified',
        'percent_complete': percent_complete,
        'cost': cost,
        'wip_balance': wip,
        'committed': committed,
        'margin': margin,
        'margin_pct': _pct(margin, revenue),
        'eac': eac,
        'cpi': cpi,
        'forecast_margin': (revised_value - eac) if eac else zero,
    }
