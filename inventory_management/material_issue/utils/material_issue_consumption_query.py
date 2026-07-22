"""
Consumption traceability — "what has been issued against this document?"

The reverse of `material_issue_source_service`. Feeds the Material Issues panel on the
Purchase Order, GRN and Requisition detail pages.

Permission note
---------------
These are plain ORM queries, deliberately NOT an HTTP call into the material-issue API.
Each host module exposes its own endpoint over these functions gated by ITS OWN
permission (`purchase-order:view`, the GRN module's view, `requisition:view`), so a user
who can see a purchase order can see what was consumed against it without also needing
`material-issue` grants.

`MaterialIssueLineSource` is the authoritative record of receipt-level consumption; the
denormalised `MaterialIssue.purchase_order` header tag is only a filtering hint and is
not used here.
"""

from decimal import Decimal

from django.db.models import Sum, F, DecimalField, ExpressionWrapper

from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineSource, MaterialIssueStatus,
)

_ZERO = Decimal('0')

# Only approved, unreversed issues have actually consumed anything.
_CONSUMED = dict(
    line__material_issue__status=MaterialIssueStatus.APPROVED,
    line__material_issue__is_reversed=False,
)


def _serialize_source_rows(rows):
    out = []
    for r in rows:
        mi = r.line.material_issue
        je = mi.journal_entry if mi.journal_entry_id else None
        out.append({
            'material_issue_id': str(r.line.material_issue_id),
            'issue_no': mi.issue_no,
            'issue_date': mi.issue_date,
            'status': mi.status,
            'warehouse_name': getattr(mi.warehouse, 'name', None),
            'project_name': getattr(mi.project, 'project_name', None),
            'cost_center_name': getattr(mi.cost_center, 'cost_center_name', None),
            'line_no': r.line.line_no,
            'item_sku': getattr(r.line.item, 'sku', None),
            'item_name': getattr(r.line.item, 'name', None),
            'grn_no': getattr(getattr(r.grn_line, 'grn', None), 'grn_no', None),
            'grn_line_no': getattr(r.grn_line, 'line_no', None),
            'quantity': r.quantity,
            'unit_cost': r.unit_cost,
            'total_cost': (r.quantity or _ZERO) * (r.unit_cost or _ZERO),
            'basis': r.basis,
            # Posted consumption voucher for this issue (repeated across the issue's rows).
            'journal_entry': str(mi.journal_entry_id) if mi.journal_entry_id else None,
            'journal_doc_no': getattr(je, 'doc_no', None),
            'journal_entry_status': getattr(je, 'status', None),
        })
    return out


def _source_queryset(**filters):
    return (
        MaterialIssueLineSource.objects
        .filter(**_CONSUMED, **filters)
        .select_related(
            'grn_line__grn',
            'line__item',
            'line__material_issue__warehouse',
            'line__material_issue__project',
            'line__material_issue__cost_center',
            'line__material_issue__journal_entry',
        )
        .order_by('-line__material_issue__issue_date', 'line__line_no')
    )


def _totals(qs):
    agg = qs.aggregate(
        total_quantity=Sum('quantity'),
        total_value=Sum(
            ExpressionWrapper(
                F('quantity') * F('unit_cost'),
                output_field=DecimalField(max_digits=18, decimal_places=3),
            )
        ),
    )
    return {
        'total_quantity': agg['total_quantity'] or _ZERO,
        'total_value': agg['total_value'] or _ZERO,
    }


def issues_for_purchase_order(purchase_order):
    """Everything consumed from stock received against this PO."""
    qs = _source_queryset(grn_line__po_line_item__purchase_order=purchase_order)
    return {'rows': _serialize_source_rows(qs), 'totals': _totals(qs)}


def issues_for_grn(grn):
    """Everything consumed from stock received on this GRN."""
    qs = _source_queryset(grn_line__grn=grn)
    return {'rows': _serialize_source_rows(qs), 'totals': _totals(qs)}


def issues_for_requisition(requisition):
    """
    Issues raised to fulfil this requisition.

    Requisition fulfilment is tracked on the requisition line itself
    (`RequisitionLineItem.issued_quantity`, maintained by
    `material_issue_requisition_service`), so this reports the issue documents rather
    than recomputing quantities that are already authoritative elsewhere.
    """
    issues = (
        MaterialIssue.objects
        .filter(requisition=requisition)
        .select_related('warehouse', 'project', 'cost_center', 'purchase_order',
                        'source_grn', 'journal_entry')
        .order_by('-issue_date', '-created_at')
    )
    rows = [{
        'material_issue_id': str(mi.pk),
        'issue_no': mi.issue_no,
        'issue_date': mi.issue_date,
        'status': mi.status,
        'status_display': mi.get_status_display(),
        'warehouse_name': getattr(mi.warehouse, 'name', None),
        'project_name': getattr(mi.project, 'project_name', None),
        'cost_center_name': getattr(mi.cost_center, 'cost_center_name', None),
        'purchase_order_no': getattr(mi.purchase_order, 'po_no', None),
        'source_grn_no': getattr(mi.source_grn, 'grn_no', None),
        'issue_value_base': mi.issue_value_base,
        'is_reversed': mi.is_reversed,
        'journal_entry': str(mi.journal_entry_id) if mi.journal_entry_id else None,
        'journal_doc_no': getattr(mi.journal_entry, 'doc_no', None) if mi.journal_entry_id else None,
        'journal_entry_status': getattr(mi.journal_entry, 'status', None) if mi.journal_entry_id else None,
    } for mi in issues]

    line_rows = (
        requisition.line_items
        .select_related('requisition_item')
        .values(
            'line_no', 'requisition_item__sku', 'requisition_item__name',
            'requisition_quantity', 'issued_quantity', 'issue_status',
        )
        .order_by('line_no')
    )
    return {
        'rows': rows,
        'line_fulfilment': [{
            'line_no': l['line_no'],
            'item_sku': l['requisition_item__sku'],
            'item_name': l['requisition_item__name'],
            'requisition_quantity': l['requisition_quantity'],
            'issued_quantity': l['issued_quantity'],
            'issue_status': l['issue_status'],
        } for l in line_rows],
        'totals': {
            'issue_count': len(rows),
            'total_value': sum((r['issue_value_base'] or _ZERO) for r in rows),
        },
    }
