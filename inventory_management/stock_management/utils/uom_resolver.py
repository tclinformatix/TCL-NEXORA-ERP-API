"""
UoM resolution for stock movements
==================================
Converts a quantity entered in a document UoM (e.g. purchase carton, sale box)
into the item's **base UoM**, which is the only unit the stock ledger and
`WarehouseStockBalance` ever store. Buy in cartons, issue in pieces — value and
on-hand stay consistent in base units.

Reuses the existing `UoMConversion` master and its safe `apply()` / `apply_inverse()`
(whitelisted-AST formula eval — never Python `eval`). A conversion is looked up in
either direction: a direct `entered_uom → base_uom` row is applied forward; a
reverse `base_uom → entered_uom` row is applied inverse. Same-UoM is a no-op.

All movement services call `to_base_quantity()` before posting a line.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from inventory_management.models import UoMConversion, UnitOfMeasure

_ZERO = Decimal('0')


def to_base_quantity(item, entered_quantity, entered_uom):
    """
    Convert `entered_quantity` (expressed in `entered_uom`) into the item's
    `base_uom` quantity, returned as a Decimal.

    - `entered_uom` None or equal to the item's base UoM → returned unchanged.
    - A `UoMConversion` for the company is resolved in either direction.
    - No usable conversion → `ValidationError` (the caller surfaces it per line).
    """
    qty = Decimal(str(entered_quantity if entered_quantity is not None else _ZERO))

    base_uom = getattr(item, 'base_uom', None)
    # No entered unit, or it already is the base unit → nothing to convert.
    if entered_uom is None or base_uom is None or entered_uom.pk == base_uom.pk:
        return qty

    company_id = getattr(item, 'company_id', None)

    forward = UoMConversion.objects.filter(
        company_id=company_id, from_uom=entered_uom, to_uom=base_uom, is_active=True,
    ).first()
    if forward is not None:
        return Decimal(str(forward.apply(qty, item)))

    reverse = UoMConversion.objects.filter(
        company_id=company_id, from_uom=base_uom, to_uom=entered_uom, is_active=True,
    ).first()
    if reverse is not None:
        return Decimal(str(reverse.apply_inverse(qty, item)))

    raise ValidationError(
        f'No active UoM conversion between "{getattr(entered_uom, "symbol", entered_uom)}" '
        f'and the base unit "{getattr(base_uom, "symbol", base_uom)}" for item '
        f'"{getattr(item, "name", item.pk)}". Define a UoM conversion first.'
    )


def resolve_line_quantity(item, payload):
    """
    Resolve a movement line's quantity from a request payload, returning
    ``(base_quantity, entered_quantity, entered_uom)``.

    - When the payload carries an `entered_uom` (or `entered_uom_id`), the line is
      captured in that unit: `entered_quantity` (falling back to `quantity`) is
      converted to the item's base UoM via `to_base_quantity`.
    - Otherwise the supplied `quantity` is already in base UoM and the entered_*
      fields are left null (backward-compatible).

    Used by every entry document's line create/update so the conversion lives in
    one place. The stored `quantity` is always the base-UoM value the ledger uses.
    """
    entered_uom_id = payload.get('entered_uom_id', payload.get('entered_uom'))
    if entered_uom_id:
        entered_uom = UnitOfMeasure.objects.filter(pk=entered_uom_id).first()
        if entered_uom is None:
            raise ValidationError(f'Entered UoM "{entered_uom_id}" not found.')
        raw = payload.get('entered_quantity', payload.get('quantity', 0))
        entered_quantity = Decimal(str(raw if raw is not None else 0))
        base_quantity = to_base_quantity(item, entered_quantity, entered_uom)
        return base_quantity, entered_quantity, entered_uom

    base_quantity = Decimal(str(payload.get('quantity', 0) or 0))
    return base_quantity, None, None
