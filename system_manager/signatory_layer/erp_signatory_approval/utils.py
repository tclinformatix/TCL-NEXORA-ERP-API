from django.core.exceptions import ValidationError
from django.db import transaction
from django.contrib.contenttypes.models import ContentType
from snapshot.models import CompanyModelSnapShot,EmployeeModelSnapshot
from ...serializers.signatory_layer.erp_signatory_approval_serializer import *
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from django.db import DatabaseError
from ..models import ERPSignatoryApproval, ERPSignatoryEngine
from ..handler_registry import get_approval_handler
from ...utils.system_manager_utils import SystemManager
from django.utils.timezone import localtime
from system_manager.utils.pagination_utils import Pagination
from django.db.models import Min,Q
from django.utils.timezone import now
from datetime import datetime
import logging
logger = logging.getLogger(__name__)

MODEL_NAME = 'ERP Signatory Approval'

BOQ_BUDGET_VERSION             = "boqbudgetversion"
JOURNAL_ENTRY                  = 'journalentry'
ASSET_REQUEST                  = 'assetrequest'
ASSET_RETURN_REQUEST           = 'assetreturnrequest'
REQUISITION                    = 'requisition'
PURCHASE_ORDER                 = 'purchaseorder'
GOODS_RECEIPT_NOTE             = 'goodsreceiptnote'
QC_INSPECTION                  = 'qcinspection'
MATERIAL_ISSUE                 = 'materialissue'
STOCK_TRANSFER                 = 'stocktransfer'
STOCK_ADJUSTMENT               = 'stockadjustment'
OPENING_STOCK                  = 'openingstock'
INVENTORY_GL_RECONCILIATION    = 'inventoryglreconciliation'
PROCUREMENT_DEBIT_NOTE         = 'procurementdebitnote'
VENDOR_BILL                    = 'vendorbill'
SUPPLIER_QUOTATION_COMPARISON  = 'supplierquotationcomparison'
PAYMENT                        = 'payment'
RECEIPT                        = 'receipt'
VENDOR_ADJUSTMENT              = 'vendoradjustment'
SCOPE_BASELINE                 = 'scopebaseline'
SCOPE_CHANGE_REQUEST           = 'scopechangerequest'
BUDGET_VERSION                 = 'budgetversion'
RISK                           = 'risk'
RISK_RESPONSE                  = 'riskresponse'
DECISION_LOG                   = 'decisionlog'
NONCONFORMANCE_REPORT          = 'nonconformancereport'
AUDIT_FINDING                  = 'auditfinding'
# Phase 11 — construction contract, billing
CONTRACT                       = 'contract'
INTERIM_PAYMENT_CERTIFICATE    = 'interimpaymentcertificate'
WIP_RELIEF_DOCUMENT            = 'wipreliefdocument'
VARIATION_ORDER                = 'variationorder'
SUBCONTRACTOR_RA_BILL          = 'subcontractorrabill'

class ERPSignatoryApprovalUtils:
    """Utils for ERP Signatory Approval"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)

    def _get_user_data(self):
        try:
            informations = {}
            user_data = self.user_handler.prepare_user_data(user=self.request.user)
            company = user_data.get('user_company')
            location = user_data.get('user_location')
            if not company:
                raise ValidationError("User company not found.")
            informations['company'] = company
            informations['location'] = location
            return informations
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def _get_employee(self):
        user_data = self._get_user_data()
        employee = user_data.get('employee')
        if not employee:
            raise ValidationError("Employee not found for user.")
        return employee
    
    def _prepare_context(self, engine, task_instance,content_type: ContentType):
        """Prepare context with role-based approvers (project managers, etc.)"""
        context = {}
        # TODO: Ensure the managers are coming based on location of enabled in engine
        # Add project managers if enabled
        if engine.allow_project_manager_first_signatory:
            if content_type.model == REQUISITION:
                from requisition_management.utils.requisition_utils import RequisitionUtils
                context['project_managers'] = RequisitionUtils.fetch_project_managers(task_instance.pk)
            elif content_type.model == BOQ_BUDGET_VERSION:
                from project_management.budgeting_and_estimation.boq_budgeting_header.utils import BOQBudgetingHeaderUtils
                context['project_managers'] = BOQBudgetingHeaderUtils.fetch_project_managers(task_instance.pk)
        # Add more role-based approvers here as needed

        return context

    def fetch_approvals_for_task(self, task_content_type_id, task_object_id,status):
        """Fetch all approvals for a specific task"""
        try:
            queryset = ERPSignatoryApproval.objects.select_related(
                'layer', 'action_by'
            ).prefetch_related('role_approvers').filter(
                task_content_type_id=task_content_type_id,
                task_object_id=task_object_id
            ).order_by('sequence')
            
            if status != 'All':
                queryset = queryset.filter(status=status)
            
            serializer = ERPSignatoryApprovalListSerializer(queryset, many=True)
            return serializer.data
        except Exception:
            raise

    def fetch_employee_override_approvals(self, task_content_type_id, task_object_id):
        """Fetch all approvals for a specific task"""
        try:
            employee = self.request.user.employee_id
            employee = EmployeeModelSnapshot.objects.get(employee_id=employee)
            content_type = ContentType.objects.get(pk=task_content_type_id)

            task = content_type.get_object_for_this_type(pk=task_object_id)
            # The engine the task went through, not the one of the approver's home company.
            approval = ERPSignatoryApproval.objects.filter(
                task_content_type=content_type, task_object_id=str(task_object_id), layer__isnull=False,
            ).select_related('layer__engine').first()
            engine = approval.layer.engine if approval else ERPSignatoryEngine.objects.get(
                task_content_type=content_type,company__reference_id=employee.company_reference_id)

            queryset = self.get_lower_layer_approvals_for_a_task(task,engine)
            serializer = ERPSignatoryApprovalListSerializer(queryset, many=True)
            return serializer.data
        except Exception:
            raise

    @staticmethod
    def _override_reach_ids(employee_id, task_content_type=None):
        """
        Primary keys an override-enabled approver can reach: on every task the
        employee approves, the first row of each layer below their highest layer there.

        A correlated EXISTS ("the employee holds a higher layer on this task"). It was an
        OR clause per approval the employee holds -- thousands for an approver on every
        requisition, the shape of statement that ran production Postgres out of memory.
        """
        from django.db.models import Exists, OuterRef

        own_rows = ERPSignatoryApproval.objects.filter(role_approvers__employee_id=employee_id)
        reach = ERPSignatoryApproval.objects.all()
        if task_content_type:
            own_rows = own_rows.filter(task_content_type_id=task_content_type)
            reach = reach.filter(task_content_type_id=task_content_type)
        higher_own_row = own_rows.filter(
            task_content_type_id=OuterRef('task_content_type_id'),
            task_object_id=OuterRef('task_object_id'),
            sequence__gt=OuterRef('sequence'),
        )
        return (
            reach.filter(Exists(higher_own_row))
            .values('task_content_type_id', 'task_object_id', 'sequence')
            .annotate(min_pk=Min('pk'))
            .values_list('min_pk', flat=True)
        )

    def fetch_approvals_for_employee_based_on_status(self,status,task_content_type):
        """
        Fetch approvals where employee is an approver.

        `task_content_type` is optional. It used to be mandatory, which meant
        answering "what is waiting on me" required looping over all thirty-one
        approval-enabled content types; `analytics/approvals/query.py` now does
        that in two queries, and this method is the per-module drill-down.

        The approver match is on `role_approvers__employee_id`. It was
        `role_approvers__in=[employee]` with `employee = self.request.user` --
        an `ERPUser`, whose `pk` is the HRM *user* id, while
        `EmployeeModelSnapshot.pk` is the `employee_id` CharField. Django
        rendered that as `employee_id IN ('<user id>')`: normally empty, but
        wherever an employee id happens to be numeric it matched a DIFFERENT
        person's approvals. That is a disclosure, not merely a wrong result.
        """
        try:
            employee_id = getattr(self.request.user, 'employee_id', None)
            if not employee_id:
                # A service account or a user with no linked employee is an
                # approver for nothing. Empty, not an error.
                return Pagination().get_paginated_response([])

            employee_approvals = ERPSignatoryApproval.objects.select_related(
                'layer', 'action_by','layer__engine'
            ).prefetch_related('role_approvers').filter(
                role_approvers__employee_id=employee_id,
            ).order_by('-pk')
            if task_content_type:
                employee_approvals = employee_approvals.filter(
                    task_content_type_id=task_content_type,
                )
            has_override = employee_approvals.filter(
                layer__can_override=True,
                layer__engine__allow_roles_to_override=True,
            ).exists()

            if has_override:
                # Carry the content type on every clause. `task_object_id` is a
                # CharField holding another model's primary key, so it is only
                # unique WITHIN a content type -- requisition '17' and purchase
                # order '17' are different records with the same string. Keying
                # the override reach on the id alone was survivable while this
                # method demanded a single content type; now that it does not,
                # it would reach across modules.
                lower_approvals = ERPSignatoryApproval.objects.filter(
                    pk__in=self._override_reach_ids(employee_id, task_content_type)
                )

                queryset = (employee_approvals | lower_approvals).distinct()
            else:
                queryset = employee_approvals

            if status != 'All':
                queryset = queryset.filter(status=status)

            
            queryset = queryset.select_related(
                'layer', 'action_by', 'layer__engine'
            ).prefetch_related('role_approvers').order_by('-pk','-created_at')

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = ERPSignatoryApprovalListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    def get_approval_detail(self, pk):
        """Get detailed information about an approval"""
        try:
            approval = ERPSignatoryApproval.objects.select_related(
                'layer', 'layer__engine', 'action_by'
            ).prefetch_related('role_approvers').get(pk=pk)
            
            serializer = ERPSignatoryApprovalDetailsSerializer(approval,context={'request': self.request})
            return serializer.data
        except ERPSignatoryApproval.DoesNotExist:
            raise ValidationError(f"{MODEL_NAME} with key: {pk} not found.")
        except Exception:
            raise

    def get_task_status(self, task_content_type_id, task_object_id):
        """Get overall status for a task"""
        try:
            content_type = ContentType.objects.get(pk=task_content_type_id)
            
            # Create a dummy object to use static method
            class DummyTask:
                pk = task_object_id
            
            dummy = DummyTask()
            dummy._meta = content_type.model_class()._meta
            
            status = ERPSignatoryApproval.get_task_status(dummy)
            
            approvals = ERPSignatoryApproval.objects.filter(
                task_content_type_id=task_content_type_id,
                task_object_id=task_object_id
            ).order_by('sequence')
            
            return {
                'status': status,
                'total_layers': approvals.count(),
                'approved_count': approvals.filter(status='Approved').count(),
                'pending_count': approvals.filter(status='Pending').count(),
                'rejected_count': approvals.filter(status='Rejected').count(),
            }
        except ContentType.DoesNotExist:
            raise ValidationError("Invalid content type.")
        except Exception:
            raise

    def _log_on_document(self, content_type, object_id, action, operation, comments=''):
        """
        Record a signatory decision in the document's own history.

        The approval row is audited above, but a document's history reads the
        document's CRUDLog rows, so without this a Sales Order's history never
        said who approved it. HRM-bridged snapshots are skipped: their history
        lives in HRM. Never raises.
        """
        try:
            if content_type.model == 'hrmtasksnapshot':
                return
            document = content_type.get_object_for_this_type(pk=object_id)
        except Exception:
            logger.warning('Signatory decision not logged on %s:%s', content_type, object_id)
            return
        self.audit_logger.log_action(
            request=self.request, action=action, instance=document, operation=operation,
            changes={'comments': comments} if comments else None,
        )

    @transaction.atomic
    def approve(self, approval: ERPSignatoryApproval, comments=''):
        """Approve an approval"""
        try:
            employee = self.request.user.employee_id
            employee = EmployeeModelSnapshot.objects.get(employee_id=employee)
            
            previous_status = approval.status
            approval.approve(employee, comments)
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=approval,
                changes={'status': {'old': previous_status, 'new': 'Approved'}}
            )
            self._log_on_document(approval.task_content_type, approval.task_object_id, 'APPROVE',
                                  f'Approved at signatory layer {approval.sequence}', comments)
            
            return True, "Approved successfully.", ERPSignatoryApprovalDetailsSerializer(approval,context={'request': self.request}).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def reject(self, approval: ERPSignatoryApproval, comments=''):
        """Reject an approval"""
        try:
            employee = self.request.user.employee_id
            employee = EmployeeModelSnapshot.objects.get(employee_id=employee)
            
            previous_status = approval.status
            approval.reject(employee, comments)
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=approval,
                changes={'status': {'old': previous_status, 'new': 'Rejected'}}
            )
            self._log_on_document(approval.task_content_type, approval.task_object_id, 'REJECT',
                                  f'Rejected at signatory layer {approval.sequence}', comments)
            
            return True, "Rejected successfully.", ERPSignatoryApprovalDetailsSerializer(approval,context={'request': self.request}).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def override_approve(self, task_content_type_id, task_object_id, comments=''):
        """Override approve - only last layer signatories"""
        try:
            employee = self.request.user.employee_id
            employee = EmployeeModelSnapshot.objects.get(employee_id=employee)
            content_type = ContentType.objects.get(pk=task_content_type_id)
            
            # Get the task instance
            task_model = content_type.model_class()
            task = task_model.objects.get(pk=task_object_id)
            
            approval = ERPSignatoryApproval.override_approve(task, employee, comments)

            #TODO: notify logic here
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=approval,
                changes={'status': {'old': 'Pending', 'new': 'Approved (Override)'}}
            )
            self._log_on_document(content_type, task_object_id, 'APPROVE',
                                  'Approved by override (last signatory layer)', comments)
            
            return True, "Override approved successfully.", ERPSignatoryApprovalDetailsSerializer(approval,context={'request': self.request}).data
        except ValidationError:
            raise
        except ContentType.DoesNotExist:
            raise ValidationError("Invalid content type.")
        except Exception:
            raise

    @transaction.atomic
    def override_reject(self, task_content_type_id, task_object_id, comments=''):
        """Override reject - only last layer signatories"""
        try:
            employee = self.request.user.employee_id
            employee = EmployeeModelSnapshot.objects.get(employee_id=employee)
            content_type = ContentType.objects.get(pk=task_content_type_id)
            
            task_model = content_type.model_class()
            task = task_model.objects.get(pk=task_object_id)
            
            approval = ERPSignatoryApproval.override_reject(task, employee, comments)

            #TODO: notify logic here
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=approval,
                changes={'status': {'old': 'Pending', 'new': 'Rejected (Override)'}}
            )
            self._log_on_document(content_type, task_object_id, 'REJECT',
                                  'Rejected by override (last signatory layer)', comments)
            
            return True, "Override rejected successfully.", ERPSignatoryApprovalDetailsSerializer(approval,context={'request': self.request}).data
        except ValidationError:
            raise
        except ContentType.DoesNotExist:
            raise ValidationError("Invalid content type.")
        except Exception:
            raise

    @transaction.atomic
    def create_approvals_for_task(self, payload):

        try:
            engine_pk = payload.get('signatory_engine_id')
            task_object_id = payload.get('task_object_id')
            model_name = payload.get('model_name')
            engine = ERPSignatoryEngine.objects.prefetch_related('layers__signatories').get(pk=engine_pk)
            content_type = SystemManager._get_content_type(model_name)
            

            if engine.task_content_type_id != content_type.id:
                raise ValidationError(
                    f"Signatory Engine is configured for '{engine.task_content_type.model}', not '{model_name}'."
                )
            
            # Check if approvals already exist
            existing = ERPSignatoryApproval.objects.filter(
                task_content_type=content_type,
                task_object_id=str(task_object_id)
            ).exists()
            if existing:
                raise ValidationError("Approvals already exist for this task.")
            
            # Get task instance (optional - needed for context)
            task_model = content_type.model_class()
            try:
                task_instance = task_model.objects.get(pk=task_object_id)
            except task_model.DoesNotExist:
                raise ValidationError(f"{model_name} with id {task_object_id} not found.")
            
            # Prepare context
            context = self._prepare_context(engine, task_instance,content_type)
            
            # Create approvals
            approvals = ERPSignatoryApproval.create_approvals_for_task(
                task_instance, engine, context
            )
            
            for approval in approvals:
                self.audit_logger.log_action(
                    request=self.request,
                    action='CREATE',
                    instance=approval
                )
            
            return ERPSignatoryApprovalListSerializer(approvals, many=True).data
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError(f"ERP Signatory Engine with key: {engine_pk} not found.")
        except ValidationError:
            raise
        except Exception:
            raise
    
    # ── can_employee_action truth table ─────────────────────────────────────────
    #
    # PART 1 · Normal layers  (can_override = False)
    # ─────────────────────────────────────────────────────────────────────────
    # can_approve / can_reject are set by can_be_actioned_by + lower-rejection
    # block; override columns are always F for non-last-layer employees.
    #
    #   Status    can_approve  can_reject  lower_rejected  → can_ovr_approve  can_ovr_reject
    #   Pending   T            T           -                 F                 F
    #   Pending   F            F           T  (blocked)      F                 F
    #   Pending   F            F           F  (blocked)      F                 F
    #   Approved  -            -           n/a               F                 F
    #   Rejected  -            -           n/a               F                 F
    #
    # ─────────────────────────────────────────────────────────────────────────
    # PART 2 · Last layer  (can_override = True), WITHOUT time limit
    # ─────────────────────────────────────────────────────────────────────────
    #   Status    can_approve  can_reject  lower_rejected  can_ovr_approve   can_ovr_reject
    #   Pending   T            T           -               F                 F   ← normal Approve/Reject only
    #   Pending   F            F           T               T                 F
    #   Pending   F            F           F               T                 T
    #   Approved  F            F           n/a             F                 T
    #   Rejected  F            F           n/a             T                 F
    #
    # ─────────────────────────────────────────────────────────────────────────
    # PART 3 · Last layer  (can_override = True), WITH time limit
    # ─────────────────────────────────────────────────────────────────────────
    #   Status    can_approve  can_reject  has_time_limit  lower_rejected  can_ovr_approve   can_ovr_reject
    #   Pending   T            T           -               -               F                 F   ← normal Approve/Reject only
    #   Pending   F            F           -               T               T                 F
    #   Pending   F            F           -               F               T                 T
    #   Approved  F            T→F(*)      T               -               F                 T    (*) promoted to override_reject
    #   Approved  F            F           T               -               F                 T
    #   Approved  F            F           F               -               F                 F
    #   Rejected  T→F(*)       F           T               -               T                 F    (*) promoted to override_approve
    #   Rejected  F            F           T               -               T                 F
    #   Rejected  F            F           F               -               F                 F


    @staticmethod
    def can_employee_action(employee_id,approval_pk,task_content_type_id,task_object_id,
                            employee=None, approval=None, siblings=None):
        """
        Check if current employee can action an approval.

        ``employee``, ``approval`` and ``siblings`` (``(pk, sequence, status)`` of every
        current-round row of the task) are optional, for a caller that already holds
        them and is deciding every layer of a task — see ``get_signatory_details``.
        """
        try:
            if employee is None:
                employee = EmployeeModelSnapshot.objects.get(employee_id=employee_id)
            if approval is None:
                approval = ERPSignatoryApproval.objects.get(pk=approval_pk)
            approval_allowed = approval.can_be_actioned_by(employee, siblings=siblings)
            
            can_approve = False
            can_reject = False
            if approval_allowed[0]:
                if approval.status == 'Pending':
                    can_approve = True
                    can_reject = True
                elif approval.status == 'Approved':
                    can_approve = False
                    can_reject = True
                else:
                    can_approve = True
                    can_reject = False

            if siblings is None:
                any_lower_rejected = ERPSignatoryApproval.objects.filter(
                    task_content_type_id=task_content_type_id,
                    task_object_id=task_object_id,
                    sequence__lt=approval.sequence,
                    status='Rejected'
                ).exists()
            else:
                any_lower_rejected = any(
                    sequence < approval.sequence and status == 'Rejected'
                    for _, sequence, status in siblings
                )

            # If employee is acting via time-limit window (changing own decision),
            # skip the lower-layer check — they are already authorised by can_be_actioned_by.
            # Otherwise, if any lower sequence layer is rejected, block both actions.
            is_time_limit_window_action = (
                approval_allowed[0] and approval.status in ['Approved', 'Rejected']
            )
            if not is_time_limit_window_action:
                if any_lower_rejected:
                    can_approve = False
                    can_reject = False

            # Override logics
            if siblings is None:
                erp_signtory_approval = ERPSignatoryApproval.objects.filter(
                    task_content_type_id=task_content_type_id,
                    task_object_id=task_object_id
                ).order_by('-sequence').first()

                last_sequence_number = erp_signtory_approval.sequence if erp_signtory_approval else None
            else:
                last_sequence_number = max((sequence for _, sequence, _ in siblings), default=None)

            last_approvals = ERPSignatoryApproval.objects.filter(
                task_content_type_id=task_content_type_id,
                task_object_id=task_object_id,
                sequence = last_sequence_number
            )
            # Loaded once: the checks below read its first row, which was
            # re-fetched (with its layer and engine) for each of them.
            last_layer = list(last_approvals)
            last_approval = last_layer[0] if last_layer else None

            if siblings is None:
                can_override = last_approvals.filter(
                    pk=approval_pk,
                    role_approvers__employee_id=employee.employee_id
                ).exists()
            else:
                can_override = (
                    any(row.pk == approval.pk for row in last_layer)
                    and approval._has_role_approver(employee)
                )

            try:
                ERPSignatoryApproval.check_override_approve_time(last_approval,last_approval._get_engine())
                has_time_limit = True
            except ValidationError:
                has_time_limit = False

            # No engine is a legitimate state - the engine tracks signatories
            # per record, and a record can carry real approvals with no engine
            # and no layer. Absence means no time-limit policy, matching the
            # model default, so the non-time-limited branch applies.
            allows_time_limit = last_approval._allows_time_limit()

            can_override_approve = False
            can_override_reject = False
            if can_override: # meets last signatory
                if not allows_time_limit:
                    if approval.status == 'Pending':
                        if can_approve and can_reject:
                            # All lower layers passed and last layer hasn't acted — normal Approve/Reject only
                            can_override_approve = False
                            can_override_reject = False
                        elif not can_approve and not can_reject:
                            # override_approve always available; override_reject only if nothing below rejected
                            can_override_approve = True
                            can_override_reject = not any_lower_rejected
                    elif approval.status == 'Approved':
                        if not can_approve and can_reject:
                            can_override_approve = False
                            can_override_reject = True
                        elif not can_approve and not can_reject:
                            can_override_approve = False
                            can_override_reject = True
                    else:  # Rejected
                        if can_approve and not can_reject:
                            can_override_approve = True
                            can_override_reject = False
                        elif not can_approve and not can_reject:
                            can_override_approve = True
                            can_override_reject = False
                else:
                    if approval.status == 'Pending':
                        if can_approve and can_reject:
                            # All lower layers passed and last layer hasn't acted — normal Approve/Reject only
                            can_override_approve = False
                            can_override_reject = False
                        elif not can_approve and not can_reject:
                            # override_approve always available; override_reject only if nothing below rejected
                            can_override_approve = True
                            can_override_reject = not any_lower_rejected
                    elif approval.status == 'Approved':
                        if not can_approve and can_reject:
                            # Last signatory within time window — promote to override reject, not normal reject
                            can_reject = False
                            can_override_approve = False
                            can_override_reject = True
                        elif not can_approve and not can_reject:
                            # Normal flow blocked — override to reject only if override window is still open
                            can_override_approve = False
                            can_override_reject = has_time_limit
                    else:  # Rejected
                        if can_approve and not can_reject:
                            # Last signatory within time window — promote to override approve, not normal approve
                            can_approve = False
                            can_override_approve = True
                            can_override_reject = False
                        elif not can_approve and not can_reject:
                            # Normal flow blocked — override to approve only if override window is still open
                            can_override_approve = has_time_limit
                            can_override_reject = False

            return {
                'can_action': approval_allowed[0],
                'can_approve': can_approve,
                'can_reject': can_reject,
                'can_override_approve': can_override_approve,
                'can_override_reject': can_override_reject,
                'message': approval_allowed[1]
            }
        except ERPSignatoryApproval.DoesNotExist:
            raise ValidationError(f"{MODEL_NAME} with key: {approval_pk} not found.")
        except Exception:
            raise

    def can_edit(self,instance):
        try:
            employee = EmployeeModelSnapshot.objects.get(employee_id=self.request.user.employee_id)
            content_type = ContentType.objects.get_for_model(instance)
            is_editable = ERPSignatoryApproval._is_last_layer_signatory(employee,content_type,instance.pk)
            if not is_editable:
                is_editable = ERPSignatoryApproval.can_employee_action_now(employee,instance,allow_time=False)[0]
            return is_editable
        except ValidationError:
            raise
        except Exception:
            raise 

    def get_lower_layer_approvals_for_a_task(self,task,engine: ERPSignatoryEngine):
        """Returns the approvals of lower sequence than the current employees for a task"""
        try:
            employee = self.request.user.employee_id
            employee = EmployeeModelSnapshot.objects.get(employee_id=employee)
            if engine.allow_roles_to_override:
                return ERPSignatoryApproval.get_pending_approvals_below_employee(employee,task)
            return []
        except Exception:
            raise
    
    @staticmethod
    def can_employee_override(employee,task_content_type_id, task_object_id, pk):
        """Check if current employee can override (is last layer signatory)"""
        try:
            
            erp_signtory_approval = ERPSignatoryApproval.objects.filter(
                task_content_type_id=task_content_type_id,
                task_object_id=task_object_id
            ).order_by('-sequence').first()

            last_sequence_number = erp_signtory_approval.sequence if erp_signtory_approval else None

            last_approvals = ERPSignatoryApproval.objects.filter(
                task_content_type_id=task_content_type_id,
                task_object_id=task_object_id,
                sequence = last_sequence_number
            )
            
            if not last_approvals:
                return {'can_override': False, 'reason': 'No approvals found.'}
            
            can_override = last_approvals.filter(
                pk=pk,
                role_approvers__employee_id=employee
            ).exists()

            try:
                ERPSignatoryApproval.check_override_approve_time(last_approvals.first(),last_approvals.first()._get_engine())
            except ValidationError:
                return {'can_override':False,'reason':'Time limit to override exceeded'}
            
            return {
                'can_override': can_override,
                'reason': "Is a last layer signatory" if can_override else 'Not a last layer signatory.'
            }
        except Exception:
            raise

    def get_approval_history(self, pk):
        try:
            approval = ERPSignatoryApproval.objects.get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(approval).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "pk": approval.pk,
                    "task_object_id": approval.task_object_id,
                    "sequence": approval.sequence,
                    "status": approval.status,
                    "total_changes": 0,
                    "message": f"No history available for this {MODEL_NAME}",
                    "history": []
                }
            
            formatted_history = []
            
            for log_entry in history_queryset:
                entry = {
                    "id": str(log_entry.id),
                    "timestamp": localtime(log_entry.timestamp).isoformat(),
                    "action": log_entry.action,
                    "action_type": log_entry.get_action_display(),
                    "performed_by": log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                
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
                
                if log_entry.action == 'CREATE':
                    entry["summary"] = f"{MODEL_NAME} created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = f"{MODEL_NAME} deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            
            response_data = {
                "pk": approval.pk,
                "task_object_id": approval.task_object_id,
                "sequence": approval.sequence,
                "status": approval.status,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            return response_data
        
        except ERPSignatoryApproval.DoesNotExist:
            raise ValidationError(f"{MODEL_NAME} with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching {MODEL_NAME} history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching {MODEL_NAME} history: {str(e)}", exc_info=True)
            raise
    
    @staticmethod
    def get_layer_final_status(sequence_approvals) -> str:
        latest_dt = None
        latest_status = 'Pending'

        for approval in sequence_approvals:
            for timestamp_str, data in approval.meta_data.items():
                if not isinstance(data, dict):
                    continue
                try:
                    dt = datetime.fromisoformat(timestamp_str)
                    new_status = data.get('layer_new_status')
                    if new_status and (latest_dt is None or dt > latest_dt):
                        latest_dt = dt
                        latest_status = new_status
                except (ValueError, TypeError):
                    continue

        return latest_status

    @staticmethod
    def get_signatory_details(request,obj,all_false=False):
        try:
            signatory_details = {}
            content_type = ContentType.objects.get_for_model(obj)
            employee_id = request.user.employee_id
            is_superuser = request.user.is_superuser
            if not employee_id and not is_superuser:
                raise ValidationError("Cannot access signatories: requires employee profile or superuser access")
            approvals = list(
                ERPSignatoryApproval.objects
                .select_related('layer__engine','action_by','task_content_type')
                .prefetch_related('role_approvers')
                .filter(task_content_type=content_type,task_object_id=obj.pk)
                .order_by('sequence')
            )
            sequence_approvals_map = {}
            for approval in approvals:
                sequence_approvals_map.setdefault(approval.sequence, []).append(approval)
            # Every row of the task, which each layer's capability check below reads in
            # memory. Checked one query at a time, a single record cost ~80 queries.
            siblings = [(approval.pk, approval.sequence, approval.status) for approval in approvals]

            # A superuser is allowed through above without an employee profile, but
            # can_employee_action() then looks that employee up and raises DoesNotExist —
            # which 500s every record carrying signatories. Such a user simply has no
            # per-employee capability; the superuser overrides below already force these
            # flags to True, so no permission is granted here that wasn't already.
            employee = (
                EmployeeModelSnapshot.objects.filter(employee_id=employee_id).first()
                if employee_id else None
            )
            has_employee_profile = employee is not None
            no_employee_capability = {
                'can_approve': False,
                'can_reject': False,
                'can_override_approve': False,
                'can_override_reject': False,
            }

            for approval in approvals:
                approval_data = (
                    ERPSignatoryApprovalUtils.can_employee_action(
                        employee_id, approval.pk, approval.task_content_type_id, approval.task_object_id,
                        employee=employee, approval=approval, siblings=siblings,
                    )
                    if has_employee_profile
                    else no_employee_capability
                )
                # A lone approver comes from the prefetch; with several, first() picks by
                # primary key in the database's collation, so that case still asks it.
                prefetched_approvers = approval.role_approvers.all()
                if len(prefetched_approvers) <= 1:
                    approver = prefetched_approvers[0] if prefetched_approvers else None
                else:
                    approver = approval.role_approvers.first()
                layer_final_status = ERPSignatoryApprovalUtils.get_layer_final_status(
                    sequence_approvals_map[approval.sequence]
                )
                can_approve =  True if is_superuser else approval_data['can_approve']
                can_reject = True if is_superuser else approval_data['can_reject']
                can_override_approve = True if is_superuser else approval_data['can_override_approve']
                can_override_reject = True if is_superuser else approval_data['can_override_reject']
                if all_false:
                    can_approve = False
                    can_reject = False
                    can_override_reject = False
                    can_override_approve = False
                result = {
                    'pk':approval.pk,
                    'layer_final_status':layer_final_status,
                    'sequence_no':approval.sequence,
                    'status':approval.status,
                    'role':approval.role_type,
                    'can_approve': can_approve,
                    'can_reject':can_reject,
                    'can_override_approve':can_override_approve,
                    'can_override_reject':can_override_reject,
                    'sequence_approver_informtion':
                    {
                        'id':approver.employee_id if approver else approval.approver_employee_id,
                        'full_name':approver.employee_full_name if approver else approval.approver_name,
                        'department_name':approver.employee_department_name if approver else approval.approver_department,
                        'designation_title':approver.employee_designation_title if approver else approval.approver_designation,
                        'comments':approval.comments,
                        'layer_status':approval.status
                    },
                    'action_by_information':
                    {
                        'full_name':approval.action_by.employee_full_name if approval.action_by else approval.action_by_name,
                        'id':approval.action_by.employee_id if approval.action_by else approval.action_by_employee_id,
                        'department_name':approval.action_by.employee_department_name if approval.action_by else approval.action_by_department,
                        'designation_title':approval.action_by.employee_designation_title if approval.action_by else approval.action_by_designation
                    } if approval.action_by else {},
                    'action_at': localtime(approval.action_at).strftime("%d-%m-%Y %I:%M:%S %p") if approval.action_at else None,
                    'extra_informations':
                    {
                        'original_approver_employee_id':approval.approver_employee_id,
                        'original_approver_name':approval.approver_name,
                        'original_approver_company':approval.approver_company,
                        'original_action_by_employee_id':approval.action_by_employee_id,
                        'original_action_by_name':approval.action_by_name
                    }
                }
                if approval.sequence in signatory_details:
                    signatory_details[approval.sequence].append(result)
                else:
                    signatory_details[approval.sequence] = [result]
            return signatory_details

        except Exception as e:
            raise serializers.ValidationError(f"Error Retrieving signatory details: {str(e)}")

    @staticmethod
    def get_signatory_history(request, obj):
        try:
            content_type = ContentType.objects.get_for_model(obj)

            historical_rounds = list(
                ERPSignatoryApproval.all_objects.filter(
                    task_content_type=content_type,
                    task_object_id=str(obj.pk),
                    is_current_round=False,
                ).values_list('submission_round', flat=True).distinct().order_by('-submission_round')
            )

            paginator = Pagination()
            paginated_rounds = paginator.paginate_queryset(historical_rounds, request)

            results = []
            for round_no in paginated_rounds:
                round_approvals = (
                    ERPSignatoryApproval.all_objects
                    .select_related('layer', 'action_by')
                    .prefetch_related('role_approvers')
                    .filter(
                        task_content_type=content_type,
                        task_object_id=str(obj.pk),
                        submission_round=round_no,
                    )
                    .order_by('sequence')
                )

                sequence_approvals_map = {}
                for approval in round_approvals:
                    sequence_approvals_map.setdefault(approval.sequence, []).append(approval)

                layers = {}
                for approval in round_approvals:
                    approver = approval.role_approvers.first()
                    layer_final_status = ERPSignatoryApprovalUtils.get_layer_final_status(
                        sequence_approvals_map[approval.sequence]
                    )
                    layer_data = {
                        'pk': approval.pk,
                        'layer_final_status': layer_final_status,
                        'sequence_no': approval.sequence,
                        'status': approval.status,
                        'role': approval.role_type,
                        'sequence_approver_information': {
                            'id': approver.employee_id if approver else approval.approver_employee_id,
                            'full_name': approver.employee_full_name if approver else approval.approver_name,
                            'department_name': approver.employee_department_name if approver else approval.approver_department,
                            'designation_title': approver.employee_designation_title if approver else approval.approver_designation,
                            'comments': approval.comments,
                            'layer_status': approval.status,
                        },
                        'action_by_information': {
                            'full_name': approval.action_by.employee_full_name if approval.action_by else approval.action_by_name,
                            'id': approval.action_by.employee_id if approval.action_by else approval.action_by_employee_id,
                            'department_name': approval.action_by.employee_department_name if approval.action_by else approval.action_by_department,
                            'designation_title': approval.action_by.employee_designation_title if approval.action_by else approval.action_by_designation,
                        } if (approval.action_by or approval.action_by_name) else {},
                        'action_at': localtime(approval.action_at).strftime("%d-%m-%Y %I-%M-%S %p") if approval.action_at else None,
                    }
                    if approval.sequence in layers:
                        layers[approval.sequence].append(layer_data)
                    else:
                        layers[approval.sequence] = [layer_data]

                results.append({'round': round_no, 'layers': layers})

            return paginator.get_paginated_response(results)

        except Exception as e:
            raise serializers.ValidationError(f"Error retrieving signatory history: {str(e)}")

    @staticmethod
    def get_signatory_history_for_versions(request, version_pks: list, model_class=None):
        """Fetch signatory history across multiple version PKs (e.g. all BOQBudgetVersion PKs for a header)."""
        try:
            from django.contrib.contenttypes.models import ContentType
            from system_manager.signatory_layer.models import ERPSignatoryApproval
            if model_class is None:
                from project_management.budgeting_and_estimation.models import BOQBudgetVersion
                model_class = BOQBudgetVersion
            content_type = ContentType.objects.get_for_model(model_class)

            str_pks = [str(pk) for pk in version_pks]

            historical_rounds = list(
                ERPSignatoryApproval.all_objects.filter(
                    task_content_type=content_type,
                    task_object_id__in=str_pks,
                    is_current_round=False,
                ).values_list('submission_round', flat=True).distinct().order_by('-submission_round')
            )

            paginator = Pagination()
            paginated_rounds = paginator.paginate_queryset(historical_rounds, request)

            results = []
            for round_no in paginated_rounds:
                round_approvals = (
                    ERPSignatoryApproval.all_objects
                    .select_related('layer', 'action_by')
                    .prefetch_related('role_approvers')
                    .filter(
                        task_content_type=content_type,
                        task_object_id__in=str_pks,
                        submission_round=round_no,
                    )
                    .order_by('sequence')
                )

                sequence_approvals_map = {}
                for approval in round_approvals:
                    sequence_approvals_map.setdefault(approval.sequence, []).append(approval)

                layers = {}
                for approval in round_approvals:
                    approver = approval.role_approvers.first()
                    layer_final_status = ERPSignatoryApprovalUtils.get_layer_final_status(
                        sequence_approvals_map[approval.sequence]
                    )
                    layer_data = {
                        'pk': approval.pk,
                        'layer_final_status': layer_final_status,
                        'sequence_no': approval.sequence,
                        'status': approval.status,
                        'role': approval.role_type,
                        'sequence_approver_information': {
                            'id': approver.employee_id if approver else approval.approver_employee_id,
                            'full_name': approver.employee_full_name if approver else approval.approver_name,
                            'department_name': approver.employee_department_name if approver else approval.approver_department,
                            'designation_title': approver.employee_designation_title if approver else approval.approver_designation,
                            'comments': approval.comments,
                            'layer_status': approval.status,
                        },
                        'action_by_information': {
                            'full_name': approval.action_by.employee_full_name if approval.action_by else approval.action_by_name,
                            'id': approval.action_by.employee_id if approval.action_by else approval.action_by_employee_id,
                            'department_name': approval.action_by.employee_department_name if approval.action_by else approval.action_by_department,
                            'designation_title': approval.action_by.employee_designation_title if approval.action_by else approval.action_by_designation,
                        } if (approval.action_by or approval.action_by_name) else {},
                        'action_at': localtime(approval.action_at).strftime("%d-%m-%Y %I-%M-%S %p") if approval.action_at else None,
                    }
                    if approval.sequence in layers:
                        layers[approval.sequence].append(layer_data)
                    else:
                        layers[approval.sequence] = [layer_data]

                results.append({'round': round_no, 'layers': layers})

            return paginator.get_paginated_response(results)

        except Exception as e:
            raise serializers.ValidationError(f"Error retrieving signatory history for versions: {str(e)}")

    @staticmethod
    def post_signatory_approval_business_logic(task_content_type: ContentType,task_object_id, actor_employee_id=None):
        from hrm_bridge.utils import is_hrm_bridge_content_type, notify_hrm
        if is_hrm_bridge_content_type(task_content_type):
            # All HRM-side effects (status update, business logic, notifying
            # the submitter/approvers) happen in HRM once it receives this —
            # nothing ERP-local to dispatch to here.
            from hrm_bridge.models import HRMTaskSnapshot
            snapshot = HRMTaskSnapshot.objects.filter(pk=task_object_id).first()
            if snapshot:
                from hrm_bridge.utils import mark_snapshot_status
                # Before notifying: get_main_status reads this, and it is what refuses a
                # second approval of a task whose chain has already resolved.
                mark_snapshot_status(snapshot.pk, 'approved')
                notify_hrm(
                    snapshot.task_type.key, snapshot.hrm_object_id,
                    event='approved', overall_status='Approved', actor=actor_employee_id,
                )
            return

        handler = get_approval_handler(task_content_type.model)
        if handler is not None:
            handler.post_approval_logic(task_object_id)
            return

        # TODO:
        # add lgoic for business logic accoring to content type and sending notifiations to user
        if task_content_type.model == BOQ_BUDGET_VERSION:
            #task object id here is id of boq budget version
            from project_management.budgeting_and_estimation.boq_budgeting_header.utils import BOQBudgetingHeaderUtils
            BOQBudgetingHeaderUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == JOURNAL_ENTRY:
            from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
            JournalEntryUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == ASSET_REQUEST:
            from asset_management.utils.asset_request.asset_request_utils import AssetRequestUtils
            AssetRequestUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == ASSET_RETURN_REQUEST:
            from asset_management.utils.asset_return_request.asset_return_request_utils import AssetReturnRequestUtils
            AssetReturnRequestUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == REQUISITION:
            from requisition_management.utils.requisition_utils import RequisitionUtils
            RequisitionUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == PURCHASE_ORDER:
            from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils
            PurchaseOrderUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == GOODS_RECEIPT_NOTE:
            from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
            GRNApprovalService.post_approval_logic(task_object_id)
        elif task_content_type.model == QC_INSPECTION:
            from inventory_management.quality_control.utils.qc_inspection_service import QCInspectionService
            QCInspectionService.post_approval_logic(task_object_id)
        elif task_content_type.model == MATERIAL_ISSUE:
            from inventory_management.material_issue.utils.material_issue_service import MaterialIssueService
            MaterialIssueService.post_approval_logic(task_object_id)
        elif task_content_type.model == STOCK_TRANSFER:
            from inventory_management.stock_transfer.utils.stock_transfer_service import StockTransferService
            StockTransferService.post_approval_logic(task_object_id)
        elif task_content_type.model == STOCK_ADJUSTMENT:
            from inventory_management.stock_adjustment.utils.stock_adjustment_service import StockAdjustmentService
            StockAdjustmentService.post_approval_logic(task_object_id)
        elif task_content_type.model == OPENING_STOCK:
            from inventory_management.opening_stock.utils.opening_stock_service import OpeningStockService
            OpeningStockService.post_approval_logic(task_object_id)
        elif task_content_type.model == INVENTORY_GL_RECONCILIATION:
            from inventory_management.gl_reconciliation.utils.inventory_reconciliation_service import (
                InventoryReconciliationService,
            )
            InventoryReconciliationService.post_approval_logic(task_object_id)
        elif task_content_type.model == PROCUREMENT_DEBIT_NOTE:
            from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService
            DebitNoteService.post_approval_logic(task_object_id)
        elif task_content_type.model == VENDOR_BILL:
            from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
            VendorBillService.post_approval_logic(task_object_id)
        elif task_content_type.model == SUPPLIER_QUOTATION_COMPARISON:
            from procurement.rfq.utils.quotation_comparison_utils import QuotationComparisonUtils
            QuotationComparisonUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == PAYMENT:
            from accounting.payment_management.utils.payment_approval_utils import PaymentApprovalUtils
            PaymentApprovalUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == RECEIPT and task_content_type.app_label == 'receipt_management':
            from accounting.receipt_management.utils.receipt_approval_utils import ReceiptApprovalUtils
            ReceiptApprovalUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == VENDOR_ADJUSTMENT:
            from procurement.vendor_advance.utils.adjustment_approval_utils import VendorAdjustmentApprovalUtils
            VendorAdjustmentApprovalUtils.post_approval_logic(task_object_id)
        elif task_content_type.model == SCOPE_BASELINE:
            from project_management.planning_and_forecasting.scope_feature.utils import ScopeUtils
            ScopeUtils.post_baseline_approval(task_object_id)
        elif task_content_type.model == SCOPE_CHANGE_REQUEST:
            from project_management.planning_and_forecasting.scope_feature.utils import ScopeUtils
            ScopeUtils.post_cr_approval(task_object_id)
        elif task_content_type.model == BUDGET_VERSION:
            from project_management.planning_and_forecasting.budget_feature.utils import BudgetVersionUtils
            BudgetVersionUtils.post_budget_approval(task_object_id)
        elif task_content_type.model == RISK:
            from project_management.planning_and_forecasting.risk_feature.utils import RiskUtils
            RiskUtils.post_risk_acceptance_approval(task_object_id)
        elif task_content_type.model == RISK_RESPONSE:
            from project_management.planning_and_forecasting.risk_feature.utils import RiskResponseUtils
            RiskResponseUtils.post_response_approval(task_object_id)
        elif task_content_type.model == DECISION_LOG:
            from project_management.planning_and_forecasting.stakeholder_feature.utils import DecisionLogUtils
            DecisionLogUtils.post_decision_approval(task_object_id)
        elif task_content_type.model == NONCONFORMANCE_REPORT:
            from project_management.planning_and_forecasting.quality_feature.utils import NCRUtils
            NCRUtils.post_disposition_approval(task_object_id)
        elif task_content_type.model == AUDIT_FINDING:
            from project_management.planning_and_forecasting.quality_feature.utils import AuditFindingUtils
            AuditFindingUtils.post_finding_approval(task_object_id)
        elif task_content_type.model == CONTRACT:
            from project_management.planning_and_forecasting.construction_contract.utils import ContractUtils
            ContractUtils.post_contract_approval(task_object_id)
        elif task_content_type.model == INTERIM_PAYMENT_CERTIFICATE:
            from project_management.planning_and_forecasting.construction_billing.ipc_utils import IPCUtils
            IPCUtils.post_ipc_approval(task_object_id)
        elif task_content_type.model == WIP_RELIEF_DOCUMENT:
            from project_management.planning_and_forecasting.wip_feature.utils.wip_relief_utils import WIPReliefUtils
            WIPReliefUtils.post_relief_approval(task_object_id)
        elif task_content_type.model == VARIATION_ORDER:
            from project_management.planning_and_forecasting.construction_contract.vo_utils import VariationOrderUtils
            VariationOrderUtils.post_vo_approval(task_object_id)
        elif task_content_type.model == SUBCONTRACTOR_RA_BILL:
            from project_management.planning_and_forecasting.construction_billing.ra_bill_utils import RABillUtils
            RABillUtils.post_ra_approval(task_object_id)

    @staticmethod
    def post_signatory_reject_business_logic(task_content_type: ContentType,task_object_id):
        from hrm_bridge.utils import is_hrm_bridge_content_type, notify_hrm
        if is_hrm_bridge_content_type(task_content_type):
            from hrm_bridge.models import HRMTaskSnapshot
            snapshot = HRMTaskSnapshot.objects.filter(pk=task_object_id).first()
            if snapshot:
                from hrm_bridge.utils import mark_snapshot_status
                mark_snapshot_status(snapshot.pk, 'rejected')
                notify_hrm(
                    snapshot.task_type.key, snapshot.hrm_object_id,
                    event='rejected', overall_status='Rejected',
                )
            return

        # TODO:
        # add lgoic for business logic accoring to content type and sending notifiations to user
        # usually use this for rejection where previously entirely approved, but now rejecting and
        # need to do some logic changing after all
        # can add notify user here FIRST

        handler = get_approval_handler(task_content_type.model)
        if handler is not None:
            handler.post_rejection_logic(task_object_id)
            return

        if task_content_type.model == BOQ_BUDGET_VERSION:
            #task object id here is id of boq budget version
            from project_management.budgeting_and_estimation.boq_budgeting_header.utils import BOQBudgetingHeaderUtils
            BOQBudgetingHeaderUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == JOURNAL_ENTRY:
            from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
            JournalEntryUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == ASSET_REQUEST:
            from asset_management.utils.asset_request.asset_request_utils import AssetRequestUtils
            AssetRequestUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == ASSET_RETURN_REQUEST:
            from asset_management.utils.asset_return_request.asset_return_request_utils import AssetReturnRequestUtils
            AssetReturnRequestUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == REQUISITION:
            from requisition_management.utils.requisition_utils import RequisitionUtils
            RequisitionUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == PURCHASE_ORDER:
            from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils
            PurchaseOrderUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == GOODS_RECEIPT_NOTE:
            from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
            GRNApprovalService.post_rejection_logic(task_object_id)
        elif task_content_type.model == QC_INSPECTION:
            from inventory_management.quality_control.utils.qc_inspection_service import QCInspectionService
            QCInspectionService.post_rejection_logic(task_object_id)
        elif task_content_type.model == MATERIAL_ISSUE:
            from inventory_management.material_issue.utils.material_issue_service import MaterialIssueService
            MaterialIssueService.post_rejection_logic(task_object_id)
        elif task_content_type.model == STOCK_TRANSFER:
            from inventory_management.stock_transfer.utils.stock_transfer_service import StockTransferService
            StockTransferService.post_rejection_logic(task_object_id)
        elif task_content_type.model == STOCK_ADJUSTMENT:
            from inventory_management.stock_adjustment.utils.stock_adjustment_service import StockAdjustmentService
            StockAdjustmentService.post_rejection_logic(task_object_id)
        elif task_content_type.model == OPENING_STOCK:
            from inventory_management.opening_stock.utils.opening_stock_service import OpeningStockService
            OpeningStockService.post_rejection_logic(task_object_id)
        elif task_content_type.model == INVENTORY_GL_RECONCILIATION:
            from inventory_management.gl_reconciliation.utils.inventory_reconciliation_service import (
                InventoryReconciliationService,
            )
            InventoryReconciliationService.post_rejection_logic(task_object_id)
        elif task_content_type.model == PROCUREMENT_DEBIT_NOTE:
            from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService
            DebitNoteService.post_rejection_logic(task_object_id)
        elif task_content_type.model == VENDOR_BILL:
            from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
            VendorBillService.post_rejection_logic(task_object_id)
        elif task_content_type.model == SUPPLIER_QUOTATION_COMPARISON:
            from procurement.rfq.utils.quotation_comparison_utils import QuotationComparisonUtils
            QuotationComparisonUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == PAYMENT:
            from accounting.payment_management.utils.payment_approval_utils import PaymentApprovalUtils
            PaymentApprovalUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == RECEIPT and task_content_type.app_label == 'receipt_management':
            from accounting.receipt_management.utils.receipt_approval_utils import ReceiptApprovalUtils
            ReceiptApprovalUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == VENDOR_ADJUSTMENT:
            from procurement.vendor_advance.utils.adjustment_approval_utils import VendorAdjustmentApprovalUtils
            VendorAdjustmentApprovalUtils.post_rejection_logic(task_object_id)
        elif task_content_type.model == SCOPE_BASELINE:
            from project_management.planning_and_forecasting.scope_feature.utils import ScopeUtils
            ScopeUtils.post_baseline_rejection(task_object_id)
        elif task_content_type.model == SCOPE_CHANGE_REQUEST:
            from project_management.planning_and_forecasting.scope_feature.utils import ScopeUtils
            ScopeUtils.post_cr_rejection(task_object_id)
        elif task_content_type.model == BUDGET_VERSION:
            from project_management.planning_and_forecasting.budget_feature.utils import BudgetVersionUtils
            BudgetVersionUtils.post_budget_rejection(task_object_id)
        elif task_content_type.model == RISK:
            from project_management.planning_and_forecasting.risk_feature.utils import RiskUtils
            RiskUtils.post_risk_acceptance_rejection(task_object_id)
        elif task_content_type.model == RISK_RESPONSE:
            from project_management.planning_and_forecasting.risk_feature.utils import RiskResponseUtils
            RiskResponseUtils.post_response_rejection(task_object_id)
        elif task_content_type.model == DECISION_LOG:
            from project_management.planning_and_forecasting.stakeholder_feature.utils import DecisionLogUtils
            DecisionLogUtils.post_decision_rejection(task_object_id)
        elif task_content_type.model == NONCONFORMANCE_REPORT:
            from project_management.planning_and_forecasting.quality_feature.utils import NCRUtils
            NCRUtils.post_disposition_rejection(task_object_id)
        elif task_content_type.model == AUDIT_FINDING:
            from project_management.planning_and_forecasting.quality_feature.utils import AuditFindingUtils
            AuditFindingUtils.post_finding_rejection(task_object_id)
        elif task_content_type.model == CONTRACT:
            from project_management.planning_and_forecasting.construction_contract.utils import ContractUtils
            ContractUtils.post_contract_rejection(task_object_id)
        elif task_content_type.model == INTERIM_PAYMENT_CERTIFICATE:
            from project_management.planning_and_forecasting.construction_billing.ipc_utils import IPCUtils
            IPCUtils.post_ipc_rejection(task_object_id)
        elif task_content_type.model == WIP_RELIEF_DOCUMENT:
            from project_management.planning_and_forecasting.wip_feature.utils.wip_relief_utils import WIPReliefUtils
            WIPReliefUtils.post_relief_rejection(task_object_id)
        elif task_content_type.model == VARIATION_ORDER:
            from project_management.planning_and_forecasting.construction_contract.vo_utils import VariationOrderUtils
            VariationOrderUtils.post_vo_rejection(task_object_id)
        elif task_content_type.model == SUBCONTRACTOR_RA_BILL:
            from project_management.planning_and_forecasting.construction_billing.ra_bill_utils import RABillUtils
            RABillUtils.post_ra_rejection(task_object_id)

    @staticmethod
    def get_main_status(task_content_type: ContentType,task_object_id):
        from hrm_bridge.utils import is_hrm_bridge_content_type
        if is_hrm_bridge_content_type(task_content_type):
            # Every HRM workflow shares this ContentType — status is read
            # straight off the local snapshot (kept current by HRM's
            # real-time push) instead of a synchronous callback into HRM.
            from hrm_bridge.models import HRMTaskSnapshot
            snapshot = HRMTaskSnapshot.objects.filter(pk=task_object_id).first()
            return snapshot.status if snapshot else 'Unknown'

        handler = get_approval_handler(task_content_type.model)
        if handler is not None:
            return handler.get_main_status(task_object_id)

        if task_content_type.model == BOQ_BUDGET_VERSION:
            from project_management.budgeting_and_estimation.boq_budgeting_header.utils import BOQBudgetingHeaderUtils
            return BOQBudgetingHeaderUtils.get_status_of_boq_budget_version(task_object_id)
        elif task_content_type.model == JOURNAL_ENTRY:
            from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
            return JournalEntryUtils.get_status_of_journal_entry(task_object_id)
        elif task_content_type.model == ASSET_REQUEST:
            from asset_management.utils.asset_request.asset_request_utils import AssetRequestUtils
            return AssetRequestUtils.get_main_status(task_object_id)
        elif task_content_type.model == ASSET_RETURN_REQUEST:
            from asset_management.utils.asset_return_request.asset_return_request_utils import AssetReturnRequestUtils
            return AssetReturnRequestUtils.get_main_status(task_object_id)
        elif task_content_type.model == REQUISITION:
            from requisition_management.utils.requisition_utils import RequisitionUtils
            return RequisitionUtils.get_main_status(task_object_id)
        elif task_content_type.model == PURCHASE_ORDER:
            from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils
            return PurchaseOrderUtils.get_main_status(task_object_id)
        elif task_content_type.model == GOODS_RECEIPT_NOTE:
            from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
            return GRNApprovalService.get_main_status(task_object_id)
        elif task_content_type.model == QC_INSPECTION:
            from inventory_management.quality_control.utils.qc_inspection_service import QCInspectionService
            return QCInspectionService.get_main_status(task_object_id)
        elif task_content_type.model == MATERIAL_ISSUE:
            from inventory_management.material_issue.utils.material_issue_service import MaterialIssueService
            return MaterialIssueService.get_main_status(task_object_id)
        elif task_content_type.model == STOCK_TRANSFER:
            from inventory_management.stock_transfer.utils.stock_transfer_service import StockTransferService
            return StockTransferService.get_main_status(task_object_id)
        elif task_content_type.model == STOCK_ADJUSTMENT:
            from inventory_management.stock_adjustment.utils.stock_adjustment_service import StockAdjustmentService
            return StockAdjustmentService.get_main_status(task_object_id)
        elif task_content_type.model == OPENING_STOCK:
            from inventory_management.opening_stock.utils.opening_stock_service import OpeningStockService
            return OpeningStockService.get_main_status(task_object_id)
        elif task_content_type.model == INVENTORY_GL_RECONCILIATION:
            from inventory_management.gl_reconciliation.utils.inventory_reconciliation_service import (
                InventoryReconciliationService,
            )
            return InventoryReconciliationService.get_main_status(task_object_id)
        elif task_content_type.model == PROCUREMENT_DEBIT_NOTE:
            from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService
            return DebitNoteService.get_main_status(task_object_id)
        elif task_content_type.model == VENDOR_BILL:
            from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
            return VendorBillService.get_main_status(task_object_id)
        elif task_content_type.model == SUPPLIER_QUOTATION_COMPARISON:
            from procurement.rfq.utils.quotation_comparison_utils import QuotationComparisonUtils
            return QuotationComparisonUtils.get_main_status(task_object_id)
        elif task_content_type.model == PAYMENT:
            from accounting.payment_management.utils.payment_approval_utils import PaymentApprovalUtils
            return PaymentApprovalUtils.get_main_status(task_object_id)
        elif task_content_type.model == RECEIPT and task_content_type.app_label == 'receipt_management':
            from accounting.receipt_management.utils.receipt_approval_utils import ReceiptApprovalUtils
            return ReceiptApprovalUtils.get_main_status(task_object_id)
        elif task_content_type.model == VENDOR_ADJUSTMENT:
            from procurement.vendor_advance.utils.adjustment_approval_utils import VendorAdjustmentApprovalUtils
            return VendorAdjustmentApprovalUtils.get_main_status(task_object_id)
        elif task_content_type.model == BUDGET_VERSION:
            from project_management.planning_and_forecasting.budget_feature.utils import BudgetVersionUtils
            return BudgetVersionUtils.get_main_status(task_object_id)
        elif task_content_type.model == RISK:
            from project_management.planning_and_forecasting.risk_feature.utils import RiskUtils
            return RiskUtils.get_main_status(task_object_id)
        elif task_content_type.model == RISK_RESPONSE:
            from project_management.planning_and_forecasting.risk_feature.utils import RiskResponseUtils
            return RiskResponseUtils.get_main_status(task_object_id)
        elif task_content_type.model == NONCONFORMANCE_REPORT:
            from project_management.planning_and_forecasting.quality_feature.utils import NCRUtils
            return NCRUtils.get_main_status(task_object_id)
        elif task_content_type.model == DECISION_LOG:
            from project_management.planning_and_forecasting.stakeholder_feature.utils import DecisionLogUtils
            return DecisionLogUtils.get_main_status(task_object_id)
        elif task_content_type.model == CONTRACT:
            from project_management.planning_and_forecasting.construction_contract.utils import ContractUtils
            return ContractUtils.get_main_status(task_object_id)
        elif task_content_type.model == INTERIM_PAYMENT_CERTIFICATE:
            from project_management.planning_and_forecasting.construction_billing.ipc_utils import IPCUtils
            return IPCUtils.get_main_status(task_object_id)
        elif task_content_type.model == WIP_RELIEF_DOCUMENT:
            from project_management.planning_and_forecasting.wip_feature.utils.wip_relief_utils import WIPReliefUtils
            return WIPReliefUtils.get_main_status(task_object_id)
        elif task_content_type.model == VARIATION_ORDER:
            from project_management.planning_and_forecasting.construction_contract.vo_utils import VariationOrderUtils
            return VariationOrderUtils.get_main_status(task_object_id)
        elif task_content_type.model == SUBCONTRACTOR_RA_BILL:
            from project_management.planning_and_forecasting.construction_billing.ra_bill_utils import RABillUtils
            return RABillUtils.get_main_status(task_object_id)

    @staticmethod
    def get_content_type_list_details(task_content_type: ContentType,task_object_id):
        
        if task_content_type.model == JOURNAL_ENTRY:
            from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
            return JournalEntryUtils.get_list_information_of_journal_entry(task_object_id)

    @staticmethod
    def get_content_type_details(request,task_content_type: ContentType,task_object_id):
        
        if task_content_type.model == JOURNAL_ENTRY:
            from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
            return JournalEntryUtils.get_detail_information_of_journal_entry(request,task_object_id)
