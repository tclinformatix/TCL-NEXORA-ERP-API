"""
WIP Posting Service (Phase 11)
==============================
The WIP *subledger* — records `WIPEntry` rows and maintains `WIPBalance`. Relocated
from ``inventory_management/work_in_progress`` into Planning & Forecasting. The GL legs
(Dr WIP / Cr Inventory on capitalize; Dr COGS / Cr WIP on relief) are built by the
document's journal service and passed in for linkage; this service never posts GL itself
(single source of GL truth = PostingEngine via the journal services).

Stateless; all methods run inside the caller's @transaction.atomic. Concurrency-safe
balance mutation via select_for_update.

  is_wip_line(issue, category)        → the WIP-vs-COGS classifier shared with the
                                        material-issue journal service (project-tagged + wip_account).
  capitalize(issue, journal_entry)    → WIPEntry(+) per WIP category + bump balance.
  reverse_capitalization(issue)       → mark entries REVERSED + unwind balance.
  relieve(...) / reverse_relief(...)  → added in F1 (WIP relief document).
"""

import logging
from collections import defaultdict
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from project_management.planning_and_forecasting.models.wip import (
    WIPEntry, WIPBalance, WIPEntryStatus,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_THREE = Decimal('0.001')


class WIPPostingService:
    """Maintains the WIP subledger for project-tagged consumption."""

    # ── Classifier (shared with the journal service) ──────────────────────────

    @staticmethod
    def is_wip_line(issue, line):
        """
        A consumption LINE capitalizes into WIP only when it is project-tagged consumption of a
        BUDGETED (BOQ) item. Non-budget project consumption expenses to Direct Cost, and
        non-project consumption expenses to COGS — neither capitalizes WIP. Delegates to the
        shared three-way ``resolve_consumption_treatment`` so the GL split and the subledger
        split stay in lock-step. (Signature is per-line now: budget membership is a line-level
        property, not a category-level one.)
        """
        from inventory_management.material_issue.utils.material_issue_boq_service import (
            resolve_consumption_treatment,
        )
        return resolve_consumption_treatment(issue, line) == 'WIP'

    # ── Capitalize (material-issue approval) ──────────────────────────────────

    def capitalize(self, issue, journal_entry=None, employee=None):
        """Record WIP capitalization for the issue's project-tagged WIP lines."""
        dimension_amounts = self._wip_amounts_by_dimension(issue)
        if not dimension_amounts:
            return []

        ct = ContentType.objects.get_for_model(issue.__class__)
        created = []
        for (category, boq_line), amount in dimension_amounts.items():
            amount = self._quantize(amount)
            if amount <= _ZERO:
                continue
            entry = WIPEntry.objects.create(
                company=issue.company,
                project=issue.project,
                cost_center=issue.cost_center,
                item_category=category,
                boq_budgeting_line=boq_line,
                direction='CAPITALIZE',
                amount_base=amount,
                entry_date=issue.issue_date,
                status=WIPEntryStatus.CAPITALIZED,
                source_content_type=ct,
                source_object_id=str(issue.pk),
                journal_entry=journal_entry,
                created_by=employee,
            )
            self._bump_balance(issue, category, boq_line, capitalized_delta=amount)
            created.append(entry)
        logger.info('WIP capitalized for issue %s: %s dimensions', issue.issue_no, len(created))
        return created

    def reverse_capitalization(self, issue, employee=None):
        """Unwind WIP capitalization when an approved issue is reversed."""
        ct = ContentType.objects.get_for_model(issue.__class__)
        entries = WIPEntry.objects.select_for_update().filter(
            source_content_type=ct, source_object_id=str(issue.pk),
            direction='CAPITALIZE', status=WIPEntryStatus.CAPITALIZED,
        )
        for entry in entries:
            self._bump_balance_obj(entry, capitalized_delta=-(entry.amount_base or _ZERO))
            entry.status = WIPEntryStatus.REVERSED
            entry.save(update_fields=['status', 'updated_at'])
        logger.info('WIP capitalization reversed for issue %s', issue.issue_no)

    # ── Relieve (WIP relief document / POC recognition) ───────────────────────

    def relieve(self, doc, journal_entry=None, employee=None):
        """
        Record WIP relief for an approved `WIPReliefDocument`'s lines: one RELIEVE
        `WIPEntry` per line + decrement the matching `WIPBalance`. Guards each line
        against the balance's outstanding WIP (cannot relieve more than capitalized −
        already-relieved). The GL leg (Dr COGS / Cr WIP) is posted by the relief
        journal service and passed in here for linkage — this service never posts GL.
        Returns the created RELIEVE entries.
        """
        ct = ContentType.objects.get_for_model(doc.__class__)
        created = []
        for line in doc.lines.select_related('cost_center', 'item_category').all():
            amount = self._quantize(line.amount_base)
            if amount <= _ZERO:
                continue
            balance = WIPBalance.objects.select_for_update().filter(
                project_id=doc.project_id, cost_center_id=line.cost_center_id,
                item_category_id=line.item_category_id,
                boq_budgeting_line_id=line.boq_budgeting_line_id,
            ).first()
            outstanding = balance.outstanding_base if balance else _ZERO
            if amount > outstanding:
                raise ValidationError(
                    f"WIP relief {amount} exceeds outstanding WIP {outstanding} for "
                    f"project {doc.project_id} / cost_center {line.cost_center_id} / "
                    f"category {line.item_category_id} / boq {line.boq_budgeting_line_id}."
                )
            entry = WIPEntry.objects.create(
                company_id=doc.company_id,
                project_id=doc.project_id,
                cost_center_id=line.cost_center_id,
                item_category_id=line.item_category_id,
                boq_budgeting_line_id=line.boq_budgeting_line_id,
                direction='RELIEVE',
                amount_base=amount,
                entry_date=doc.relief_date,
                status=WIPEntryStatus.RELIEVED,
                source_content_type=ct,
                source_object_id=str(doc.pk),
                journal_entry=journal_entry,
                created_by=employee,
            )
            self._apply_balance_delta(balance, _ZERO, amount)
            created.append(entry)
        logger.info('WIP relieved for document %s: %s lines', doc.relief_no, len(created))
        return created

    def reverse_relief(self, doc, employee=None):
        """Unwind a WIP relief document: flip its RELIEVE entries REVERSED + restore balances."""
        ct = ContentType.objects.get_for_model(doc.__class__)
        entries = WIPEntry.objects.select_for_update().filter(
            source_content_type=ct, source_object_id=str(doc.pk),
            direction='RELIEVE', status=WIPEntryStatus.RELIEVED,
        )
        for entry in entries:
            self._bump_balance_obj(entry, relieved_delta=-(entry.amount_base or _ZERO))
            entry.status = WIPEntryStatus.REVERSED
            entry.save(update_fields=['status', 'updated_at'])
        logger.info('WIP relief reversed for document %s', doc.relief_no)

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _wip_amounts_by_dimension(self, issue):
        """
        Sum line.total_cost by (item_category, boq_budgeting_line) for WIP lines.

        The BOQ line is recovered from the issue line's provenance (GRN/PO/requisition →
        BOQ); non-budgeted lines resolve to None and aggregate at the category grain.
        """
        from inventory_management.material_issue.utils.material_issue_boq_service import (
            resolve_boq_line,
        )
        amounts = defaultdict(Decimal)
        lines = issue.line_items.select_related(
            'item__sub_category__category',
            'purchase_order_line__tagged_requisition_line__boq_budgeting_line',
            'requisition_line__boq_budgeting_line',
        ).all()
        for line in lines:
            if not self.is_wip_line(issue, line):
                continue
            category = line.item.sub_category.category
            boq_line = resolve_boq_line(line)
            amounts[(category, boq_line)] += (line.total_cost or _ZERO)
        return amounts

    def _bump_balance(self, issue, category, boq_line=None, *,
                      capitalized_delta=_ZERO, relieved_delta=_ZERO):
        balance, _ = WIPBalance.objects.select_for_update().get_or_create(
            project=issue.project, cost_center=issue.cost_center, item_category=category,
            boq_budgeting_line=boq_line,
            defaults={'company': issue.company},
        )
        self._apply_balance_delta(balance, capitalized_delta, relieved_delta)

    def _bump_balance_obj(self, entry, *, capitalized_delta=_ZERO, relieved_delta=_ZERO):
        balance, _ = WIPBalance.objects.select_for_update().get_or_create(
            project_id=entry.project_id, cost_center_id=entry.cost_center_id,
            item_category_id=entry.item_category_id,
            boq_budgeting_line_id=entry.boq_budgeting_line_id,
            defaults={'company_id': entry.company_id},
        )
        self._apply_balance_delta(balance, capitalized_delta, relieved_delta)

    @staticmethod
    def _apply_balance_delta(balance, capitalized_delta, relieved_delta):
        balance.capitalized_base = (balance.capitalized_base or _ZERO) + capitalized_delta
        balance.relieved_base = (balance.relieved_base or _ZERO) + relieved_delta
        if balance.capitalized_base < _ZERO:
            balance.capitalized_base = _ZERO
        if balance.relieved_base < _ZERO:
            balance.relieved_base = _ZERO
        balance.save(update_fields=['capitalized_base', 'relieved_base', 'updated_at'])

    def _quantize(self, value):
        return Decimal(value or 0).quantize(_THREE)
