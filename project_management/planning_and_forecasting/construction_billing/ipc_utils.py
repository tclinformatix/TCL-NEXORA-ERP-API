"""
Phase 11 · Interim Payment Certificate service layer (client billing / AR).

IPCUtils computes an IPC from selected verified `WorkMeasurement`s (gross + escalation
− retention − advance recovery + vat → net), runs it through the signatory engine, and
on certification posts `Dr AR / Cr Revenue` via `IPCPostingService`, marks measurements
billed, and writes the retention ledger + advance recovery. Every write is audited.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils.timezone import now

from accounting.receipt_management.utils.receipt_service import ReceiptService

from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval,NOTIFICATION_APPROVAL_LINK_DICT
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from ..construction_common import _BaseConstructionUtils
from ..common import build_object_history
from ..models import (
    Contract, WorkMeasurement, InterimPaymentCertificate, BillingMeasurement,
    RetentionLedger, AdvancePayment, AdvanceRecoverySchedule,
)
from ..engine_core.construction.ipc import compute_ipc
from ..engine_core.construction.retention import retention_for_bill, advance_recovery_for_bill
from .ipc_posting_service import IPCPostingService
from ..serializers.construction_billing_serializer import (
    IPCListSerializer, IPCDetailSerializer,
)
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from sync_consumer.utils import HRMServiceClient
from system_manager.utils.metadata_builder import MetadataBuilder
from accounting.receipt_management.models import ReceiptMethod

import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
EDITABLE_IPC_STATUSES = {'draft', 'rejected'}


class IPCUtils(_BaseConstructionUtils):

    @property
    def erp_signatory_approval_utils(self):
        return ERPSignatoryApprovalUtils(self.request)

    # ---- queries ----
    def _get_ipc(self, ipc_id):
        ipc = (InterimPaymentCertificate.objects.select_related('contract', 'company')
               .filter(pk=ipc_id, company__in=self.user_companies).first())
        if not ipc:
            raise InterimPaymentCertificate.DoesNotExist(f"IPC {ipc_id} not found or not accessible.")
        return ipc

    def _get_contract(self, contract_id):
        contract = Contract.objects.filter(pk=contract_id, company__in=self.user_companies).first()
        if not contract:
            raise ValidationError("Contract not found or not accessible.")
        return contract
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        contract = self.request.query_params.get("contract","false")
        receipt = self.request.query_params.get("receipt","false")
        journal_entry = self.request.query_params.get("journal_entry","false")
        bank_account = self.request.query_params.get("bank_account","false")
        account = self.request.query_params.get("account","false")
        currency = self.request.query_params.get("currency","false")
        cost_center = self.request.query_params.get("cost_center","false")
        subsidiary_entity = self.request.query_params.get("subsidiary_entity","false")
        measurement = self.request.query_params.get("measurement","false")

        
        if static == "true":
            builder.add_choices("receipt_method",ReceiptMethod.choices)
            builder.add_choices("status",InterimPaymentCertificate.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if contract == "true":
            builder.add_contract()
        if receipt == "true":
            builder.add_receipt()
        if journal_entry == "true":
            builder.add_journal_entry()
        if bank_account == "true":
            builder.add_bank_account()
        if account == "true":
            builder.add_account()
        if currency == "true":
            builder.add_currency()
        if cost_center == "true":
            builder.add_cost_center()
        if subsidiary_entity == "true":
            builder.add_subsidiary_entity()
        if measurement == "true":
            builder.add_measurement()
        

        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = InterimPaymentCertificate.objects.select_related('contract').filter(company__id=company_id)
        contract = self.request.query_params.get('contract')
        status_ = self.request.query_params.get('status')
        if contract:
            qs = qs.filter(contract_id=contract)
        if status_:
            qs = qs.filter(status=status_)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(IPCListSerializer(page, many=True).data)

    def detail(self, ipc_id):
        return IPCDetailSerializer(self._get_ipc(ipc_id),context={'request':self.request}).data

    def _next_ipc_no(self, contract):
        seq = InterimPaymentCertificate.objects.filter(contract=contract).count() + 1
        return f"IPC-{str(seq).zfill(3)}"

    # ---- create (compute the certificate) ----
    @transaction.atomic
    def create(self, payload):
        contract = self._get_contract(payload.get('contract'))
        measurement_ids = payload.get('measurements') or []
        if not measurement_ids:
            raise ValidationError("Select at least one verified measurement to bill.")

        measurements = list(
            WorkMeasurement.objects.filter(
                pk__in=measurement_ids, project=contract.project, status='verified',
            )
        )
        if len(measurements) != len(set(str(m) for m in measurement_ids)):
            raise ValidationError("Some measurements are missing, not verified, or not on this contract's project.")

        gross = sum((m.measured_value or _ZERO for m in measurements), _ZERO)
        escalation = Decimal(str(payload.get('escalation_amount') or 0))
        vat = Decimal(str(payload.get('vat_amount') or 0))
        tax = Decimal(str(payload.get('tax_amount') or 0))  # client-withheld tax at source (AIT/TDS)

        prior = InterimPaymentCertificate.objects.filter(
            contract=contract, status__in=['certified', 'invoiced', 'received'],
        )
        previous_cum_value = prior.aggregate(s=Sum('gross_work_value'))['s'] or _ZERO
        prior_retention = prior.aggregate(s=Sum('retention_amount'))['s'] or _ZERO

        retention = retention_for_bill(
            gross, contract.retention_pct,
            prior_cumulative_retention=prior_retention,
            contract_value=contract.contract_value, retention_cap_pct=contract.retention_cap_pct,
        )

        advance = (AdvancePayment.objects.filter(contract=contract, advance_type='mobilization')
                   .exclude(status='recovered').order_by('created_at').first())
        advance_recovery = _ZERO
        if advance and contract.advance_recovery_pct:
            advance_recovery = advance_recovery_for_bill(
                gross, contract.advance_recovery_pct, outstanding_balance=advance.balance,
            )

        amounts = compute_ipc(gross, escalation=escalation, retention=retention,
                              advance_recovery=advance_recovery, vat=vat, tax=tax)

        ipc = InterimPaymentCertificate.objects.create(
            company=contract.company, contract=contract,
            ipc_no=self._next_ipc_no(contract),
            period_from=payload.get('period_from') or None,
            period_to=payload.get('period_to') or None,
            gross_work_value=amounts['gross_work_value'],
            escalation_amount=amounts['escalation_amount'],
            retention_amount=amounts['retention_amount'],
            advance_recovery_amount=amounts['advance_recovery_amount'],
            vat_amount=amounts['vat_amount'],
            tax_amount=amounts['tax_amount'],
            previous_cum_value=previous_cum_value,
            net_certified_amount=amounts['net_certified_amount'],
            status='draft', created_by=self._current_employee(),
        )
        for m in measurements:
            BillingMeasurement.objects.create(
                work_measurement=m, ipc=ipc,
                billed_qty=m.current_qty or _ZERO, billed_value=m.measured_value or _ZERO,
            )
        self._log('CREATE', ipc, operation="IPC created",
                  additional_context={'event': 'ipc_created', 'ipc_no': ipc.ipc_no,
                                      'gross': str(gross), 'net': str(amounts['net_certified_amount'])})
        return IPCDetailSerializer(ipc,context={'request':self.request}).data

    # ---- edit (recompute the certificate) ----
    @transaction.atomic
    def update(self, ipc_id, payload):
        ipc = self._get_ipc(ipc_id)
        if ipc.status not in EDITABLE_IPC_STATUSES:
            raise ValidationError(f"Only draft/rejected IPCs can be edited (status: {ipc.status}).")
        contract = ipc.contract

        measurement_ids = payload.get('measurements') or []
        if not measurement_ids:
            raise ValidationError("Select at least one verified measurement to bill.")

        measurements = list(
            WorkMeasurement.objects.filter(
                pk__in=measurement_ids, project=contract.project, status='verified',
            )
        )
        if len(measurements) != len(set(str(m) for m in measurement_ids)):
            raise ValidationError("Some measurements are missing, not verified, or not on this contract's project.")

        gross = sum((m.measured_value or _ZERO for m in measurements), _ZERO)
        escalation = Decimal(str(payload.get('escalation_amount') or 0))
        vat = Decimal(str(payload.get('vat_amount') or 0))
        tax = Decimal(str(payload.get('tax_amount') or 0))  # client-withheld tax at source (AIT/TDS)

        prior = InterimPaymentCertificate.objects.filter(
            contract=contract, status__in=['certified', 'invoiced', 'received'],
        ).exclude(pk=ipc.pk)
        previous_cum_value = prior.aggregate(s=Sum('gross_work_value'))['s'] or _ZERO
        prior_retention = prior.aggregate(s=Sum('retention_amount'))['s'] or _ZERO

        retention = retention_for_bill(
            gross, contract.retention_pct,
            prior_cumulative_retention=prior_retention,
            contract_value=contract.contract_value, retention_cap_pct=contract.retention_cap_pct,
        )

        advance = (AdvancePayment.objects.filter(contract=contract, advance_type='mobilization')
                   .exclude(status='recovered').order_by('created_at').first())
        advance_recovery = _ZERO
        if advance and contract.advance_recovery_pct:
            advance_recovery = advance_recovery_for_bill(
                gross, contract.advance_recovery_pct, outstanding_balance=advance.balance,
            )

        amounts = compute_ipc(gross, escalation=escalation, retention=retention,
                              advance_recovery=advance_recovery, vat=vat, tax=tax)

        ipc.period_from = payload.get('period_from', ipc.period_from)
        ipc.period_to = payload.get('period_to', ipc.period_to)
        ipc.gross_work_value = amounts['gross_work_value']
        ipc.escalation_amount = amounts['escalation_amount']
        ipc.retention_amount = amounts['retention_amount']
        ipc.advance_recovery_amount = amounts['advance_recovery_amount']
        ipc.vat_amount = amounts['vat_amount']
        ipc.tax_amount = amounts['tax_amount']
        ipc.previous_cum_value = previous_cum_value
        ipc.net_certified_amount = amounts['net_certified_amount']
        ipc.save()

        ipc.billing_measurements.all().delete()
        for m in measurements:
            BillingMeasurement.objects.create(
                work_measurement=m, ipc=ipc,
                billed_qty=m.current_qty or _ZERO, billed_value=m.measured_value or _ZERO,
            )
        self._log('UPDATE', ipc, operation="IPC updated",
                  additional_context={'event': 'ipc_updated', 'ipc_no': ipc.ipc_no,
                                      'gross': str(gross), 'net': str(amounts['net_certified_amount'])})
        return IPCDetailSerializer(ipc,context={'request':self.request}).data

    @transaction.atomic
    def delete(self, ipc_id):
        ipc = self._get_ipc(ipc_id)
        if ipc.status not in EDITABLE_IPC_STATUSES:
            raise ValidationError(f"Only draft/rejected IPCs can be deleted (status: {ipc.status}).")
        self._log('DELETE', ipc, operation="IPC deleted", additional_context={'ipc_no': ipc.ipc_no})
        ipc.delete()
        return {'message': 'IPC deleted.'}

    @transaction.atomic
    def submit(self, ipc_id):
        ipc = self._get_ipc(ipc_id)
        if ipc.status not in EDITABLE_IPC_STATUSES:
            raise ValidationError(f"Only draft/rejected IPCs can be submitted (status: {ipc.status}).")
        ipc.status = 'submitted'
        ipc.save(update_fields=['status', 'updated_at'])

        content_type = ContentType.objects.get_for_model(ipc)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Iterim Payment Certificate Approval Required: {ipc.ipc_no}'
        description = f'Iterim Payment Certificate: {ipc.ipc_no} requires approval.'

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type,
            task_object_id=str(ipc.pk),
        ).exists()

        if has_previous_approvals:
            ERPSignatoryApproval.reset_all_approvals(ipc)
            ERPSignatoryApproval.notify_current_layer(ipc, title, description, model_name)
        else:
            company_ref_id = ipc.company.reference_id
            try:
                engine = ERPSignatoryEngine.objects.get(
                    task_content_type=content_type,
                    company__reference_id=company_ref_id,
                    is_active=True, location__isnull=True,
                )
            except ERPSignatoryEngine.DoesNotExist:
                raise ValidationError(
                    "No signatory engine is configured for IPC for this company. "
                    "Set up the approval chain before submitting."
                )
            context = self.erp_signatory_approval_utils._prepare_context(engine, ipc,content_type)
            ERPSignatoryApproval.create_approvals_for_task(ipc, engine, context)

        self._log('UPDATE', ipc, operation="IPC submitted for certification",
                  additional_context={'event': 'ipc_submitted'})
        return {'ipc_id': str(ipc.pk), 'status': ipc.status,
                'approval_status': ERPSignatoryApproval.get_task_status(ipc)}

    @transaction.atomic
    def post_receipt(self, ipc_id, payload):
        """
        Record the client's collection against a certified IPC by creating, approving and
        posting a real ``accounting.receipt_management.Receipt`` (Dr Bank / Cr AR), allocated
        to this IPC. The Receipt is the single source of truth for the cash leg; we only link
        it back and flip the IPC to ``received``.
        """
        ipc = self._get_ipc(ipc_id)
        if ipc.status not in {'certified', 'invoiced'}:
            raise ValidationError("Only a certified/invoiced IPC can record a receipt.")
        if ipc.client_receipt_id:
            raise ValidationError(f"IPC {ipc.ipc_no} already has a receipt ({ipc.receipt_ref}).")

        bank_account = payload.get('bank_account')
        if not bank_account:
            raise ValidationError("bank_account is required to post the client receipt.")
        receipt_date = payload.get('receipt_date')
        if not receipt_date:
            raise ValidationError("receipt_date is required.")

        amount = Decimal(str(payload.get('amount') or ipc.net_certified_amount or 0))
        if amount <= _ZERO:
            raise ValidationError("Receipt amount must be greater than zero.")

        config = self._construction_config(ipc.company)
        ar_account_id = config.ar_account_id if config else None

        ipc_ct = SystemManager._get_content_type("InterimPaymentCertificate")
        receipt_payload = {
            'receipt_type': 'CUSTOMER',
            'bank_account': bank_account,
            'ar_account': payload.get('ar_account') or ar_account_id,
            'receipt_method': payload.get('receipt_method', 'EFT'),
            'amount': amount,
            'currency': payload.get('currency'),
            'fx_rate': payload.get('fx_rate', '1'),
            'receipt_date': receipt_date,
            'cost_center': payload.get('cost_center') or ipc.contract.cost_center_id,
            'payer_subsidiary_entity': payload.get('payer_subsidiary_entity'),
            'payer_name': payload.get('payer_name') or getattr(ipc.contract, 'client_name', '') or '',
            'narration': payload.get('narration') or f"Collection for IPC {ipc.ipc_no} ({ipc.contract.contract_no})",
            'allocations': [{
                'target_content_type': ipc_ct.pk,
                'target_object_id': str(ipc.pk),
                'reference': ipc.ipc_no,
                'allocated_amount': amount,
            }],
        }

        employee = self._current_employee()
        service = ReceiptService()
        receipt = service.create_receipt(receipt_payload, employee=employee)
        service.submit(receipt, employee=employee)
        # System-driven approval of an already-certified IPC's collection: approve as system
        # (employee=None) so the single-operator API call is not blocked by maker-checker.
        service.approve(receipt, employee=None)
        service.post(receipt, employee=employee)

        ipc.client_receipt = receipt
        ipc.receipt_ref = receipt.receipt_no
        ipc.status = 'received'
        ipc.save(update_fields=['client_receipt', 'receipt_ref', 'status', 'updated_at'])
        self._log('UPDATE', ipc, operation="IPC client receipt posted",
                  additional_context={'event': 'ipc_receipt', 'receipt_no': receipt.receipt_no,
                                       'receipt_id': str(receipt.pk), 'amount': str(amount)})
        return IPCDetailSerializer(ipc,context={'request':self.request}).data

    def get_history(self, ipc_id):
        ipc = self._get_ipc(ipc_id)
        return build_object_history(ipc, {
            'ipc_id': str(ipc.pk), 'ipc_no': ipc.ipc_no,
            'status': ipc.status, 'net_certified_amount': str(ipc.net_certified_amount),
        })

    # ---- signatory hooks ----
    @staticmethod
    def _notify(ipc: InterimPaymentCertificate, title: str, description: str):
        notified_by = ipc.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_APPROVAL_LINK_DICT.get('Interim Payment Certificate')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=ipc.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    def get_main_status(task_object_id):
        ipc = InterimPaymentCertificate.objects.get(pk=task_object_id)
        return ipc.status.lower()

    @staticmethod
    @transaction.atomic
    def post_ipc_approval(ipc_id):
        """On final certification: post GL, mark measurements billed, write retention/advance."""
        ipc = (InterimPaymentCertificate.objects.select_related('contract', 'company')
               .filter(pk=ipc_id).first())
        if not ipc or ipc.status == 'certified':
            return
        entry = IPCPostingService().post_ipc_journal(ipc)

        ipc.journal_entry = entry
        ipc.status = 'certified'
        ipc.certified_at = now()
        ipc.save(update_fields=['journal_entry', 'status', 'certified_at', 'updated_at'])

        # Mark billed measurements.
        WorkMeasurement.objects.filter(
            billing_links__ipc=ipc
        ).update(status='billed')

        # Retention ledger.
        if (ipc.retention_amount or _ZERO) > _ZERO:
            RetentionLedger.objects.create(
                contract=ipc.contract, bill_type='ipc', bill_ref=ipc.ipc_no,
                held_amount=ipc.retention_amount, released_amount=_ZERO, balance=ipc.retention_amount,
            )

        # Advance recovery.
        if (ipc.advance_recovery_amount or _ZERO) > _ZERO:
            advance = (AdvancePayment.objects.filter(contract=ipc.contract, advance_type='mobilization')
                       .exclude(status='recovered').order_by('created_at').first())
            if advance:
                AdvanceRecoverySchedule.objects.create(
                    advance=advance, bill_type='ipc', bill_ref=ipc.ipc_no,
                    recovery_amount=ipc.advance_recovery_amount, recovered_at=now().date(),
                )
                advance.balance = (advance.balance or _ZERO) - ipc.advance_recovery_amount
                if advance.balance <= _ZERO:
                    advance.balance = _ZERO
                    advance.status = 'recovered'
                else:
                    advance.status = 'partially_recovered'
                advance.save(update_fields=['balance', 'status', 'updated_at'])

        IPCUtils._notify(
            ipc,
            title=f'Interim Payment Certificate {ipc.ipc_no} Approved',
            description=f'Interim Payment Certificate: {ipc.ipc_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_ipc_rejection(ipc_id):
        ipc = InterimPaymentCertificate.objects.filter(pk=ipc_id).first()
        if not ipc:
            return
        ipc.status = 'rejected'
        ipc.save(update_fields=['status', 'updated_at'])

        IPCUtils._notify(
            ipc,
            title=f'Interim Payment Certificate {ipc.ipc_no} Rejected',
            description=f'Interim Payment Certificate: {ipc.ipc_no} has been rejected.',
        )
