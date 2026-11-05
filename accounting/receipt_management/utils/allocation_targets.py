"""
What a receipt allocation may be set against (F-4).

A receipt allocation names any document through a generic target. Before this, only the receipt's
own total was checked, so a receipt could be allocated against an IPC or invoice that no longer
owed anything. The app that owns a document type registers how much of one is still open:

    register_open_amount(model_class, fn)      fn(obj, receipt) -> Decimal open amount, counting
                                               everything already set against it except ``receipt``
                                               (None: this one cannot be measured, skip it)

``check_open_amounts(receipt)`` is called whenever a receipt's allocations are validated. Targets
of an unregistered type keep the old behaviour (no check).
"""
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError

_OPEN_AMOUNT = {}


def register_open_amount(model_class, fn):
    _OPEN_AMOUNT[model_class] = fn


def check_open_amounts(receipt):
    totals = defaultdict(Decimal)
    references = {}
    # Allocations made in Collections carry their own settlement and were checked there.
    for allocation in receipt.allocations.filter(target_content_type__isnull=False, ar_settlement__isnull=True):
        key = (allocation.target_content_type_id, allocation.target_object_id)
        totals[key] += allocation.allocated_amount
        references[key] = (allocation.target_content_type, allocation.reference)
    for key, amount in totals.items():
        content_type, reference = references[key]
        model = content_type.model_class()
        fn = _OPEN_AMOUNT.get(model)
        if fn is None:
            continue
        obj = model.objects.filter(pk=key[1]).first()
        label = reference or str(obj or key[1])
        if obj is None:
            raise ValidationError(f'Allocation target {label} no longer exists.')
        open_amount = fn(obj, receipt)
        if open_amount is not None and amount > open_amount:
            raise ValidationError(f'{label} has only {open_amount:,.2f} open; {amount:,.2f} is allocated to it.')
