"""
Material Issue → Budget Consumption Service
===========================================
Depletes the project budget when a material issue is approved (and restores it on
reversal), across BOTH budget layers:

  1. BOQ estimate layer — increments `BOQBudgetingLine.consumption` (quantity): the ACTUALS
     figure, surfaced on the BOQ budgeting line serializers, the BOQ item report and admin.
     Over-budget is **warn only**.

     It does NOT drive `BudgetUtils.get_available_budget_quantity` or the requisition
     over-budget check — those compute `planned − committed` from requisition quantities
     (`COMMITTED_REQUISITION_STATUSES`) and never read `consumption`. Consumption is a strict
     SUBSET of that committed total, because a BOQ line is only ever resolved for an issue
     line that traces back to a requisition line. Subtracting both would double count the
     same material.
  2. Planning layer — writes a `BudgetActualLink(source='material_issue')` (value) on
     the matching planning `BudgetLine`, so `BudgetVariance` reflects the spend without
     a manual GL sync, attributed to its source. Skipped entirely when the project has no
     planning budget configured (no `BudgetLine` maps to the BOQ line).

The same spend must be counted once in planning variance: `BudgetActualsUtils.sync_actuals`
excludes MaterialIssue-origin GL journal lines (see A2.4), leaving the `material_issue`
link as the single source of truth.

Stateless service, called from inside MaterialIssueService._execute_issue_cascade /
.reverse (both @transaction.atomic). No request context (signatory callback) → logs via
`logger`, like the rest of the cascade.
"""

import logging
from decimal import Decimal

from inventory_management.material_issue.utils.material_issue_boq_service import resolve_boq_line
from project_management.budgeting_and_estimation.models import BOQBudgetingLine
from project_management.budgeting_and_estimation.utils.utils import BudgetUtils

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_THREE = Decimal('0.001')


class MaterialIssueBudgetService:
    """Applies / reverses material-issue consumption against both budget layers."""

    # ── Forward (on approval) ─────────────────────────────────────────────────

    def apply_consumption(self, issue):
        for line in issue.line_items.select_related(
            'item', 'requisition_line__boq_budgeting_line', 'requisition_line__project_work',
        ).all():
            boq_line = self._resolve_boq_line(line)
            if boq_line is None:
                continue
            qty = self._quantize(line.quantity)
            if qty <= _ZERO:
                continue
            self._adjust_boq_consumption(boq_line.pk, qty)
            self._upsert_planning_actual(issue, line, boq_line)

    # ── Reverse (on reversal) ─────────────────────────────────────────────────

    def reverse_consumption(self, issue):
        for line in issue.line_items.select_related(
            'item', 'requisition_line__boq_budgeting_line', 'requisition_line__project_work',
        ).all():
            boq_line = self._resolve_boq_line(line)
            if boq_line is None:
                continue
            qty = self._quantize(line.quantity)
            if qty <= _ZERO:
                continue
            self._adjust_boq_consumption(boq_line.pk, -qty)
            self._remove_planning_actual(line, boq_line)

    # ── Resolution ────────────────────────────────────────────────────────────

    def _resolve_boq_line(self, issue_line):
        """
        The BOQ line this issue's cost belongs to.

        Delegates to the shared `resolve_boq_line`, which tries the requisition line's own
        budget line AND backtracks through `purchase_order_line → tagged_requisition_line`
        for GRN-sourced issues. This service previously read `requisition_line` only, so an
        issue whose stamp was missing silently skipped budget consumption while WIP — which
        already used the shared resolver — still found the BOQ line. The two must agree.

        Falls back to (project_work, item) for requisition lines that carry no budget line.
        Free-form issues with neither cannot be budget-resolved → skipped.
        """
        boq_line = resolve_boq_line(issue_line)
        if boq_line is not None:
            return boq_line
        req_line = issue_line.requisition_line
        if req_line is not None and req_line.project_work_id:
            return BudgetUtils.get_budget_line_for_item(req_line.project_work, issue_line.item)
        return None

    # ── BOQ consumption (quantity) ────────────────────────────────────────────

    def _adjust_boq_consumption(self, boq_line_pk, delta):
        boq_line = BOQBudgetingLine.objects.select_for_update().get(pk=boq_line_pk)
        new_consumption = self._quantize((boq_line.consumption or _ZERO) + delta)
        if new_consumption < _ZERO:
            new_consumption = _ZERO
        boq_line.consumption = new_consumption
        boq_line.save(update_fields=['consumption'])

        planned = boq_line.planned_quantity or _ZERO
        if delta > _ZERO and planned and new_consumption > planned:
            # Warn only — record the consumption but flag the over-budget condition.
            logger.warning(
                'BOQ budget over-consumed: line %s consumption %s exceeds planned %s.',
                boq_line_pk, new_consumption, planned,
            )
        logger.info('BOQ line %s consumption -> %s', boq_line_pk, new_consumption)

    # ── Planning actual link (value) ──────────────────────────────────────────

    def _upsert_planning_actual(self, issue, issue_line, boq_line):
        from project_management.planning_and_forecasting.models.budget import (
            BudgetLine, BudgetActualLink,
        )
        budget_line = self._resolve_planning_budget_line(boq_line, issue.project_id, BudgetLine)
        if budget_line is None:
            return
        amount = self._quantize(issue_line.total_cost or _ZERO)
        BudgetActualLink.objects.update_or_create(
            budget_line=budget_line,
            actual_source='material_issue',
            actual_reference_id=str(issue_line.pk),
            defaults={
                'actual_amount_base': amount,
                'actual_date': issue.issue_date,
                'description': f'Material Issue {issue.issue_no} — qty {issue_line.quantity}',
            },
        )

    def _remove_planning_actual(self, issue_line, boq_line):
        from project_management.planning_and_forecasting.models.budget import BudgetActualLink
        BudgetActualLink.objects.filter(
            actual_source='material_issue',
            actual_reference_id=str(issue_line.pk),
        ).delete()

    def _resolve_planning_budget_line(self, boq_line, project_id, BudgetLine):
        """The planning BudgetLine for this BOQ line — prefer baseline, else current version."""
        base_qs = BudgetLine.objects.filter(boq_budget_line=boq_line)
        if project_id:
            base_qs = base_qs.filter(version__budget__project_id=project_id)
        return (
            base_qs.filter(version__is_baseline=True).first()
            or base_qs.filter(version__is_current=True).first()
            or base_qs.first()
        )

    # ── helper ────────────────────────────────────────────────────────────────

    def _quantize(self, value):
        return Decimal(value or 0).quantize(_THREE)
