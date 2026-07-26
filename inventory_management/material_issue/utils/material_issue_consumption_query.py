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

    Sourced from the LINE-level link (`MaterialIssueLineItem.requisition_line`, or the PO
    provenance behind it), not the `MaterialIssue.requisition` header FK. The header is only
    populated when every line of a GRN-sourced issue traces to the SAME requisition — a GRN
    spanning several requisitions leaves it NULL by design (see
    `material_issue_grn_service.create_from_grn`), which used to make perfectly well-linked
    issues invisible here. The header FK is still unioned in so requisition-sourced issues
    that carry no line link continue to list.

    DRAFT / PENDING_APPROVAL issues are included so in-flight work is visible, flagged with
    `counts_towards_fulfilment=False` — only APPROVED, non-reversed issues move
    `RequisitionLineItem.issued_quantity` (maintained by `fulfilment_sync`).
    """
    from django.db.models import Q

    from inventory_management.material_issue.models import MaterialIssueLineItem
    from requisition_management.utils.fulfilment_sync import (
        _fulfils_requisition_line, resolve_requisition_line_for,
    )

    req_line_pks = list(requisition.line_items.values_list('pk', flat=True))

    # Which requisition line each issue line serves, and how much it moved — so the panel can
    # show the demand a document fed rather than just that it exists.
    served = {}
    if req_line_pks:
        line_filter = Q()
        for pk in req_line_pks:
            line_filter |= _fulfils_requisition_line(pk)
        for il in (
            MaterialIssueLineItem.objects
            .filter(line_filter)
            .select_related('requisition_line', 'purchase_order_line__tagged_requisition_line')
        ):
            req_line = resolve_requisition_line_for(il)
            if req_line is None:
                continue
            served.setdefault(il.material_issue_id, []).append({
                'requisition_line_no': req_line.line_no,
                'quantity': il.quantity,
            })

    issues = (
        MaterialIssue.objects
        .filter(Q(pk__in=served.keys()) | Q(requisition=requisition))
        .select_related('warehouse', 'project', 'cost_center', 'purchase_order',
                        'source_grn', 'journal_entry')
        .order_by('-issue_date', '-created_at')
        .distinct()
    )
    rows = []
    for mi in issues:
        counts = mi.status == MaterialIssueStatus.APPROVED and not mi.is_reversed
        rows.append({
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
            # False for DRAFT / PENDING_APPROVAL / reversed — listed for visibility, but not
            # part of issued_quantity. The UI greys these out.
            'counts_towards_fulfilment': counts,
            'served_lines': served.get(mi.pk, []),
            'journal_entry': str(mi.journal_entry_id) if mi.journal_entry_id else None,
            'journal_doc_no': getattr(mi.journal_entry, 'doc_no', None) if mi.journal_entry_id else None,
            'journal_entry_status': getattr(mi.journal_entry, 'status', None) if mi.journal_entry_id else None,
        })

    line_fulfilment = [{
        'line_no': l.line_no,
        'item_sku': getattr(l.requisition_item, 'sku', None),
        'item_name': getattr(l.requisition_item, 'name', None),
        'requisition_quantity': l.requisition_quantity,
        'issued_quantity': l.issued_quantity,
        'pending_quantity': l.get_pending_issue_quantity(),
        'issue_status': l.issue_status,
        'issue_status_display': l.get_issue_status_display(),
    } for l in requisition.line_items.select_related('requisition_item').order_by('line_no')]

    counted = [r for r in rows if r['counts_towards_fulfilment']]
    return {
        'rows': rows,
        'line_fulfilment': line_fulfilment,
        'totals': {
            'issue_count': len(rows),
            'counted_issue_count': len(counted),
            'total_value': sum((r['issue_value_base'] or _ZERO) for r in counted),
        },
    }
