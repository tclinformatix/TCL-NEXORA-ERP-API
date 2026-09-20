"""
B7 — Delivery-wise Bill Statement (the running-account bill sheet).

For one supplier (optionally one PO, some projects, some items), what the paper R/A bill carries:

  1. Deliveries in the period — challan date and no, GRN, challan qty vs received vs accepted qty
     (short / excess), PO rate and value, and how much of each delivery has been billed.
  2. Item summary — billed quantity and amount "up to previous", "in this period" and "up to date",
     against the PO quantity (the work order).
  3. Received-amount status — billed to date, advances paid, paid against bills, advances
     adjusted, debit notes, and what is still outstanding.
  4. Payments log — every payment / adjustment / debit note on the bills in scope, with the
     outstanding after each (the handwritten "Paid 7/1/26 … → 47,42,880" column).

Money is paid against whole bills; with a project / item scope the money figures are attributed
pro rata to the bill lines in scope (``base.payables_scope``) and labelled so.
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, column, fmt_date, fmt_int, fmt_number,
    group_row, info_section, note_section, subtotal_row, table_section,
)
from ..base.payables_scope import BillScope, BILL_LINE_RELATED

MAX_DELIVERIES = 5000

DELIVERY_COLUMNS = [
    column('challan_date', 'Challan Date', FMT_DATE, width=0.8),
    column('challan_no', 'Challan No', width=0.9, excel_width=16),
    column('grn_no', 'GRN No', width=1.1, excel_width=20),
    column('po_no', 'PO No', width=1.0, excel_width=18),
    column('project', 'Project', width=1.0, excel_width=18),
    column('unit', 'Unit', width=0.5, excel_width=8),
    column('challan_qty', 'Challan Qty', FMT_NUMBER, width=0.8),
    column('received_qty', 'Received Qty', FMT_NUMBER, width=0.8),
    column('short_excess', 'Short (−) / Excess', FMT_NUMBER, width=0.8),
    column('accepted_qty', 'Accepted Qty', FMT_NUMBER, width=0.8),
    column('rate', 'PO Rate', FMT_MONEY, width=0.8),
    column('value', 'Value', FMT_MONEY, width=1.0),
    column('billed_qty', 'Billed Qty', FMT_NUMBER, width=0.8),
    column('bills', 'Bill No(s)', width=1.2, excel_width=22),
]

SUMMARY_COLUMNS = [
    column('item', 'Item', width=1.6, excel_width=28),
    column('rate', 'PO Rate', FMT_MONEY, width=0.7),
    column('po_qty', 'Work Order Qty', FMT_NUMBER, width=0.8),
    column('prev_qty', 'Up to Previous — Qty', FMT_NUMBER, width=0.8),
    column('prev_amount', 'Up to Previous — Amount', FMT_MONEY, width=1.0),
    column('period_qty', 'This Period — Qty', FMT_NUMBER, width=0.8),
    column('period_amount', 'This Period — Amount', FMT_MONEY, width=1.0),
    column('todate_qty', 'Up to Date — Qty', FMT_NUMBER, width=0.8),
    column('todate_amount', 'Up to Date — Amount', FMT_MONEY, width=1.0),
]

LOG_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('what', 'What', width=0.9, excel_width=16),
    column('document', 'Document', width=1.1, excel_width=20),
    column('bills', 'Bill(s)', width=1.2, excel_width=22),
    column('amount', 'Amount', FMT_MONEY, width=1.0),
    column('outstanding', 'Outstanding After', FMT_MONEY, width=1.1),
]


class DeliveryBillStatementReport(BaseProcurementReport):

    REPORT_NAME = 'Delivery-wise Bill Statement'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Delivery Bill Statement'

    def build(self, params):
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
        )
        from procurement.vendor_bill.models import VendorBill, VendorBillLineItem, BillStatus
        from procurement.vendor_advance.models import VendorAdvance, VendorCreditKind
        from procurement.vendor_advance.utils.bill_history import bill_settlement_history
        from procurement.purchase_order.models import PurchaseOrder

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        if vendor is None:
            raise ValidationError('Pick the vendor whose bill statement to build.')
        projects = ctx.resolve_projects(params, company)
        categories = ctx.resolve_item_categories(params, company)
        item = ctx.resolve_item(params, company)
        date_from, date_to = ctx.date_range(params, default_days=30)
        po = None
        if params.get('purchase_order'):
            po = PurchaseOrder.objects.filter(pk=params['purchase_order'], company=company).first()
            if po is None:
                raise ValidationError('Purchase order not found for the selected company.')
        scope = BillScope(projects, categories, [item] if item else None)
        project_ids = {str(p.pk) for p in projects}

        # ── 1. deliveries in the period ─────────────────────────────────────
        lines = GoodsReceiptNoteLineItem.objects.filter(
            grn__purchase_order__supplier=vendor, grn__purchase_order__company=company,
            grn__status=GoodsReceiptNoteStatus.APPROVED,
            grn__receive_date__gte=date_from, grn__receive_date__lte=date_to, po_line_item__isnull=False,
        ).select_related(
            'grn__warehouse', 'grn__purchase_order', 'po_line_item__item__sub_category__category',
            'po_line_item__order_unit', 'po_line_item__tagged_requisition_line__requisition',
        )
        # A delivery lands in a warehouse, so a caller granted only some locations sees
        # only the receipts they may read (WarehouseScope also covers a project-less
        # central store, which a plain location filter would hide from everyone).
        from inventory_management.warehouse_management.utils.warehouse_scope import WarehouseScope
        warehouses = WarehouseScope.for_request(self.request, [company.pk])
        if not warehouses.unrestricted:
            lines = warehouses.narrow(lines, 'grn__warehouse')
        if po:
            lines = lines.filter(grn__purchase_order=po)
        if categories:
            lines = lines.filter(po_line_item__item__sub_category__category__in=categories)
        if item:
            lines = lines.filter(po_line_item__item=item)
        if projects:
            lines = lines.filter(Q(grn__warehouse__project__in=projects)
                                 | Q(po_line_item__tagged_requisition_line__requisition__project__in=projects))

        billed_by_line = {}
        for row in VendorBillLineItem.objects.filter(
            grn_line__in=lines, vendor_bill__status=BillStatus.POSTED, charge_type='GOODS',
        ).values('grn_line_id', 'billed_quantity', 'vendor_bill__bill_no'):
            entry = billed_by_line.setdefault(row['grn_line_id'], {'qty': ZERO, 'bills': []})
            entry['qty'] += row['billed_quantity'] or ZERO
            if row['vendor_bill__bill_no'] not in entry['bills']:
                entry['bills'].append(row['vendor_bill__bill_no'])

        by_item = {}
        for line in lines.order_by('po_line_item__item__name', 'grn__receive_date', 'grn__grn_no')[:MAX_DELIVERIES]:
            grn, po_line = line.grn, line.po_line_item
            rate = (po_line.unit_price or ZERO) * (grn.purchase_order.exchange_rate or 1)
            received = line.received_quantity or ZERO
            challan = line.challan_quantity
            billed = billed_by_line.get(line.pk, {'qty': ZERO, 'bills': []})
            warehouse_project = getattr(grn.warehouse, 'project_id', None)
            req = getattr(po_line.tagged_requisition_line, 'requisition', None)
            by_item.setdefault(po_line.item.name, []).append({
                'challan_date': grn.receive_date, 'challan_no': grn.challan_no or '—', 'grn_no': grn.grn_no,
                'po_no': grn.purchase_order.po_no,
                'project': warehouse_project or getattr(req, 'project_id', None) or '—',
                'unit': getattr(po_line.order_unit, 'symbol', '') or '',
                'challan_qty': challan, 'received_qty': received,
                'short_excess': (received - challan) if challan is not None else None,
                'accepted_qty': line.accepted_quantity or ZERO, 'rate': rate,
                'value': (line.accepted_quantity or received) * rate,
                'billed_qty': billed['qty'], 'bills': ', '.join(billed['bills']),
            })

        delivery_rows = []
        delivered = {'challan_qty': ZERO, 'received_qty': ZERO, 'accepted_qty': ZERO, 'value': ZERO}
        deliveries = 0
        for item_name, rows in by_item.items():
            delivery_rows.append(group_row(item_name, level=0))
            delivery_rows.extend(rows)
            sums = {k: sum((r[k] or ZERO for r in rows), ZERO)
                    for k in ('challan_qty', 'received_qty', 'accepted_qty', 'value', 'billed_qty')}
            delivery_rows.append(subtotal_row(f'{item_name} — {len(rows)} deliveries', sums))
            deliveries += len(rows)
            for k in delivered:
                delivered[k] += sums[k]

        # ── bills in scope (up to the end of the period) ────────────────────
        bills_qs = VendorBill.objects.filter(
            company=company, supplier=vendor, status=BillStatus.POSTED, supplier_invoice_date__lte=date_to,
        ).select_related('purchase_order')
        if po:
            bills_qs = bills_qs.filter(purchase_order=po)
        bills = [(b, scope.share(b)) for b in bills_qs]
        bills = [(b, s) for b, s in bills if s > ZERO]

        # ── 2. item summary: up to previous / this period / up to date ──────
        summary = {}
        bill_lines = VendorBillLineItem.objects.filter(
            vendor_bill__in=[b for b, _ in bills],
        ).select_related(*BILL_LINE_RELATED, 'po_line', 'item')
        for bl in bill_lines:
            if scope.active and not scope.line_in_scope(bl):
                continue
            bill = bl.vendor_bill
            name = bl.item.name + ('' if bl.charge_type == 'GOODS' else f' ({bl.get_charge_type_display()})')
            row = summary.setdefault(name, {'item': name, 'rate': ZERO, 'po_qty': ZERO,
                                            'prev_qty': ZERO, 'prev_amount': ZERO, 'period_qty': ZERO,
                                            'period_amount': ZERO, 'todate_qty': ZERO, 'todate_amount': ZERO,
                                            '_po_lines': set()})
            rate = bill.exchange_rate or Decimal('1')
            qty, amount = bl.billed_quantity or ZERO, (bl.line_total or ZERO) * rate
            if bl.charge_type == 'GOODS' and bl.po_line_id not in row['_po_lines']:
                row['_po_lines'].add(bl.po_line_id)
                row['po_qty'] += bl.po_line.ordered_quantity or ZERO
                row['rate'] = (bl.po_unit_price or ZERO) * rate
            bucket = 'prev' if bill.supplier_invoice_date < date_from else 'period'
            row[f'{bucket}_qty'] += qty
            row[f'{bucket}_amount'] += amount
            row['todate_qty'] += qty
            row['todate_amount'] += amount
        summary_rows = [{k: v for k, v in r.items() if k != '_po_lines'} for r in summary.values()]

        # ── 3. received-amount status + 4. payments log ─────────────────────
        billed_to_date = sum(((b.total_payable or ZERO) * (b.exchange_rate or 1) * s for b, s in bills), ZERO)
        log, paid, adjusted, credited = [], ZERO, ZERO, ZERO
        for bill, share in bills:
            rate = bill.exchange_rate or Decimal('1')
            for event in bill_settlement_history(bill)['events']:
                if event['kind'] == 'BILL' or not event['date'] or event['date'] > date_to.isoformat():
                    continue
                amount = Decimal(event['amount']) * rate * share
                if event['kind'] == 'PAYMENT':
                    paid -= amount
                elif event['kind'] == 'ADJUSTMENT':
                    adjusted -= amount
                elif event['kind'] == 'DEBIT_NOTE':
                    credited -= amount
                elif event['kind'] == 'REVERSAL':
                    if event['description'].startswith('Payment'):
                        paid -= amount
                    else:
                        adjusted -= amount
                log.append({'date': event['date'], 'what': {'PAYMENT': 'Payment', 'ADJUSTMENT': 'Advance adjusted',
                                                           'DEBIT_NOTE': 'Debit note', 'REVERSAL': 'Reversal'}[event['kind']],
                            'document': event['document'], 'bills': bill.bill_no, 'amount': amount})
        # One row per document (a payment may cover several bills in scope).
        merged = {}
        for row in log:
            key = (row['date'], row['what'], row['document'])
            if key in merged:
                merged[key]['amount'] += row['amount']
                merged[key]['bills'] += f", {row['bills']}"
            else:
                merged[key] = dict(row)
        outstanding = billed_to_date
        log_rows = []
        for row in sorted(merged.values(), key=lambda r: (r['date'], r['document'])):
            outstanding += row['amount']
            log_rows.append({**row, 'date': date.fromisoformat(row['date']), 'amount': -row['amount'],
                             'outstanding': outstanding})

        advances = VendorAdvance.objects.filter(company=company, supplier=vendor, kind=VendorCreditKind.ADVANCE,
                                                advance_date__lte=date_to).exclude(status__in=('REVERSED', 'VOID'))
        if po:
            advances = advances.filter(Q(purchase_order=po) | Q(purchase_order__isnull=True))
        if project_ids:
            advances = advances.filter(Q(project_id__in=project_ids) | Q(project__isnull=True))
        advance_paid = sum((a.amount * (a.fx_rate or 1) for a in advances), ZERO)
        advance_left = sum((a.balance * (a.fx_rate or 1) for a in advances), ZERO)
        still_owed = billed_to_date - paid - adjusted - credited
        status_rows = [
            {'particular': 'a. Billed up to date', 'amount': billed_to_date},
            {'particular': 'b. Advance paid (incl. untied advances)', 'amount': advance_paid},
            {'particular': 'c. Paid against bills', 'amount': paid},
            {'particular': 'd. Advances adjusted against bills', 'amount': adjusted},
            {'particular': 'e. Debit notes (returns / price credits)', 'amount': credited},
            {'particular': 'f. Outstanding on bills (a − c − d − e)', 'amount': still_owed},
            {'particular': 'g. Advance still to be adjusted', 'amount': advance_left},
            {'particular': 'h. Net payable (f − g)', 'amount': still_owed - advance_left},
        ]

        info = {
            'company': company.company_name, 'vendor': vendor.supplier_name,
            'purchase_order': po.po_no if po else 'All purchase orders',
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
        }
        scope_text = scope.describe(projects, categories)
        if item:
            scope_text = '; '.join(filter(None, [scope_text, f'Item: {item.name}']))
        if scope_text:
            info['scope'] = scope_text

        sections = [
            cards_section([
                card('Deliveries in Period', fmt_int(deliveries), color='primary', fmt='int'),
                card('Received Qty', fmt_number(delivered['received_qty']), color='info'),
                card('Delivered Value', fmt_number(delivered['value']), color='secondary'),
                card('Billed up to Date', fmt_number(billed_to_date), color='info'),
                card('Paid + Adjusted', fmt_number(paid + adjusted), color='success'),
                card('Outstanding', fmt_number(still_owed), color='danger'),
            ]),
            info_section(info),
        ]
        if scope.active:
            sections.append(note_section(
                'Money figures (billed, paid, adjusted, debit notes) are attributed to the selected projects / '
                'items in proportion to the bill lines in scope, because payments settle whole bills.',
                header='Pro-rata attribution'))
        sections += [
            table_section(header='Deliveries in the Period (by Item)', columns=DELIVERY_COLUMNS, rows=delivery_rows,
                          grouped=True, empty_text='No approved deliveries in the period.'),
            table_section(header='Item Summary — Up to Previous / This Period / Up to Date (billed)',
                          columns=SUMMARY_COLUMNS, rows=summary_rows,
                          totals={k: 'sum' for k in ('prev_amount', 'period_amount', 'todate_amount')},
                          empty_text='Nothing billed yet.'),
            breakdown_section(header='Received Amount Status', rows=status_rows,
                              columns=[column('particular', 'Particulars', width=2.4, excel_width=44),
                                       column('amount', 'Amount', FMT_MONEY, width=1.2)]),
            table_section(header='Payments & Adjustments Log', columns=LOG_COLUMNS, rows=log_rows,
                          empty_text='No payments, adjustments or debit notes yet.'),
        ]
        return {'company': company, 'sub_title': f'{vendor.supplier_name} · {fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
