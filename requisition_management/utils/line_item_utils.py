from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError
from django.db.models import Q
from decimal import Decimal
from snapshot.models import CompanyModelSnapShot
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from requisition_management.models import Requisition, RequisitionLineItem
from project_management.budgeting_and_estimation.models import BOQBudgetingLine
from requisition_management.serializers.line_item_serializers import (
    LineItemListSerializer,
    LineItemDetailSerializer,
    LineItemCreateSerializer,
    LineItemUpdateSerializer,
    LineItemBulkCreateSerializer,
    LineItemBulkDeleteSerializer
)
from requisition_management.filters import RequisitionLineItemFilter
from inventory_management.models import Item, UnitOfMeasure
from project_management.budgeting_and_estimation.utils.utils import BudgetUtils
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from ..requisition_summary.models import RequisitionSummaryHeader

import logging

logger = logging.getLogger(__name__)


class LineItemUtils:
    """Utils for Requisition Line Item operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_user_company(self):
        """Get the user's company from request"""
        try:
            return self.user_access_service_utils.get_scoped_company()
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def _get_base_queryset(self, any_company=False):
        """Line items with related data; ``any_company`` as in RequisitionUtils."""
        companies = self.user_access_service_utils.get_user_company()[1] if any_company else [self._get_user_company()]
        return RequisitionLineItem.objects.filter(
            requisition__project__project_type__company__in=companies
        ).select_related(
            'requisition', 'requisition__project',
            'requisition_item', 'requisition_item__sub_category',
            'requisition_item__sub_category__category',
            'unit', 'project_work', 'boq_budgeting_line',
            'boq_budgeting_line__boq_budgeting_header__boq_header_line',
        )
    
    def utility_informations(self):
        """MetadataBuilder contract: ``?static=true`` -> ``header_type`` and ``companies``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('header_type', RequisitionSummaryHeader.choices)
            builder.add_companies(self.user_access_service_utils.get_user_company()[1])
        return builder.build()

    def fetch_line_items(self, requisition_id=None, params=None):
        """
        Fetch line items with optional filters.
        
        Args:
            requisition_id: Optional UUID to filter by specific requisition
            params: dict of filter parameters
        
        Returns:
            queryset: Filtered line items
        """
        try:
            queryset = self._get_base_queryset(any_company=bool(requisition_id))
            
            # Filter by requisition if provided
            if requisition_id:
                queryset = queryset.filter(requisition__id=requisition_id)
            
            # Apply additional filters
            if params:
                filter_handler = RequisitionLineItemFilter(queryset, params)
                queryset = filter_handler.apply_filters()
            
            # Order by line number
            queryset = queryset.order_by('requisition', 'line_no')
            
            return queryset
            
        except Exception as e:
            logger.error(f"Error fetching line items: {str(e)}", exc_info=True)
            raise

    def get_line_item_detail(self, line_item_id):
        """
        Get detailed information about a line item.
        
        Args:
            line_item_id: UUID of the line item
        
        Returns:
            dict: Serialized line item data with budget info
        """
        try:
            line_item = self._get_base_queryset(any_company=True).get(id=line_item_id)
            
            # Full budget check (includes planned_quantity in budget_info)
            budget_check = BudgetUtils.check_budget_for_requisition_item(line_item)
            budget_info = budget_check.get('budget_info')

            # Live remaining = planned_quantity - current total committed (SUBMITTED + APPROVED)
            current_budget = BudgetUtils.get_line_item_current_budget_values(line_item)
            available_now = current_budget['available_quantity_of_budget_on_current_date']
            remaining_on_budget = float(available_now) if available_now is not None else None

            serializer = LineItemDetailSerializer(
                line_item,
                context={
                    'budget_info': {str(line_item.id): budget_info},
                    'remaining_quantity_on_budget': {str(line_item.id): remaining_on_budget},
                }
            )
            data = serializer.data

            # Add budget warning if any
            if budget_check.get('warning'):
                data['budget_warning'] = budget_check['warning']
                data['is_over_budget'] = budget_check.get('is_over_budget', False)

            return data
            
        except RequisitionLineItem.DoesNotExist:
            raise ValidationError(f"Line item with ID {line_item_id} not found.")
        except Exception as e:
            logger.error(f"Error getting line item detail: {str(e)}", exc_info=True)
            raise

    @transaction.atomic
    def create_line_item(self, payload):
        """
        Create a new line item.
        
        Args:
            payload: dict with line item data
        
        Returns:
            tuple: (data, warnings)
        """
        try:
            warnings = []
            
            serializer = LineItemCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            
            # Create line item
            instance = serializer.save()

            # Snapshot approved-qty and remaining-qty at creation time
            BudgetUtils.update_line_item_budget_snapshot(instance)
            instance.save(update_fields=[
                'total_committed_quantity_on_requisition_date',
                'remaining_quantity_on_requisition_date'
            ])
            
            # Check budget and add warning if needed
            budget_check = BudgetUtils.check_budget_for_requisition_item(instance)
            if budget_check.get('warning'):
                warnings.append({
                    'type': 'BUDGET_WARNING',
                    'message': budget_check['warning'],
                    'is_over_budget': budget_check.get('is_over_budget', False)
                })
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            logger.info(f"Line item created: {instance.id} for requisition {instance.requisition.requisition_no}")
            
            return LineItemDetailSerializer(instance).data, warnings
            
        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error creating line item: {str(e)}", exc_info=True)
            raise

    @transaction.atomic
    def update_line_item(self, line_item, payload):
        """
        Update an existing line item.
        
        Args:
            line_item: RequisitionLineItem instance
            payload: dict with update data
        
        Returns:
            tuple: (success, message, data, warnings)
        """
        try:
            warnings = []
            
            # Check if parent requisition can be edited
            if not line_item.requisition.can_edit():
                return False, f"Cannot edit items in requisition with status '{line_item.requisition.get_requisition_status_display()}'.", None, []
            
            # Store previous data for audit
            previous_data = LineItemDetailSerializer(line_item).data
            
            serializer = LineItemUpdateSerializer(line_item, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Snapshot approved-qty and remaining-qty at update time
            BudgetUtils.update_line_item_budget_snapshot(instance)
            instance.save(update_fields=[
                'total_committed_quantity_on_requisition_date',
                'remaining_quantity_on_requisition_date'
            ])

            # Check budget and add warning
            budget_check = BudgetUtils.check_budget_for_requisition_item(instance)
            if budget_check.get('warning'):
                warnings.append({
                    'type': 'BUDGET_WARNING',
                    'message': budget_check['warning'],
                    'is_over_budget': budget_check.get('is_over_budget', False)
                })
            
            # Log audit action
            changed_data = LineItemDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            logger.info(f"Line item updated: {instance.id}")
            
            return True, "Line item updated successfully.", LineItemDetailSerializer(instance).data, warnings
            
        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error updating line item: {str(e)}", exc_info=True)
            raise

    @transaction.atomic
    def delete_line_item(self, line_item):
        """
        Delete a line item.
        
        Args:
            line_item: RequisitionLineItem instance
        
        Returns:
            tuple: (success, message)
        """
        try:
            # Check if parent requisition can be edited
            if not line_item.requisition.can_edit():
                return False, f"Cannot delete items from requisition with status '{line_item.requisition.get_requisition_status_display()}'."
            
            requisition = line_item.requisition
            line_no = line_item.line_no
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=line_item
            )
            
            # Delete the line item
            line_item.delete()
            
            # Update line numbers for remaining items
            requisition.update_line_numbers()
            
            # Recalculate requisition total
            requisition.calculate_total_amount()
            
            logger.info(f"Line item deleted: line {line_no} from requisition {requisition.requisition_no}")
            
            return True, f"Line item {line_no} deleted successfully."
            
        except Exception as e:
            logger.error(f"Error deleting line item: {str(e)}", exc_info=True)
            raise

    @transaction.atomic
    def bulk_create_line_items(self, payload):
        """
        Bulk create line items.
        
        Args:
            payload: dict with requisition ID and list of items
        
        Returns:
            tuple: (success, message, data, warnings)
        """
        try:
            warnings = []
            
            serializer = LineItemBulkCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            
            requisition = serializer.validated_data['requisition']
            items_data = serializer.validated_data['items']
            
            created_items = []
            
            for item_data in items_data:
                # Validate item exists
                try:
                    item = Item.objects.get(id=item_data['requisition_item'])
                except Item.DoesNotExist:
                    warnings.append({
                        'type': 'ITEM_NOT_FOUND',
                        'message': f"Item with ID {item_data['requisition_item']} not found. Skipped."
                    })
                    continue
                
                # Validate unit exists
                try:
                    unit = UnitOfMeasure.objects.get(id=item_data['unit'])
                except UnitOfMeasure.DoesNotExist:
                    warnings.append({
                        'type': 'UNIT_NOT_FOUND',
                        'message': f"Unit with ID {item_data['unit']} not found for item {item.name}. Skipped."
                    })
                    continue
                
                # Create line item. Type defaults to GENERAL_ITEMS (no budget linkage);
                # BUDGETED_BOQ_ITEMS rows must supply project_work + boq_budgeting_line,
                # which RequisitionLineItem.clean() enforces on save. General items may
                # still optionally carry a project_work for informational tracking.
                item_type = item_data.get('requisition_item_type', 'GENERAL_ITEMS')
                is_general = item_type == 'GENERAL_ITEMS'
                line_item = RequisitionLineItem(
                    requisition=requisition,
                    requisition_item=item,
                    requisition_item_type=item_type,
                    requisition_quantity=Decimal(str(item_data['requisition_quantity'])),
                    unit=unit,
                    unit_price=Decimal(str(item_data.get('unit_price', 0))),
                    requisition_remarks=item_data.get('requisition_remarks'),
                    specification=item_data.get('specification'),
                    project_work_id=item_data.get('project_work'),
                    # General items never carry budget linkage.
                    boq_budgeting_line_id=None if is_general else item_data.get('boq_budgeting_line'),
                )
                
                # Update budget snapshot
                BudgetUtils.update_line_item_budget_snapshot(line_item)
                
                line_item.save()
                
                # Check budget warning
                budget_check = BudgetUtils.check_budget_for_requisition_item(line_item)
                if budget_check.get('warning'):
                    warnings.append({
                        'type': 'BUDGET_WARNING',
                        'item_name': item.name,
                        'message': budget_check['warning']
                    })
                
                created_items.append(line_item)
                
                # Log audit
                self.audit_logger.log_action(
                    request=self.request,
                    action='CREATE',
                    instance=line_item
                )
            
            # Recalculate requisition total
            requisition.calculate_total_amount()
            
            logger.info(f"Bulk created {len(created_items)} line items for requisition {requisition.requisition_no}")
            
            return True, f"Successfully created {len(created_items)} line items.", LineItemListSerializer(created_items, many=True).data, warnings
            
        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error bulk creating line items: {str(e)}", exc_info=True)
            raise

    @transaction.atomic
    def bulk_delete_line_items(self, payload):
        """
        Bulk delete line items.
        
        Args:
            payload: dict with requisition ID and list of line item IDs
        
        Returns:
            tuple: (success, message, deleted_count)
        """
        try:
            serializer = LineItemBulkDeleteSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            
            requisition = serializer.validated_data['requisition']
            line_item_ids = serializer.validated_data['line_item_ids']
            
            # Get line items to delete
            line_items = RequisitionLineItem.objects.filter(
                id__in=line_item_ids,
                requisition=requisition
            )
            
            deleted_count = line_items.count()
            
            if deleted_count == 0:
                return False, "No matching line items found to delete.", 0
            
            # Log audit for each item
            for line_item in line_items:
                self.audit_logger.log_action(
                    request=self.request,
                    action='DELETE',
                    instance=line_item
                )
            
            # Delete
            line_items.delete()
            
            # Update line numbers
            requisition.update_line_numbers()
            
            # Recalculate total
            requisition.calculate_total_amount()
            
            logger.info(f"Bulk deleted {deleted_count} line items from requisition {requisition.requisition_no}")
            
            return True, f"Successfully deleted {deleted_count} line items.", deleted_count
            
        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error bulk deleting line items: {str(e)}", exc_info=True)
            raise

    def get_items_for_requisition(self, project_work_id=None):
        """
        Get available items for creating line items.
        Optionally filter by project work to show budget info.
        
        Args:
            project_work_id: Optional project work ID
        
        Returns:
            list: Items with budget info
        """
        try:
            company = self._get_user_company()
            
            items = Item.objects.filter(
                company=company,
                is_active=True
            ).select_related(
                'sub_category', 'sub_category__category',
                'base_uom', 'purchase_uom'
            ).order_by('sub_category__category__category_priority', 'name')
            
            result = []
            
            for item in items:
                item_data = {
                    'id': str(item.id),
                    'sku': item.sku,
                    'name': item.name,
                    'category': item.sub_category.category.name,
                    'sub_category': item.sub_category.name,
                    'base_uom': {
                        'id': str(item.base_uom.id),
                        'name': item.base_uom.name,
                        'symbol': item.base_uom.symbol
                    },
                    'is_stock_item': item.is_stock_item,
                    'is_service': item.is_service
                }
                
                # Add budget info if project_work is specified
                if project_work_id:
                    from project_management.models import ProjectWorks
                    try:
                        project_work = ProjectWorks.objects.get(project_work_id=project_work_id)
                        budget_info = BudgetUtils.get_available_budget_quantity(project_work, item)
                        if budget_info:
                            item_data['budget_info'] = budget_info
                    except ProjectWorks.DoesNotExist:
                        pass
                
                result.append(item_data)
            
            return result
            
        except Exception as e:
            logger.error(f"Error getting items for requisition: {str(e)}", exc_info=True)
            raise

    def get_line_item_history(self, line_item_id):
        """
        Get change history for a single line item.

        Args:
            line_item_id: UUID of the line item

        Returns:
            dict: History data matching the requisition history format
        """
        try:
            line_item = RequisitionLineItem.objects.select_related(
                'requisition', 'requisition_item'
            ).get(id=line_item_id)

            history_queryset = CRUDLog.objects.for_object(line_item).order_by('-timestamp')

            item_name = line_item.requisition_item.name if line_item.requisition_item else ''

            if not history_queryset.exists():
                return {
                    'line_item_id': str(line_item_id),
                    'item_name': item_name,
                    'line_no': line_item.line_no,
                    'requisition_no': line_item.requisition.requisition_no,
                    'total_changes': 0,
                    'message': 'No history available for this line item.',
                    'history': [],
                }

            formatted_history = []

            for log_entry in history_queryset:
                entry = {
                    'id': str(log_entry.id),
                    'timestamp': log_entry.timestamp.isoformat(),
                    'action': log_entry.action,
                    'action_type': log_entry.get_action_display(),
                    'performed_by': log_entry.user_display_name,
                    'user_type': log_entry.get_user_type_display_verbose(),
                    'description': log_entry.operation or log_entry.get_action_display(),
                    'ip_address': log_entry.ip_address or 'Unknown',
                }

                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        old_value = change_data.get('old', 'N/A')
                        new_value = change_data.get('new', 'N/A')
                        changes_made.append({
                            'field': field_name,
                            'field_name': _format_field_name(field_name),
                            'old_value': str(old_value),
                            'new_value': str(new_value),
                            'display': _format_change_display(field_name, old_value, new_value),
                        })

                entry['changes_made'] = changes_made
                entry['changes_count'] = len(changes_made)

                if log_entry.action == 'CREATE':
                    entry['summary'] = f'Line item created — {item_name}'
                elif log_entry.action == 'DELETE':
                    entry['summary'] = f'Line item deleted — {item_name}'
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        entry['summary'] = (
                            f"Updated {changed_fields[0]}"
                            if len(changed_fields) == 1
                            else f"Updated {len(changed_fields)} fields"
                        )
                    else:
                        entry['summary'] = 'Updated (no changes recorded)'
                else:
                    entry['summary'] = log_entry.get_action_display()

                formatted_history.append(entry)

            return {
                'line_item_id': str(line_item_id),
                'item_name': item_name,
                'line_no': line_item.line_no,
                'requisition_no': line_item.requisition.requisition_no,
                'total_changes': history_queryset.count(),
                'history': formatted_history,
            }

        except RequisitionLineItem.DoesNotExist:
            raise ValidationError(f'Line item with ID {line_item_id} not found.')
        except Exception as e:
            logger.error(f'Error fetching line item history: {str(e)}', exc_info=True)
            raise

    def get_line_item_budget_values(self, budget_line):
        """
        Return all key budget variables for a BOQBudgetingLine for use during
        requisition line item creation (pre-creation statistics).

        Variables returned:
            budget_quantity               – BOQBudgetingLine.planned_quantity
            total_committed_quantity      – SUBMITTED + APPROVED req. quantities
            approved_quantity             – APPROVED req. quantities only
            submitted_quantity            – SUBMITTED (pending) req. quantities
            remaining_quantity_on_budget  – budget_quantity - total_committed_quantity
            planned_rate                  – BOQBudgetingLine.planned_rate
            unit                          – unit symbol
            boq_budgeting_line_id         – BOQBudgetingLine pk
        """
        try:
            from decimal import Decimal

            # Trace project_work from the BOQ structure
            boq_header = budget_line.boq_budgeting_header.boq_header_line.boq_header
            project_work = boq_header.project_work
            item = budget_line.boq_item

            budget_quantity = budget_line.planned_quantity or Decimal('0')
            breakdown = BudgetUtils.get_quantity_commitment_breakdown(project_work, item)
            total_committed = breakdown['total_committed_quantity']
            remaining_on_budget = budget_quantity - total_committed

            return {
                'budget_quantity': float(budget_quantity),
                'total_committed_quantity': float(total_committed),
                'approved_quantity': float(breakdown['approved_quantity']),
                'submitted_quantity': float(breakdown['submitted_quantity']),
                'remaining_quantity_on_budget': float(remaining_on_budget),
                'planned_rate': float(budget_line.planned_rate),
                'unit': budget_line.unit.symbol if budget_line.unit else None,
                'boq_budgeting_line_id': str(budget_line.id),
            }
        except Exception as e:
            logger.error(f'Error computing budget values for BOQ line: {str(e)}', exc_info=True)
            raise

    def get_budget_stats_for_item(self, project_work_id, item_id):
        """
        Return pre-creation budget statistics for a given project_work + item
        combination.  Intended for the front-end to display budget context
        before the user submits a new RequisitionLineItem.

        Returns:
            dict with all budget variables, or None if no budget line exists.
        """
        try:
            from project_management.models import ProjectWorks
            from inventory_management.models import Item

            project_work = ProjectWorks.objects.get(project_work_id=project_work_id)
            item = Item.objects.get(id=item_id)

            budget_line = BudgetUtils.get_budget_line_for_item(project_work, item)
            if not budget_line:
                return None

            return self.get_line_item_budget_values(budget_line)

        except (ProjectWorks.DoesNotExist, Item.DoesNotExist):
            raise ValidationError('Invalid project_work_id or item_id.')
        except Exception as e:
            logger.error(f'Error fetching budget stats for item: {str(e)}', exc_info=True)
            raise

    def get_commitment_breakdown_for_item(self, project_work_id, item_id):
        """
        Return the approved vs submitted quantity breakdown for a given
        (project_work, item) pair.  Used by the commitment-breakdown endpoint.
        """
        try:
            from project_management.models import ProjectWorks
            from inventory_management.models import Item
            from decimal import Decimal

            project_work = ProjectWorks.objects.get(project_work_id=project_work_id)
            item = Item.objects.get(id=item_id)

            budget_line = BudgetUtils.get_budget_line_for_item(project_work, item)
            breakdown = BudgetUtils.get_quantity_commitment_breakdown(project_work, item)

            result = {
                'approved_quantity': float(breakdown['approved_quantity']),
                'submitted_quantity': float(breakdown['submitted_quantity']),
                'total_committed_quantity': float(breakdown['total_committed_quantity']),
            }

            if budget_line:
                budget_quantity = budget_line.planned_quantity or Decimal('0')
                result['budget_quantity'] = float(budget_quantity)
                result['remaining_quantity_on_budget'] = float(
                    budget_quantity - breakdown['total_committed_quantity']
                )
                result['planned_rate'] = float(budget_line.planned_rate)
                result['unit'] = budget_line.unit.symbol if budget_line.unit else None
                result['boq_budgeting_line_id'] = str(budget_line.id)
            else:
                result['budget_quantity'] = None
                result['remaining_quantity_on_budget'] = None
                result['planned_rate'] = None
                result['unit'] = None
                result['boq_budgeting_line_id'] = None

            return result

        except (ProjectWorks.DoesNotExist, Item.DoesNotExist):
            raise ValidationError('Invalid project_work_id or item_id.')
        except Exception as e:
            logger.error(f'Error fetching commitment breakdown: {str(e)}', exc_info=True)
            raise

    def get_line_items_by_requisition(self, requisition_id):
        """
        Get all line items for a specific requisition with budget info.
        
        Args:
            requisition_id: UUID of the requisition
        
        Returns:
            dict: Line items data with budget summary
        """
        try:
            requisition = Requisition.objects.get(id=requisition_id)
            line_items = self._get_base_queryset(any_company=True).filter(
                requisition=requisition
            ).order_by('line_no')
            
            # Prepare budget info for each line item
            budget_info_map = {}
            for line_item in line_items:
                budget_check = BudgetUtils.check_budget_for_requisition_item(line_item)
                budget_info_map[str(line_item.id)] = budget_check.get('budget_info')
            
            serializer = LineItemListSerializer(line_items, many=True)
            
            return {
                'requisition_id': str(requisition_id),
                'requisition_no': requisition.requisition_no,
                'line_items': serializer.data,
                'total_items': line_items.count(),
                'total_amount': float(requisition.total_amount)
            }
            
        except Requisition.DoesNotExist:
            raise ValidationError(f"Requisition with ID {requisition_id} not found.")
        except Exception as e:
            logger.error(f"Error getting line items by requisition: {str(e)}", exc_info=True)
            raise