"""
Phase 11 · WIP Relief service layer.

`WIPReliefUtils` drives the explicit WIP→COGS relief document: CRUD (draft),
signatory submission, the post-approval / post-rejection hooks the signatory engine
calls, and reversal. On approval it posts `Dr COGS / Cr WIP` via
`WIPReliefPostingService` and decrements the WIP subledger via
`WIPPostingService.relieve` (single relief path; F2's POC run reuses it). Every write
is audited via `AuditLogMixin`.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from project_management.planning_and_forecasting.construction_common import _BaseConstructionUtils
from project_management.planning_and_forecasting.common import build_object_history, generate_unique_code
from project_management.planning_and_forecasting.models import WIPReliefDocument, WIPReliefLine
from project_management.planning_and_forecasting.serializers.wip_serializer import (
    WIPReliefListSerializer, WIPReliefDetailSerializer,
)
from .wip_posting_service import WIPPostingService
from .wip_relief_posting_service import WIPReliefPostingService

import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
EDITABLE_RELIEF_STATUSES = {'draft', 'rejected'}


class WIPReliefUtils(_BaseConstructionUtils):
    """WIP relief document CRUD + signatory lifecycle + reversal."""

    @property
    def erp_signatory_approval_utils(self):
        return ERPSignatoryApprovalUtils(self.request)

    # ---- queries ----
    def _get_doc(self, doc_id):
        doc = (WIPReliefDocument.objects.select_related('project', 'company', 'contract')
               .filter(pk=doc_id, company__in=self.user_companies).first())
        if not doc:
            raise WIPReliefDocument.DoesNotExist(f"WIP relief {doc_id} not found or not accessible.")
        return doc

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = WIPReliefDocument.objects.select_related('project', 'company').filter(company__id=company_id)
        project = self.request.query_params.get('project_code')
        status_ = self.request.query_params.get('status')
        if project:
            qs = qs.filter(project__project_code=project)
        if status_:
            qs = qs.filter(status=status_)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(WIPReliefListSerializer(page, many=True).data)

    def detail(self, doc_id):
        return WIPReliefDetailSerializer(self._get_doc(doc_id)).data

    # ---- writes ----
    @transaction.atomic
    def create(self, payload):
        project = self._resolve_project(payload.get('project'))
        company = self._project_company(project)
        if not company:
            raise ValidationError("Could not resolve the project's company.")
        lines = payload.get('lines') or []
        if not lines:
            raise ValidationError("Add at least one relief line.")

        total = _ZERO
        clean_lines = []
        for ln in lines:
            amount = Decimal(str(ln.get('amount_base') or 0))
            if amount <= _ZERO:
                raise ValidationError("Each relief line amount must be greater than zero.")
            total += amount
            clean_lines.append({
                'cost_center_id': ln.get('cost_center'),
                'item_category_id': ln.get('item_category'),
                'amount_base': amount,
            })

        doc = WIPReliefDocument.objects.create(
            company=company, project=project, contract_id=payload.get('contract'),
            relief_no=generate_unique_code(WIPReliefDocument, company, 'WIPR', field='relief_no'),
            trigger=payload.get('trigger', 'manual'),
            relief_date=payload.get('relief_date') or now().date(),
            narration=payload.get('narration', ''),
            total_amount_base=total, status='draft', created_by=self._current_employee(),
        )
        WIPReliefLine.objects.bulk_create([
            WIPReliefLine(document=doc, **cl) for cl in clean_lines
        ])
        self._log('CREATE', doc, operation="WIP relief created",
                  additional_context={'event': 'wip_relief_created', 'relief_no': doc.relief_no,
                                      'total': str(total)})
        return WIPReliefDetailSerializer(doc).data

    @transaction.atomic
    def delete(self, doc_id):
        doc = self._get_doc(doc_id)
        if doc.status not in EDITABLE_RELIEF_STATUSES:
            raise ValidationError(f"Only draft/rejected relief documents can be deleted (status: {doc.status}).")
        self._log('DELETE', doc, operation="WIP relief deleted", additional_context={'relief_no': doc.relief_no})
        doc.delete()
        return {'message': 'WIP relief deleted.'}

    @transaction.atomic
    def submit(self, doc_id):
        doc = self._get_doc(doc_id)
        if doc.status not in EDITABLE_RELIEF_STATUSES:
            raise ValidationError(f"Only draft/rejected relief documents can be submitted (status: {doc.status}).")
        content_type = SystemManager._get_content_type("WIPReliefDocument")
        try:
            engine = ERPSignatoryEngine.objects.get(company=doc.company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No signatory engine configured for WIP relief approval for this company.")
        doc.status = 'submitted'
        doc.save(update_fields=['status', 'updated_at'])
        self.erp_signatory_approval_utils.create_approvals_for_task({
            'signatory_engine_id': engine.pk,
            'task_object_id': doc.pk,
            'model_name': 'WIPReliefDocument',
        })
        self._log('UPDATE', doc, operation="WIP relief submitted for approval",
                  additional_context={'event': 'wip_relief_submitted'})
        return {'relief_id': str(doc.pk), 'status': doc.status,
                'approval_status': ERPSignatoryApproval.get_task_status(doc)}

    @transaction.atomic
    def reverse(self, doc_id):
        doc = self._get_doc(doc_id)
        if doc.status != 'approved':
            raise ValidationError("Only an approved WIP relief can be reversed.")
        if doc.journal_entry_id:
            WIPReliefPostingService().post_reversal_journal(
                doc, reversal_date=now().date(), reason=f"Reversal of WIP relief {doc.relief_no}")
        WIPPostingService().reverse_relief(doc, employee=self._current_employee())
        doc.status = 'reversed'
        doc.save(update_fields=['status', 'updated_at'])
        self._log('UPDATE', doc, operation="WIP relief reversed",
                  additional_context={'event': 'wip_relief_reversed', 'relief_no': doc.relief_no})
        return WIPReliefDetailSerializer(doc).data

    # ---- signatory hooks ----
    @staticmethod
    @transaction.atomic
    def post_relief_approval(doc_id):
        """On final approval: post Dr COGS / Cr WIP, relieve the subledger, link the entry."""
        doc = (WIPReliefDocument.objects.select_related('contract', 'company', 'project')
               .filter(pk=doc_id).first())
        if not doc or doc.status == 'approved':
            return
        entry = WIPReliefPostingService().post_relief_journal(doc)
        WIPPostingService().relieve(doc, journal_entry=entry, employee=None)
        doc.journal_entry = entry
        doc.status = 'approved'
        doc.approved_at = now()
        doc.save(update_fields=['journal_entry', 'status', 'approved_at', 'updated_at'])

    @staticmethod
    @transaction.atomic
    def post_relief_rejection(doc_id):
        doc = WIPReliefDocument.objects.filter(pk=doc_id).first()
        if not doc:
            return
        doc.status = 'rejected'
        doc.save(update_fields=['status', 'updated_at'])

    # ---- history ----
    def get_history(self, doc_id):
        doc = self._get_doc(doc_id)
        return build_object_history(doc, {
            'relief_id': str(doc.pk), 'relief_no': doc.relief_no,
            'status': doc.status, 'total_amount_base': str(doc.total_amount_base),
        })
