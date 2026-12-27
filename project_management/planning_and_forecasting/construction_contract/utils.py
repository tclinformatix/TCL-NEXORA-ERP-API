"""
Phase 11 · Contract administration service layer.

Holds the business logic for client `Contract`s and their `ContractMilestone`s:
CRUD, signatory submission (draft → submitted → active), and the post-approval /
post-rejection hooks the signatory engine calls. Thin ViewSets delegate here.
Every write is audited via `AuditLogMixin`.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval,NOTIFICATION_APPROVAL_LINK_DICT
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from ..construction_common import _BaseConstructionUtils
from ..common import build_object_history, generate_unique_code
from ..models import Contract, ContractMilestone
from ..serializers.construction_contract_serializer import (
    ContractListSerializer, ContractDetailSerializer, ContractWriteSerializer,
    ContractMilestoneSerializer, ContractMilestoneWriteSerializer,
)
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from sync_consumer.utils import HRMServiceClient
from system_manager.utils.metadata_builder import MetadataBuilder

import logging
logger = logging.getLogger(__name__)

EDITABLE_CONTRACT_STATUSES = {'draft', 'rejected'}


class ContractUtils(_BaseConstructionUtils):
    """Client contract CRUD + signatory lifecycle."""

    @property
    def erp_signatory_approval_utils(self):
        return ERPSignatoryApprovalUtils(self.request)
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        currency = self.request.query_params.get("currency","false")
        cost_center = self.request.query_params.get("cost_center","false")


        if static == "true":
            builder.add_choices("contract_typer_choice",Contract.CONTRACT_TYPE_CHOICES)
            builder.add_choices("status",Contract.STATUS_CHOICES)
            # The milestone form had no source for these and hardcoded its own set,
            # two of which the model rejects. Serve them like every other choice list.
            builder.add_choices("milestone_trigger",ContractMilestone.TRIGGER_CHOICES)
            builder.add_choices("milestone_status",ContractMilestone.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if currency == "true":
            builder.add_currency()
        if cost_center == "true":
            builder.add_cost_center()
        
        return builder.build()
        

    # ---- queries ----
    def _get_contract(self, contract_id):
        contract = (Contract.objects.select_related('project', 'company', 'currency')
                    .filter(pk=contract_id, company__in=self.user_companies).first())
        if not contract:
            raise Contract.DoesNotExist(f"Contract {contract_id} not found or not accessible.")
        return contract

    def fetch(self):
        project_code = self.request.query_params.get('project_code')
        if not project_code:
            raise ValidationError("Project code is required")
        qs = Contract.objects.select_related('project', 'company', 'currency').filter(project__project_code=project_code)
        status_ = self.request.query_params.get('status')
        search = self.request.query_params.get('search')
        if status_:
            qs = qs.filter(status=status_)
        if search:
            qs = qs.filter(Q(contract_no__icontains=search) | Q(title__icontains=search) |
                           Q(client_name__icontains=search))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ContractListSerializer(page, many=True).data)

    def detail(self, contract_id):
        return ContractDetailSerializer(self._get_contract(contract_id),context={'request':self.request}).data

    # ---- writes ----
    @transaction.atomic
    def create(self, payload):
        project = self._resolve_project(payload.get('project'))
        company = self._project_company(project)
        if not company:
            raise ValidationError("Could not resolve the project's company.")
        payload['company'] = company.pk
        if not payload.get('contract_no'):
            payload['contract_no'] = generate_unique_code(Contract, company, 'CON', field='contract_no')
        serializer = ContractWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(created_by=self._current_employee())
        self._log('CREATE', instance, operation="Contract created",
                  additional_context={'event': 'contract_created', 'contract_no': instance.contract_no})
        return ContractDetailSerializer(instance,context={'request':self.request}).data

    @transaction.atomic
    def update(self, contract_id, payload):
        contract = self._get_contract(contract_id)
        if contract.status not in EDITABLE_CONTRACT_STATUSES:
            raise ValidationError(f"Only draft/rejected contracts can be edited (status: {contract.status}).")
        previous = ContractDetailSerializer(contract,context={'request':self.request}).data
        serializer = ContractWriteSerializer(contract, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ContractDetailSerializer(instance,context={'request':self.request}).data),
                  operation="Contract updated")
        return ContractDetailSerializer(instance,context={'request':self.request}).data

    @transaction.atomic
    def delete(self, contract_id):
        contract = self._get_contract(contract_id)
        if contract.status not in EDITABLE_CONTRACT_STATUSES:
            raise ValidationError(f"Only draft/rejected contracts can be deleted (status: {contract.status}).")
        self._log('DELETE', contract, operation="Contract deleted",
                  additional_context={'contract_no': contract.contract_no})
        contract.delete()
        return {'message': 'Contract deleted.'}

    @transaction.atomic
    def submit(self, contract_id):
        contract = self._get_contract(contract_id)
        employee = self._current_employee()
        if contract.status not in EDITABLE_CONTRACT_STATUSES:
            raise ValidationError(f"Only draft/rejected contracts can be submitted (status: {contract.status}).")
        if not contract.contract_value or contract.contract_value <= 0:
            raise ValidationError("Set a positive contract value before submitting.")

        contract.status = 'submitted'
        contract.save(update_fields=['status', 'updated_at'])

        content_type = ContentType.objects.get_for_model(contract)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Contract Approval Required: {contract.contract_no}'
        description = f'Contract No: {contract.contract_no} requires approval.'

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type,
            task_object_id=str(contract.pk),
        ).exists()

        if has_previous_approvals:
            ERPSignatoryApproval.reset_all_approvals(contract)
            ERPSignatoryApproval.notify_current_layer(contract, title, description, model_name)
        else:
            company_ref_id = contract.company.reference_id
            try:
                engine = ERPSignatoryEngine.objects.get(
                    task_content_type=content_type,
                    company__reference_id=company_ref_id,
                    is_active=True, location__isnull=True,
                )
            except ERPSignatoryEngine.DoesNotExist:
                raise ValidationError(
                    "No signatory engine is configured for Contract for this company. "
                    "Set up the approval chain before submitting."
                )
            context = self.erp_signatory_approval_utils._prepare_context(engine, contract,content_type)
            context['project'] = contract.project
            context['submitter'] = employee
            ERPSignatoryApproval.create_approvals_for_task(contract, engine, context)

        self._log('UPDATE', contract, operation="Submitted for approval",
                  additional_context={'event': 'contract_submitted'})
        return {
            'contract_id': str(contract.pk), 'status': contract.status,
            'approval_status': ERPSignatoryApproval.get_task_status(contract),
        }

    # ---- signatory hooks (called by ERPSignatoryApprovalUtils) ----
    @staticmethod
    def _notify(contract: Contract, title: str, description: str):
        notified_by = contract.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_APPROVAL_LINK_DICT.get('Contract')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=contract.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    def get_main_status(task_object_id):
        contract = Contract.objects.get(pk=task_object_id)
        return contract.status.lower()
    
    @staticmethod
    @transaction.atomic
    def post_contract_approval(contract_id):
        contract = Contract.objects.filter(pk=contract_id).first()
        if not contract:
            return
        contract.status = 'active'
        contract.approved_at = now()
        if not contract.original_value:
            contract.original_value = contract.contract_value
        # The hook is handed only the object id, so the approver has to be read back
        # off the approval that just closed the chain — otherwise the contract shows
        # an approval timestamp with nobody against it.
        last_approval = (ERPSignatoryApproval.all_objects
                         .filter(task_content_type=ContentType.objects.get_for_model(contract),
                                 task_object_id=str(contract.pk), status='Approved',
                                 action_by__isnull=False)
                         .order_by('-action_at', '-sequence').first())
        if last_approval:
            contract.approved_by = last_approval.action_by
        contract.save(update_fields=['status', 'approved_at', 'approved_by',
                                     'original_value', 'updated_at'])
        ContractUtils._notify(
            contract,
            title=f'Contract {contract.contract_no} Approved',
            description=f'Contract: {contract.contract_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_contract_rejection(contract_id):
        contract = Contract.objects.filter(pk=contract_id).first()
        if not contract:
            return
        contract.status = 'rejected'
        contract.save(update_fields=['status', 'updated_at'])
        ContractUtils._notify(
            contract,
            title=f'Contract {contract.contract_no} Rejected',
            description=f'Contract: {contract.contract_no} has been rejected.',
        )

    # ---- history ----
    def get_history(self, contract_id):
        contract = self._get_contract(contract_id)
        return build_object_history(contract, {
            'contract_id': str(contract.pk), 'contract_no': contract.contract_no,
            'title': contract.title, 'status': contract.status,
        })


class ContractMilestoneUtils(_BaseConstructionUtils):
    """Contract milestone CRUD."""

    def _get_contract(self, contract_id):
        contract = Contract.objects.filter(pk=contract_id, company__in=self.user_companies).first()
        if not contract:
            raise Contract.DoesNotExist(f"Contract {contract_id} not found or not accessible.")
        return contract

    def _get_milestone(self, milestone_id):
        milestone = (ContractMilestone.objects.select_related('contract')
                     .filter(pk=milestone_id, contract__company__in=self.user_companies).first())
        if not milestone:
            raise ContractMilestone.DoesNotExist(f"Contract milestone {milestone_id} not found.")
        return milestone

    def fetch(self, contract_id):
        contract = self._get_contract(contract_id)
        return ContractMilestoneSerializer(contract.milestones.all(), many=True).data

    @transaction.atomic
    def create(self, contract_id, payload):
        contract = self._get_contract(contract_id)
        serializer = ContractMilestoneWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(contract=contract)
        self._log('CREATE', instance, operation="Contract milestone created",
                  additional_context={'contract_no': contract.contract_no})
        return ContractMilestoneSerializer(instance).data

    @transaction.atomic
    def update(self, milestone_id, payload):
        milestone = self._get_milestone(milestone_id)
        previous = ContractMilestoneSerializer(milestone).data
        serializer = ContractMilestoneWriteSerializer(milestone, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ContractMilestoneSerializer(instance).data),
                  operation="Contract milestone updated")
        return ContractMilestoneSerializer(instance).data

    @transaction.atomic
    def delete(self, milestone_id):
        milestone = self._get_milestone(milestone_id)
        self._log('DELETE', milestone, operation="Contract milestone deleted")
        milestone.delete()
        return {'message': 'Contract milestone deleted.'}
