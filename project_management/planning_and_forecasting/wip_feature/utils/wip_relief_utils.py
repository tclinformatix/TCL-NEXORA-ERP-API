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
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval,NOTIFICATION_APPROVAL_LINK_DICT
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from project_management.planning_and_forecasting.construction_common import _BaseConstructionUtils
from project_management.planning_and_forecasting.common import build_object_history, generate_unique_code
from project_management.planning_and_forecasting.models import WIPReliefDocument, WIPReliefLine
from project_management.planning_and_forecasting.serializers.wip_serializer import (
    WIPReliefListSerializer, WIPReliefDetailSerializer, WIPReliefLineSerializer,
)
from .wip_posting_service import WIPPostingService
from .wip_relief_posting_service import WIPReliefPostingService
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient
import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
EDITABLE_RELIEF_STATUSES = {'draft', 'rejected'}


class WIPReliefUtils(_BaseConstructionUtils):
    """WIP relief document CRUD + signatory lifecycle + reversal."""

    @property
    def erp_signatory_approval_utils(self):
        return ERPSignatoryApprovalUtils(self.request)
    
    def utils(self):

        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        contract = self.request.query_params.get("contract","false")
        journal_entry = self.request.query_params.get("journal_entry","false")
        content_type = self.request.query_params.get("content_type","false")
        cost_center = self.request.query_params.get("cost_center","false")
        item_category = self.request.query_params.get("item_category","false")


        if static == "true":
            builder.add_choices("status",WIPReliefDocument.STATUS_CHOICES)
            builder.add_choices("trigger_choice",WIPReliefDocument.TRIGGER_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if contract == "true":
            builder.add_contract()
        if journal_entry == "true":
            builder.add_journal_entry()
        if content_type == "true":
            builder.add_content_type()
        if cost_center == "true":
            builder.add_cost_center()
        if item_category == "true":
            builder.add_item_category()
        
        return builder.build()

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
        return WIPReliefDetailSerializer(self._get_doc(doc_id),context={'request':self.request}).data

    def lines(self, doc_id):
        doc = self._get_doc(doc_id)
        qs = WIPReliefLine.objects.select_related('cost_center', 'item_category').filter(document=doc)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(WIPReliefLineSerializer(page, many=True).data)

    def _get_line(self, line_id):
        line = (WIPReliefLine.objects.select_related('document')
                .filter(pk=line_id, document__company__in=self.user_companies).first())
        if not line:
            raise WIPReliefLine.DoesNotExist(f"WIP relief line {line_id} not found.")
        return line

    def get_line(self, line_id):
        return WIPReliefLineSerializer(self._get_line(line_id)).data

    @transaction.atomic
    def add_line(self, doc_id, payload):
        doc = self._get_doc(doc_id)
        if doc.status not in EDITABLE_RELIEF_STATUSES:
            raise ValidationError(f"Cannot change lines on a relief document with status: {doc.status}.")
        amount = Decimal(str(payload.get('amount_base') or 0))
        if amount <= _ZERO:
            raise ValidationError("Relief line amount must be greater than zero.")
        line = WIPReliefLine.objects.create(
            document=doc, cost_center_id=payload.get('cost_center'),
            item_category_id=payload.get('item_category'), amount_base=amount,
        )
        doc.total_amount_base = (doc.total_amount_base or _ZERO) + amount
        doc.save(update_fields=['total_amount_base', 'updated_at'])
        self._log('UPDATE', doc, operation="WIP relief line added",
                  additional_context={'event': 'wip_relief_line_added', 'line_id': str(line.pk)})
        return WIPReliefLineSerializer(line).data

    @transaction.atomic
    def update_line(self, line_id, payload):
        line = self._get_line(line_id)
        doc = line.document
        if doc.status not in EDITABLE_RELIEF_STATUSES:
            raise ValidationError(f"Cannot change lines on a relief document with status: {doc.status}.")
        previous_amount = line.amount_base
        if 'cost_center' in payload:
            line.cost_center_id = payload['cost_center']
        if 'item_category' in payload:
            line.item_category_id = payload['item_category']
        if 'amount_base' in payload:
            amount = Decimal(str(payload.get('amount_base') or 0))
            if amount <= _ZERO:
                raise ValidationError("Relief line amount must be greater than zero.")
            line.amount_base = amount
        line.save()
        if line.amount_base != previous_amount:
            doc.total_amount_base = (doc.total_amount_base or _ZERO) - previous_amount + line.amount_base
            doc.save(update_fields=['total_amount_base', 'updated_at'])
        self._log('UPDATE', doc, operation="WIP relief line updated",
                  additional_context={'event': 'wip_relief_line_updated', 'line_id': str(line.pk)})
        return WIPReliefLineSerializer(line).data

    @transaction.atomic
    def delete_line(self, line_id):
        line = self._get_line(line_id)
        doc = line.document
        if doc.status not in EDITABLE_RELIEF_STATUSES:
            raise ValidationError(f"Cannot change lines on a relief document with status: {doc.status}.")
        amount = line.amount_base
        line.delete()
        doc.total_amount_base = (doc.total_amount_base or _ZERO) - amount
        doc.save(update_fields=['total_amount_base', 'updated_at'])
        self._log('UPDATE', doc, operation="WIP relief line deleted",
                  additional_context={'event': 'wip_relief_line_deleted', 'line_id': str(line_id)})
        return {'message': 'WIP relief line deleted.'}

    def get_line_history(self, line_id):
        line = self._get_line(line_id)
        return build_object_history(line, {
            'line_id': str(line.pk), 'document_id': str(line.document_id), 'amount_base': str(line.amount_base),
        })

    # ---- writes ----
    @transaction.atomic
    def create(self, payload):
        project = self._resolve_project(payload.get('project'))
        company = self._project_company(project)
        if not company:
            raise ValidationError("Could not resolve the project's company.")

        doc = WIPReliefDocument.objects.create(
            company=company, project=project, contract_id=payload.get('contract'),
            relief_no=generate_unique_code(WIPReliefDocument, company, 'WIPR', field='relief_no'),
            trigger=payload.get('trigger', 'manual'),
            relief_date=payload.get('relief_date') or now().date(),
            narration=payload.get('narration', ''),
            total_amount_base=_ZERO, status='draft', created_by=self._current_employee(),
        )
        self._log('CREATE', doc, operation="WIP relief created",
                  additional_context={'event': 'wip_relief_created', 'relief_no': doc.relief_no})
        return WIPReliefDetailSerializer(doc,context={'request':self.request}).data

    @transaction.atomic
    def update(self, doc_id, payload):
        doc = self._get_doc(doc_id)
        if doc.status not in EDITABLE_RELIEF_STATUSES:
            raise ValidationError(f"Only draft/rejected relief documents can be updated (status: {doc.status}).")
        previous = WIPReliefDetailSerializer(doc, context={'request': self.request}).data
        if 'trigger' in payload:
            doc.trigger = payload['trigger']
        if payload.get('relief_date'):
            # NOT NULL. An empty value on an edit means "unchanged"; taking the
            # key's presence as permission wrote the None into the column.
            doc.relief_date = payload['relief_date']
        if 'narration' in payload:
            doc.narration = payload['narration']
        if 'contract' in payload:
            doc.contract_id = payload['contract']
        doc.save(update_fields=['trigger', 'relief_date', 'narration', 'contract', 'updated_at'])
        self._log('UPDATE', doc,
                  changes=self._changes(previous, WIPReliefDetailSerializer(doc, context={'request': self.request}).data),
                  operation="WIP relief updated")
        return WIPReliefDetailSerializer(doc, context={'request': self.request}).data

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
        doc.status = 'submitted'
        doc.save(update_fields=['status', 'updated_at'])

        content_type = ContentType.objects.get_for_model(doc)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'WIP Relief Document Approval Required: {doc.relief_no}'
        description = f'WIP Relief Document: {doc.relief_no} requires approval.'

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type,
            task_object_id=str(doc.pk),
        ).exists()

        if has_previous_approvals:
            ERPSignatoryApproval.reset_all_approvals(doc)
            ERPSignatoryApproval.notify_current_layer(doc, title, description, model_name)
        else:
            company_ref_id = doc.company.reference_id
            try:
                engine = ERPSignatoryEngine.objects.get(
                    task_content_type=content_type,
                    company__reference_id=company_ref_id,
                    is_active=True, location__isnull=True,
                )
            except ERPSignatoryEngine.DoesNotExist:
                raise ValidationError(
                    "No signatory engine is configured for WIP Relief for this company. "
                    "Set up the approval chain before submitting."
                )
            context = self.erp_signatory_approval_utils._prepare_context(engine, doc,content_type)
            ERPSignatoryApproval.create_approvals_for_task(doc, engine, context)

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
        return WIPReliefDetailSerializer(doc,context={'request':self.request}).data

    # ---- signatory hooks ----

    @staticmethod
    def _notify(doc: WIPReliefDocument, title: str, description: str):
        notified_by = doc.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_APPROVAL_LINK_DICT.get('WIP Relief Document')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=doc.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    def get_main_status(task_object_id):
        doc = WIPReliefDocument.objects.get(pk=task_object_id)
        return doc.status.lower()

    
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
        WIPReliefUtils._notify(
            doc,
            title=f'WIP Relief Document {doc.relief_no} Approved',
            description=f'WIP Relief Document: {doc.relief_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_relief_rejection(doc_id):
        doc = WIPReliefDocument.objects.filter(pk=doc_id).first()
        if not doc:
            return
        doc.status = 'rejected'
        doc.save(update_fields=['status', 'updated_at'])
        WIPReliefUtils._notify(
            doc,
            title=f'WIP Relief Document {doc.relief_no} Rejected',
            description=f'WIP Relief Document: {doc.relief_no} has been rejected.',
        )

    # ---- history ----
    def get_history(self, doc_id):
        doc = self._get_doc(doc_id)
        return build_object_history(doc, {
            'relief_id': str(doc.pk), 'relief_no': doc.relief_no,
            'status': doc.status, 'total_amount_base': str(doc.total_amount_base),
        })
