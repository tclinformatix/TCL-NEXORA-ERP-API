"""
Material Issue — issuing against a specific GRN
==============================================
Lets a user raise an issue directly from a receipt ("issue what we just received"),
which is the only creation path that gives an exact, user-asserted provenance rather
than one derived at approval.

  issuable_grn_lines(grn)          → per-line remaining-issuable feed for the picker
  MaterialIssueGrnService
      .create_from_grn(...)        → seed a DRAFT issue from selected GRN lines

What "remaining issuable" means
-------------------------------
A GRN line's received quantity is NOT what can be issued. Three things reduce it:
  1. QC — only the accepted portion is ever released into AVAILABLE; the rest is
     rejected/scrapped or still sitting in QUARANTINE.
  2. Prior issues — quantity already drawn against this GRN line by approved issues.
  3. Reality — the stock may since have been transferred, adjusted or consumed by a
     free-form issue, so the bucket can hold less than (1) − (2) suggests.

We therefore clamp to the live AVAILABLE balance. Even so this figure is a UI
affordance, not a lock: the authoritative guards remain the reservation soft-commit at
submit and the hard availability check in StockMovementService.apply_out.
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum, Q
from django.utils import timezone
from django.core.exceptions import ValidationError

from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem, MaterialIssueStatus, SourceLinkBasis,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

# Issues that have actually consumed stock. DRAFT/PENDING/REJECTED have not withdrawn
# anything yet, so they must not reduce what is still issuable.
_CONSUMED_STATUSES = [MaterialIssueStatus.APPROVED]


def issuable_grn_lines(grn):
    """
    Per-line issuable feed for a GRN, computed in a bounded number of queries
    (no per-line lookups — this must not degrade as GRNs get bigger).

    Returns a list of dicts for the picker.
    """
    from inventory_management.stock_management.models import WarehouseStockBalance

    lines = list(
        grn.line_items
        .select_related(
            'po_line_item__item__base_uom', 'po_line_item__order_unit', 'batch', 'bin',
        )
        .annotate(
            # QC-accepted total for this line (what was ever released to AVAILABLE).
            qc_accepted=Sum('qc_inspection_lines__accepted_quantity', distinct=False),
        )
        .order_by('line_no')
    )
    if not lines:
        return []

    # Already issued against these GRN lines, in one grouped query.
    from inventory_management.material_issue.models import MaterialIssueLineSource
    issued_rows = (
        MaterialIssueLineSource.objects
        .filter(
            grn_line__in=lines,
            line__material_issue__status__in=_CONSUMED_STATUSES,
            line__material_issue__is_reversed=False,
        )
        .values('grn_line_id')
        .annotate(total=Sum('quantity'))
    )
    issued_by_line = {r['grn_line_id']: r['total'] or _ZERO for r in issued_rows}

    # Live on-hand per (item, batch, status) in this GRN's warehouse, in one query.
    # QUARANTINE is fetched alongside AVAILABLE purely so we can tell the user WHY a line
    # is not issuable — "still awaiting QC release" and "the stock is gone" look identical
    # from the AVAILABLE bucket alone, and conflating them sends people hunting the wrong
    # problem.
    item_ids = {l.po_line_item.item_id for l in lines if l.po_line_item_id}
    balance_rows = (
        WarehouseStockBalance.objects
        .filter(
            warehouse=grn.warehouse, item_id__in=item_ids,
            stock_status__in=['AVAILABLE', 'QUARANTINE'],
        )
        .values('item_id', 'batch_id', 'stock_status')
        .annotate(qty=Sum('quantity'), reserved=Sum('reserved_quantity'),
                  value=Sum('total_value'))
    )
    # Indicative unit cost = live moving-average of the item's AVAILABLE stock
    # (Σ value / Σ qty). This is what post_issue will actually charge at approval, so it
    # is the honest figure to preview — the final cost is still resolved at approval.
    atp_by_key, quarantine_by_item = {}, {}
    avail_value_by_item, avail_qty_by_item = {}, {}
    for r in balance_rows:
        net = (r['qty'] or _ZERO) - (r['reserved'] or _ZERO)
        if r['stock_status'] == 'AVAILABLE':
            atp_by_key[(r['item_id'], r['batch_id'])] = net
            avail_value_by_item[r['item_id']] = (
                avail_value_by_item.get(r['item_id'], _ZERO) + (r['value'] or _ZERO))
            avail_qty_by_item[r['item_id']] = (
                avail_qty_by_item.get(r['item_id'], _ZERO) + (r['qty'] or _ZERO))
        else:
            quarantine_by_item[r['item_id']] = (
                quarantine_by_item.get(r['item_id'], _ZERO) + (r['qty'] or _ZERO)
            )

    out = []
    for line in lines:
        po_line = line.po_line_item
        item = getattr(po_line, 'item', None)
        if item is None:
            continue

        received = line.received_quantity or _ZERO
        accepted = line.qc_accepted or _ZERO
        already_issued = issued_by_line.get(line.pk, _ZERO)

        atp = atp_by_key.get((item.pk, line.batch_id))
        if atp is None:
            # Fall back to the item's total AVAILABLE in the warehouse when the batch
            # dimension does not line up (non-batch-tracked stock).
            atp = sum(
                (v for (i, _b), v in atp_by_key.items() if i == item.pk), _ZERO,
            )

        remaining = max(_ZERO, accepted - already_issued)
        remaining_issuable = min(remaining, max(_ZERO, atp))

        # Live moving-average unit cost of this item's AVAILABLE stock (what approval will
        # charge). Guard divide-by-zero; leave None when there is no priced stock on hand.
        avail_qty = avail_qty_by_item.get(item.pk, _ZERO)
        indicative_unit_cost = (
            (avail_value_by_item.get(item.pk, _ZERO) / avail_qty).quantize(Decimal('0.001'))
            if avail_qty > _ZERO else None
        )
        indicative_value = (
            (remaining_issuable * indicative_unit_cost).quantize(Decimal('0.001'))
            if indicative_unit_cost is not None else None
        )

        # Tell the UI *why* a line cannot be issued, so it can explain rather than
        # silently disable the row. Each branch names a different thing to go fix.
        quarantined = quarantine_by_item.get(item.pk, _ZERO)
        if accepted <= _ZERO:
            reason = 'Not yet inspected by QC'
        elif remaining <= _ZERO:
            reason = 'Fully issued'
        elif remaining_issuable <= _ZERO and quarantined > _ZERO:
            # Accepted on paper but the release cascade has not run — the QC inspection
            # is still awaiting approval.
            reason = 'Awaiting QC approval — stock is still in quarantine'
        elif remaining_issuable <= _ZERO:
            reason = 'No stock on hand (moved, adjusted or consumed elsewhere)'
        else:
            reason = None

        out.append({
            'grn_line_id': str(line.pk),
            'line_no': line.line_no,
            'item_id': str(item.pk),
            'item_name': item.name,
            'item_sku': item.sku,
            'batch_id': str(line.batch_id) if line.batch_id else None,
            'batch_number': getattr(line.batch, 'batch_number', None),
            'bin_id': str(line.bin_id) if line.bin_id else None,
            'bin_code': getattr(line.bin, 'code', None),
            'received_quantity': received,
            'qc_accepted_quantity': accepted,
            'already_issued': already_issued,
            'remaining_issuable': remaining_issuable,
            'on_hand_atp': max(_ZERO, atp),
            'unavailable_reason': reason,
            # UoM: the item base UoM is the ledger unit the issue quantity is stored in;
            # order UoM is what the GRN was received in (equal magnitude in this system —
            # GRN posts received straight to the base-unit ledger with no conversion).
            'base_uom_symbol': getattr(getattr(item, 'base_uom', None), 'symbol', None),
            'order_uom_symbol': getattr(getattr(po_line, 'order_unit', None), 'symbol', None),
            # Indicative cost preview (final cost set at approval from moving-average).
            'indicative_unit_cost': indicative_unit_cost,
            'indicative_value': indicative_value,
        })
    return out


def resolve_grn_sourced_line(issue, *, item_id=None, grn_line_id=None, qty, exclude_line=None):
    """
    Enforce, for a GRN-sourced issue, that a line added/edited on the detail page can only
    draw an item that this GRN actually received, and only within that GRN line's
    remaining-issuable headroom.

    `create_from_grn` already validates the initial lines against `issuable_grn_lines`; this
    is the same gate for the later add-line / update-line paths, which are otherwise
    GRN-unaware. Returns `(grn_line, feed_row)` so the caller can stamp provenance
    (grn_line / purchase_order_line / requisition_line / EXPLICIT) exactly like
    `create_from_grn`. Returns `(None, None)` for non-GRN issues (caller keeps its
    free-form behaviour).

    Raises ValidationError when the item is not on the GRN, when the item is ambiguous
    (received on multiple GRN lines — the caller must pass `grn_line_id`), or when the
    requested quantity exceeds the line's remaining issuable net of what this same draft
    already commits to that GRN line.
    """
    grn = issue.source_grn
    if grn is None:
        return None, None

    feed = {row['grn_line_id']: row for row in issuable_grn_lines(grn)}

    grn_line_id = str(grn_line_id) if grn_line_id else None
    if grn_line_id:
        row = feed.get(grn_line_id)
        if row is None:
            raise ValidationError(
                f'GRN line {grn_line_id} does not belong to source GRN {grn.grn_no}.'
            )
    else:
        target_item = str(item_id) if item_id else None
        matches = [r for r in feed.values() if r['item_id'] == target_item]
        if not matches:
            raise ValidationError(
                f'Item does not belong to source GRN {grn.grn_no}; '
                'only received items can be issued.'
            )
        if len(matches) > 1:
            raise ValidationError(
                'This item was received on multiple GRN lines; '
                'select a specific GRN line to issue against.'
            )
        row = matches[0]
        grn_line_id = row['grn_line_id']

    try:
        qty = Decimal(str(qty if qty is not None else '0'))
    except Exception:
        raise ValidationError('Invalid quantity.')
    if qty <= _ZERO:
        raise ValidationError('Quantity must be greater than zero.')

    # remaining_issuable already nets APPROVED issues; also subtract what THIS draft commits
    # to the same GRN line so a single draft cannot self-over-issue past the receipt.
    sibling_qs = issue.line_items.filter(grn_line_id=grn_line_id)
    if exclude_line is not None:
        sibling_qs = sibling_qs.exclude(pk=exclude_line.pk)
    sibling_committed = sibling_qs.aggregate(total=Sum('quantity'))['total'] or _ZERO

    headroom = row['remaining_issuable'] - sibling_committed
    if qty > headroom:
        capped = headroom if headroom > _ZERO else _ZERO
        raise ValidationError(
            f'{row["item_name"]}: requested {qty} exceeds the issuable quantity of {capped}'
            + (f' — {row["unavailable_reason"]}.' if row['unavailable_reason'] else '.')
        )

    from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem
    grn_line = (
        GoodsReceiptNoteLineItem.objects
        .select_related('po_line_item__item', 'po_line_item__tagged_requisition_line')
        .get(pk=grn_line_id)
    )
    return grn_line, row


class MaterialIssueGrnService:
    """Creates a DRAFT material issue from selected lines of a GRN."""

    @transaction.atomic
    def create_from_grn(self, grn, company, employee, *, lines, issue_date=None,
                        project_id=None, cost_center_id=None, purpose=None, remarks=None):
        """
        `lines` is [{grn_line_id, quantity, bin_id?, batch_id?, serial_numbers?, remarks?}].

        Every quantity is re-validated server-side against the same remaining-issuable
        figure the picker showed — the client-side max is a convenience, not a control.
        """
        if grn.status != 'APPROVED':
            raise ValidationError(
                f'Material can only be issued from an APPROVED GRN. Current status: {grn.status}.'
            )
        if getattr(grn, 'is_reversed', False):
            raise ValidationError(f'GRN {grn.grn_no} has been reversed; it cannot supply an issue.')
        if not lines:
            raise ValidationError('Select at least one GRN line to issue.')

        feed = {row['grn_line_id']: row for row in issuable_grn_lines(grn)}

        # Validate everything before writing anything, so a bad line cannot leave a
        # half-populated draft behind.
        validated = []
        errors = []
        for raw in lines:
            grn_line_id = str(raw.get('grn_line_id') or '')
            row = feed.get(grn_line_id)
            if row is None:
                errors.append(f'GRN line {grn_line_id} does not belong to GRN {grn.grn_no}.')
                continue
            try:
                qty = Decimal(str(raw.get('quantity') or '0'))
            except Exception:
                errors.append(f'Line {row["line_no"]}: invalid quantity.')
                continue
            if qty <= _ZERO:
                continue  # deselected line
            if qty > row['remaining_issuable']:
                errors.append(
                    f'Line {row["line_no"]} ({row["item_name"]}): requested {qty} exceeds '
                    f'the issuable quantity of {row["remaining_issuable"]}'
                    + (f' — {row["unavailable_reason"]}.' if row['unavailable_reason'] else '.')
                )
                continue
            validated.append((row, raw, qty))

        if errors:
            raise ValidationError(errors)
        if not validated:
            raise ValidationError('No line had an issue quantity greater than zero.')

        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem,
        )
        grn_lines = {
            str(l.pk): l for l in GoodsReceiptNoteLineItem.objects
            .filter(pk__in=[row['grn_line_id'] for row, _r, _q in validated])
            .select_related('po_line_item__item', 'po_line_item__tagged_requisition_line')
        }

        # Resolve the requisition line each GRN-sourced line ultimately fulfils
        # (GRN ← PO line ← tagged requisition line), so the issue reflects onto the
        # requisition's store-issue fulfilment axis (issued_quantity / issue_status) at
        # approval — the same axis create_from_requisition drives. Guarded for null:
        # direct (non-requisitioned) PO lines simply carry no requisition link.
        req_line_by_grn_line = {}
        distinct_requisition_ids = set()
        for row, _raw, _qty in validated:
            po_line = grn_lines[row['grn_line_id']].po_line_item
            req_line = getattr(po_line, 'tagged_requisition_line', None)
            req_line_by_grn_line[row['grn_line_id']] = req_line
            if req_line is not None:
                distinct_requisition_ids.add(req_line.requisition_id)

        issue = MaterialIssue(
            company=company,
            warehouse=grn.warehouse,
            project_id=project_id or None,
            cost_center_id=cost_center_id or None,
            source_grn=grn,
            purchase_order=grn.purchase_order,
            # Link the header requisition only when every tagged line traces to the SAME
            # requisition, so the requisition detail surfaces this issue document. A GRN
            # whose lines span multiple requisitions keeps the header null; the per-line
            # requisition_line below still drives fulfilment correctly in either case.
            requisition_id=(
                next(iter(distinct_requisition_ids))
                if len(distinct_requisition_ids) == 1 else None
            ),
            status=MaterialIssueStatus.DRAFT,
            issue_date=issue_date or timezone.now().date(),
            issued_by=employee,
            purpose=purpose,
            remarks=remarks,
            created_by=employee,
            last_updated_by=employee,
        )
        issue.save()

        for idx, (row, raw, qty) in enumerate(validated, start=1):
            grn_line = grn_lines[row['grn_line_id']]
            MaterialIssueLineItem(
                material_issue=issue,
                line_no=idx,
                item=grn_line.po_line_item.item,
                quantity=qty,
                entered_quantity=qty,
                bin_id=raw.get('bin_id') or row['bin_id'],
                batch_id=raw.get('batch_id') or row['batch_id'],
                serial_numbers=raw.get('serial_numbers') or [],
                # The provenance IS the reason this document exists — record it up front
                # rather than deriving it at approval.
                grn_line=grn_line,
                purchase_order_line=grn_line.po_line_item,
                # GRN ← PO ← requisition backtrack, so approval updates the requisition's
                # issued_quantity / issue_status (and budget/BOQ consumption, which also
                # reads requisition_line).
                requisition_line=req_line_by_grn_line.get(row['grn_line_id']),
                source_link_basis=SourceLinkBasis.EXPLICIT,
                remarks=raw.get('remarks'),
                created_by=employee,
                last_updated_by=employee,
            ).save()

        return issue
