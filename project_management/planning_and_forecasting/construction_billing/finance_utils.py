"""
Phase 11 · Contract finance service layer (retention, advance, escalation).

Read surfaces for the retention ledger, CRUD for advances, and price-escalation
compute (weighted cost-index formula). IPC/RA posting (E2/I2) write into these
ledgers; finance teams also seed advances and compute escalation here directly.
Every write is audited via `AuditLogMixin`.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from system_manager.utils.pagination_utils import Pagination

from ..construction_common import _BaseConstructionUtils
from ..models import RetentionLedger, AdvancePayment, PriceEscalation, Contract
from ..engine_core.construction.escalation import compute_escalation_factor, compute_escalation_amount
from ..serializers.construction_finance_serializer import (
    RetentionLedgerSerializer, AdvancePaymentSerializer, AdvancePaymentWriteSerializer,
    PriceEscalationSerializer,
)

import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


class RetentionLedgerUtils(_BaseConstructionUtils):
    def fetch(self):
        qs = RetentionLedger.objects.select_related('contract').filter(
            contract__company__in=self.user_companies
        )
        contract = self.request.query_params.get('contract')
        bill_type = self.request.query_params.get('bill_type')
        if contract:
            qs = qs.filter(contract_id=contract)
        if bill_type:
            qs = qs.filter(bill_type=bill_type)
        return RetentionLedgerSerializer(qs.order_by('-created_at'), many=True).data


class AdvancePaymentUtils(_BaseConstructionUtils):

    def _get_advance(self, advance_id):
        adv = (AdvancePayment.objects.select_related('contract')
               .filter(pk=advance_id, contract__company__in=self.user_companies).first())
        if not adv:
            raise AdvancePayment.DoesNotExist(f"Advance {advance_id} not found or not accessible.")
        return adv

    def _get_contract(self, contract_id):
        contract = Contract.objects.filter(pk=contract_id, company__in=self.user_companies).first()
        if not contract:
            raise ValidationError("Contract not found or not accessible.")
        return contract

    def fetch(self):
        qs = AdvancePayment.objects.select_related('contract').prefetch_related('recoveries').filter(
            contract__company__in=self.user_companies
        )
        contract = self.request.query_params.get('contract')
        status_ = self.request.query_params.get('status')
        if contract:
            qs = qs.filter(contract_id=contract)
        if status_:
            qs = qs.filter(status=status_)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(AdvancePaymentSerializer(page, many=True).data)

    @transaction.atomic
    def create(self, payload):
        contract = self._get_contract(payload.get('contract'))
        serializer = AdvancePaymentWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        amount = Decimal(str(serializer.validated_data.get('advance_amount') or 0))
        instance = serializer.save(
            contract=contract, balance=amount, status='outstanding',
            created_by=self._current_employee(),
        )
        self._log('CREATE', instance, operation="Advance payment recorded",
                  additional_context={'event': 'advance_created', 'advance_type': instance.advance_type,
                                      'amount': str(amount)})
        return AdvancePaymentSerializer(instance).data

    @transaction.atomic
    def update(self, advance_id, payload):
        adv = self._get_advance(advance_id)
        if adv.status != 'outstanding' or adv.recoveries.exists():
            raise ValidationError("Only an outstanding advance with no recoveries can be edited.")
        previous = AdvancePaymentSerializer(adv).data
        serializer = AdvancePaymentWriteSerializer(adv, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        instance.balance = Decimal(str(instance.advance_amount or 0))
        instance.save(update_fields=['balance', 'updated_at'])
        self._log('UPDATE', instance, changes=self._changes(previous, AdvancePaymentSerializer(instance).data),
                  operation="Advance payment updated")
        return AdvancePaymentSerializer(instance).data

    @transaction.atomic
    def delete(self, advance_id):
        adv = self._get_advance(advance_id)
        if adv.recoveries.exists():
            raise ValidationError("Cannot delete an advance that has recoveries.")
        self._log('DELETE', adv, operation="Advance payment deleted")
        adv.delete()
        return {'message': 'Advance deleted.'}


class PriceEscalationUtils(_BaseConstructionUtils):

    def _get_contract(self, contract_id):
        contract = Contract.objects.filter(pk=contract_id, company__in=self.user_companies).first()
        if not contract:
            raise ValidationError("Contract not found or not accessible.")
        return contract

    def fetch(self):
        qs = PriceEscalation.objects.select_related('contract').filter(
            contract__company__in=self.user_companies
        )
        contract = self.request.query_params.get('contract')
        if contract:
            qs = qs.filter(contract_id=contract)
        return PriceEscalationSerializer(qs.order_by('-created_at'), many=True).data

    @transaction.atomic
    def compute(self, payload):
        """Compute (and persist) a price-escalation row for a contract period."""
        contract = self._get_contract(payload.get('contract'))
        base_indices = payload.get('base_indices') or {}
        current_indices = payload.get('current_indices') or {}
        applicable_value = Decimal(str(payload.get('applicable_value') or 0))
        weights = (contract.escalation_formula or {}).get('weights') if contract.escalation_formula else None

        factor = compute_escalation_factor(base_indices, current_indices, weights)
        amount = compute_escalation_amount(applicable_value, factor)
        instance = PriceEscalation.objects.create(
            contract=contract,
            period_from=payload.get('period_from') or None,
            period_to=payload.get('period_to') or None,
            base_indices=base_indices, current_indices=current_indices,
            escalation_factor=factor, applicable_value=applicable_value, escalation_amount=amount,
            computed_by=self._current_employee(),
        )
        self._log('GENERATE', instance, operation="Price escalation computed",
                  additional_context={'event': 'escalation_computed', 'factor': str(factor), 'amount': str(amount)})
        return PriceEscalationSerializer(instance).data
