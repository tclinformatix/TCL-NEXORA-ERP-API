"""
Phase 11 · Variation Order service layer.

`VariationOrderUtils` holds the logic for client variation orders: CRUD + line capture
(draft), signatory submission, and the post-approval / post-rejection hooks. On approval
the hook atomically revises `Contract.contract_value`, applies the lines to the BOQ
(add / omit / rate-change / new-item), and marks the lines applied. Every write is audited.
"""

from decimal import Decimal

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
from ..models import Contract, VariationOrder, VariationOrderLine
from ..serializers.construction_contract_serializer import (
    VariationOrderListSerializer, VariationOrderDetailSerializer, VariationOrderWriteSerializer,
    VariationOrderLineSerializer, VariationOrderLineWriteSerializer,
)
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from sync_consumer.utils import HRMServiceClient
from system_manager.utils.metadata_builder import MetadataBuilder
import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
EDITABLE_VO_STATUSES = {'draft', 'rejected'}


class VariationOrderUtils(_BaseConstructionUtils):
    """Variation order CRUD + signatory lifecycle + BOQ/contract-value application."""

    @property
    def erp_signatory_approval_utils(self):
        return ERPSignatoryApprovalUtils(self.request)

    # ---- queries ----
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        contract = self.request.query_params.get("contract","false")
        project = self.request.query_params.get("project","false")
        scope_change_request = self.request.query_params.get("scope_change_request","false")
        boq_line = self.request.query_params.get("boq_line","false")

        if static == "true":
            builder.add_choices("action",VariationOrderLine.ACTION_CHOICES)
            builder.add_choices("vo_type_choice",VariationOrder.VO_TYPE_CHOICES)
            builder.add_choices("status",VariationOrder.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if contract == "true":
            builder.add_contract()
        if project == "true":
            builder.add_projects()
        if scope_change_request == "true":
            builder.add_scope_change_request()
        if boq_line == "true":
            builder.add_boq_lines()
        
        return builder.build()


    def _get_vo(self, vo_id):
        vo = (VariationOrder.objects.select_related('contract', 'company', 'project')
              .filter(pk=vo_id, company__in=self.user_companies).first())
        if not vo:
            raise VariationOrder.DoesNotExist(f"Variation order {vo_id} not found or not accessible.")
        return vo

    def _get_contract(self, contract_id):
        contract = Contract.objects.filter(pk=contract_id, company__in=self.user_companies).first()
        if not contract:
            raise ValidationError("Contract not found or not accessible.")
        return contract

    def _get_line(self, line_id):
        line = (VariationOrderLine.objects.select_related('variation_order')
                .filter(pk=line_id, variation_order__company__in=self.user_companies).first())
        if not line:
            raise VariationOrderLine.DoesNotExist(f"Variation order line {line_id} not found.")
        return line

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = VariationOrder.objects.select_related('contract').filter(company__id=company_id)
        contract = self.request.query_params.get('contract')
        status_ = self.request.query_params.get('status')
        search = self.request.query_params.get('search')
        if contract:
            qs = qs.filter(contract_id=contract)
        if status_:
            qs = qs.filter(status=status_)
        if search:
            qs = qs.filter(Q(vo_no__icontains=search) | Q(title__icontains=search))
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(VariationOrderListSerializer(page, many=True).data)

    def detail(self, vo_id):
        return VariationOrderDetailSerializer(self._get_vo(vo_id),context={'request':self.request}).data

    def _next_vo_no(self, contract):
        seq = VariationOrder.objects.filter(contract=contract).count() + 1
        return f"VO-{str(seq).zfill(3)}"

    # ---- writes ----
    @transaction.atomic
    def create(self, payload):
        contract = self._get_contract(payload.get('contract'))
        payload['company'] = contract.company_id
        payload['project'] = contract.project_id
        if not payload.get('vo_no'):
            payload['vo_no'] = self._next_vo_no(contract)
        lines = payload.pop('lines', None) or []
        serializer = VariationOrderWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        vo = serializer.save(requested_by=self._current_employee(), created_by=self._current_employee())
        for ln in lines:
            self._create_line(vo, ln)
        self._log('CREATE', vo, operation="Variation order created",
                  additional_context={'event': 'vo_created', 'vo_no': vo.vo_no,
                                      'impact': str(vo.contract_value_impact)})
        return VariationOrderDetailSerializer(vo,context={'request':self.request}).data

    def _create_line(self, vo, payload):
        s = VariationOrderLineWriteSerializer(data=payload)
        s.is_valid(raise_exception=True)
        return s.save(variation_order=vo)

    @transaction.atomic
    def update(self, vo_id, payload):
        vo = self._get_vo(vo_id)
        if vo.status not in EDITABLE_VO_STATUSES:
            raise ValidationError(f"Only draft/rejected variation orders can be edited (status: {vo.status}).")
        previous = VariationOrderDetailSerializer(vo,context={'request':self.request}).data
        serializer = VariationOrderWriteSerializer(vo, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, VariationOrderDetailSerializer(instance,context={'request':self.request}).data),
                  operation="Variation order updated")
        return VariationOrderDetailSerializer(instance,context={'request':self.request}).data

    @transaction.atomic
    def delete(self, vo_id):
        vo = self._get_vo(vo_id)
        if vo.status not in EDITABLE_VO_STATUSES:
            raise ValidationError(f"Only draft/rejected variation orders can be deleted (status: {vo.status}).")
        self._log('DELETE', vo, operation="Variation order deleted", additional_context={'vo_no': vo.vo_no})
        vo.delete()
        return {'message': 'Variation order deleted.'}

    # ---- line management (draft/rejected only) ----
    def fetch_lines(self, vo_id):
        vo = self._get_vo(vo_id)
        qs = vo.lines.all().order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(VariationOrderLineSerializer(page, many=True).data)

    @transaction.atomic
    def add_line(self, vo_id, payload):
        vo = self._get_vo(vo_id)
        if vo.status not in EDITABLE_VO_STATUSES:
            raise ValidationError("Lines can only change before approval.")
        line = self._create_line(vo, payload)
        self._log('UPDATE', vo, operation="Variation order line added",
                  additional_context={'vo_no': vo.vo_no, 'action': line.action})
        return VariationOrderLineSerializer(line).data

    @transaction.atomic
    def update_line(self, line_id, payload):
        line = self._get_line(line_id)
        if line.variation_order.status not in EDITABLE_VO_STATUSES:
            raise ValidationError("Lines can only change before approval.")
        previous = VariationOrderLineSerializer(line).data
        serializer = VariationOrderLineWriteSerializer(line, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, VariationOrderLineSerializer(instance).data),
                  operation="Variation order line updated",
                  additional_context={'vo_no': line.variation_order.vo_no})
        return VariationOrderLineSerializer(instance).data

    @transaction.atomic
    def delete_line(self, line_id):
        line = self._get_line(line_id)
        if line.variation_order.status not in EDITABLE_VO_STATUSES:
            raise ValidationError("Lines can only change before approval.")
        vo = line.variation_order
        line.delete()
        self._log('UPDATE', vo, operation="Variation order line deleted", additional_context={'vo_no': vo.vo_no})
        return {'message': 'Variation order line deleted.'}

    def get_line_history(self, line_id):
        line = self._get_line(line_id)
        return build_object_history(line, {
            'line_id': str(line.pk), 'vo_id': str(line.variation_order_id),
            'action': line.action, 'amount': str(line.amount),
        })

    @transaction.atomic
    def submit(self, vo_id):
        vo = self._get_vo(vo_id)
        employee = self._current_employee()
        if vo.status not in EDITABLE_VO_STATUSES:
            raise ValidationError(f"Only draft/rejected variation orders can be submitted (status: {vo.status}).")
        vo.status = 'submitted'
        vo.save(update_fields=['status', 'updated_at'])

        content_type = ContentType.objects.get_for_model(vo)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Variation Order Approval Required: {vo.vo_no}'
        description = f'Variation Order: {vo.vo_no} requires approval.'

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type,
            task_object_id=str(vo.pk),
        ).exists()

        if has_previous_approvals:
            ERPSignatoryApproval.reset_all_approvals(vo)
            ERPSignatoryApproval.notify_current_layer(vo, title, description, model_name)
        else:
            company_ref_id = vo.company.reference_id
            try:
                engine = ERPSignatoryEngine.objects.get(
                    task_content_type=content_type,
                    company__reference_id=company_ref_id,
                    is_active=True, location__isnull=True,
                )
            except ERPSignatoryEngine.DoesNotExist:
                raise ValidationError(
                    "No signatory engine is configured for Variation Order for this company. "
                    "Set up the approval chain before submitting."
                )
            context = self.erp_signatory_approval_utils._prepare_context(engine, vo,content_type)
            context['submitter'] = employee
            ERPSignatoryApproval.create_approvals_for_task(vo, engine, context)

        self._log('UPDATE', vo, operation="Variation order submitted for approval",
                  additional_context={'event': 'vo_submitted'})
        return {'vo_id': str(vo.pk), 'status': vo.status,
                'approval_status': ERPSignatoryApproval.get_task_status(vo)}

    # ---- signatory hooks ----
    @staticmethod
    def _notify(vo: VariationOrder, title: str, description: str):
        notified_by = vo.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_APPROVAL_LINK_DICT.get('Variation Order')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=vo.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    @transaction.atomic
    def post_vo_approval(vo_id):
        """On approval: revise contract value, apply lines to BOQ, mark implemented."""
        vo = (VariationOrder.objects.select_related('contract').prefetch_related('lines__boq_line')
              .filter(pk=vo_id).first())
        if not vo or vo.status == 'implemented':
            return
        contract = vo.contract
        new_value = (contract.contract_value or _ZERO) + (vo.contract_value_impact or _ZERO)
        if new_value < _ZERO:
            raise ValidationError("Variation order would make the contract value negative.")
        contract.contract_value = new_value
        contract.save(update_fields=['contract_value', 'updated_at'])

        for line in vo.lines.all():
            VariationOrderUtils._apply_line_to_boq(line, contract)
            line.applied = True
            line.save(update_fields=['applied'])

        vo.status = 'implemented'
        vo.revised_contract_value = new_value
        vo.decided_at = now()
        vo.save(update_fields=['status', 'revised_contract_value', 'decided_at', 'updated_at'])
        VariationOrderUtils._notify(
            vo,
            title=f'Variation Order {vo.vo_no} Approved',
            description=f'Variation Order: {vo.vo_no} has been approved.',
        )

    @staticmethod
    def _apply_line_to_boq(line, contract):
        """Apply one VO line to the BOQ (add / omit / rate-change / new-item)."""
        boq = line.boq_line
        if line.action == 'new_item':
            VariationOrderUtils._create_boq_item(line, contract)
            return
        if boq is None:
            raise ValidationError(f"Variation line {line.pk} ({line.action}) has no BOQ line to apply.")
        if line.action == 'rate_change':
            boq.rate = line.rate
        elif line.action == 'add':
            boq.quantity = (boq.quantity or _ZERO) + (line.quantity or _ZERO)
        elif line.action == 'omit':
            boq.quantity = max((boq.quantity or _ZERO) - (line.quantity or _ZERO), _ZERO)
        boq.estimated_cost = (boq.quantity or _ZERO) * (boq.rate or _ZERO)
        boq.save(update_fields=['quantity', 'rate', 'estimated_cost', 'updated_at'])

    @staticmethod
    def _create_boq_item(line, contract):
        """Create a new BOQ header line item from new_item_payload (extra item)."""
        from project_management.boq_management.models import BOQHeaderLineItem, BOQHeader
        from inventory_management.models import UnitOfMeasure
        payload = line.new_item_payload or {}
        boq_header_id = payload.get('boq_header')
        unit_id = payload.get('unit')
        if not boq_header_id or not unit_id:
            raise ValidationError(
                "new_item variation line needs new_item_payload with 'boq_header' and 'unit' ids."
            )
        qty = Decimal(str(payload.get('quantity', line.quantity or 0)))
        rate = Decimal(str(payload.get('rate', line.rate or 0)))
        BOQHeaderLineItem.objects.create(
            boq_header=BOQHeader.objects.get(pk=boq_header_id),
            unit=UnitOfMeasure.objects.get(pk=unit_id),
            code=payload.get('code') or None,
            description=payload.get('description', f"Extra item — VO {line.variation_order.vo_no}"),
            item_name=payload.get('item_name', ''),
            quantity=qty, rate=rate, estimated_cost=qty * rate,
        )

    @staticmethod
    def get_main_status(task_object_id):
        vo = VariationOrder.objects.get(pk=task_object_id)
        return vo.status.lower()

    @staticmethod
    @transaction.atomic
    def post_vo_rejection(vo_id):
        vo = VariationOrder.objects.filter(pk=vo_id).first()
        if not vo:
            return
        vo.status = 'rejected'
        vo.decided_at = now()
        vo.save(update_fields=['status', 'decided_at', 'updated_at'])
        VariationOrderUtils._notify(
            vo,
            title=f'Variation Order {vo.vo_no} Rejected',
            description=f'Variation Order: {vo.vo_no} has been rejected.',
        )

    # ---- history ----
    def get_history(self, vo_id):
        vo = self._get_vo(vo_id)
        return build_object_history(vo, {
            'vo_id': str(vo.pk), 'vo_no': vo.vo_no, 'status': vo.status,
            'contract_value_impact': str(vo.contract_value_impact),
        })
