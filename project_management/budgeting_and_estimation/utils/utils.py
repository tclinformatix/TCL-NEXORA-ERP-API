from django.db.models import Sum, F
from django.core.exceptions import ValidationError
from decimal import Decimal
from requisition_management.requisition_summary.models import DailyRequisitionSummaryLineItem
import logging
from django.utils import timezone
logger = logging.getLogger(__name__)


# Requisition statuses whose quantities hold budget.
#
# A requisition commits budget from the moment it is submitted and KEEPS holding it once fully
# delivered (RECIEVED) — the material has been drawn against this budget line, so the commitment
# has become an actual, not disappeared. Excluding RECIEVED made availability RISE as material
# was consumed: a 200-unit requisition against a 990 budget showed 790 available while partly
# issued, then jumped back to 990 the moment it was fully issued.
#
# Only DRAFT (not yet a commitment) and REJECTED (never was one) are excluded.
#
# Note on double counting: BOQBudgetingLine.consumption is a strict SUBSET of this committed
# total — MaterialIssueBudgetService only resolves a BOQ line for issue lines that carry a
# requisition line, so every consumed unit belongs to a requisition already counted here.
# `available` therefore subtracts committed ONLY. Subtracting consumption as well would count
# the same material twice.
COMMITTED_REQUISITION_STATUSES = ('SUBMITTED', 'APPROVED', 'RECIEVED')


class BudgetUtils:
    """
    Utility class for budget-related operations in requisitions.

    Budget Flow:
    - RequisitionLineItem.project_work -> ProjectWorks
    - BOQHeader.project_work -> same ProjectWorks
    - BOQBudgetingHeader.boq_header -> BOQHeader
    - BOQBudgetingLine.boq_item -> Item (same as requisition_item)
    """

    # Re-exported on the class so callers that already import BudgetUtils get it for free.
    COMMITTED_REQUISITION_STATUSES = COMMITTED_REQUISITION_STATUSES

    @staticmethod
    def get_budget_line_for_item(project_work, item):
        """
        Find the BOQBudgetingLine for a given project_work and item.

        Mapping flow:
            RequisitionLineItem.project_work → ProjectWorks
            BOQHeader.project_work           → same ProjectWorks
            BOQHeaderLineItem.boq_header     → BOQHeader
            BOQBudgetingHeader.boq_header_line → BOQHeaderLineItem
            BOQBudgetingLine.boq_budgeting_header → BOQBudgetingHeader
            BOQBudgetingLine.boq_item        → Item (same as requisition_item)
        """
        try:
            from project_management.boq_management.models import BOQHeader
            from project_management.budgeting_and_estimation.models import BOQBudgetingHeader, BOQBudgetingLine

            if not project_work or not item:
                return None

            # Latest approved BOQHeader for this project_work
            boq_header = BOQHeader.objects.filter(
                project_work=project_work,
                project=project_work.project,
                status='approved'
            ).order_by('-created_at').first()

            if not boq_header:
                logger.debug(f"No approved BOQHeader found for project_work: {project_work.project_work_id}")
                return None

            # Approved BOQBudgetingHeader that links through a BOQHeaderLineItem of this BOQHeader
            budget_header = BOQBudgetingHeader.objects.filter(
                boq_header_line__boq_header=boq_header,
                status='approved'
            ).first()

            if not budget_header:
                logger.debug(f"No approved BOQBudgetingHeader found for BOQHeader: {boq_header.code}")
                return None

            # BOQBudgetingLine for this item (latest version)
            budget_line = BOQBudgetingLine.objects.filter(
                boq_budgeting_header=budget_header,
                boq_item=item
            ).select_related('unit', 'version_id').order_by('-version_id__version_no').first()

            return budget_line

        except Exception as e:
            logger.error(f"Error getting budget line: {str(e)}", exc_info=True)
            return None

    @staticmethod
    def get_available_budget_quantity(project_work, item):
        """
        Calculate available budget quantity for an item in a project work.

        Available = planned_quantity − committed, where committed is the requisition
        quantity held across COMMITTED_REQUISITION_STATUSES. NOT planned − consumption:
        consumption is a subset of committed, so subtracting it too would double count.


        Args:
            project_work: ProjectWorks instance
            item: Item instance
        
        Returns:
            dict with budget info or None
        """
        budget_line = BudgetUtils.get_budget_line_for_item(project_work, item)
        
        if not budget_line:
            return None

        planned_qty = budget_line.planned_quantity or Decimal('0')
        committed_qty = BudgetUtils.get_total_committed_quantity(project_work, item)
        available_qty = planned_qty - committed_qty

        return {
            'budget_line_id': str(budget_line.id),
            'planned_quantity': float(planned_qty),
            'committed_quantity': float(committed_qty),
            'available_quantity': float(available_qty),
            'planned_rate': float(budget_line.planned_rate),
            'planned_cost': float(budget_line.planned_cost),
            'unit': budget_line.unit.symbol if budget_line.unit else None,
            'is_over_budget': available_qty < 0
        }

    @staticmethod
    def check_budget_for_requisition_item(requisition_line_item):
        """
        Check if requisition quantity exceeds available budget.
        
        Args:
            requisition_line_item: RequisitionLineItem instance
        
        Returns:
            dict with validation result
        """
        # General items are not budget-tracked — never a warning, never a budget row.
        if getattr(requisition_line_item, 'requisition_item_type', None) == 'GENERAL_ITEMS':
            return {
                'has_budget': False,
                'warning': None,
                'can_proceed': True,
                'is_over_budget': False,
                'budget_info': None,
                'is_general_item': True,
            }

        project_work = requisition_line_item.project_work
        item = requisition_line_item.requisition_item
        requested_qty = requisition_line_item.requisition_quantity

        budget_info = BudgetUtils.get_available_budget_quantity(project_work, item)
        
        if not budget_info:
            return {
                'has_budget': False,
                'warning': 'No budget found for this item in the selected project work.',
                'can_proceed': True,
                'budget_info': None
            }
        
        available_qty = Decimal(str(budget_info['available_quantity']))
        
        if requested_qty > available_qty:
            return {
                'has_budget': True,
                'warning': f"Requested quantity ({requested_qty}) exceeds available budget ({available_qty}). "
                          f"Over budget by {requested_qty - available_qty} units.",
                'can_proceed': True,  # Allow but warn
                'is_over_budget': True,
                'over_budget_by': float(requested_qty - available_qty),
                'budget_info': budget_info
            }
        
        return {
            'has_budget': True,
            'warning': None,
            'can_proceed': True,
            'is_over_budget': False,
            'budget_info': budget_info
        }

    @staticmethod
    def get_budget_summary_for_requisition(requisition):
        """
        Get budget summary for all line items in a requisition.
        
        Args:
            requisition: Requisition instance
        
        Returns:
            dict with budget summary
        """
        line_items = requisition.line_items.select_related(
            'requisition_item', 'project_work', 'unit'
        ).all()
        
        items_with_budget = []
        items_without_budget = []
        over_budget_items = []
        total_requested_value = Decimal('0')
        total_budget_value = Decimal('0')
        
        for line_item in line_items:
            # General items are outside budget control — they never contribute
            # over-budget or missing-budget warnings to the requisition summary.
            if getattr(line_item, 'requisition_item_type', None) == 'GENERAL_ITEMS':
                total_requested_value += line_item.line_total
                continue

            budget_check = BudgetUtils.check_budget_for_requisition_item(line_item)

            can_be_added_to_summary = True
            today = timezone.localdate()
            if DailyRequisitionSummaryLineItem.objects.filter(
                summary_header__date=today,
                requisition_line=line_item,
            ).exists():
                can_be_added_to_summary = False
            
            item_info = {
                'line_no': line_item.line_no,
                'item_id': str(line_item.requisition_item.id),
                'item_name': line_item.requisition_item.name,
                'requested_quantity': float(line_item.requisition_quantity),
                'unit': line_item.unit.symbol if line_item.unit else None,
                'line_total': float(line_item.line_total),
                'can_add_to_summary':can_be_added_to_summary
            }
            
            total_requested_value += line_item.line_total
            
            if budget_check['has_budget']:
                item_info['budget_info'] = budget_check['budget_info']
                items_with_budget.append(item_info)
                
                if budget_check.get('is_over_budget'):
                    item_info['over_budget_by'] = budget_check['over_budget_by']
                    over_budget_items.append(item_info)
                
                budget_info = budget_check['budget_info']
                total_budget_value += Decimal(str(budget_info['planned_cost']))
            else:
                item_info['warning'] = budget_check['warning']
                items_without_budget.append(item_info)
        
        return {
            'requisition_id': str(requisition.id),
            'requisition_no': requisition.requisition_no,
            'total_line_items': line_items.count(),
            'items_with_budget': len(items_with_budget),
            'items_without_budget': len(items_without_budget),
            'over_budget_items_count': len(over_budget_items),
            'total_requested_value': float(total_requested_value),
            'total_budget_value': float(total_budget_value),
            'has_budget_warnings': len(over_budget_items) > 0 or len(items_without_budget) > 0,
            'over_budget_items': over_budget_items,
            'items_without_budget_list': items_without_budget
        }

    @staticmethod
    def get_total_committed_quantity(project_work, item, exclude_pk=None):
        """
        Sum of requisition_quantity across all SUBMITTED + APPROVED
        RequisitionLineItems for the given (project_work, item) pair.

        "Committed" = formally submitted or already approved — i.e. quantities
        that are in the pipeline and should be deducted from the remaining budget.

        Args:
            project_work: ProjectWorks instance
            item:         Item instance
            exclude_pk:   Optional RequisitionLineItem pk to exclude (avoids
                          double-counting when updating an existing line item)

        Returns:
            Decimal
        """
        from django.db.models import Sum
        from requisition_management.models import RequisitionLineItem

        qs = RequisitionLineItem.objects.filter(
            project_work=project_work,
            requisition_item=item,
            requisition__requisition_status__in=COMMITTED_REQUISITION_STATUSES
        )
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)
        return qs.aggregate(total=Sum('requisition_quantity'))['total'] or Decimal('0')

    @staticmethod
    def get_general_committed_quantity(project, item, exclude_pk=None):
        """
        Committed quantity for a GENERAL_ITEMS line, scoped to (project, item).

        General items are not budget-tracked and carry no project_work, so their
        commitment cannot be keyed on (project_work, item). Instead we sum the
        requisition_quantity of every GENERAL_ITEMS line for the same item across
        all SUBMITTED + APPROVED requisitions of the same project. This gives a
        meaningful "how much of this item is already committed on this project"
        figure without inventing a budget.

        Args:
            project: Project instance
            item:    Item instance
            exclude_pk: Optional RequisitionLineItem pk to exclude

        Returns:
            Decimal
        """
        from django.db.models import Sum
        from requisition_management.models import RequisitionLineItem

        qs = RequisitionLineItem.objects.filter(
            requisition__project=project,
            requisition_item=item,
            requisition_item_type='GENERAL_ITEMS',
            requisition__requisition_status__in=COMMITTED_REQUISITION_STATUSES,
        )
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)
        return qs.aggregate(total=Sum('requisition_quantity'))['total'] or Decimal('0')

    @staticmethod
    def get_quantity_commitment_breakdown(project_work, item, exclude_pk=None):
        """
        Return the approved, submitted and received quantities separately for a given
        (project_work, item) pair, plus the combined committed total.

        Returns:
            dict with keys:
                approved_quantity  – sum of APPROVED requisition line items
                submitted_quantity – sum of SUBMITTED (pending approval) items
                received_quantity  – sum of RECIEVED (fully delivered) items, which still
                                     hold budget — see COMMITTED_REQUISITION_STATUSES
                total_committed_quantity – approved + submitted + received
        """
        from django.db.models import Sum
        from requisition_management.models import RequisitionLineItem

        qs = RequisitionLineItem.objects.filter(
            project_work=project_work,
            requisition_item=item,
            requisition__requisition_status__in=COMMITTED_REQUISITION_STATUSES
        )
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)

        rows = (
            qs.values('requisition__requisition_status')
            .annotate(total=Sum('requisition_quantity'))
        )

        breakdown = {status: Decimal('0') for status in COMMITTED_REQUISITION_STATUSES}
        for row in rows:
            breakdown[row['requisition__requisition_status']] = row['total'] or Decimal('0')

        return {
            'approved_quantity': breakdown['APPROVED'],
            'submitted_quantity': breakdown['SUBMITTED'],
            'received_quantity': breakdown['RECIEVED'],
            'total_committed_quantity': (
                breakdown['APPROVED'] + breakdown['SUBMITTED'] + breakdown['RECIEVED']
            ),
        }

    @staticmethod
    def update_line_item_budget_snapshot(line_item):
        """
        Populate the budget snapshot fields on a RequisitionLineItem.
        Called when a line item is created/updated and refreshed on submit/reject
        (after the requisition status has been persisted).

        Fields written:
            total_committed_quantity_on_requisition_date  – sum of committed req.
                quantities for this (project_work, item) pair, per
                COMMITTED_REQUISITION_STATUSES. Self is NOT excluded, so this line is
                counted only while it is itself a live commitment and drops out once
                DRAFT/REJECTED.
            remaining_quantity_on_requisition_date        – budget_quantity minus
                the committed total above.
        """
        # GENERAL_ITEMS are never budget-tracked: no remaining budget, but we still
        # record a committed quantity scoped to (project, item) for information.
        if getattr(line_item, 'requisition_item_type', None) == 'GENERAL_ITEMS':
            project = line_item.requisition.project if line_item.requisition_id else None
            if project and line_item.requisition_item_id:
                line_item.total_committed_quantity_on_requisition_date = (
                    BudgetUtils.get_general_committed_quantity(
                        project, line_item.requisition_item
                    )
                )
            else:
                line_item.total_committed_quantity_on_requisition_date = Decimal('0')
            line_item.remaining_quantity_on_requisition_date = None
            return

        # Prefer the direct FK already on the line item; fall back to traversal
        if getattr(line_item, 'boq_budgeting_line_id', None):
            budget_line = line_item.boq_budgeting_line
        else:
            budget_line = BudgetUtils.get_budget_line_for_item(
                line_item.project_work, line_item.requisition_item
            )
            if budget_line:
                line_item.boq_budgeting_line = budget_line

        if budget_line:
            budget_quantity = budget_line.planned_quantity or Decimal('0')
            # Committed quantities for this (project_work, item) — see
            # COMMITTED_REQUISITION_STATUSES. Do NOT exclude self: because the snapshot is
            # refreshed after each status transition and get_total_committed_quantity()
            # filters to those statuses, this line is counted iff it is itself a live
            # commitment. A REJECTED/DRAFT line therefore self-excludes and frees its own
            # quantity back to remaining.
            total_committed = BudgetUtils.get_total_committed_quantity(
                line_item.project_work,
                line_item.requisition_item,
            )
            line_item.total_committed_quantity_on_requisition_date = total_committed
            line_item.remaining_quantity_on_requisition_date = budget_quantity - total_committed
        else:
            line_item.total_committed_quantity_on_requisition_date = None
            line_item.remaining_quantity_on_requisition_date = None

    @staticmethod
    def get_line_item_current_budget_values(line_item):
        """
        Live ("on current date") budget figures for a requisition line item.

        Distinct from the frozen snapshot fields on the line
        (``total_committed_quantity_on_requisition_date`` /
        ``remaining_quantity_on_requisition_date``) which are captured at creation time.
        These are recomputed on every call from the current state of committed requisitions.

        Returns a dict:
            total_requisition_quantity_on_current_date    – live SUBMITTED + APPROVED committed
                                                            quantity for this (project_work, item)
            available_quantity_of_budget_on_current_date  – planned_quantity − live committed,
                                                            or None when no budget line exists
            budget_quantity                               – BOQ planned_quantity, or None
        """
        if getattr(line_item, 'boq_budgeting_line_id', None):
            budget_line = line_item.boq_budgeting_line
        else:
            budget_line = BudgetUtils.get_budget_line_for_item(
                line_item.project_work, line_item.requisition_item
            )

        total_committed = BudgetUtils.get_total_committed_quantity(
            line_item.project_work, line_item.requisition_item
        )

        if budget_line:
            budget_quantity = budget_line.planned_quantity or Decimal('0')
            available = budget_quantity - total_committed
        else:
            budget_quantity = None
            available = None

        return {
            'total_requisition_quantity_on_current_date': total_committed,
            'available_quantity_of_budget_on_current_date': available,
            'budget_quantity': budget_quantity,
        }

    @staticmethod
    def get_project_budget_overview(project_code):
        """
        Get overall budget overview for a project.
        
        Args:
            project_code: Project code string
        
        Returns:
            dict with project budget overview
        """
        try:
            from project_management.models import Project
            from project_management.budgeting_and_estimation.models import BOQBudgetingLine
            
            project = Project.objects.get(project_code=project_code)
            
            # Get all approved budget lines for this project
            budget_lines = BOQBudgetingLine.objects.filter(
                boq_budgeting_header__boq_header__project=project,
                boq_budgeting_header__status='approved'
            ).select_related('boq_item', 'unit')
            
            total_planned_cost = budget_lines.aggregate(
                total=Sum('planned_cost')
            )['total'] or Decimal('0')
            
            total_planned_qty = budget_lines.aggregate(
                total=Sum('planned_quantity')
            )['total'] or Decimal('0')
            
            total_consumed = budget_lines.aggregate(
                total=Sum('consumption')
            )['total'] or Decimal('0')
            
            return {
                'project_code': project_code,
                'project_name': project.project_name,
                'total_budget_lines': budget_lines.count(),
                'total_planned_cost': float(total_planned_cost),
                'total_planned_quantity': float(total_planned_qty),
                'total_consumed_quantity': float(total_consumed),
                'consumption_percentage': float(
                    (total_consumed / total_planned_qty * 100) if total_planned_qty > 0 else 0
                )
            }
            
        except Exception as e:
            logger.error(f"Error getting project budget overview: {str(e)}", exc_info=True)
            return None