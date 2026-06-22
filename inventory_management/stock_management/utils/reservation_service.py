"""
Stock reservation / available-to-promise (ATP)
=============================================
A soft-commit layer over the AVAILABLE bucket so two demands never promise the
same units. `available_to_promise = quantity − reserved_quantity`.

  reserve(...)   → guard ATP, bump the bucket's reserved_quantity, open a
                   StockReservation (ACTIVE) against a demand document.
  consume(...)   → the demand withdrew the stock (apply_out already dropped
                   quantity); drop reserved_quantity too and mark CONSUMED.
  release(...)   → cancel an open reservation; drop reserved_quantity, mark RELEASED.

Reservations are demand-agnostic (content-type + object id), so a Sales Order or
production order reserves through the same calls as a Material Issue today.
All functions run inside the caller's @transaction.atomic block.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from inventory_management.stock_management.models import (
    WarehouseStockBalance, StockReservation, StockStatus,
)

_ZERO = Decimal('0')


def _balance_filter(item, warehouse, bin, batch):
    return dict(item=item, warehouse=warehouse, bin=bin, batch=batch,
               stock_status=StockStatus.AVAILABLE)


def available_to_promise(item, warehouse, *, bin=None, batch=None):
    """on-hand − reserved for the AVAILABLE bucket (0 when no balance row exists)."""
    bal = WarehouseStockBalance.objects.filter(**_balance_filter(item, warehouse, bin, batch)).first()
    if bal is None:
        return _ZERO
    return bal.available_to_promise


def reserve(company, source, item, warehouse, quantity, *, bin=None, batch=None, employee=None):
    """
    Reserve `quantity` of AVAILABLE stock for `source` (a demand instance). Raises
    if available-to-promise is insufficient. Returns the StockReservation.
    """
    qty = Decimal(str(quantity or _ZERO))
    if qty <= _ZERO:
        raise ValidationError('Reservation quantity must be greater than zero.')

    balance = (
        WarehouseStockBalance.objects.select_for_update()
        .filter(**_balance_filter(item, warehouse, bin, batch)).first()
    )
    atp = balance.available_to_promise if balance else _ZERO
    if atp < qty:
        raise ValidationError(
            f'Cannot reserve {qty} of "{getattr(item, "name", item.pk)}" — only {atp} '
            f'available-to-promise in "{getattr(warehouse, "name", warehouse.pk)}".'
        )

    WarehouseStockBalance.objects.filter(pk=balance.pk).update(
        reserved_quantity=balance.reserved_quantity + qty)

    ct = ContentType.objects.get_for_model(source.__class__) if source is not None else None
    return StockReservation.objects.create(
        company=company, item=item, warehouse=warehouse, bin=bin, batch=batch,
        quantity=qty, status=StockReservation.ReservationStatus.ACTIVE,
        source_content_type=ct,
        source_object_id=str(source.pk) if source is not None else None,
        created_by=employee,
    )


def _settle(reservation, new_status):
    """Drop the reserved_quantity this reservation held and set its terminal status."""
    if reservation.status != StockReservation.ReservationStatus.ACTIVE:
        return reservation
    balance = (
        WarehouseStockBalance.objects.select_for_update()
        .filter(**_balance_filter(reservation.item, reservation.warehouse,
                                  reservation.bin, reservation.batch)).first()
    )
    if balance is not None:
        new_reserved = max(_ZERO, balance.reserved_quantity - (reservation.quantity or _ZERO))
        WarehouseStockBalance.objects.filter(pk=balance.pk).update(reserved_quantity=new_reserved)
    reservation.status = new_status
    reservation.released_at = timezone.now()
    reservation.save(update_fields=['status', 'released_at'])
    return reservation


def consume(reservation):
    """Mark a reservation fulfilled — its units physically left stock."""
    return _settle(reservation, StockReservation.ReservationStatus.CONSUMED)


def release(reservation):
    """Cancel an open reservation, returning its units to available-to-promise."""
    return _settle(reservation, StockReservation.ReservationStatus.RELEASED)


def _active_for_source(source):
    if source is None:
        return StockReservation.objects.none()
    ct = ContentType.objects.get_for_model(source.__class__)
    return StockReservation.objects.select_for_update().filter(
        source_content_type=ct, source_object_id=str(source.pk),
        status=StockReservation.ReservationStatus.ACTIVE,
    )


def consume_for_source(source):
    """Consume every ACTIVE reservation held by a demand document (on fulfilment)."""
    for r in _active_for_source(source):
        consume(r)


def release_for_source(source):
    """Release every ACTIVE reservation held by a demand document (on cancel/reverse)."""
    for r in _active_for_source(source):
        release(r)
