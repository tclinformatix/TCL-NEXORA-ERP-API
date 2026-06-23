"""
Serial-number resolution for stock movements
============================================
Serial-tracked items move one unit per serial, so a movement line carries a list
of serial numbers whose count must equal the line quantity. Inbound movements
**register** serials (get-or-create, status → IN_STOCK); outbound movements
**consume** them (validate IN_STOCK, flip to ISSUED / SCRAPPED). Each serial is
linked to its `InventoryStockLedger` row via `StockLedgerSerial` for traceability.

All functions run inside the caller's `@transaction.atomic` block.
"""

from django.core.exceptions import ValidationError

from inventory_management.models import SerialNumber
from inventory_management.stock_management.models import StockLedgerSerial


def is_serial_tracked(item):
    return bool(getattr(item, 'is_serial_tracked', False))


def _clean_list(serial_numbers):
    return [str(s).strip() for s in (serial_numbers or []) if str(s).strip()]


def validate_line_serials(item, quantity, serial_numbers):
    """
    For serial-tracked items the supplied serials must be unique and number exactly
    `quantity` (serials are quantity-1). Non-tracked items must not carry serials.
    Returns the cleaned list.
    """
    serials = _clean_list(serial_numbers)
    if not is_serial_tracked(item):
        if serials:
            raise ValidationError(
                f'Item "{getattr(item, "name", item.pk)}" is not serial-tracked; '
                f'remove the serial numbers.'
            )
        return []
    if len(set(serials)) != len(serials):
        raise ValidationError('Duplicate serial numbers supplied on a line.')
    if len(serials) != int(quantity):
        raise ValidationError(
            f'Item "{getattr(item, "name", item.pk)}" is serial-tracked — exactly '
            f'{int(quantity)} serial number(s) required, got {len(serials)}.'
        )
    return serials


def register_serials_in(ledger_entry, item, serial_numbers, *, company=None):
    """Inbound: get-or-create each serial, set IN_STOCK, link to the ledger row."""
    serials = _clean_list(serial_numbers)
    if not is_serial_tracked(item) or not serials:
        return
    for serial_no in serials:
        serial, _created = SerialNumber.objects.get_or_create(
            item=item, serial_no=serial_no,
            defaults={'company_id': company.pk if company else getattr(item, 'company_id', None)},
        )
        if serial.status != SerialNumber.SerialStatus.IN_STOCK:
            serial.status = SerialNumber.SerialStatus.IN_STOCK
            serial.save(update_fields=['status', 'updated_at'])
        StockLedgerSerial.objects.create(ledger_entry=ledger_entry, serial_number=serial)


def consume_serials_out(ledger_entry, item, serial_numbers,
                        new_status=SerialNumber.SerialStatus.ISSUED):
    """Outbound: validate each serial is IN_STOCK for this item, flip status, link."""
    serials = _clean_list(serial_numbers)
    if not is_serial_tracked(item) or not serials:
        return
    for serial_no in serials:
        serial = SerialNumber.objects.filter(item=item, serial_no=serial_no).first()
        if serial is None:
            raise ValidationError(
                f'Serial "{serial_no}" is not registered for item '
                f'"{getattr(item, "name", item.pk)}".'
            )
        if serial.status != SerialNumber.SerialStatus.IN_STOCK:
            raise ValidationError(
                f'Serial "{serial_no}" is not in stock (status: {serial.get_status_display()}).'
            )
        serial.status = new_status
        serial.save(update_fields=['status', 'updated_at'])
        StockLedgerSerial.objects.create(ledger_entry=ledger_entry, serial_number=serial)
