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

from project_management.planning_and_forecasting.models.wip import (
    WIPEntry, WIPBalance, WIPEntryStatus,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_DEC = DecimalField(max_digits=18, decimal_places=3)


class WIPReportUtils:

    def __init__(self, request):
        self.request = request

    # ── filters ───────────────────────────────────────────────────────────────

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
