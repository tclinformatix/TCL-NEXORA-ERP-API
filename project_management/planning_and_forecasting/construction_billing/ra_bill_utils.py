"""
Phase 11 · Subcontractor RA-bill service layer (I2) — the hybrid AP adapter.

`RABillUtils` computes a subcontractor running-account bill (gross + escalation − material
recovery − retention − advance recovery − AIT + VAT → net payable), runs it through the
signatory engine, and on certification posts the payable GL via `RABillPostingService`
(Dr WIP/Subcontract / Cr AP + retention/advance/material/AIT/VAT) into the existing AP layer,
writes the retention ledger + advance recovery + material recovery, and logs the procurement
transaction. `pay` settles it through `accounting.payment_management.Payment`. Every write
is audited. No PO/GRN goods records are created (the hybrid rule).
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils.timezone import now

from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval,NOTIFICATION_APPROVAL_LINK_DICT
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from ..construction_common import _BaseConstructionUtils
from ..common import build_object_history
from ..models import (
    Contract, SubcontractPackage, WorkOrder, SubcontractorRABill,
    RetentionLedger, AdvancePayment, AdvanceRecoverySchedule, MaterialIssueToSubcontractor,
)
from ..engine_core.construction.ra_bill import compute_ra_bill
from ..engine_core.construction.retention import retention_for_bill, advance_recovery_for_bill
from .ra_bill_posting_service import RABillPostingService
from ..serializers.construction_billing_serializer import (
    RABillListSerializer, RABillDetailSerializer,
)
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from sync_consumer.utils import HRMServiceClient
from system_manager.utils.metadata_builder import MetadataBuilder
from accounting.payment_management.models import PaymentMethod

import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
EDITABLE_RA_STATUSES = {'draft', 'rejected'}


class RABillUtils(_BaseConstructionUtils):

    @property
    def erp_signatory_approval_utils(self):
        return ERPSignatoryApprovalUtils(self.request)
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        subcontractor_package = self.request.query_params.get("subcontractor_package","false")
        work_order = self.request.query_params.get("work_order","false")
        vendor = self.request.query_params.get("vendor","false")
        journal_entry = self.request.query_params.get("journal_entry","false")
        payment = self.request.query_params.get("payment")
        bank_account = self.request.query_params.get("bank_account")
        account = self.request.query_params.get("account")
        currency = self.request.query_params.get("currency")
        cost_center = self.request.query_params.get("cost_center")

        if static == "true":
            builder.add_choices("payment_method",PaymentMethod.choices)
            builder.add_choices("status",SubcontractorRABill.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if subcontractor_package == "true":
            builder.add_subcontractor_package()
        if work_order == "true":
            builder.add_work_order()
        if vendor == "true":
            builder.add_vendor()
        if journal_entry == "true":
            builder.add_journal_entry()
        if payment == "true":
            builder.add_payment()
        if bank_account == "true":
            builder.add_bank_account()
        if account == "true":
            builder.add_account()
        if currency == "true":
            builder.add_currency()
        if cost_center == "true":
            builder.add_cost_center()
        if project == "true":
            builder.add_projects()

        return builder.build()

    # ---- queries ----
    def _get_ra(self, ra_id):
        ra = (SubcontractorRABill.objects.select_related('package', 'company', 'subcontractor', 'work_order')
              .filter(pk=ra_id, company__in=self.user_companies).first())
        if not ra:
            raise SubcontractorRABill.DoesNotExist(f"RA bill {ra_id} not found or not accessible.")
        return ra

    def _get_package(self, package_id):
        pkg = SubcontractPackage.objects.filter(pk=package_id, company__in=self.user_companies).first()
        if not pkg:
            raise ValidationError("Subcontract package not found or not accessible.")
        return pkg

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = SubcontractorRABill.objects.select_related('package', 'subcontractor').filter(company__id=company_id)
        package = self.request.query_params.get('package')
        status_ = self.request.query_params.get('status')
        if package:
            qs = qs.filter(package_id=package)
        if status_:
            qs = qs.filter(status=status_)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(RABillListSerializer(page, many=True).data)

    def detail(self, ra_id):
        return RABillDetailSerializer(self._get_ra(ra_id),context={'request':self.request}).data

    def _next_ra_no(self, package):
        seq = SubcontractorRABill.objects.filter(package=package).count() + 1
        return f"RA-{str(seq).zfill(3)}"

    @staticmethod
    def _resolve_cost_center(package):
        contract = (Contract.objects.filter(project=package.project, cost_center__isnull=False)
                    .exclude(status__in=['draft', 'rejected', 'cancelled']).order_by('-created_at').first())
        return contract.cost_center if contract else None

    # ---- create (compute the bill) ----
    @transaction.atomic
    def create(self, payload):
        package = self._get_package(payload.get('package'))
        gross = Decimal(str(payload.get('gross_work_value') or 0))
        if gross <= _ZERO:
            raise ValidationError("gross_work_value must be greater than zero.")
        escalation = Decimal(str(payload.get('escalation_amount') or 0))
        material_recovery = Decimal(str(payload.get('material_recovery_amount') or 0))
        ait = Decimal(str(payload.get('ait_amount') or 0))
        vat = Decimal(str(payload.get('vat_amount') or 0))

        prior = SubcontractorRABill.objects.filter(
            package=package, status__in=['certified', 'posted_to_ap', 'paid'],
        )
        previous_cum_value = prior.aggregate(s=Sum('gross_work_value'))['s'] or _ZERO
        prior_retention = prior.aggregate(s=Sum('retention_amount'))['s'] or _ZERO

        retention = retention_for_bill(
            gross, package.retention_pct, prior_cumulative_retention=prior_retention,
            contract_value=package.package_value, retention_cap_pct=None,
        )

        advance = (AdvancePayment.objects.filter(package=package).exclude(status='recovered')
                   .order_by('created_at').first())
        advance_recovery = _ZERO
        if advance and package.advance_recovery_pct:
            advance_recovery = advance_recovery_for_bill(
                gross, package.advance_recovery_pct, outstanding_balance=advance.balance,
            )

        amounts = compute_ra_bill(gross, escalation=escalation, material_recovery=material_recovery,
                                  retention=retention, advance_recovery=advance_recovery, ait=ait, vat=vat)

        # `subcontractor` is NOT NULL, so this has to be checked BEFORE the insert:
        # inside the atomic block a missing vendor surfaced as an IntegrityError
        # (a 500) and the guard that used to sit after the create never ran.
        subcontractor_id = payload.get('subcontractor') or package.subcontractor_id
        if not subcontractor_id:
            raise ValidationError("No subcontractor on the package or payload — cannot raise an RA bill.")

        ra = SubcontractorRABill.objects.create(
            company=package.company, package=package, work_order_id=payload.get('work_order'),
            subcontractor_id=subcontractor_id,
            ra_no=self._next_ra_no(package),
            period_from=payload.get('period_from') or None, period_to=payload.get('period_to') or None,
            previous_cum_value=previous_cum_value,
            gross_work_value=amounts['gross_work_value'], escalation_amount=amounts['escalation_amount'],
            material_recovery_amount=amounts['material_recovery_amount'], retention_amount=amounts['retention_amount'],
            advance_recovery_amount=amounts['advance_recovery_amount'], ait_amount=amounts['ait_amount'],
            vat_amount=amounts['vat_amount'], net_payable_amount=amounts['net_payable_amount'],
            status='draft', created_by=self._current_employee(),
        )
        self._log('CREATE', ra, operation="RA bill created",
                  additional_context={'ra_no': ra.ra_no, 'net': str(ra.net_payable_amount)})
        return RABillDetailSerializer(ra,context={'request':self.request}).data

    # ---- update (recompute a draft/rejected bill) ----
    @transaction.atomic
    def update(self, ra_id, payload):
        ra = self._get_ra(ra_id)
        if ra.status not in EDITABLE_RA_STATUSES:
            raise ValidationError(f"Only draft/rejected RA bills can be updated (status: {ra.status}).")

        package = ra.package
        if payload.get('package') and str(payload['package']) != str(package.pk):
            package = self._get_package(payload.get('package'))

        gross = Decimal(str(payload.get('gross_work_value') or ra.gross_work_value or 0))
        if gross <= _ZERO:
            raise ValidationError("gross_work_value must be greater than zero.")
        escalation = Decimal(str(payload.get('escalation_amount') or 0))
        material_recovery = Decimal(str(payload.get('material_recovery_amount') or 0))
        ait = Decimal(str(payload.get('ait_amount') or 0))
        vat = Decimal(str(payload.get('vat_amount') or 0))

        prior = SubcontractorRABill.objects.filter(
            package=package, status__in=['certified', 'posted_to_ap', 'paid'],
        ).exclude(pk=ra.pk)
        previous_cum_value = prior.aggregate(s=Sum('gross_work_value'))['s'] or _ZERO
        prior_retention = prior.aggregate(s=Sum('retention_amount'))['s'] or _ZERO

        retention = retention_for_bill(
            gross, package.retention_pct, prior_cumulative_retention=prior_retention,
            contract_value=package.package_value, retention_cap_pct=None,
        )

        advance = (AdvancePayment.objects.filter(package=package).exclude(status='recovered')
                   .order_by('created_at').first())
        advance_recovery = _ZERO
        if advance and package.advance_recovery_pct:
            advance_recovery = advance_recovery_for_bill(
                gross, package.advance_recovery_pct, outstanding_balance=advance.balance,
            )

        amounts = compute_ra_bill(gross, escalation=escalation, material_recovery=material_recovery,
                                  retention=retention, advance_recovery=advance_recovery, ait=ait, vat=vat)

        ra.package = package
        if payload.get('work_order') is not None:
            ra.work_order_id = payload.get('work_order') or None
        if payload.get('subcontractor'):
            ra.subcontractor_id = payload.get('subcontractor')
        if 'period_from' in payload:
            ra.period_from = payload.get('period_from') or None
        if 'period_to' in payload:
            ra.period_to = payload.get('period_to') or None
        ra.previous_cum_value = previous_cum_value
        ra.gross_work_value = amounts['gross_work_value']
        ra.escalation_amount = amounts['escalation_amount']
        ra.material_recovery_amount = amounts['material_recovery_amount']
        ra.retention_amount = amounts['retention_amount']
        ra.advance_recovery_amount = amounts['advance_recovery_amount']
        ra.ait_amount = amounts['ait_amount']
        ra.vat_amount = amounts['vat_amount']
        ra.net_payable_amount = amounts['net_payable_amount']
        ra.save()

        if not ra.subcontractor_id:
            raise ValidationError("No subcontractor on the package or payload — cannot update the RA bill.")
        self._log('UPDATE', ra, operation="RA bill updated",
                  additional_context={'ra_no': ra.ra_no, 'net': str(ra.net_payable_amount)})
        return RABillDetailSerializer(ra, context={'request': self.request}).data

    @transaction.atomic
    def delete(self, ra_id):
        ra = self._get_ra(ra_id)
        if ra.status not in EDITABLE_RA_STATUSES:
            raise ValidationError(f"Only draft/rejected RA bills can be deleted (status: {ra.status}).")
        self._log('DELETE', ra, operation="RA bill deleted", additional_context={'ra_no': ra.ra_no})
        ra.delete()
        return {'message': 'RA bill deleted.'}

    @transaction.atomic
    def submit(self, ra_id):
        ra = self._get_ra(ra_id)
        if ra.status not in EDITABLE_RA_STATUSES:
            raise ValidationError(f"Only draft/rejected RA bills can be submitted (status: {ra.status}).")
        ra.status = 'submitted'
        ra.save(update_fields=['status', 'updated_at'])

        content_type = ContentType.objects.get_for_model(ra)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Subcontractor Running Account Bill Approval Required: {ra.ra_no}'
        description = f'Subcontractor Running Account Bill: {ra.ra_no} requires approval.'

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type,
            task_object_id=str(ra.pk),
        ).exists()

        if has_previous_approvals:
            ERPSignatoryApproval.reset_all_approvals(ra)
            ERPSignatoryApproval.notify_current_layer(ra, title, description, model_name)
        else:
            company_ref_id = ra.company.reference_id
            try:
                engine = ERPSignatoryEngine.objects.get(
                    task_content_type=content_type,
                    company__reference_id=company_ref_id,
                    is_active=True, location__isnull=True,
                )
            except ERPSignatoryEngine.DoesNotExist:
                raise ValidationError(
                    "No signatory engine is configured for RA Bill for this company. "
                    "Set up the approval chain before submitting."
                )
            context = self.erp_signatory_approval_utils._prepare_context(engine, ra,content_type)
            ERPSignatoryApproval.create_approvals_for_task(ra, engine, context)
        self._log('UPDATE', ra, operation="RA bill submitted for certification",
                  additional_context={'event': 'ra_submitted'})
        return {'ra_id': str(ra.pk), 'status': ra.status,
                'approval_status': ERPSignatoryApproval.get_task_status(ra)}

    # ---- signatory hooks ----
    @staticmethod
    def _notify(ra: SubcontractorRABill, title: str, description: str):
        notified_by = ra.certified_by if ra.certified_by else ra.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_APPROVAL_LINK_DICT.get('Subcontractor RA Bill')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=ra.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    @transaction.atomic
    def post_ra_approval(ra_id):
        """On certification: post the AP GL, write retention/advance/material recovery + tx log."""
        ra = (SubcontractorRABill.objects.select_related('package', 'company', 'subcontractor')
              .filter(pk=ra_id).first())
        if not ra or ra.status in ('posted_to_ap', 'paid'):
            return
        cost_center = RABillUtils._resolve_cost_center(ra.package)
        entry = RABillPostingService().post_ra_journal(ra, cost_center)

        ra.journal_entry = entry
        ra.ap_payable_ref = entry.doc_no or ra.ra_no
        ra.status = 'posted_to_ap'
        ra.certified_at = now()
        ra.save(update_fields=['journal_entry', 'ap_payable_ref', 'status', 'certified_at', 'updated_at'])

        # Retention withheld → ledger.
        if (ra.retention_amount or _ZERO) > _ZERO:
            RetentionLedger.objects.create(
                package=ra.package, bill_type='ra', bill_ref=ra.ra_no,
                held_amount=ra.retention_amount, released_amount=_ZERO, balance=ra.retention_amount,
            )
        # Advance recovery → schedule + balance.
        if (ra.advance_recovery_amount or _ZERO) > _ZERO:
            advance = (AdvancePayment.objects.filter(package=ra.package).exclude(status='recovered')
                       .order_by('created_at').first())
            if advance:
                AdvanceRecoverySchedule.objects.create(
                    advance=advance, bill_type='ra', bill_ref=ra.ra_no,
                    recovery_amount=ra.advance_recovery_amount, recovered_at=now().date(),
                )
                advance.balance = (advance.balance or _ZERO) - ra.advance_recovery_amount
                advance.status = 'recovered' if advance.balance <= _ZERO else 'partially_recovered'
                if advance.balance < _ZERO:
                    advance.balance = _ZERO
                advance.save(update_fields=['balance', 'status', 'updated_at'])
        # Material recovery → reduce outstanding on our material-to-SC records (FIFO).
        if (ra.material_recovery_amount or _ZERO) > _ZERO:
            remaining = ra.material_recovery_amount
            for mi in (MaterialIssueToSubcontractor.objects.select_for_update()
                       .filter(package=ra.package).order_by('created_at')):
                if remaining <= _ZERO:
                    break
                take = min(mi.outstanding_recovery, remaining)
                if take <= _ZERO:
                    continue
                mi.recovered_value = (mi.recovered_value or _ZERO) + take
                mi.save(update_fields=['recovered_value', 'updated_at'])
                remaining -= take
        # Procurement transaction log (best-effort; goods FKs left null).
        RABillUtils._log_procurement_txn(ra, 'SUBCONTRACT_RA_POSTED', f"RA bill {ra.ra_no} posted to AP")
        RABillUtils._notify(
            ra,
            title=f'Subcontractor Running Account Bill {ra.ra_no} Approved',
            description=f'Subcontractor Running Account Bill: {ra.ra_no} has been approved.',
        )

    @staticmethod
    def get_main_status(task_object_id):
        ra = SubcontractorRABill.objects.get(pk=task_object_id)
        return ra.status.lower()

    @staticmethod
    @transaction.atomic
    def post_ra_rejection(ra_id):
        ra = SubcontractorRABill.objects.filter(pk=ra_id).first()
        if not ra:
            return
        ra.status = 'rejected'
        ra.save(update_fields=['status', 'updated_at'])
        RABillUtils._notify(
            ra,
            title=f'Subcontractor Running Account Bill {ra.ra_no} Rejected',
            description=f'Subcontractor Running Account Bill: {ra.ra_no} has been rejected.',
        )

    @staticmethod
    def _log_procurement_txn(ra, txn_type, description):
        try:
            from procurement.transaction_log.models import ProcurementTransactionLog
            ProcurementTransactionLog.objects.create(
                transaction_type=txn_type, description=f"{description} | net {ra.net_payable_amount}",
                performed_by=ra.created_by,
            )
        except Exception as e:
            logger.warning(f"Subcontract RA procurement-log skipped: {e}")

    # ---- pay (settle via payment_management) ----
    @transaction.atomic
    def pay(self, ra_id, payload):
        ra = self._get_ra(ra_id)
        if ra.status != 'posted_to_ap':
            raise ValidationError("Only a posted-to-AP RA bill can be paid.")
        if ra.payment_id:
            raise ValidationError(f"RA bill {ra.ra_no} is already paid ({ra.payment_ref}).")
        bank_account = payload.get('bank_account')
        if not bank_account:
            raise ValidationError("bank_account is required to pay the RA bill.")

        from accounting.payment_management.utils.payment_service import PaymentService
        config = self._construction_config(ra.company)
        ra_ct = SystemManager._get_content_type("SubcontractorRABill")
        cost_center = self._resolve_cost_center(ra.package)
        payload_payment = {
            'payment_type': 'VENDOR',
            'supplier': ra.subcontractor_id,
            'bank_account': bank_account,
            'ap_account': payload.get('ap_account') or (config.ap_control_account_id if config else None),
            'payment_method': payload.get('payment_method', 'EFT'),
            'amount': ra.net_payable_amount,
            'currency': payload.get('currency'),
            'payment_date': payload.get('payment_date') or now().date().isoformat(),
            'cost_center': payload.get('cost_center') or (cost_center.pk if cost_center else None),
            'narration': payload.get('narration') or f"Payment for RA {ra.ra_no}",
            'allocations': [{
                'target_content_type': ra_ct.pk, 'target_object_id': str(ra.pk),
                'allocated_amount': ra.net_payable_amount,
            }],
        }
        employee = self._current_employee()
        service = PaymentService()
        payment = service.create_payment(payload_payment, employee=employee)
        service.submit(payment, employee=employee)
        service.approve(payment, employee=None)
        service.post(payment, employee=employee)

        ra.payment = payment
        ra.payment_ref = payment.payment_no
        ra.status = 'paid'
        ra.save(update_fields=['payment', 'payment_ref', 'status', 'updated_at'])
        self._log('UPDATE', ra, operation="RA bill paid",
                  additional_context={'event': 'ra_paid', 'payment_no': payment.payment_no})
        RABillUtils._log_procurement_txn(ra, 'SUBCONTRACT_RA_PAID', f"RA bill {ra.ra_no} paid")
        return RABillDetailSerializer(ra,context={'request':self.request}).data

    def get_history(self, ra_id):
        ra = self._get_ra(ra_id)
        return build_object_history(ra, {'ra_id': str(ra.pk), 'ra_no': ra.ra_no, 'status': ra.status,
                                         'net_payable_amount': str(ra.net_payable_amount)})
