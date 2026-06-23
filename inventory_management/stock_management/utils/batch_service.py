"""
Batch / lot resolution for stock movements
==========================================
Batch-tracked items carry a `Batch` on every movement line (one batch per line):

  * IN  movements (receipt, opening, write-on) **register** the batch — get-or-create
    a `Batch` by (item, batch_number), capturing manufacture/expiry dates.
  * OUT movements (issue, transfer, write-off) **pick** a batch. An explicit batch is
    used as given; otherwise the earliest-expiry batch with enough AVAILABLE stock is
    chosen (**FEFO** — first-expiry-first-out, falling back to oldest registration).

A line spanning more than one batch is not auto-split here — pick a batch that can
cover the line (or split the line), which keeps `batch` a simple per-line dimension
(mirroring `bin`). The balance key already includes batch, so each lot is valued and
counted independently.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import F

from inventory_management.models import Batch
from inventory_management.stock_management.models import WarehouseStockBalance, StockStatus

_ZERO = Decimal('0')


def is_batch_tracked(item):
    return bool(getattr(item, 'is_batch_tracked', False))


def register_batch(item, *, batch_number, manufacture_date=None, expiry_date=None):
    """Get-or-create a Batch for an inbound movement. Returns the Batch (or None)."""
    if not batch_number:
        if is_batch_tracked(item):
            raise ValidationError(
                f'Item "{getattr(item, "name", item.pk)}" is batch-tracked — a batch number '
                f'is required to receive it.'
            )
        return None
    batch, _created = Batch.objects.get_or_create(
        item=item, batch_number=str(batch_number).strip(),
        defaults={
            'company_id': getattr(item, 'company_id', None),
            'manufacture_date': manufacture_date or None,
            'expiry_date': expiry_date or None,
        },
    )
    return batch


def resolve_existing_batch(item, batch_id):
    if not batch_id:
        return None
    batch = Batch.objects.filter(pk=batch_id, item=item).first()
    if batch is None:
        raise ValidationError(f'Batch "{batch_id}" not found for item "{getattr(item, "name", item.pk)}".')
    return batch


def pick_fefo_batch(item, warehouse, qty, *, bin=None, stock_status=StockStatus.AVAILABLE):
    """
    Choose the earliest-expiry batch of `item` in `warehouse`/`bin` that has at least
    `qty` available (FEFO; NULL expiry sorts last, then oldest batch first). Raises if
    no single batch can cover the line.
    """
    qty = Decimal(str(qty or _ZERO))
    candidates = (
        WarehouseStockBalance.objects
        .filter(item=item, warehouse=warehouse, bin=bin, stock_status=stock_status,
                batch__isnull=False, quantity__gte=qty)
        .select_related('batch')
        .order_by(F('batch__expiry_date').asc(nulls_last=True), 'batch__created_at')
    )
    balance = candidates.first()
    if balance is None:
        raise ValidationError(
            f'No single batch of "{getattr(item, "name", item.pk)}" has {qty} available for '
            f'FEFO picking in "{getattr(warehouse, "name", warehouse.pk)}". Select a batch '
            f'explicitly or split the line.'
        )
    return balance.batch


def resolve_line_batch(item, payload):
    """
    Resolve the batch to store on a line at create/update time from a request payload:
      * `batch_id`     → an existing batch (typically an explicit OUT pick), or
      * `batch_number` → register/get the batch (inbound — captures mfg/expiry), or
      * neither        → None (OUT lines of batch-tracked items are FEFO-filled at approval).
    """
    batch_id = payload.get('batch_id')
    if batch_id:
        return resolve_existing_batch(item, batch_id)
    batch_number = payload.get('batch_number')
    if batch_number:
        return register_batch(
            item, batch_number=batch_number,
            manufacture_date=payload.get('manufacture_date'),
            expiry_date=payload.get('expiry_date'),
        )
    return None


def resolve_out_batch(item, warehouse, qty, *, bin=None, batch_id=None,
                      stock_status=StockStatus.AVAILABLE):
    """
    Resolve the batch to withdraw for an outbound line: explicit `batch_id` if given,
    else FEFO when the item is batch-tracked, else None (non-tracked → default bucket).
    """
    if batch_id:
        return resolve_existing_batch(item, batch_id)
    if is_batch_tracked(item):
        return pick_fefo_batch(item, warehouse, qty, bin=bin, stock_status=stock_status)
    return None
