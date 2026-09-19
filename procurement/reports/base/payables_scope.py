"""
Which part of a vendor bill belongs to a project / item scope — shared by the payables reports.

A bill can bill goods for several projects (one PO, lines tagged to different requisitions,
received into different project warehouses). Payments, debit notes and advance adjustments are
made against the whole bill, never a line, so a project- or item-scoped report can only
attribute them **pro rata**: in proportion to the bill lines that fall in the scope. Every report
that uses this labels those figures as pro-rata; unscoped reports use the bill's own amounts.

A bill line's project, in order of authority:
  1. the project of the warehouse the goods were received into (what the site actually got);
  2. the project of the requisition line the PO line was raised from;
  3. the project of the requisition the whole PO was raised for.
"""
from decimal import Decimal

_ZERO = Decimal('0')
_ONE = Decimal('1')


def line_project_id(line):
    warehouse = getattr(getattr(line.grn_line, 'grn', None), 'warehouse', None)
    if warehouse is not None and warehouse.project_id:
        return str(warehouse.project_id)
    requisition = getattr(getattr(line.po_line, 'tagged_requisition_line', None), 'requisition', None)
    if requisition is not None and requisition.project_id:
        return str(requisition.project_id)
    try:
        raised = line.vendor_bill.purchase_order.requisition
        if raised and raised.requisition_no_id and raised.requisition_no.project_id:
            return str(raised.requisition_no.project_id)
    except Exception:  # noqa: BLE001 — no raise chain: the line has no project
        pass
    return None


def line_value(line):
    """What a line adds to the bill's payable: line total + VAT − AIT."""
    return (line.line_total or _ZERO) + (line.vat_amount or _ZERO) - (line.ait_amount or _ZERO)


BILL_LINE_RELATED = (
    'grn_line__grn__warehouse', 'po_line__tagged_requisition_line__requisition',
    'item__sub_category__category', 'vendor_bill__purchase_order__requisition__requisition_no',
)


class BillScope:
    """``share(bill)`` = fraction of the bill inside the project / item scope (1 when unscoped)."""

    def __init__(self, projects=None, categories=None, items=None):
        self.projects = {str(getattr(p, 'pk', p)) for p in (projects or [])}
        self.categories = {str(getattr(c, 'pk', c)) for c in (categories or [])}
        self.items = {str(getattr(i, 'pk', i)) for i in (items or [])}
        self._cache = {}

    @property
    def active(self):
        return bool(self.projects or self.categories or self.items)

    def line_in_scope(self, line):
        if self.projects and line_project_id(line) not in self.projects:
            return False
        if self.categories:
            category_id = getattr(getattr(getattr(line.item, 'sub_category', None), 'category', None), 'pk', None)
            if str(category_id) not in self.categories:
                return False
        if self.items and str(line.item_id) not in self.items:
            return False
        return True

    def share(self, bill):
        if not self.active:
            return _ONE
        key = str(bill.pk)
        if key not in self._cache:
            lines = list(bill.line_items.select_related(*BILL_LINE_RELATED))
            total = sum((line_value(l) for l in lines), _ZERO)
            inside = sum((line_value(l) for l in lines if self.line_in_scope(l)), _ZERO)
            if total > _ZERO:
                self._cache[key] = inside / total
            else:  # a zero-value bill: in scope if any line is
                self._cache[key] = _ONE if any(self.line_in_scope(l) for l in lines) else _ZERO
        return self._cache[key]

    def describe(self, projects=(), categories=()):
        parts = []
        if projects:
            parts.append('Projects: ' + ', '.join(p.short_name or p.project_name or p.pk for p in projects))
        if categories:
            parts.append('Item categories: ' + ', '.join(c.name for c in categories))
        return '; '.join(parts)
