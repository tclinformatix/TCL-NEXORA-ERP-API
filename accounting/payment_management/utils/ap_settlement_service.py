"""
AP settlement — keeps procurement's PurchasePayableRecord.settled_amount + status
in lockstep with posted/reversed payments. Service-layer only: no schema changes
to procurement, no reverse FKs.
"""

from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError

from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus


class APSettlementService:

    def _recompute_status(self, payable: PurchasePayableRecord):
        settled = payable.settled_amount or Decimal("0")
        total = payable.total_amount or Decimal("0")
        if settled <= 0:
            payable.status = PayableStatus.BILLED
        elif settled >= total:
            payable.status = PayableStatus.FULLY_PAID
        else:
            payable.status = PayableStatus.PARTIALLY_PAID

    @transaction.atomic
    def apply_payment(self, payment):
        """On POST: add each allocation to the payable's settled_amount."""
        for alloc in payment.allocations.select_related('purchase_payable'):
            payable = alloc.purchase_payable
            if not payable:
                continue
            payable = PurchasePayableRecord.objects.select_for_update().get(pk=payable.pk)
            remaining = (payable.total_amount or Decimal("0")) - (payable.settled_amount or Decimal("0"))
            if alloc.allocated_amount > remaining:
                raise ValidationError(
                    f"Allocation {alloc.allocated_amount} exceeds remaining payable {remaining} "
                    f"on {payable}."
                )
            payable.settled_amount = (payable.settled_amount or Decimal("0")) + alloc.allocated_amount
            self._recompute_status(payable)
            payable.save(update_fields=['settled_amount', 'status'])

    @transaction.atomic
    def rollback_payment(self, payment):
        """On REVERSE: subtract each allocation back off the payable."""
        for alloc in payment.allocations.select_related('purchase_payable'):
            payable = alloc.purchase_payable
            if not payable:
                continue
            payable = PurchasePayableRecord.objects.select_for_update().get(pk=payable.pk)
            payable.settled_amount = max(
                Decimal("0"), (payable.settled_amount or Decimal("0")) - alloc.allocated_amount)
            self._recompute_status(payable)
            payable.save(update_fields=['settled_amount', 'status'])
