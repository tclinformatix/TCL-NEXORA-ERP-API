"""
Phase 11 · POC Revenue Recognition service layer (F2).

`RevenueRecognitionUtils` computes percentage-of-completion for a contract (cost-to-cost,
measured-%, or manual override), recognises revenue over time, and reconciles it to billing
(IPC) by parking the difference as an unbilled receivable (recognised > billed) or deferred
revenue (billed > recognised). The matching cost is realised by relieving WIP → COGS through
the F1 relief path (single cost truth). Every write is audited.

Lifecycle: preview → run (draft snapshot) → post (GL + auto WIP relief) → reverse.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum, Q
from django.utils.timezone import now

from system_manager.utils.pagination_utils import Pagination

from ..construction_common import _BaseConstructionUtils
from ..common import build_object_history
from ..models import (
    Contract, InterimPaymentCertificate, RevenueRecognitionRun,
    WIPBalance, WIPReliefDocument, WIPReliefLine, RollingForecast,
)
from ..engine_core.construction.poc import compute_poc
from ..wip_feature.utils.wip_posting_service import WIPPostingService
from ..wip_feature.utils.wip_relief_posting_service import WIPReliefPostingService
from .revenue_recognition_posting_service import RevenueRecognitionPostingService
from ..serializers.construction_billing_serializer import (
    RevenueRecognitionListSerializer, RevenueRecognitionDetailSerializer,
)
from ..common import generate_unique_code
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer
import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_BILLED_STATUSES = ['certified', 'invoiced', 'received']


class RevenueRecognitionUtils(_BaseConstructionUtils):
    """POC recognition run lifecycle."""

    # ---- queries ----
    def _get_contract(self, contract_id):
        contract = (Contract.objects.select_related('project', 'company', 'cost_center')
                    .filter(pk=contract_id, company__in=self.user_companies).first())
        if not contract:
            raise ValidationError("Contract not found or not accessible.")
        return contract

    def _get_run(self, run_id):
        run = (RevenueRecognitionRun.objects.select_related('contract', 'company', 'wip_relief', 'journal_entry')
               .filter(pk=run_id, company__in=self.user_companies).first())
        if not run:
            raise RevenueRecognitionRun.DoesNotExist(f"Revenue recognition run {run_id} not found or not accessible.")
        return run
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        contract = self.request.query_params.get("contract","false")
        project = self.request.query_params.get("project","false")
        journal_entry = self.request.query_params.get("journal_entry","false")
        wip_relief_document = self.request.query_params.get("wip_relief_document","false")

        if static == "true":
            builder.add_choices("method_choice",RevenueRecognitionRun.METHOD_CHOICES)
            builder.add_choices("status",RevenueRecognitionRun.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if contract == "true":
            builder.add_contract()
        if project == "true":
            builder.add_projects()
        if journal_entry == "true":
            builder.add_journal_entry()
        if wip_relief_document == "true":
            builder.add_wip_relief_document()

        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = RevenueRecognitionRun.objects.select_related('contract').filter(company__id=company_id)
        contract = self.request.query_params.get('contract')
        status_ = self.request.query_params.get('status')
        if contract:
            qs = qs.filter(contract_id=contract)
        if status_:
            qs = qs.filter(status=status_)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(RevenueRecognitionListSerializer(page, many=True).data)

    def detail(self, run_id):
        return RevenueRecognitionDetailSerializer(self._get_run(run_id)).data

    # ---- input resolution ----
    def _cost_incurred(self, project):
        return WIPBalance.objects.filter(project=project).aggregate(
            s=Sum('capitalized_base'))['s'] or _ZERO

    def _billed_to_date(self, contract):
        rows = InterimPaymentCertificate.objects.filter(contract=contract, status__in=_BILLED_STATUSES)
        agg = rows.aggregate(gross=Sum('gross_work_value'), esc=Sum('escalation_amount'))
        return (agg['gross'] or _ZERO) + (agg['esc'] or _ZERO)

    def _estimated_cost(self, contract, payload):
        override = payload.get('estimated_cost')
        if override not in (None, ''):
            return Decimal(str(override))
        if contract.project_id:
            rf = (RollingForecast.objects.filter(budget__project_id=contract.project_id)
                  .order_by('-as_of_date', '-created_at').first())
            if rf and rf.eac_base:
                return Decimal(str(rf.eac_base))
        raise ValidationError(
            "Could not determine estimated cost. Pass estimated_cost, or create a RollingForecast "
            "(eac_base) for the contract's project budget first."
        )

    def _prior_posted(self, contract):
        return (RevenueRecognitionRun.objects.filter(contract=contract, status='posted')
                .order_by('-as_of_date', '-created_at').first())

    def _compute(self, contract, payload):
        project = contract.project
        estimated_cost = self._estimated_cost(contract, payload)
        cost_incurred = self._cost_incurred(project) if project else _ZERO
        billed = self._billed_to_date(contract)
        prior = self._prior_posted(contract)
        method = payload.get('method', 'cost_to_cost')
        percent_override = None
        if method in ('measured', 'manual'):
            percent_override = payload.get('percent_complete')
            if percent_override in (None, ''):
                raise ValidationError("percent_complete is required for measured/manual recognition.")
        result = compute_poc(
            contract_value=contract.contract_value, estimated_cost=estimated_cost,
            cost_incurred_to_date=cost_incurred, percent_override=percent_override,
            billed_to_date=billed,
            prior_recognised_revenue=(prior.recognised_revenue_to_date if prior else _ZERO),
            prior_recognised_cost=(prior.recognised_cost_to_date if prior else _ZERO),
            prior_unbilled=(prior.unbilled_amount if prior else _ZERO),
            prior_deferred=(prior.deferred_amount if prior else _ZERO),
        )
        result.update({'estimated_cost': estimated_cost, 'cost_incurred_to_date': cost_incurred,
                       'contract_value': contract.contract_value, 'method': method})
        return result

    def preview(self, payload):
        contract = self._get_contract(payload.get('contract'))
        result = self._compute(contract, payload)
        return {k: str(v) if isinstance(v, Decimal) else v for k, v in result.items()}

    # ---- create draft run ----
    def _next_run_no(self, contract):
        seq = RevenueRecognitionRun.objects.filter(contract=contract).count() + 1
        return f"RR-{str(seq).zfill(3)}"

    @transaction.atomic
    def run(self, payload):
        contract = self._get_contract(payload.get('contract'))
        r = self._compute(contract, payload)
        run = RevenueRecognitionRun.objects.create(
            company=contract.company, contract=contract, project=contract.project,
            run_no=self._next_run_no(contract), method=r['method'],
            as_of_date=payload.get('as_of_date') or now().date(),
            period_label=payload.get('period_label', ''),
            percent_complete=r['percent_complete'],
            contract_value_snapshot=r['contract_value'], estimated_cost_snapshot=r['estimated_cost'],
            cost_incurred_to_date=r['cost_incurred_to_date'],
            recognised_revenue_to_date=r['recognised_revenue_to_date'],
            recognised_cost_to_date=r['recognised_cost_to_date'],
            period_revenue=r['period_revenue'], period_cost=r['period_cost'],
            billed_to_date=r['billed_to_date'], unbilled_amount=r['unbilled_amount'],
            deferred_amount=r['deferred_amount'], status='draft', created_by=self._current_employee(),
        )
        self._log('CREATE', run, operation="POC recognition run created",
                  additional_context={'event': 'revrec_created', 'run_no': run.run_no,
                                      'percent_complete': str(run.percent_complete)})
        return RevenueRecognitionDetailSerializer(run).data

    @transaction.atomic
    def update(self, run_id, payload):
        run = self._get_run(run_id)
        if run.status != 'draft':
            raise ValidationError(f"Only draft runs can be updated (status: {run.status}).")
        r = self._compute(run.contract, payload)
        run.method = r['method']
        # `as_of_date` is NOT NULL. A caller that sends the key with an empty
        # value means "leave it alone", not "clear it" -- `.get(k, default)`
        # honours the key and wrote the None straight through to the column.
        run.as_of_date = payload.get('as_of_date') or run.as_of_date
        run.period_label = payload.get('period_label', run.period_label)
        run.percent_complete = r['percent_complete']
        run.contract_value_snapshot = r['contract_value']
        run.estimated_cost_snapshot = r['estimated_cost']
        run.cost_incurred_to_date = r['cost_incurred_to_date']
        run.recognised_revenue_to_date = r['recognised_revenue_to_date']
        run.recognised_cost_to_date = r['recognised_cost_to_date']
        run.period_revenue = r['period_revenue']
        run.period_cost = r['period_cost']
        run.billed_to_date = r['billed_to_date']
        run.unbilled_amount = r['unbilled_amount']
        run.deferred_amount = r['deferred_amount']
        run.save()
        self._log('UPDATE', run, operation="POC recognition run updated",
                  additional_context={'event': 'revrec_updated', 'run_no': run.run_no,
                                      'percent_complete': str(run.percent_complete)})
        return RevenueRecognitionDetailSerializer(run).data

    @transaction.atomic
    def delete(self, run_id):
        run = self._get_run(run_id)
        if run.status != 'draft':
            raise ValidationError(f"Only draft runs can be deleted (status: {run.status}).")
        self._log('DELETE', run, operation="POC recognition run deleted",
                  additional_context={'run_no': run.run_no})
        run.delete()
        return {'message': 'Revenue recognition run deleted.'}

    # ---- post (GL + automated WIP relief) ----
    @transaction.atomic
    def post(self, run_id):
        run = self._get_run(run_id)
        if run.status != 'draft':
            raise ValidationError(f"Only a draft run can be posted (status: {run.status}).")
        # Re-compute on fresh data to avoid posting stale figures (the "incorrect figures" pitfall).
        r = self._compute(run.contract, {
            'method': run.method, 'estimated_cost': run.estimated_cost_snapshot,
            'percent_complete': run.percent_complete if run.method in ('measured', 'manual') else None,
        })

        # 1. Automated WIP relief for the cost earned this period (Dr COGS / Cr WIP).
        if r['period_cost'] > _ZERO:
            run.wip_relief = self._auto_wip_relief(run, r['period_cost'])

        # 2. Revenue reconciliation entry (unbilled / deferred / revenue adjustment).
        entry = RevenueRecognitionPostingService().post_recognition_journal(
            run, d_unbilled=r['d_unbilled'], d_deferred=r['d_deferred'],
            revenue_adjustment=r['revenue_adjustment'],
        )

        run.journal_entry = entry
        run.percent_complete = r['percent_complete']
        run.recognised_revenue_to_date = r['recognised_revenue_to_date']
        run.recognised_cost_to_date = r['recognised_cost_to_date']
        run.period_revenue = r['period_revenue']
        run.period_cost = r['period_cost']
        run.billed_to_date = r['billed_to_date']
        run.unbilled_amount = r['unbilled_amount']
        run.deferred_amount = r['deferred_amount']
        run.status = 'posted'
        run.posted_at = now()
        run.save()
        self._log('UPDATE', run, operation="POC recognition posted",
                  additional_context={'event': 'revrec_posted', 'run_no': run.run_no,
                                      'period_revenue': str(run.period_revenue),
                                      'period_cost': str(run.period_cost)})
        return RevenueRecognitionDetailSerializer(run).data

    def _auto_wip_relief(self, run, amount):
        """Relieve `amount` of WIP→COGS across the project's outstanding balances (FIFO), via the F1 path."""
        balances = list(WIPBalance.objects.select_for_update().filter(project=run.project)
                        .order_by('created_at'))
        remaining = amount
        line_specs = []
        for bal in balances:
            if remaining <= _ZERO:
                break
            take = min(bal.outstanding_base, remaining)
            if take <= _ZERO:
                continue
            line_specs.append((bal.cost_center_id, bal.item_category_id, take))
            remaining -= take
        if not line_specs:
            return None  # nothing capitalized to relieve yet

        doc = WIPReliefDocument.objects.create(
            company=run.company, project=run.project, contract=run.contract,
            relief_no=generate_unique_code(WIPReliefDocument, run.company, 'WIPR', field='relief_no'),
            trigger='poc', relief_date=run.as_of_date,
            narration=f'POC auto-relief for {run.run_no}',
            total_amount_base=sum((amt for _, _, amt in line_specs), _ZERO),
            status='submitted', created_by=self._current_employee(),
        )
        WIPReliefLine.objects.bulk_create([
            WIPReliefLine(document=doc, cost_center_id=cc, item_category_id=cat, amount_base=amt)
            for cc, cat, amt in line_specs
        ])
        entry = WIPReliefPostingService().post_relief_journal(doc)
        WIPPostingService().relieve(doc, journal_entry=entry, employee=self._current_employee())
        doc.journal_entry = entry
        doc.status = 'approved'
        doc.approved_at = now()
        doc.save(update_fields=['journal_entry', 'status', 'approved_at', 'updated_at'])
        return doc

    # ---- reverse ----
    @transaction.atomic
    def reverse(self, run_id):
        run = self._get_run(run_id)
        if run.status != 'posted':
            raise ValidationError("Only a posted run can be reversed.")
        # Reverse the revenue reconciliation entry (mirror) using the same signed deltas.
        if run.journal_entry_id:
            prior = (RevenueRecognitionRun.objects.filter(contract=run.contract, status='posted')
                     .exclude(pk=run.pk).order_by('-as_of_date', '-created_at').first())
            d_unbilled = run.unbilled_amount - (prior.unbilled_amount if prior else _ZERO)
            d_deferred = run.deferred_amount - (prior.deferred_amount if prior else _ZERO)
            RevenueRecognitionPostingService().post_recognition_journal(
                run, d_unbilled=d_unbilled, d_deferred=d_deferred,
                revenue_adjustment=(d_unbilled - d_deferred), reversing=True,
            )
        # Reverse the WIP relief (restore WIP, mirror Dr WIP / Cr COGS).
        if run.wip_relief_id and run.wip_relief.status == 'approved':
            doc = run.wip_relief
            WIPReliefPostingService().post_reversal_journal(
                doc, reversal_date=now().date(), reason=f"Reversal of POC relief {doc.relief_no}")
            WIPPostingService().reverse_relief(doc, employee=self._current_employee())
            doc.status = 'reversed'
            doc.save(update_fields=['status', 'updated_at'])

        run.status = 'reversed'
        run.save(update_fields=['status', 'updated_at'])
        self._log('UPDATE', run, operation="POC recognition reversed",
                  additional_context={'event': 'revrec_reversed', 'run_no': run.run_no})
        return RevenueRecognitionDetailSerializer(run).data

    # ---- history ----
    def get_history(self, run_id):
        run = self._get_run(run_id)
        return build_object_history(run, {
            'run_id': str(run.pk), 'run_no': run.run_no,
            'status': run.status, 'percent_complete': str(run.percent_complete),
        })
