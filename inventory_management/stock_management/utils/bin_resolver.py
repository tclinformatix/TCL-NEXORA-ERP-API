"""
Bin resolution for stock movements
==================================
Resolves an optional bin id from a request payload to a `BinLocation`, validating
that it belongs to the movement's warehouse. NULL/absent → the warehouse-level
default bucket (backward-compatible). Used by the entry-document line create/update.
"""

from django.core.exceptions import ValidationError

from inventory_management.warehouse_management.models import BinLocation


def resolve_bin(warehouse, bin_id):
    """
    Return a `BinLocation` for `bin_id` that belongs to `warehouse`, or None when
    no bin is supplied. Raises `ValidationError` if the bin is unknown or belongs
    to a different warehouse.
    """
    if not bin_id:
        return None
    bin_obj = BinLocation.objects.filter(pk=bin_id).first()
    if bin_obj is None:
        raise ValidationError(f'Bin "{bin_id}" not found.')
    if warehouse is not None and bin_obj.warehouse_id != getattr(warehouse, 'pk', warehouse):
        raise ValidationError(
            f'Bin "{bin_obj.code}" does not belong to warehouse '
            f'"{getattr(warehouse, "name", warehouse)}".'
        )
    return bin_obj
