"""
Material Issue Service
======================
Orchestrates the material-issue lifecycle and the consumption cascade that runs on
approval. Mirrors GRNApprovalService / QCInspectionService (signatory-driven).

  create_freeform()          → a DRAFT issue with explicitly listed lines (no source doc)
  create_from_requisition()  → seed a DRAFT issue + lines from an APPROVED requisition
  submit_for_approval()      → DRAFT → PENDING_APPROVAL (creates ERPSignatoryApproval)
  post_approval_logic()      → static signatory callback → _execute_issue_cascade()
  post_rejection_logic()     → static signatory callback → REJECTED
  get_main_status()          → static, current status for the signatory layer
  reverse()                  → undo stock + GL atomically (traceability preserved)

Consumption cascade on approval (atomic):
  withdraw each line from AVAILABLE at weighted-average cost  → MATERIAL_ISSUE_OUT
  post  Dr COGS / Cr Inventory (per category, cost-center tagged)
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst


from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem, MaterialIssueStatus,
)
from inventory_management.material_issue.utils.material_issue_stock_service import (
    MaterialIssueStockService,
)
from inventory_management.material_issue.utils.material_issue_journal_service import (
    MaterialIssueJournalPostingService,
)
from inventory_management.material_issue.utils.material_issue_requisition_service import (
    MaterialIssueRequisitionService,
)
from inventory_management.material_issue.utils.material_issue_budget_service import (
    MaterialIssueBudgetService,
)
from inventory_management.stock_management.utils import reservation_service
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

# Requisition statuses an issue may be raised against
_ISSUABLE_REQUISITION_STATUSES = {'APPROVED', 'RECIEVED'}

NOTIFICATION_LINK_DICT = {
    'Material Issue': 'inventory-management/material-issue/{id}?company_id={company_id}'
}


class MaterialIssueService:

    def __init__(self):
        self._stock_service = MaterialIssueStockService()
        self._journal_service = MaterialIssueJournalPostingService()
        self._requisition_service = MaterialIssueRequisitionService()
        self._budget_service = MaterialIssueBudgetService()
        from project_management.planning_and_forecasting.wip_feature.utils.wip_posting_service import (
            WIPPostingService,
        )
        self._wip_service = WIPPostingService()

    # ── Free-form creation ─────────────────────────────────────────────────────

    @transaction.atomic
    def create_freeform(self, company, employee, payload):
        """
        A DRAFT issue whose lines are stated outright, with no source document.

        This is how general (non-budget) items are consumed: once received they are
        ordinary stock, so there is nothing to trace back to. Lines are therefore
        validated against the item and the warehouse only — UoM conversion, bin
        ownership, batch resolution and serial counts — with the real availability
        check deferred to the reservation soft-commit at submit and the hard check
        in `StockMovementService.apply_out`, exactly as the screen does it.

        Payload:
            warehouse_id (required), project_code, cost_center_id, requisition_id,
            issue_date, purpose, remarks,
            lines: [{item_id, quantity | entered_quantity + entered_uom_id,
                     requisition_line_id?, bin_id?, batch_id? | batch_number?,
                     serial_numbers?, remarks?}]

        Raises `ValidationError`; a raise rolls the whole issue back rather than
        leaving a header with some of its lines.
        """
        from inventory_management.models import Item
        from inventory_management.stock_management.utils.batch_service import resolve_line_batch
        from inventory_management.stock_management.utils.bin_resolver import resolve_bin
        from inventory_management.stock_management.utils.serial_service import (
            validate_line_serials,
        )
        from inventory_management.stock_management.utils.uom_resolver import (
            resolve_line_quantity,
        )
        from inventory_management.warehouse_management.models import Warehouse

        if company is None:
            raise ValidationError('A company is required to raise a material issue.')

        warehouse_id = payload.get('warehouse_id')
        warehouse = Warehouse.objects.filter(pk=warehouse_id).first()
        if warehouse is None:
            raise ValidationError('Warehouse not found.')

        issue = MaterialIssue(
            company=company,
            warehouse=warehouse,
            project_id=payload.get('project_code'),
            cost_center_id=payload.get('cost_center_id'),
            requisition_id=payload.get('requisition_id'),
            status=MaterialIssueStatus.DRAFT,
            issue_date=payload.get('issue_date') or timezone.now().date(),
            issued_by=employee,
            purpose=payload.get('purpose'),
            remarks=payload.get('remarks'),
            created_by=employee,
            last_updated_by=employee,
        )
        issue.save()

        for idx, line in enumerate(payload.get('lines') or [], start=1):
            item = Item.objects.filter(pk=line.get('item_id')).first()
            if item is None:
                raise ValidationError(f'Line {idx}: item not found.')
            base_qty, entered_qty, entered_uom = resolve_line_quantity(item, line)
            MaterialIssueLineItem(
                material_issue=issue,
                line_no=idx,
                item=item,
                requisition_line_id=line.get('requisition_line_id'),
                quantity=base_qty,
                entered_quantity=entered_qty,
                entered_uom=entered_uom,
                bin=resolve_bin(warehouse, line.get('bin_id')),
                batch=resolve_line_batch(item, line),
                serial_numbers=validate_line_serials(
                    item, base_qty, line.get('serial_numbers'),
                ),
                remarks=line.get('remarks'),
                created_by=employee,
                last_updated_by=employee,
            ).save()

        return issue

    # ── Creation from requisition ──────────────────────────────────────────────

    @transaction.atomic
    def create_from_requisition(self, requisition, company, employee, *, issue_date=None,
                                warehouse=None, project=None, cost_center=None, purpose=None):
        """
        Seed a DRAFT material issue (one line per requisition line) from an
        APPROVED requisition. Quantities default to the requisition quantity; the
        user can trim lines before submitting.
        """
        if requisition.requisition_status not in _ISSUABLE_REQUISITION_STATUSES:
            raise ValidationError(
                f'Material can only be issued against an APPROVED requisition. '
                f'Current requisition status: {requisition.requisition_status}.'
            )

        issue = MaterialIssue(
            company=company,
            # A vendor-purchase requisition has no From store: its goods were
            # received (GRN) into the To store, so they are issued from there.
            warehouse=warehouse or requisition.from_store or requisition.to_store,
            project=project or requisition.project,
            cost_center=cost_center or requisition.cost_center,
            requisition=requisition,
            status=MaterialIssueStatus.DRAFT,
            issue_date=issue_date or timezone.now().date(),
            issued_by=employee,
            purpose=purpose,
            created_by=employee,
            last_updated_by=employee,
        )
        issue.save()

        idx = 0
        # From-requisition issues cover only BUDGETED (BOQ) items — they draw against the
        # project budget. General (non-budget) items are consumed via a free-form issue
        # instead (they live in inventory once received), so they are not seeded here.
        budgeted_lines = requisition.line_items.select_related('requisition_item').filter(
            requisition_item_type='BUDGETED_BOQ_ITEMS'
        ).order_by('line_no')
        for req_line in budgeted_lines:
            # Seed only the still-open quantity (requisition − already issued); skip
            # lines that have been fully issued by earlier material issues.
            remaining = req_line.get_pending_issue_quantity()
            if remaining <= _ZERO:
                continue
            idx += 1
            MaterialIssueLineItem(
                material_issue=issue,
                line_no=idx,
                item=req_line.requisition_item,
                requisition_line=req_line,
                quantity=remaining,
                created_by=employee,
                last_updated_by=employee,
            ).save()

        return issue

    @staticmethod
    def _available_stock(item_id, warehouse):
        """Total AVAILABLE on-hand (item, warehouse) across bins/batches — the physical
        ceiling for a general-item issue."""
        if not item_id or warehouse is None:
            return _ZERO
        from django.db.models import Sum
        from inventory_management.stock_management.models import WarehouseStockBalance, StockStatus
        total = WarehouseStockBalance.objects.filter(
            item_id=item_id, warehouse=warehouse, stock_status=StockStatus.AVAILABLE,
        ).aggregate(q=Sum('quantity'))['q']
        return total or _ZERO

    # ── Submit for signatory approval ─────────────────────────────────────────

    @transaction.atomic
    def submit_for_approval(self, issue, employee):
        """DRAFT → PENDING_APPROVAL. Creates ERPSignatoryApproval (same pattern as GRN)."""
        if issue.status != MaterialIssueStatus.DRAFT:
            raise ValidationError(
                f'Material issue must be in DRAFT before submitting for approval. '
                f'Current status: {issue.get_status_display()}.'
            )
        if not issue.line_items.filter(quantity__gt=0).exists():
            raise ValidationError(
                'Material issue must have at least one line with quantity > 0.'
            )
        if not issue.cost_center_id:
            raise ValidationError(
                'A cost center is required before submitting a material issue for approval.'
            )

        # GRN-sourced defense-in-depth: every line must draw a line of the source GRN, and
        # the cumulative quantity per GRN line may not exceed its remaining-issuable. This
        # backstops the add/update-line guards against any future line-creation path.
        if issue.source_grn_id:
            from inventory_management.material_issue.utils.material_issue_grn_service import (
                issuable_grn_lines,
            )
            feed = {row['grn_line_id']: row for row in issuable_grn_lines(issue.source_grn)}
            committed = {}
            for line in issue.line_items.select_related('item').all():
                if (line.quantity or _ZERO) <= _ZERO:
                    continue
                gl_id = str(line.grn_line_id) if line.grn_line_id else None
                row = feed.get(gl_id) if gl_id else None
                if row is None:
                    raise ValidationError(
                        f'Line {line.line_no} ({getattr(line.item, "name", "item")}) is not '
                        f'part of source GRN {issue.source_grn.grn_no}; only received items '
                        f'can be issued.'
                    )
                committed[gl_id] = committed.get(gl_id, _ZERO) + (line.quantity or _ZERO)
                if committed[gl_id] > row['remaining_issuable']:
                    raise ValidationError(
                        f'GRN line {row["line_no"]} ({row["item_name"]}): total issue '
                        f'quantity {committed[gl_id]} exceeds the issuable quantity of '
                        f'{row["remaining_issuable"]}.'
                    )

        # Soft-commit the requested stock so two demands can't promise the same units
        # (available-to-promise = on-hand − reserved). Blocks if ATP is insufficient.
        for line in issue.line_items.select_related('item').order_by('line_no'):
            if (line.quantity or _ZERO) <= _ZERO:
                continue
            reservation_service.reserve(
                issue.company, issue, line.item, issue.warehouse, line.quantity,
                bin=getattr(line, 'bin', None), batch=line.batch, employee=employee,
            )

        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval

        MaterialIssue.objects.filter(pk=issue.pk).update(
            status=MaterialIssueStatus.PENDING_APPROVAL,
            last_updated_by=employee,
        )

        content_type = ContentType.objects.get_for_model(issue)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Material Issue Approval Required: {issue.issue_no}'
        description = f'Material Issue {issue.issue_no} requires approval.'

        has_previous = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type,
            task_object_id=str(issue.pk),
        ).exists()

        if has_previous:
            ERPSignatoryApproval.reset_all_approvals(issue)
            ERPSignatoryApproval.notify_current_layer(issue, title, description, model_name)
        else:
            company_ref_id = issue.company.reference_id if issue.company_id else None
            engine = ERPSignatoryEngine.objects.get(
                task_content_type=content_type,
                company__reference_id=company_ref_id,
                is_active=True, location__isnull=True,
            )
            ERPSignatoryApproval.create_approvals_for_task(issue, engine, {})

    # ── Signatory callbacks ───────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        from system_manager.signatory_layer.models import ERPSignatoryApproval

        issue = MaterialIssue.objects.select_related(
            'company', 'warehouse', 'cost_center', 'project',
        ).prefetch_related(
            'line_items__item__sub_category__category',
        ).get(pk=task_object_id)

        final_approver = ERPSignatoryApproval.get_final_approver(issue)
        approver_employee = final_approver.action_by if final_approver else None

        service = MaterialIssueService()
        service._execute_issue_cascade(issue, approver_employee)
        MaterialIssueService._notify(
            issue,
            title=f'Material Issue {issue.issue_no} Approved',
            description=f'Material Issue {issue.issue_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        issue = MaterialIssue.objects.get(pk=task_object_id)
        reservation_service.release_for_source(issue)  # free the soft-committed stock
        MaterialIssue.objects.filter(pk=issue.pk).update(
            status=MaterialIssueStatus.REJECTED,
            rejected_at=timezone.now(),
        )
        logger.info('Material Issue %s rejected via signatory workflow.', issue.issue_no)
        MaterialIssueService._notify(
            issue,
            title=f'Material Issue {issue.issue_no} Rejected',
            description=f'Material Issue {issue.issue_no} has been rejected.',
        )

    @staticmethod
    def get_main_status(task_object_id):
        issue = MaterialIssue.objects.get(pk=task_object_id)
        return issue.status.lower()

    # ── Consumption cascade ────────────────────────────────────────────────────

    def _execute_issue_cascade(self, issue, approver_employee):
        """Atomic execution of all material-issue side-effects after signatory approval."""
        if issue.status != MaterialIssueStatus.PENDING_APPROVAL:
            raise ValidationError(
                f'Material issue {issue.issue_no} is not pending approval '
                f'(status: {issue.get_status_display()}).'
            )
        if issue.is_reversed:
            raise ValidationError(f'Material issue {issue.issue_no} has been reversed.')

        # A. Withdraw stock from AVAILABLE (sets per-line unit_cost / total_cost)
        self._stock_service.post_issue(issue, employee=approver_employee)

        # A2. The demand is fulfilled — settle its reservations (drops reserved_quantity).
        reservation_service.consume_for_source(issue)

        # A3. Deplete the project budget — BOQ consumption (qty) + planning actual (value).
        # Runs after stock so line.total_cost is snapshotted.
        self._budget_service.apply_consumption(issue)

        # B. Post the consumption journal (Dr WIP/COGS / Cr Inventory)
        journal_entry, total_value = self._journal_service.post_issue_journal(issue)
        self._stock_service.link_journal_to_ledger_entries(issue, journal_entry)

        # B2. Capitalize project-tagged consumption into the WIP subledger (mirrors the
        # WIP debit legs of the journal); non-project lines went straight to COGS.
        self._wip_service.capitalize(issue, journal_entry=journal_entry, employee=approver_employee)

        # C. Finalize
        MaterialIssue.objects.filter(pk=issue.pk).update(
            status=MaterialIssueStatus.APPROVED,
            approved_by=approver_employee,
            approved_at=timezone.now(),
            journal_entry=journal_entry,
            issue_value_base=total_value,
            last_updated_by=approver_employee,
        )

        # D. Reflect the issued quantities onto the source requisition (store-issue fulfilment
        # axis): issued_quantity, issue_status, and the requisition roll-up.
        #
        # MUST run after C. The service recomputes each requisition line from its source
        # documents, and only APPROVED, unreversed issues count — so running it while this
        # issue is still PENDING_APPROVAL would compute the quantity as though this issue did
        # not exist. Still inside the same atomic block, so nothing is observable in between.
        self._requisition_service.apply_issue(issue, employee=approver_employee)

        logger.info('Material Issue %s approved and consumed (value %s).', issue.issue_no, total_value)

    # ── Reversal ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def reverse(self, issue, reversed_by, reason):
        """Reverse an APPROVED material issue: restore stock + reverse the GL entry."""
        if issue.status != MaterialIssueStatus.APPROVED:
            raise ValidationError(
                f'Only an APPROVED material issue can be reversed '
                f'(status: {issue.get_status_display()}).'
            )
        if issue.is_reversed:
            raise ValidationError(f'Material issue {issue.issue_no} is already reversed.')

        # A. Restore stock into AVAILABLE
        self._stock_service.post_reversal(issue, employee=reversed_by)

        # A2. Restore the project budget (BOQ consumption + planning actual).
        self._budget_service.reverse_consumption(issue)

        # A4. Unwind WIP capitalization (subledger); the GL reversal below undoes the legs.
        self._wip_service.reverse_capitalization(issue, employee=reversed_by)

        # B. Reverse the GL journal
        if issue.journal_entry_id:
            from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
            # Posted → reversing entry; still awaiting approval → withdrawn and archived.
            reverse_or_void_voucher(
                issue.journal_entry, timezone.now().date(),
                f'Reversal of Material Issue {issue.issue_no}: {reason}',
                employee=reversed_by,
            )

        # C. Mark reversed (status stays APPROVED for audit trail)
        MaterialIssue.objects.filter(pk=issue.pk).update(
            is_reversed=True,
            last_updated_by=reversed_by,
        )

        # D. Roll back the requisition fulfilment (issued_quantity / status).
        #
        # MUST run after C, for the mirror of the reason in _execute_issue_cascade: the
        # recompute excludes reversed issues, so it has to see is_reversed already set.
        self._requisition_service.reverse_issue(issue, employee=reversed_by)

        logger.info('Material Issue %s reversed: %s', issue.issue_no, reason)

    @staticmethod
    def _notify(material_issue: MaterialIssue, title: str, description: str):
        notified_by = material_issue.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('Material Issue')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=material_issue.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })
