from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError
from django.db.models import Q
from django.utils import timezone
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from snapshot.models import EmployeeModelSnapshot
from audit.utils import _format_field_name, _format_change_display
from requisition_management.models import Requisition, RequisitionLineItem
from requisition_management.serializers.requisition_serializers import (
    RequisitionDetailSerializer,
    RequisitionCreateSerializer,
    RequisitionUpdateSerializer
)
from requisition_management.filters import RequisitionFilter
from project_management.budgeting_and_estimation.utils.utils import BudgetUtils
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from authentication.user_handler import UserHandler
from sync_consumer.utils import HRMServiceClient
from snapshot.models import CompanyModelSnapShot
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from project_management.models import Project,ProjectWorks
from snapshot.serializers import EmployeeModelSnapshotListSerializer,LocationModelSnapshot
from django.utils.timezone import localtime,now
from inventory_management.warehouse_management.models import Warehouse
from cost_center.models import CostCenter
from inventory_management.models import UnitOfMeasure

NOTIFICATION_LINK_DICT = {
    'Requisition': 'requisition-management/requisition-details/{id}?company_id={company_id}'
}

import logging

logger = logging.getLogger(__name__)

class RequisitionUtils:
    """Utils for Requisition operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(self.request)
        self.user_companies=self.user_access_service_utils.get_user_company()[1]
        self.user_locations = self.user_access_service_utils.get_user_location()[1]
        self.user_handler=UserHandler(request=self.request)

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_informations(self):
        """
        MetadataBuilder contract: ``?static=true`` for choices and companies, and
        ``?<key>=true`` for one paginated block (``<key>_page`` / ``<key>_search``):
        ``unit``, ``projects``, ``employees``, ``company_warehouse``, ``warehouse``
        (the project's stores when ``project_code`` has any, else the company's),
        ``cost_center`` and ``project_works`` (both need ``project_code``).
        ``requisition_lines`` is one requisition's lines, returned whole.
        """
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        if builder.wants('static'):
            builder.add_choices('requisition_status', Requisition.REQUISITION_STATUS)
            builder.add_choices('requisition_priority', Requisition.PRIORITY_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('unit'):
            builder.add_list('unit',
                             UnitOfMeasure.objects.filter(company__id=builder.require_company()).order_by('name'),
                             ['id', 'name', 'symbol'], ['name', 'symbol'])
        if builder.wants('projects'):
            builder.add_page('projects',
                             Project.objects.filter(project_type__company__id=builder.require_company(),
                                                    project_location__in=self.user_locations).order_by('-created_at'),
                             lambda objs: [{'project_id': p.pk, 'project_code': p.project_code,
                                            'project_name': p.project_name} for p in objs],
                             ['project_code', 'project_name'])
        if builder.wants('employees'):
            builder.add_page('employees', self._employee_queryset(builder.require_company()),
                             lambda objs: EmployeeModelSnapshotListSerializer(objs, many=True).data,
                             ['employee_id', 'employee_full_name'])
        if builder.wants('company_warehouse'):
            builder.add_list('company_warehouse', self._company_warehouses(builder.require_company()),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('warehouse'):
            # To Store: the project's warehouses, falling back to the company list
            # when the project has none (or no project is chosen yet).
            warehouses = self._company_warehouses(builder.require_company())
            project_code = builder.param('project_code')
            if project_code:
                project_warehouses = warehouses.filter(project__project_code=project_code)
                if project_warehouses.exists():
                    warehouses = project_warehouses
            builder.add_list('warehouse', warehouses, ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('cost_center'):
            company_id = builder.require_company()
            builder.add_list('cost_center',
                             CostCenter.objects.filter(company__id=company_id,
                                                       cost_center_project__project_code=builder.require_project(),
                                                       cost_center_project__project_location__in=self.user_locations)
                             .order_by('cost_center_name'),
                             ['id', 'cost_center_name'], ['cost_center_name'])
        if builder.wants('project_works'):
            builder.require_company()
            builder.add_list('project_works',
                             ProjectWorks.objects.filter(project__project_code=builder.require_project(),
                                                         project__project_location__in=self.user_locations)
                             .order_by('project_work_name'),
                             ['project_work_id', 'project_work_name'], ['project_work_id', 'project_work_name'])
        requisition_id = builder.param('requisition_id')
        if builder.wants('requisition_lines') and requisition_id:
            builder.add_value('requisition_lines', self._get_requisition_line_items_list(requisition_id))
        return builder.build()

    def _company_warehouses(self, company_id):
        return Warehouse.objects.filter(project__project_type__company__id=company_id,
                                        project__project_location__in=self.user_locations).order_by('name')

    def _get_requisition_line_items_list(self,requisition_id):
        try:
            data = []
            lines = RequisitionLineItem.objects.select_related('requisition_item').filter(requisition__id=requisition_id,
                                                                                          requisition__project__project_location__in=self.user_locations).order_by('-created_at')
            for item in lines:
                data.append({
                    'pk':item.pk,
                    'item_name':item.requisition_item.name,
                    'item_unit_symbol':item.unit.symbol,
                    'requisition_quantity':item.requisition_quantity,
                    'unit_price':item.unit_price,
                    'total':item.line_total
                })
            return data
        except Exception:
            raise

    def fetch_user_location_ids(self):
        return [loc.reference_id for loc in self.user_locations]

    def _employee_queryset(self, company_id):
        company = CompanyModelSnapShot.objects.get(id=company_id)
        return EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id,
                                                    employee_status='Active',
                                                    working_location_id__in=self.fetch_user_location_ids()).order_by('-employee_id')

    def _get_user_company(self):
        """The company picked on the page, else the user's own"""
        try:
            return self.user_access_service_utils.get_scoped_company()
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def _get_user_locations(self):
        try:
            locations = self.user_access_service_utils.get_user_location()[1]
            if not locations:
                raise ValidationError("User locations not found.")
            return locations
        except LocationModelSnapshot.DoesNotExist:
            raise ValidationError("Active locations not found for user.")
        except Exception:
            raise

    def _get_employee_snapshot(self):
        """Get the current user's employee snapshot"""
        try:
            user_data = self.user_handler.prepare_user_data(user=self.request.user)
            employee = EmployeeModelSnapshot.objects.get(employee_id=user_data['user_id'])
            if not employee:
                raise ValidationError("Employee snapshot not found for user.")
            return employee
        except Exception:
            raise

    def _get_base_queryset(self, any_company=False):
        """
        Requisitions of the company picked on the page; ``any_company`` covers all the user's
        companies, for a lookup by id that names no company.
        """
        companies = self.user_access_service_utils.get_user_company()[1] if any_company else [self._get_user_company()]
        locations = self._get_user_locations()
        return Requisition.objects.filter(
            project__project_type__company__in=companies,
            project__project_location__in=locations
        ).select_related(
            'project', 'cost_center',
            'from_store', 'to_store',
            'requested_by', 'created_by',
            'last_updated_by', 'submitted_by'
        ).prefetch_related('line_items')

    def fetch_requisitions(self, params=None):
        """
        Fetch requisitions with optional filters.
        Returns paginated results.
        
        Args:
            params: dict of filter parameters
        
        Returns:
            tuple: (queryset, paginator) for view to handle pagination
        """
        try:
            queryset = self._get_base_queryset()
            
            # Apply filters
            if params:
                filter_handler = RequisitionFilter(queryset, params)
                queryset = filter_handler.apply_filters()

                # When fuzzy search was applied the queryset carries a
                # _relevance annotation; order by it so the best-matching
                # records appear first, with recency as the tiebreaker.
                if filter_handler.fuzzy_search_applied:
                    queryset = queryset.order_by('-_relevance', '-created_at')
                else:
                    queryset = queryset.order_by('-created_at', '-requisition_no')
            else:
                queryset = queryset.order_by('-created_at', '-requisition_no')
            return queryset
            
        except Exception as e:
            logger.error(f"Error fetching requisitions: {str(e)}", exc_info=True)
            raise

    def get_requisition_detail(self, requisition_id):
        """
        Get detailed information about a requisition.
        
        Args:
            requisition_id: UUID of the requisition
        
        Returns:
            dict: Serialized requisition data with budget info
        """
        try:
            requisition = self._get_base_queryset(any_company=True).get(id=requisition_id)
            
            serializer = RequisitionDetailSerializer(requisition,context={'request':self.request})
            data = serializer.data
            
            # Add budget summary
            budget_summary = BudgetUtils.get_budget_summary_for_requisition(requisition)
            data['budget_summary'] = budget_summary
            
            return data
            
        except Requisition.DoesNotExist:
            raise ValidationError(f"Requisition with ID {requisition_id} not found.")
        except Exception as e:
            logger.error(f"Error getting requisition detail: {str(e)}", exc_info=True)
            raise

    def get_requisition_by_no(self, requisition_no):
        """
        Get requisition by requisition number.
        
        Args:
            requisition_no: Requisition number string
        
        Returns:
            dict: Serialized requisition data
        """
        try:
            requisition = self._get_base_queryset(any_company=True).get(requisition_no=requisition_no)
            serializer = RequisitionDetailSerializer(requisition,context={'request':self.request})
            return serializer.data
            
        except Requisition.DoesNotExist:
            raise ValidationError(f"Requisition with number {requisition_no} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_requisition(self, payload):
        """
        Create a new requisition in DRAFT status.

        Args:
            payload: dict with requisition data

        Returns:
            dict: Created requisition data
        """
        try:
            # Get employee snapshot for created_by
            employee = self._get_employee_snapshot()

            # Resolve requested_by — strip it from the payload before serializer
            # validation so the serializer does not try to treat it as a FK field.
            payload_copy = dict(payload)
            requested_by_id = payload_copy.pop('requested_by', None)

            requested_by = employee  # default: the creator is also the requester
            if requested_by_id:
                try:
                    requested_by = EmployeeModelSnapshot.objects.get(
                        employee_id=str(requested_by_id)
                    )
                except EmployeeModelSnapshot.DoesNotExist:
                    pass  # fall back to created_by

            serializer = RequisitionCreateSerializer(data=payload_copy)
            serializer.is_valid(raise_exception=True)

            # Create requisition with auto fields
            instance = serializer.save(
                created_by=employee,
                requested_by=requested_by,
                requisition_status='DRAFT'
            )
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            logger.info(f"Requisition created: {instance.requisition_no}")
            
            return RequisitionDetailSerializer(instance,context={'request':self.request}).data
            
        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error creating requisition: {str(e)}", exc_info=True)
            raise

    @transaction.atomic
    def update_requisition(self, requisition, payload):
        """
        Update an existing requisition.
        
        Args:
            requisition: Requisition instance
            payload: dict with update data
        
        Returns:
            tuple: (success, message, data)
        """
        try:
            # Check if requisition can be edited
            if not requisition.can_edit():
                return False, f"Requisition with status '{requisition.get_requisition_status_display()}' cannot be edited.", None
            
            # Store previous data for audit
            previous_data = RequisitionDetailSerializer(requisition,context={'request':self.request}).data
            
            # Get employee for last_updated_by
            employee = self._get_employee_snapshot()
            
            serializer = RequisitionUpdateSerializer(requisition, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save(last_updated_by=employee)
            
            # Log audit action
            changed_data = RequisitionDetailSerializer(instance,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            logger.info(f"Requisition updated: {instance.requisition_no}")
            
            return True, "Requisition updated successfully.", RequisitionDetailSerializer(instance,context={'request':self.request}).data
            
        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error updating requisition: {str(e)}", exc_info=True)
            raise

    @transaction.atomic
    def delete_requisition(self, requisition):
        """
        Delete a requisition.
        
        Args:
            requisition: Requisition instance
        
        Returns:
            tuple: (success, message)
        """
        try:
            # Check if requisition can be deleted
            if not requisition.can_delete():
                return False, f"Requisition with status '{requisition.get_requisition_status_display()}' cannot be deleted."
            
            requisition_no = requisition.requisition_no
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=requisition
            )
            
            # Delete (cascade will delete line items)
            requisition.delete()
            
            logger.info(f"Requisition deleted: {requisition_no}")
            
            return True, f"Requisition {requisition_no} deleted successfully."
            
        except Exception as e:
            logger.error(f"Error deleting requisition: {str(e)}", exc_info=True)
            raise

    @transaction.atomic
    def submit_requisition(self, requisition):
        """
        Submit a requisition (DRAFT -> SUBMITTED).
        
        Args:
            requisition: Requisition instance
        
        Returns:
            tuple: (success, message, data, warnings)
        """
        try:
            warnings = []
            
            # Validate current status
            if requisition.requisition_status != 'DRAFT':
                return False, f"Only DRAFT requisitions can be submitted. Current status: {requisition.get_requisition_status_display()}", None, []
            
            # Check if has line items
            if not requisition.line_items.exists():
                return False, "Cannot submit requisition without line items.", None, []

            # Drafts created before cost center became mandatory must pick one first.
            if not requisition.cost_center_id:
                return False, "Cannot submit requisition without a cost center. Edit the requisition and select one.", None, []

            # Get budget warnings
            budget_summary = BudgetUtils.get_budget_summary_for_requisition(requisition)
            
            if budget_summary['has_budget_warnings']:
                if budget_summary['over_budget_items_count'] > 0:
                    warnings.append({
                        'type': 'OVER_BUDGET',
                        'message': f"{budget_summary['over_budget_items_count']} item(s) exceed available budget.",
                        'items': budget_summary['over_budget_items']
                    })
                
                if budget_summary['items_without_budget'] > 0:
                    warnings.append({
                        'type': 'NO_BUDGET',
                        'message': f"{budget_summary['items_without_budget']} item(s) have no budget defined.",
                        'items': budget_summary['items_without_budget_list']
                    })
            
            # Get employee for submitted_by
            employee = self._get_employee_snapshot()
            
            # Store previous data for audit
            previous_data = RequisitionDetailSerializer(requisition,context={'request':self.request}).data
            
            # Update status
            requisition.requisition_status = 'SUBMITTED'
            requisition.submitted_by = employee
            requisition.submitted_at = timezone.now()
            requisition.last_updated_by = employee
            # Clear stale rejection metadata — the full record is retained in the
            # audit log and the archived signatory round.
            requisition.rejected_by = None
            requisition.rejected_at = None
            requisition.rejection_reason = None
            requisition.save()

            # A new approval round starts from the quantities being submitted now; earlier
            # signatory adjustments stay in RequisitionLineQuantityAdjustment.
            requisition.line_items.filter(requested_quantity__isnull=False).update(requested_quantity=None)

            # Refresh snapshots at the authoritative commitment moment so approvers
            # see figures that account for all concurrent commitments, not draft-time values.
            for line in requisition.line_items.select_related(
                'requisition_item', 'project_work', 'boq_budgeting_line', 'requisition__project'
            ).all():
                BudgetUtils.update_line_item_budget_snapshot(line)
                line.save(update_fields=[
                    'total_committed_quantity_on_requisition_date',
                    'remaining_quantity_on_requisition_date',
                ])

            # Trigger signatory approval workflow
            company = requisition.project.project_type.company
            content_type = ContentType.objects.get_for_model(requisition)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f"Approval Required for {model_name}."
            description = f"{model_name} requires approval."

            has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
                task_content_type=content_type,
                task_object_id=str(requisition.pk)
            ).exists()

            if has_previous_approvals:
                # Resubmission after rejection — archive current round, start a fresh one
                ERPSignatoryApproval.reset_all_approvals(requisition)
                ERPSignatoryApproval.notify_current_layer(requisition, title, description, model_name)
            else:
                # First submission — sequence 1 submitter (auto-approved) + engine layers
                engine = ERPSignatoryEngine.objects.get(
                    company=company,
                    task_content_type=content_type,
                    is_active=True, location__isnull=True,
                )
                context = self.erp_signatory_approval_utils._prepare_context(engine, requisition,content_type)
                context['project'] = requisition.project
                context['submitter'] = employee
                ERPSignatoryApproval.create_approvals_for_task(
                    requisition, engine, context, auto_approve_by_submitter=True
                )

            # Log audit action
            changed_data = RequisitionDetailSerializer(requisition,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=requisition,
                changes=changes,
                operation='Requisition Submitted'
            )

            logger.info(f"Requisition submitted: {requisition.requisition_no}")

            returned_data = RequisitionDetailSerializer(requisition,context={'request':self.request}).data
            returned_data['approval_status'] = ERPSignatoryApproval.get_task_status(requisition)

            return True, "Requisition submitted successfully.", returned_data, warnings
            
        except Exception as e:
            logger.error(f"Error submitting requisition: {str(e)}", exc_info=True)
            raise

    @transaction.atomic
    def reopen_requisition(self, requisition):
        """
        Reopen a REJECTED requisition for revision (REJECTED -> DRAFT).

        This is the only allowed transition out of REJECTED. It is a deliberate,
        audited action: the rejected record is never mutated in place. Header
        rejection fields are kept so the reviser can see the last rejection reason
        while editing; they are cleared on the next submit.

        Returns:
            tuple: (success, message, data)
        """
        try:
            if not requisition.can_reopen():
                return (
                    False,
                    f"Only REJECTED requisitions can be reopened. "
                    f"Current status: {requisition.get_requisition_status_display()}.",
                    None,
                )

            employee = self._get_employee_snapshot()
            previous_status = requisition.requisition_status
            requisition.requisition_status = 'DRAFT'
            requisition.last_updated_by = employee
            requisition.save(update_fields=['requisition_status', 'last_updated_by', 'last_updated_at'])

            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=requisition,
                changes={'requisition_status': {'old': previous_status, 'new': 'DRAFT'}},
                operation='Requisition Reopened for Revision',
            )

            logger.info(f"Requisition reopened for revision: {requisition.requisition_no}")

            return (
                True,
                "Requisition reopened for revision.",
                RequisitionDetailSerializer(requisition, context={'request': self.request}).data,
            )

        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error reopening requisition: {str(e)}", exc_info=True)
            raise

    def get_requisition_history(self, requisition_id):
        """
        Get change history for a requisition.
        
        Args:
            requisition_id: UUID of the requisition
        
        Returns:
            dict: History data
        """
        try:
            requisition = Requisition.objects.get(id=requisition_id)
            
            history_queryset = CRUDLog.objects.for_object(requisition).order_by('-timestamp')
            
            if not history_queryset.exists():
                return {
                    "requisition_no": requisition.requisition_no,
                    "project_name": requisition.project.project_name if requisition.project else "",
                    "total_changes": 0,
                    "message": "No history available for this requisition",
                    "history": []
                }
            
            # Format history
            formatted_history = []
            
            for log_entry in history_queryset:
                entry = {
                    "id": str(log_entry.id),
                    "timestamp": log_entry.timestamp.isoformat(),
                    "action": log_entry.action,
                    "action_type": log_entry.get_action_display(),
                    "performed_by": log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                
                # Process changes
                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        old_value = change_data.get('old', 'N/A')
                        new_value = change_data.get('new', 'N/A')
                        
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "Requisition created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Requisition deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            response_data = {
                "requisition_no": requisition.requisition_no,
                "requisition_status": requisition.requisition_status,
                "project_name": requisition.project.project_name if requisition.project else "",
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            if creation_log:
                response_data["created_at"] = creation_log.timestamp.isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            if last_modification:
                response_data["last_modified_at"] = last_modification.timestamp.isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            return response_data
            
        except Requisition.DoesNotExist:
            raise ValidationError(f"Requisition with ID {requisition_id} not found.")
        except DatabaseError as e:
            logger.error(f"Database error fetching requisition history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching requisition history: {str(e)}", exc_info=True)
            raise

    def get_fetch_statistics(self, queryset):
        """
        Compute statistics for a filtered requisition queryset.
        Called before pagination so stats cover all matched records.
        """
        from django.db.models import BooleanField, Case, Count, Sum, Value, When
        from django.utils import timezone

        today = timezone.now().date()
        overdue_statuses = ['SUBMITTED', 'APPROVED']

        # Build a clean, annotation-free queryset scoped to the same records.
        # The incoming queryset may carry select_related, prefetch_related, and
        # fuzzy-search annotations (_req_no_sim, _relevance, etc.) that bleed
        # into GROUP BY clauses and cause Django to treat `total_amount` as an
        # aggregate when running values().annotate() or aggregate() on it.
        # Filtering by PK via a subquery preserves the same record set without
        # any of that extra queryset state.
        requisition_ids = queryset.values('pk')
        clean_qs = Requisition.objects.filter(pk__in=requisition_ids)

        # Every figure below is a requisition count or a line-total sum within a
        # few dimensions, so two GROUP BY queries answer all of them: counts over
        # requisitions alone, and line totals over line items, grouped the same way.
        # This used to be five queries, each LEFT JOINing every line item and
        # undoing the fan-out with COUNT(DISTINCT). Amounts are summed from
        # line_total, the same source as Requisition.calculate_total_amount.
        count_rows = (
            clean_qs
            .annotate(overdue=Case(
                When(requisition_status__in=overdue_statuses, required_by_date__lt=today, then=Value(True)),
                default=Value(False), output_field=BooleanField(),
            ))
            .order_by()
            .values('project__project_code', 'project__project_name', 'requisition_status',
                    'priority', 'raised_for_purchase_order', 'overdue')
            .annotate(count=Count('id'))
        )
        amount_rows = (
            RequisitionLineItem._base_manager
            .filter(requisition__in=requisition_ids)
            .annotate(overdue=Case(
                When(requisition__requisition_status__in=overdue_statuses,
                     requisition__required_by_date__lt=today, then=Value(True)),
                default=Value(False), output_field=BooleanField(),
            ))
            .order_by()
            .values('requisition__project__project_code', 'requisition__project__project_name',
                    'requisition__requisition_status', 'requisition__priority',
                    'requisition__raised_for_purchase_order', 'overdue')
            .annotate(amount=Sum('line_total'))
        )

        # Each bucket holds {'count', 'amount'}; amount stays None while no line
        # total has been added, as SQL SUM over no rows does.
        buckets = {}

        def add(bucket, key, count=0, amount=None):
            entry = buckets.setdefault(bucket, {}).setdefault(key, {'count': 0, 'amount': None})
            entry['count'] += count
            if amount is not None:
                entry['amount'] = amount if entry['amount'] is None else entry['amount'] + amount

        def fold(project_code, project_name, status_key, priority, raised, overdue, count=0, amount=None):
            add('totals', 'all', count, amount)
            add('totals', 'raised_for_po' if raised else 'not_raised_for_po', count, amount)
            add('status', status_key, count, amount)
            add('priority', priority, count, amount)
            add('project', (project_code, project_name), count, amount)
            if overdue:
                add('totals', 'overdue', count, amount)
                add('overdue_project', (project_code, project_name), count, amount)

        for row in count_rows:
            fold(row['project__project_code'], row['project__project_name'], row['requisition_status'],
                 row['priority'], row['raised_for_purchase_order'], row['overdue'], count=row['count'])
        for row in amount_rows:
            fold(row['requisition__project__project_code'], row['requisition__project__project_name'],
                 row['requisition__requisition_status'], row['requisition__priority'],
                 row['requisition__raised_for_purchase_order'], row['overdue'], amount=row['amount'])

        empty = {'count': 0, 'amount': None}

        def figure(bucket, key):
            entry = buckets.get(bucket, {}).get(key, empty)
            return {'count': entry['count'], 'total_amount': float(entry['amount'] or 0)}

        def projects(bucket, sort_key):
            return [
                {
                    'project_code': project_code,
                    'project_name': project_name,
                    'count': entry['count'],
                    'total_amount': float(entry['amount'] or 0),
                }
                for (project_code, project_name), entry in sorted(
                    buckets.get(bucket, {}).items(), key=sort_key,
                )
            ]

        status_breakdown = {
            key: {'label': label, **figure('status', key)}
            for key, label in Requisition.REQUISITION_STATUS
        }
        priority_breakdown = {
            key: {'label': label, **figure('priority', key)}
            for key, label in Requisition.PRIORITY_CHOICES
        }

        # Project breakdown — amount descending, with no-line projects first as
        # Postgres sorts NULL amounts in a descending ORDER BY.
        project_breakdown = projects('project', lambda item: (
            item[1]['amount'] is not None, -(item[1]['amount'] or 0), str(item[0]),
        ))
        overdue_project_breakdown = projects('overdue_project', lambda item: (
            -item[1]['count'], str(item[0]),
        ))

        totals = figure('totals', 'all')
        overdue = figure('totals', 'overdue')
        return {
            'total_count': totals['count'],
            'total_amount': totals['total_amount'],
            'status_breakdown': status_breakdown,
            'priority_breakdown': priority_breakdown,
            'po_stats': {
                'raised_for_po': figure('totals', 'raised_for_po'),
                'not_raised_for_po': figure('totals', 'not_raised_for_po'),
            },
            'project_breakdown': project_breakdown,
            'overdue_stats': {
                'count': overdue['count'],
                'total_amount': overdue['total_amount'],
                'project_breakdown': overdue_project_breakdown,
            }
        }

    def get_requisitions_summary(self, project_code=None):
        """
        Get summary statistics for requisitions.
        
        Args:
            project_code: Optional project code to filter
        
        Returns:
            dict: Summary statistics
        """
        try:
            queryset = self._get_base_queryset()
            
            if project_code:
                queryset = queryset.filter(project__project_code=project_code)
            
            # Status breakdown
            status_breakdown = {}
            for status, _ in Requisition.REQUISITION_STATUS:
                count = queryset.filter(requisition_status=status).count()
                status_breakdown[status] = count
            
            # Priority breakdown
            priority_breakdown = {}
            for priority, _ in Requisition.PRIORITY_CHOICES:
                count = queryset.filter(priority=priority).count()
                priority_breakdown[priority] = count
            
            # Calculate totals
            from django.db.models import Sum, Count
            
            totals = queryset.aggregate(
                total_count=Count('id'),
                total_amount=Sum('total_amount')
            )
            
            return {
                'total_requisitions': totals['total_count'] or 0,
                'total_amount': float(totals['total_amount'] or 0),
                'status_breakdown': status_breakdown,
                'priority_breakdown': priority_breakdown,
                'project_code': project_code
            }

        except Exception as e:
            logger.error(f"Error getting requisitions summary: {str(e)}", exc_info=True)
            raise

    @staticmethod
    def get_main_status(task_object_id):
        requisition = Requisition.objects.get(pk=task_object_id)
        return requisition.requisition_status.lower()
    
    @staticmethod
    def fetch_project_managers(task_object_id):
        requisition = Requisition.objects.select_related(
            'submitted_by', 'project__project_type__company'
        ).get(pk=task_object_id)
        project_manager_list = [requisition.project.manager] if requisition.project.manager else []
        return project_manager_list

    @staticmethod
    def _log_status_event(requisition, action, operation, actor, changes=None):
        """Write a CRUDLog entry from a request-less context (signatory engine callbacks).

        `actor` is the EmployeeModelSnapshot who performed the action (approver/rejector).
        Failures are swallowed so they never break the main status transition.
        """
        try:
            from audit.models import CRUDLog
            from audit.utils import UserTypeHandler
            user_data = UserTypeHandler.prepare_user_data(actor)
            # user_content_type is NOT NULL — fall back to the employee snapshot type
            # when the actor is unknown so we never break the surrounding transaction.
            user_content_type = user_data['user_content_type'] or ContentType.objects.get_for_model(EmployeeModelSnapshot)
            # Run inside a savepoint so an audit-write failure rolls back only itself,
            # leaving the caller's atomic status transition intact.
            with transaction.atomic():
                CRUDLog.objects.create(
                    user_type=user_data['user_type'] or 'HRM_USER',
                    user_content_type=user_content_type,
                    user_id=user_data['user_id'] or '',
                    user_display_name=user_data['user_display_name'],
                    content_type=ContentType.objects.get_for_model(requisition),
                    object_id=str(requisition.pk),
                    object_display_name=str(requisition),
                    action=action,
                    operation=operation,
                    changes=changes,
                )
        except Exception as e:
            logger.error(f"Failed to write requisition status audit log: {str(e)}", exc_info=True)

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        """Set status to APPROVED, persist approver/date, audit, and notify the submitter."""
        requisition = Requisition.objects.select_related(
            'submitted_by', 'project__project_type__company'
        ).get(pk=task_object_id)
        final_approver = ERPSignatoryApproval.get_final_approver(requisition)
        approver_employee = final_approver.action_by if final_approver else None
        previous_status = requisition.requisition_status
        requisition.requisition_status = 'APPROVED'
        requisition.requisition_approved_by = approver_employee
        requisition.requisition_approval_date = localtime(now())
        # Clear any stale rejection metadata carried over from a prior round.
        requisition.rejected_by = None
        requisition.rejected_at = None
        requisition.rejection_reason = None
        requisition.save(update_fields=[
            'requisition_status',
            'requisition_approved_by',
            'requisition_approval_date',
            'rejected_by',
            'rejected_at',
            'rejection_reason',
        ])

        RequisitionUtils._log_status_event(
            requisition,
            action='APPROVE',
            operation='Requisition Approved',
            actor=approver_employee,
            changes={'requisition_status': {'old': previous_status, 'new': 'APPROVED'}},
        )

        RequisitionUtils._notify_submitter(
            requisition,
            title=f"Requisition {requisition.requisition_no} Approved",
            description=f"Requisition {requisition.requisition_no} has been approved.",
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        """Set status to REJECTED (read-only), capture who/when/why, audit, and notify the submitter."""
        requisition = Requisition.objects.select_related(
            'submitted_by', 'project__project_type__company'
        ).get(pk=task_object_id)

        # Source the rejecting signatory (actor + reason) from the current round.
        content_type = ContentType.objects.get_for_model(requisition)
        rejecting_approval = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(requisition.pk),
            status='Rejected',
        ).select_related('action_by').order_by('-action_at').first()

        rejector = rejecting_approval.action_by if rejecting_approval else None
        reason = rejecting_approval.comments if rejecting_approval else ''
        rejected_at = (
            rejecting_approval.action_at
            if (rejecting_approval and rejecting_approval.action_at)
            else timezone.now()
        )

        previous_status = requisition.requisition_status
        requisition.requisition_status = 'REJECTED'
        requisition.rejected_by = rejector
        requisition.rejected_at = rejected_at
        requisition.rejection_reason = reason
        requisition.save(update_fields=[
            'requisition_status', 'rejected_by', 'rejected_at', 'rejection_reason'
        ])

        # Refresh budget snapshots on all line items so the requisition table
        # reflects current committed/remaining values after rejection.
        for line in requisition.line_items.select_related(
            'requisition_item', 'project_work', 'boq_budgeting_line', 'requisition__project'
        ).all():
            BudgetUtils.update_line_item_budget_snapshot(line)
            line.save(update_fields=[
                'total_committed_quantity_on_requisition_date',
                'remaining_quantity_on_requisition_date'
            ])

        RequisitionUtils._log_status_event(
            requisition,
            action='REJECT',
            operation='Requisition Rejected',
            actor=rejector,
            changes={
                'requisition_status': {'old': previous_status, 'new': 'REJECTED'},
                'rejection_reason': {'old': None, 'new': reason},
            },
        )

        RequisitionUtils._notify_submitter(
            requisition,
            title=f"Requisition {requisition.requisition_no} Rejected",
            description=f"Requisition {requisition.requisition_no} has been rejected. Reopen, modify and resubmit if required.",
        )

    def refresh_budget_snapshots(self, requisition):
        """
        Manually refresh budget snapshot fields on all line items.
        Only allowed while the requisition is in DRAFT state.

        Returns:
            tuple: (success, message)
        """
        if requisition.requisition_status != 'DRAFT':
            return False, 'Budget snapshots can only be refreshed while the requisition is in DRAFT state.'
        for line in requisition.line_items.select_related(
            'requisition_item', 'project_work', 'boq_budgeting_line', 'requisition__project'
        ).all():
            BudgetUtils.update_line_item_budget_snapshot(line)
            line.save(update_fields=[
                'total_committed_quantity_on_requisition_date',
                'remaining_quantity_on_requisition_date',
            ])
        return True, 'Budget snapshots refreshed successfully.'

    @staticmethod
    @transaction.atomic
    def _notify_submitter(requisition: Requisition, title: str, description: str):
        notified_by = requisition.submitted_by or requisition.created_by
        if not notified_by:
            return

        content_type = ContentType.objects.get_for_model(requisition)
        model_name = content_type.model_class()._meta.verbose_name.title()
        path_template = NOTIFICATION_LINK_DICT.get(model_name)
        if not path_template:
            raise ValidationError("Notification link not configured for Requisition")

        company_id = CompanyModelSnapShot.objects.get(
            reference_id=notified_by.company_reference_id
        ).id
        link = path_template.format(id=requisition.pk, company_id=company_id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })
    
    def fetch_requisitions_by_params(self, params):
        """
        Fetch requisitions matching cross-model query parameters.

        All supplied params are ANDed. Every filter is optional.

        Params:
            item_id                  – inventory Item UUID
            project_code             – project code
            project_work_id          – ProjectWorks.project_work_id
            boq_header_line_item_id  – BOQHeaderLineItem UUID
            budgeting_line_item_id   – BOQBudgetingLine UUID
            status                   – comma-separated DRAFT/SUBMITTED/APPROVED/REJECTED/RECIEVED
            priority                 – comma-separated LOW/MEDIUM/HIGH/URGENT
            date_from / date_to      – created_at range (YYYY-MM-DD)
            order_status             – line item order status (comma-separated)
            receive_status           – line item receive status (comma-separated)
            issue_status             – line item store-issue status (comma-separated)
            transfer_status          – line item store-transfer status (comma-separated)

        Returns:
            Queryset of distinct Requisitions ordered by -created_at.
        """
        try:
            queryset = self._get_base_queryset()

            # ── Requisition-level filters ──────────────────────────────────
            if params.get('project_code'):
                queryset = queryset.filter(project__project_code=params['project_code'])

            if params.get('status'):
                statuses = [s.strip().upper() for s in params['status'].split(',')]
                queryset = queryset.filter(requisition_status__in=statuses)

            if params.get('priority'):
                priorities = [p.strip().upper() for p in params['priority'].split(',')]
                queryset = queryset.filter(priority__in=priorities)

            if params.get('date_from'):
                try:
                    from datetime import datetime, time as dt_time
                    from django.utils.timezone import make_aware
                    date_from = datetime.strptime(params['date_from'], '%Y-%m-%d').date()
                    queryset = queryset.filter(
                        created_at__gte=make_aware(datetime.combine(date_from, dt_time.min))
                    )
                except ValueError:
                    logger.warning(f"Invalid date_from: {params['date_from']}")

            if params.get('date_to'):
                try:
                    from datetime import datetime, time as dt_time
                    from django.utils.timezone import make_aware
                    date_to = datetime.strptime(params['date_to'], '%Y-%m-%d').date()
                    queryset = queryset.filter(
                        created_at__lte=make_aware(datetime.combine(date_to, dt_time.max))
                    )
                except ValueError:
                    logger.warning(f"Invalid date_to: {params['date_to']}")

            # ── Line-item-level filters ────────────────────────────────────

            if params.get('item_id'):
                queryset = queryset.filter(
                    line_items__requisition_item__id=params['item_id']
                )

            if params.get('project_work_id'):
                queryset = queryset.filter(
                    line_items__project_work__project_work_id=params['project_work_id']
                )

            # Traversal: line_items → project_work → boq_headers → boq_header_lineitems
            if params.get('boq_header_line_item_id'):
                queryset = queryset.filter(
                    line_items__project_work__boq_headers__boq_header_lineitems__id=(
                        params['boq_header_line_item_id']
                    )
                )

            # Resolve BOQBudgetingLine → item + BOQ header line → filter both
            if params.get('budgeting_line_item_id'):
                from project_management.budgeting_and_estimation.models import BOQBudgetingLine
                try:
                    budget_line = BOQBudgetingLine.objects.select_related(
                        'boq_item',
                        'boq_budgeting_header__boq_header_line',
                    ).get(id=params['budgeting_line_item_id'])
                except BOQBudgetingLine.DoesNotExist:
                    raise ValidationError(
                        f"BOQ budgeting line item with ID "
                        f"'{params['budgeting_line_item_id']}' not found."
                    )
                item_filter = Q(line_items__requisition_item=budget_line.boq_item)
                boq_header_line = budget_line.boq_budgeting_header.boq_header_line
                if boq_header_line:
                    item_filter &= Q(
                        line_items__project_work__boq_headers__boq_header_lineitems=boq_header_line
                    )
                queryset = queryset.filter(item_filter)

            if params.get('order_status'):
                order_statuses = [s.strip().upper() for s in params['order_status'].split(',')]
                queryset = queryset.filter(line_items__order_status__in=order_statuses)

            if params.get('receive_status'):
                receive_statuses = [s.strip().upper() for s in params['receive_status'].split(',')]
                queryset = queryset.filter(line_items__receive_status__in=receive_statuses)

            if params.get('issue_status'):
                issue_statuses = [s.strip().upper() for s in params['issue_status'].split(',')]
                queryset = queryset.filter(line_items__issue_status__in=issue_statuses)

            if params.get('transfer_status'):
                transfer_statuses = [s.strip().upper() for s in params['transfer_status'].split(',')]
                queryset = queryset.filter(line_items__transfer_status__in=transfer_statuses)

            return queryset.distinct().order_by('-created_at', '-requisition_no')

        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error fetching requisitions by params: {str(e)}", exc_info=True)
            raise

    def get_line_items_for_params(self, requisitions_qs, params):
        """
        Return line items belonging to the given requisitions queryset that
        also match the same line-level filter params.

        Used alongside fetch_requisitions_by_params to show only the
        matched line items for each requisition in the response.
        """
        qs = RequisitionLineItem.objects.filter(
            requisition__in=requisitions_qs
        ).select_related(
            'requisition',
            'requisition__project',
            'requisition_item',
            'requisition_item__sub_category__category',
            'unit',
            'project_work',
            'boq_budgeting_line',
            'boq_budgeting_line__boq_budgeting_header',
            'boq_budgeting_line__boq_budgeting_header__boq_header_line',
            'boq_budgeting_line__boq_budgeting_header__boq_header_line__boq_header',
        ).order_by('requisition_id', 'line_no')

        if params.get('item_id'):
            qs = qs.filter(requisition_item__id=params['item_id'])

        if params.get('project_work_id'):
            qs = qs.filter(project_work__project_work_id=params['project_work_id'])

        if params.get('boq_header_line_item_id'):
            qs = qs.filter(
                project_work__boq_headers__boq_header_lineitems__id=(
                    params['boq_header_line_item_id']
                )
            ).distinct()

        if params.get('budgeting_line_item_id'):
            from project_management.budgeting_and_estimation.models import BOQBudgetingLine
            try:
                budget_line = BOQBudgetingLine.objects.select_related(
                    'boq_item',
                    'boq_budgeting_header__boq_header_line',
                ).get(id=params['budgeting_line_item_id'])
                qs = qs.filter(requisition_item=budget_line.boq_item)
                boq_header_line = budget_line.boq_budgeting_header.boq_header_line
                if boq_header_line:
                    qs = qs.filter(
                        project_work__boq_headers__boq_header_lineitems=boq_header_line
                    ).distinct()
            except BOQBudgetingLine.DoesNotExist:
                pass

        if params.get('order_status'):
            order_statuses = [s.strip().upper() for s in params['order_status'].split(',')]
            qs = qs.filter(order_status__in=order_statuses)

        if params.get('receive_status'):
            receive_statuses = [s.strip().upper() for s in params['receive_status'].split(',')]
            qs = qs.filter(receive_status__in=receive_statuses)

        if params.get('issue_status'):
            issue_statuses = [s.strip().upper() for s in params['issue_status'].split(',')]
            qs = qs.filter(issue_status__in=issue_statuses)

        if params.get('transfer_status'):
            transfer_statuses = [s.strip().upper() for s in params['transfer_status'].split(',')]
            qs = qs.filter(transfer_status__in=transfer_statuses)

        return qs.exclude(line_total=0)

    def get_matched_line_items(self, params):
        """Matched line items for the given cross-model params (same set the table shows)."""
        requisitions_qs = self.fetch_requisitions_by_params(params)
        return self.get_line_items_for_params(requisitions_qs, params)

    def get_item_history_summary(self, params):
        """
        Aggregate summary + facet lists for the Item Requisition History view.

        Summary aggregates respect ALL supplied filter params. Facet lists are
        scoped only to the item + project (item_id / project_code) so the
        drill-down dropdowns always expose every context the item appears in,
        regardless of the currently applied Status / Project Work / etc. filters.

        Returns: {'summary': {...}, 'facets': {...}}
        """
        from decimal import Decimal
        from django.db.models import Sum, Count

        status_labels = dict(Requisition.REQUISITION_STATUS)

        # ── Aggregates over the fully-filtered set ──────────────────────────
        qs = self.get_matched_line_items(params)

        totals = qs.aggregate(
            total_quantity=Sum('requisition_quantity'),
            total_amount=Sum('line_total'),
        )
        total_quantity = totals['total_quantity'] or Decimal('0')
        total_amount = totals['total_amount'] or Decimal('0')
        requisition_count = qs.values('requisition_id').distinct().count()

        first = qs.select_related('unit').first()
        unit_symbol = ''
        item_name = ''
        if first:
            unit_symbol = getattr(first.unit, 'symbol', '') or ''
            item_name = getattr(first.requisition_item, 'name', '') or ''

        by_status_rows = (
            qs.values('requisition__requisition_status')
            .annotate(
                count=Count('requisition_id', distinct=True),
                quantity=Sum('requisition_quantity'),
                amount=Sum('line_total'),
            )
            .order_by('requisition__requisition_status')
        )
        by_status = [
            {
                'status': r['requisition__requisition_status'],
                'label': status_labels.get(r['requisition__requisition_status'],
                                           r['requisition__requisition_status']),
                'count': r['count'],
                'quantity': r['quantity'] or Decimal('0'),
                'amount': r['amount'] or Decimal('0'),
            }
            for r in by_status_rows
        ]

        by_pw_rows = (
            qs.values('project_work__project_work_id', 'project_work__project_work_name')
            .annotate(
                count=Count('requisition_id', distinct=True),
                quantity=Sum('requisition_quantity'),
                amount=Sum('line_total'),
            )
            .order_by('-amount')
        )
        by_project_work = [
            {
                'project_work_id': r['project_work__project_work_id'],
                'name': r['project_work__project_work_name'] or (r['project_work__project_work_id'] or '—'),
                'count': r['count'],
                'quantity': r['quantity'] or Decimal('0'),
                'amount': r['amount'] or Decimal('0'),
            }
            for r in by_pw_rows
            # Skip general-item lines (no project_work) so a null "—" slice never
            # appears in the by-project-work breakdown/chart.
            if r['project_work__project_work_id']
        ]

        # ── Distinct context lists (respect active filters) ─────────────────
        def _distinct_list(field):
            return sorted({
                v for v in qs.order_by().values_list(field, flat=True).distinct() if v
            })

        project_works_list = _distinct_list('project_work__project_work_name')
        boq_items_list = _distinct_list(
            'boq_budgeting_line__boq_budgeting_header__boq_header_line__item_name'
        )
        budget_items_list = _distinct_list(
            'boq_budgeting_line__boq_budgeting_header__title'
        )

        summary = {
            'item_name': item_name,
            'unit_symbol': unit_symbol,
            'total_quantity': total_quantity,
            'total_amount': total_amount,
            'requisition_count': requisition_count,
            'line_count': qs.count(),
            'by_status': by_status,
            'by_project_work': by_project_work,
            'project_works_list': project_works_list,
            'boq_items_list': boq_items_list,
            'budget_items_list': budget_items_list,
        }

        # ── Facets scoped to item + project only ────────────────────────────
        facet_params = {}
        if params.get('item_id'):
            facet_params['item_id'] = params['item_id']
        if params.get('project_code'):
            facet_params['project_code'] = params['project_code']
        base_qs = self.get_matched_line_items(facet_params)

        statuses_present = (
            base_qs.values_list('requisition__requisition_status', flat=True).distinct()
        )
        status_facets = [
            {'value': s, 'label': status_labels.get(s, s)}
            for s in statuses_present if s
        ]

        pw_facets = [
            {'value': pw_id, 'label': pw_name or pw_id}
            for pw_id, pw_name in base_qs.values_list(
                'project_work__project_work_id',
                'project_work__project_work_name',
            ).distinct()
            if pw_id
        ]

        boq_item_facets = [
            {'value': str(boq_id), 'label': boq_name or 'BOQ Item'}
            for boq_id, boq_name in base_qs.values_list(
                'boq_budgeting_line__boq_budgeting_header__boq_header_line__id',
                'boq_budgeting_line__boq_budgeting_header__boq_header_line__item_name',
            ).distinct()
            if boq_id
        ]

        budget_item_facets = [
            {'value': str(bl_id), 'label': bl_title or 'Budget Item'}
            for bl_id, bl_title in base_qs.values_list(
                'boq_budgeting_line__id',
                'boq_budgeting_line__boq_budgeting_header__title',
            ).distinct()
            if bl_id
        ]

        facets = {
            'statuses': status_facets,
            'project_works': pw_facets,
            'boq_items': boq_item_facets,
            'budget_items': budget_item_facets,
        }

        return {'summary': summary, 'facets': facets}
