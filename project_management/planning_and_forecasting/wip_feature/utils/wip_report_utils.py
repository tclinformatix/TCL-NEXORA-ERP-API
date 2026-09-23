"""
WIP Reporting & Analytics (Phase 11)
====================================
Read-side utilities for WIP balances, the WIP ledger, and chart-ready statistical
analysis (by project / category / status + a monthly capitalized-vs-relieved trend).
Relocated from ``inventory_management/work_in_progress`` into Planning & Forecasting.
Scoped by company_id. Request-scoped utility, mirroring the planning util pattern.

The full construction **WIP report** (contract value, revenue received, original &
revised estimate, billed-to-date, % complete, costs-to-date, over/under-billing) is
added in chunk G2 (`engine_core/wip/report.py` + `WIPReportUtils.wip_report`). This file
keeps the subledger balance/ledger/analytics surfaces from the original module.
"""

import logging
from decimal import Decimal

from django.db.models import Sum, Count, F, DecimalField, ExpressionWrapper
from django.db.models.functions import TruncMonth, Coalesce
from django.core.exceptions import ValidationError

from audit.mixins import AuditLogMixin

from project_management.planning_and_forecasting.models.wip import (
    WIPEntry, WIPBalance, WIPEntryStatus,
)
from project_management.planning_and_forecasting.engine_core.wip.report import build_wip_report
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_DEC = DecimalField(max_digits=18, decimal_places=3)
_BILLED_STATUSES = ['certified', 'invoiced', 'received']


class WIPReportUtils:

    def __init__(self, request):
        self.request = request
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    # ── filters ───────────────────────────────────────────────────────────────

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        cost_center = self.request.query_params.get("cost_center","false")
        item_category = self.request.query_params.get("item_category","false")
        content_type = self.request.query_params.get("content_type","false")
        journal_entry = self.request.query_params.get("journal_entry","false")

        if static == "true":
            builder.add_choices("entry_direction",WIPEntry.ENTRY_DIRECTION)
            builder.add_choices("wip_entry_status",WIPEntryStatus.choices)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if cost_center == "true":
            builder.add_cost_center()
        if item_category == "true":
            builder.add_item_category()
        if content_type == "true":
            builder.add_content_type()
        if journal_entry == "true":
            builder.add_journal_entry()
        
        return builder.build()

    def _company_id(self):
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            from rest_framework.exceptions import ValidationError
            raise ValidationError('company_id is required.')
        return company_id

    def _balance_qs(self):
        qs = WIPBalance.objects.select_related('project', 'cost_center', 'item_category').filter(
            company__id=self._company_id()
        )
        project = self.request.query_params.get('project_code')
        if project:
            qs = qs.filter(project__project_code=project)
        return qs

    def _entry_qs(self):
        qs = WIPEntry.objects.select_related(
            'project', 'cost_center', 'item_category', 'source_content_type', 'journal_entry'
        ).filter(company__id=self._company_id())
        project = self.request.query_params.get('project_code')
        status_ = self.request.query_params.get('status')
        direction = self.request.query_params.get('direction')
        date_from = self.request.query_params.get('date_from')
        date_to = self.request.query_params.get('date_to')
        if project:
            qs = qs.filter(project__project_code=project)
        if status_:
            qs = qs.filter(status=status_)
        if direction:
            qs = qs.filter(direction=direction)
        if date_from:
            qs = qs.filter(entry_date__gte=date_from)
        if date_to:
            qs = qs.filter(entry_date__lte=date_to)
        return qs

    # ── read surfaces ──────────────────────────────────────────────────────────

    def balances(self):
        return self._balance_qs().order_by('project__project_name')

    def ledger(self):
        return self._entry_qs().order_by('-entry_date', '-created_at')

    # ── analytics (chart-ready) ─────────────────────────────────────────────────

    def analytics(self):
        """Statistical summary + breakdowns for dashboards (bar / pie / line)."""
        balances = self._balance_qs()
        entries = self._entry_qs()

        outstanding_expr = ExpressionWrapper(
            Coalesce(F('capitalized_base'), _ZERO) - Coalesce(F('relieved_base'), _ZERO),
            output_field=_DEC,
        )

        totals = balances.aggregate(
            total_capitalized=Coalesce(Sum('capitalized_base'), _ZERO),
            total_relieved=Coalesce(Sum('relieved_base'), _ZERO),
        )
        total_capitalized = totals['total_capitalized'] or _ZERO
        total_relieved = totals['total_relieved'] or _ZERO

        summary = {
            'total_capitalized_base': total_capitalized,
            'total_relieved_base': total_relieved,
            'total_outstanding_base': total_capitalized - total_relieved,
            'relief_pct': float(round((total_relieved / total_capitalized * 100), 2)) if total_capitalized else 0.0,
            'open_balance_rows': balances.filter(capitalized_base__gt=F('relieved_base')).count(),
            'entry_count': entries.count(),
        }

        by_project = list(
            balances.values('project__project_code', 'project__project_name')
            .annotate(
                capitalized=Coalesce(Sum('capitalized_base'), _ZERO),
                relieved=Coalesce(Sum('relieved_base'), _ZERO),
                outstanding=Coalesce(Sum(outstanding_expr), _ZERO),
            )
            .order_by('-outstanding')
        )

        by_category = list(
            balances.values('item_category__name')
            .annotate(
                capitalized=Coalesce(Sum('capitalized_base'), _ZERO),
                relieved=Coalesce(Sum('relieved_base'), _ZERO),
                outstanding=Coalesce(Sum(outstanding_expr), _ZERO),
            )
            .order_by('-outstanding')
        )

        by_status = list(
            entries.values('status')
            .annotate(amount=Coalesce(Sum('amount_base'), _ZERO), count=Count('id'))
            .order_by('status')
        )

        monthly_trend = list(
            entries.annotate(month=TruncMonth('entry_date'))
            .values('month', 'direction')
            .annotate(amount=Coalesce(Sum('amount_base'), _ZERO))
            .order_by('month', 'direction')
        )

        return {
            'summary': summary,
            'by_project': by_project,
            'by_category': by_category,
            'by_status': by_status,
            'monthly_trend': monthly_trend,
        }

    # ── full construction WIP report (G2) ───────────────────────────────────────

    def _resolve_project_and_contract(self):
        """Resolve (contract_or_none, project). Contract is optional: the report can be
        generated from material-issue / subledger data alone (project-only). A project is
        always required — the contract-derived figures degrade to zero when absent."""
        from project_management.planning_and_forecasting.models import Contract
        from project_management.models import Project
        contract_id = self.request.query_params.get('contract')
        project_code = self.request.query_params.get('project_code')
        qs = Contract.objects.select_related('project', 'company')
        if contract_id:
            contract = qs.filter(pk=contract_id).first()
            if not contract:
                raise ValidationError("Contract not found for the WIP report.")
            return contract, contract.project
        if project_code:
            project = Project.objects.filter(project_code=project_code).first()
            if not project:
                raise ValidationError("Project not found for the WIP report.")
            # Best active contract, else latest — may be None (project-only report).
            contract = (qs.filter(project=project)
                        .exclude(status__in=['draft', 'rejected', 'cancelled'])
                        .order_by('-created_at').first()
                        or qs.filter(project=project).order_by('-created_at').first())
            return contract, project
        raise ValidationError("Provide contract (id) or project_code for the WIP report.")

    def _project_wip(self, project):
        agg = WIPBalance.objects.filter(project=project).aggregate(
            capitalized=Coalesce(Sum('capitalized_base'), _ZERO),
            relieved=Coalesce(Sum('relieved_base'), _ZERO),
        )
        capitalized = agg['capitalized'] or _ZERO
        relieved = agg['relieved'] or _ZERO
        return capitalized, relieved, (capitalized - relieved)

    def _estimates(self, project):
        """(original_estimated_cost, revised_estimated_cost) from the latest RollingForecast / budget."""
        from project_management.planning_and_forecasting.models import RollingForecast, ProjectBudget
        rf = (RollingForecast.objects.filter(budget__project=project)
              .order_by('-as_of_date', '-created_at').first())
        if rf:
            original = rf.bac_base or _ZERO
            revised = rf.eac_base or rf.bac_base or _ZERO
            return original, revised, rf
        budget = ProjectBudget.objects.filter(project=project).first()
        if budget:
            version = (budget.versions.filter(is_baseline=True).first()
                       or budget.versions.filter(is_current=True).first())
            if version:
                total = version.total_planned_cost or _ZERO
                return total, total, None
        return _ZERO, _ZERO, None

    def _billed_to_date(self, contract):
        if not contract:
            return _ZERO, _ZERO
        rows = contract.ipcs.filter(status__in=_BILLED_STATUSES)
        agg = rows.aggregate(gross=Sum('gross_work_value'), esc=Sum('escalation_amount'),
                             net=Sum('net_certified_amount'))
        billed_revenue = (agg['gross'] or _ZERO) + (agg['esc'] or _ZERO)
        return billed_revenue, (agg['net'] or _ZERO)

    def _revenue_received(self, contract):
        if not contract:
            return _ZERO
        return contract.ipcs.filter(
            client_receipt__isnull=False, client_receipt__status='POSTED'
        ).aggregate(s=Coalesce(Sum('client_receipt__amount'), _ZERO))['s'] or _ZERO

    def _committed_costs(self, project):
        """Open-PO commitments + awarded subcontract commitments (the committed-cost pitfall)."""
        from project_management.planning_and_forecasting.models import (
            ProjectBudget, SubcontractPackage, WorkOrder,
        )
        total = _ZERO
        budget = ProjectBudget.objects.filter(project=project).first()
        if budget:
            try:
                from project_management.planning_and_forecasting.budget_feature.utils import BudgetActualsUtils
                total += BudgetActualsUtils(self.request)._open_commitment_base(budget) or _ZERO
            except Exception as e:
                logger.warning(f"WIP report open-PO commitment skipped: {e}")
        # Awarded/active subcontract packages + issued standalone work orders (own team).
        total += SubcontractPackage.objects.filter(
            project=project, status__in=['awarded', 'active']
        ).aggregate(s=Coalesce(Sum('package_value'), _ZERO))['s'] or _ZERO
        total += WorkOrder.objects.filter(
            project=project, package__isnull=True, status__in=['issued', 'in_progress']
        ).aggregate(s=Coalesce(Sum('value'), _ZERO))['s'] or _ZERO
        return total

    def wip_report(self):
        """Assemble the construction WIP report for a project (contract optional)."""
        contract, project = self._resolve_project_and_contract()
        capitalized, relieved, outstanding = self._project_wip(project) if project else (_ZERO, _ZERO, _ZERO)
        original_cost, revised_cost, rf = self._estimates(project) if project else (_ZERO, _ZERO, None)
        billed_revenue, billed_net = self._billed_to_date(contract)
        revenue_received = self._revenue_received(contract)
        committed = self._committed_costs(project) if project else _ZERO

        report = build_wip_report(
            # None, not zero: "no contract" is not "a contract worth nothing".
            contract_value=(contract.contract_value if contract else None),
            original_estimated_cost=original_cost,
            revised_estimated_cost=revised_cost,
            costs_to_date=capitalized,           # total cost incurred (capitalized to WIP)
            committed_costs=committed,
            billed_to_date=billed_revenue,
            revenue_received_to_date=revenue_received,
            wip_outstanding=outstanding,
            wip_relieved=relieved,
        )

        # Reconcile to the F2 GL position (last posted POC run), if any (contract-only).
        gl = {'gl_unbilled_receivable': None, 'gl_deferred_revenue': None, 'last_run_no': None}
        if contract:
            from project_management.planning_and_forecasting.models import RevenueRecognitionRun
            last_run = (RevenueRecognitionRun.objects.filter(contract=contract, status='posted')
                        .order_by('-as_of_date', '-created_at').first())
            if last_run:
                gl = {'gl_unbilled_receivable': str(last_run.unbilled_amount),
                      'gl_deferred_revenue': str(last_run.deferred_amount),
                      'last_run_no': last_run.run_no}

        meta = {
            'contract_id': (str(contract.pk) if contract else None),
            'contract_no': (contract.contract_no if contract else None),
            'project_code': getattr(project, 'project_code', None),
            'amount_billed_net_certified': str(billed_net),
            'revised_estimate_method': (rf.method if rf else None),
            'revised_estimate_as_of': (str(rf.as_of_date) if rf else None),
        }
        report.update(meta)
        report['gl_reconciliation'] = gl

        # Audit the read as GENERATE (the "run regularly" WIP guidance).
        try:
            AuditLogMixin().log_action(
                request=self.request, action='GENERATE', instance=(contract or project),
                operation="WIP report generated",
                additional_context={'event': 'wip_report',
                                    'contract_no': (contract.contract_no if contract else None),
                                    'project_code': getattr(project, 'project_code', None)},
            )
        except Exception:
            pass
        return report
