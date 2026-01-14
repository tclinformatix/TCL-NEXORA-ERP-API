from django.db.models import Sum, F
from django.core.exceptions import ValidationError
from decimal import Decimal

import logging

logger = logging.getLogger(__name__)


class BudgetUtils:
    """
    Utility class for budget-related operations in requisitions.
    
    Budget Flow:
    - RequisitionLineItem.project_work -> ProjectWorks
    - BOQHeader.project_work -> same ProjectWorks
    - BOQBudgetingHeader.boq_header -> BOQHeader
    - BOQBudgetingLine.boq_item -> Item (same as requisition_item)
    """

    @staticmethod
    def get_budget_line_for_item(project_work, item):
        """
        Find the BOQBudgetingLine for a given project_work and item.
        
        Mapping Flow:
            RequisitionLineItem.project_work → ProjectWorks
            BOQHeader.project_work → same ProjectWorks
            BOQBudgetingHeader.boq_header → BOQHeader
            BOQBudgetingLine.boq_budgeting_header → BOQBudgetingHeader
            BOQBudgetingLine.boq_item → Item (same as requisition_item)
        
        Args:
            project_work: ProjectWorks instance
            item: Item instance
        
        Returns:
            BOQBudgetingLine instance or None
        """
        try:
            from project_management.boq_management.models import BOQHeader
            from project_management.budgeting_and_estimation.models import BOQBudgetingHeader, BOQBudgetingLine
            
            if not project_work or not item:
                return None
            
            # Find approved BOQHeader for this project_work (latest version)
            boq_header = BOQHeader.objects.filter(
                project_work=project_work,
                project=project_work.project,
                status='approved'
            ).order_by('-version').first()
            
            if not boq_header:
                logger.debug(f"No approved BOQHeader found for project_work: {project_work.project_work_id}")
                return None
            
            # Find approved BOQBudgetingHeader for this BOQHeader
            budget_header = BOQBudgetingHeader.objects.filter(
                boq_header=boq_header,
                status='approved'
            ).first()
            
            if not budget_header:
                logger.debug(f"No approved BOQBudgetingHeader found for BOQHeader: {boq_header.code}")
                return None
            
            # Find BOQBudgetingLine for this item (latest version)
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
        Available = planned_quantity - consumption
        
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
        consumed_qty = budget_line.consumption or Decimal('0')
        available_qty = planned_qty - consumed_qty
        
        return {
            'budget_line_id': str(budget_line.id),
            'planned_quantity': float(planned_qty),
            'consumed_quantity': float(consumed_qty),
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
            budget_check = BudgetUtils.check_budget_for_requisition_item(line_item)
            
            item_info = {
                'line_no': line_item.line_no,
                'item_id': str(line_item.requisition_item.id),
                'item_name': line_item.requisition_item.name,
                'requested_quantity': float(line_item.requisition_quantity),
                'unit': line_item.unit.symbol if line_item.unit else None,
                'line_total': float(line_item.line_total)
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
    def update_line_item_budget_snapshot(line_item):
        """
        Update the budget snapshot fields on a requisition line item.
        Called when line item is created or updated.
        
        Args:
            line_item: RequisitionLineItem instance
        """
        budget_info = BudgetUtils.get_available_budget_quantity(
            line_item.project_work,
            line_item.requisition_item
        )
        
        if budget_info:
            line_item.available_quantity = Decimal(str(budget_info['available_quantity']))
            line_item.total_consumed_quantity_on_requisition_date = Decimal(str(budget_info['consumed_quantity']))
            line_item.remaining_quantity_on_requisition_date = Decimal(str(budget_info['available_quantity']))
        else:
            line_item.available_quantity = None
            line_item.total_consumed_quantity_on_requisition_date = None
            line_item.remaining_quantity_on_requisition_date = None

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
            from project_management.models import Project, ProjectWorks
            from project_management.boq_management.models import BOQHeader
            from project_management.budgeting_and_estimation.models import BOQBudgetingHeader, BOQBudgetingLine
            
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