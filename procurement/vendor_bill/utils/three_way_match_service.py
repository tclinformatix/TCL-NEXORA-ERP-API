"""
Three-Way Match Service
========================
Stateless service that reconciles a Vendor Bill against the PO and GRN.

For each bill line it computes:
  * financial amounts (gross, vat, ait, line_total, base values)
  * price variance (invoice price vs PO price)
  * quantity variance (over-billing guard against received - already-billed)
  * a per-line MatchStatus (MATCHED / VARIANCE / EXCEPTION)

It also rolls up a summary used by:
  * the /match/ endpoint (statistics shown before submission), and
  * the submit guard (a bill cannot be submitted while any line is EXCEPTION).

Tolerance: a non-zero unit-price variance within ``price_tolerance_percentage``
is a VARIANCE (posts to PPV); beyond tolerance it is an EXCEPTION.

PO match: the bill is also compared with what the PO says the billed quantities should cost
(PO price − PO discount share + VAT − AIT ± PO adjustment shares). A difference — a discount
or adjustment typed differently from the PO — makes the bill at least VARIANCE so a reviewer
sees it before it posts; it never blocks on its own (the unit-price tolerance does that).
"""

from decimal import Decimal, ROUND_HALF_UP

_THREE = Decimal('0.001')
_ZERO = Decimal('0')
_HUNDRED = Decimal('100')
_EPS = Decimal('0.0005')


def _q(value):
    return (value or _ZERO).quantize(_THREE, rounding=ROUND_HALF_UP)


class ThreeWayMatchService:

    def __init__(self, tolerance_percentage=_ZERO):
        self.tolerance = Decimal(tolerance_percentage or _ZERO)

    # ── Per-line computation ─────────────────────────────────────────────────

    def compute_line(self, *, billed_quantity, invoice_unit_price, po_unit_price,
                     vat_percentage, ait_percentage, discount_amount,
                     available_to_bill):
        """
        Pure computation for a single bill line. Returns a dict of derived values
        without touching the database.
        """
        billed_quantity = Decimal(billed_quantity or _ZERO)
        invoice_unit_price = Decimal(invoice_unit_price or _ZERO)
        po_unit_price = Decimal(po_unit_price or _ZERO)
        vat_percentage = Decimal(vat_percentage or _ZERO)
        ait_percentage = Decimal(ait_percentage or _ZERO)
        discount_amount = Decimal(discount_amount or _ZERO)
        available_to_bill = Decimal(available_to_bill or _ZERO)

        gross = _q(billed_quantity * invoice_unit_price)
        line_total = _q(gross - discount_amount)          # taxable base
        vat_amount = _q(line_total * vat_percentage / _HUNDRED)
        ait_amount = _q(line_total * ait_percentage / _HUNDRED)

        price_variance = _q((invoice_unit_price - po_unit_price) * billed_quantity)
        quantity_variance = _q(billed_quantity - available_to_bill)

        match_status = self._classify(
            billed_quantity=billed_quantity,
            available_to_bill=available_to_bill,
            invoice_unit_price=invoice_unit_price,
            po_unit_price=po_unit_price,
        )

        return {
            'gross': gross,
            'line_total': line_total,
            'vat_amount': vat_amount,
            'ait_amount': ait_amount,
            'price_variance': price_variance,
            'quantity_variance': quantity_variance,
            'match_status': match_status,
        }

    def _classify(self, *, billed_quantity, available_to_bill,
                  invoice_unit_price, po_unit_price):
        from procurement.vendor_bill.models import MatchStatus

        # Over-billing beyond what was received (and not yet billed) is always an exception
        if billed_quantity > (available_to_bill + _EPS):
            return MatchStatus.EXCEPTION

        if po_unit_price <= _ZERO:
            return MatchStatus.MATCHED if invoice_unit_price <= _ZERO else MatchStatus.EXCEPTION

        variance_pct = (abs(invoice_unit_price - po_unit_price) / po_unit_price) * _HUNDRED
        if variance_pct <= _EPS:
            return MatchStatus.MATCHED
        if variance_pct <= self.tolerance:
            return MatchStatus.VARIANCE
        return MatchStatus.EXCEPTION

    # ── Bill-level evaluation ────────────────────────────────────────────────

    def evaluate(self, bill, *, persist=False):
        """
        Evaluate every line of ``bill`` and roll up summary statistics.

        If persist=True, the recomputed line financials/variance/match status and
        the bill header totals + overall match_status are written to the database.

        Returns a dict suitable for the /match/ endpoint.
        """
        from procurement.vendor_bill.models import (
            VendorBill, VendorBillLineItem, MatchStatus, ChargeType,
        )

        exchange_rate = Decimal(bill.exchange_rate or Decimal('1'))

        lines = list(
            bill.line_items.select_related('item', 'po_line', 'grn_line').all()
        )

        line_results = []
        totals = {
            'gross': _ZERO, 'discount': _ZERO, 'vat': _ZERO, 'ait': _ZERO,
            'price_variance': _ZERO, 'po_value': _ZERO, 'invoice_value': _ZERO,
            'received_value': _ZERO,
            # What the PO says the billed goods lines should come to.
            'expected_discount': _ZERO, 'expected_vat': _ZERO, 'expected_ait': _ZERO,
            'clearing_base': _ZERO,
            # Discount billed beyond the PO share (goods) or on freight lines, which clear at
            # invoice gross. More discount than planned is a favourable variance.
            'discount_variance': _ZERO,
            # Base-currency figures the vendor bill journal posts, to reproduce its PPV plug.
            'landed_base': _ZERO, 'vat_base': _ZERO, 'ait_base': _ZERO,
        }
        counts = {MatchStatus.MATCHED: 0, MatchStatus.VARIANCE: 0, MatchStatus.EXCEPTION: 0}

        for line in lines:
            is_goods = line.charge_type == ChargeType.GOODS
            if is_goods:
                available = self.available_to_bill(line.grn_line, exclude_bill_id=bill.pk)
                po_price_for_match = line.po_unit_price
            else:
                # Freight/handling lines have no PO unit price or qty ceiling — they clear the
                # landed-cost accrual, so they never carry a goods price/qty variance.
                available = Decimal(line.billed_quantity or _ZERO)
                po_price_for_match = line.invoice_unit_price

            computed = self.compute_line(
                billed_quantity=line.billed_quantity,
                invoice_unit_price=line.invoice_unit_price,
                po_unit_price=po_price_for_match,
                vat_percentage=line.vat_percentage,
                ait_percentage=line.ait_percentage,
                discount_amount=line.discount_amount,
                available_to_bill=available,
            )

            totals['gross'] += computed['gross']
            totals['discount'] += _q(line.discount_amount)
            totals['vat'] += computed['vat_amount']
            totals['ait'] += computed['ait_amount']
            totals['price_variance'] += computed['price_variance']
            if is_goods:
                po_value = _q(Decimal(line.billed_quantity or _ZERO) * Decimal(line.po_unit_price or _ZERO))
                expected_discount = _q(Decimal(str((line.expected_breakdown or {}).get('discount') or 0)))
                expected_taxable = po_value - expected_discount
                totals['po_value'] += po_value
                totals['expected_discount'] += expected_discount
                totals['expected_vat'] += _q(expected_taxable * Decimal(line.vat_percentage or _ZERO) / _HUNDRED)
                totals['expected_ait'] += _q(expected_taxable * Decimal(line.ait_percentage or _ZERO) / _HUNDRED)
                totals['received_value'] += _q(Decimal(line.received_quantity or _ZERO) * Decimal(line.po_unit_price or _ZERO))
                from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
                totals['clearing_base'] += VendorBillService.line_clearing_base(line, exchange_rate)
                totals['discount_variance'] -= _q(line.discount_amount) - expected_discount
            else:
                totals['landed_base'] += _q(Decimal(line.billed_quantity or _ZERO)
                                            * Decimal(line.invoice_unit_price or _ZERO) * exchange_rate)
                totals['discount_variance'] -= _q(line.discount_amount)
            totals['vat_base'] += _q(computed['vat_amount'] * exchange_rate)
            totals['ait_base'] += _q(computed['ait_amount'] * exchange_rate)
            totals['invoice_value'] += computed['gross']
            counts[computed['match_status']] += 1

            line_results.append({
                'line_id': str(line.pk),
                'line_no': line.line_no,
                'charge_type': line.charge_type,
                'item': str(line.item_id),
                'item_name': getattr(line.item, 'name', None),
                'po_unit_price': str(_q(line.po_unit_price)),
                'invoice_unit_price': str(_q(line.invoice_unit_price)),
                'received_quantity': str(_q(line.received_quantity)),
                'available_to_bill': str(_q(available)),
                'billed_quantity': str(_q(line.billed_quantity)),
                'gross': str(computed['gross']),
                'discount_amount': str(_q(line.discount_amount)),
                'expected_discount_amount': (
                    str(_q(Decimal(str((line.expected_breakdown or {}).get('discount') or 0))))
                    if is_goods else None
                ),
                'vat_amount': str(computed['vat_amount']),
                'ait_amount': str(computed['ait_amount']),
                'line_total': str(computed['line_total']),
                'price_variance': str(computed['price_variance']),
                'quantity_variance': str(computed['quantity_variance']),
                'match_status': computed['match_status'],
            })

            if persist:
                VendorBillLineItem.objects.filter(pk=line.pk).update(
                    line_total=computed['line_total'],
                    vat_amount=computed['vat_amount'],
                    ait_amount=computed['ait_amount'],
                    price_variance=computed['price_variance'],
                    quantity_variance=computed['quantity_variance'],
                    line_match_status=computed['match_status'],
                )

        adjustments = list(bill.adjustments.all())
        added = _q(sum((a.amount for a in adjustments if a.direction == 'ADD'), _ZERO))
        deducted = _q(sum((a.amount for a in adjustments if a.direction != 'ADD'), _ZERO))
        expected_added = _q(sum((a.expected_amount for a in adjustments if a.direction == 'ADD'), _ZERO))
        expected_deducted = _q(sum((a.expected_amount for a in adjustments if a.direction != 'ADD'), _ZERO))
        other_po_charges = _q(sum((a.signed_amount for a in adjustments if not a.in_item_cost), _ZERO))

        gross = _q(totals['gross'])
        discount = _q(totals['discount'])
        vat = _q(totals['vat'])
        ait = _q(totals['ait'])
        other = _q(bill.other_charges)
        total_payable = _q(gross - discount + vat - ait + added - deducted + other)
        total_payable_base = _q(total_payable * exchange_rate)

        # Everything the invoice says differently from the PO lands in PPV, not just the unit
        # price: the discount, item-cost adjustments typed differently from their PO share and
        # unplanned other charges. Adjustments outside item cost post in full to their own
        # account, so they are no variance.
        unit_price_variance = _q(totals['price_variance'])
        discount_variance = _q(totals['discount_variance'])
        adjustment_variance = _q(sum(
            ((a.amount - a.expected_amount) * (1 if a.direction == 'ADD' else -1)
             for a in adjustments if a.in_item_cost), _ZERO))
        price_variance = _q(unit_price_variance + discount_variance + adjustment_variance + other)
        # The PPV the journal will post (base currency) — the same plug as
        # VendorBillJournalPostingService: Cr (AP + AIT) − Dr (clearing + landed + VAT + PO charges).
        ppv_base = _q(
            (total_payable_base + _q(totals['ait_base']))
            - (_q(totals['clearing_base']) + _q(totals['landed_base']) + _q(totals['vat_base'])
               + _q(other_po_charges * exchange_rate))
        )
        # What is left is the GRN-vs-bill exchange rate difference and unit-cost rounding.
        fx_and_rounding_base = _q(ppv_base - _q(price_variance * exchange_rate))

        # Freight bills and lines have no PO expectation; only goods bills are compared.
        has_goods = any(l.charge_type == ChargeType.GOODS for l in lines)
        po_expected_payable = None
        difference_from_po = _ZERO
        if has_goods:
            freight_value = _q(sum(
                (_q(Decimal(l.billed_quantity or _ZERO) * Decimal(l.invoice_unit_price or _ZERO))
                 for l in lines if l.charge_type != ChargeType.GOODS), _ZERO))
            po_expected_payable = _q(
                totals['po_value'] - totals['expected_discount'] + totals['expected_vat']
                - totals['expected_ait'] + expected_added - expected_deducted
            )
            # Compare like with like: the bill's goods part (freight lines have no PO figure).
            goods_payable = total_payable - freight_value
            difference_from_po = _q(goods_payable - po_expected_payable)

        # Overall match status = worst line status, raised to VARIANCE when the bill differs
        # from what the PO says.
        if counts[MatchStatus.EXCEPTION] > 0:
            overall = MatchStatus.EXCEPTION
        elif counts[MatchStatus.VARIANCE] > 0 or abs(difference_from_po) > _EPS:
            overall = MatchStatus.VARIANCE
        else:
            overall = MatchStatus.MATCHED

        if persist:
            VendorBill.objects.filter(pk=bill.pk).update(
                gross_amount=gross,
                discount_amount=discount,
                vat_amount=vat,
                ait_amount=ait,
                adjustment_added_amount=added,
                adjustment_deducted_amount=deducted,
                total_payable=total_payable,
                total_payable_base=total_payable_base,
                price_variance_amount=price_variance,
                match_status=overall,
            )

        from accounting.tax_management.utils.tax_summary_service import TaxSummaryService
        tax_rows = []
        for line in lines:
            taxable = _q(Decimal(line.billed_quantity or _ZERO) * Decimal(line.invoice_unit_price or _ZERO)
                         - Decimal(line.discount_amount or _ZERO))
            tax_rows.append({
                'vat_code': line.vat_tax_code.code if line.vat_tax_code_id else None,
                'vat_rate': line.vat_percentage, 'vat_base': taxable, 'vat_amount': line.vat_amount,
                'ait_code': line.ait_tax_code.code if line.ait_tax_code_id else None,
                'ait_rate': line.ait_percentage, 'ait_base': taxable, 'ait_amount': line.ait_amount,
            })
        tax_summary = TaxSummaryService.summarize(tax_rows)

        return {
            'bill_id': str(bill.pk),
            'bill_no': bill.bill_no,
            'bill_type': bill.bill_type,
            'match_status': overall,
            'tolerance_percentage': str(self.tolerance),
            'summary': {
                'po_value': str(_q(totals['po_value'])),
                'received_value': str(_q(totals['received_value'])),
                'invoice_value': str(_q(totals['invoice_value'])),
                'gross_amount': str(gross),
                'discount_amount': str(discount),
                'vat_amount': str(vat),
                'ait_amount': str(ait),
                'adjustment_added_amount': str(added),
                'adjustment_deducted_amount': str(deducted),
                'other_po_charges_amount': str(other_po_charges),
                'other_charges': str(other),
                'total_payable': str(total_payable),
                'total_payable_base': str(total_payable_base),
                'price_variance_amount': str(price_variance),
                'variance_breakdown': {
                    'unit_price': str(unit_price_variance),
                    'discount': str(discount_variance),
                    'adjustments': str(adjustment_variance),
                    'other_charges': str(other),
                    'total': str(price_variance),
                    'fx_and_rounding_base': str(fx_and_rounding_base),
                    'ppv_base': str(ppv_base),
                },
                'expected_discount_amount': str(_q(totals['expected_discount'])),
                'po_expected_payable': str(po_expected_payable) if po_expected_payable is not None else None,
                'difference_from_po': str(difference_from_po),
                'clearing_amount_base': str(_q(totals['clearing_base'])),
                'matched_lines': counts[MatchStatus.MATCHED],
                'variance_lines': counts[MatchStatus.VARIANCE],
                'exception_lines': counts[MatchStatus.EXCEPTION],
                'total_lines': len(lines),
            },
            'tax_summary': tax_summary,
            'adjustments': [
                {
                    'id': a.pk, 'po_adjustment': a.po_adjustment_id, 'name': a.name,
                    'direction': a.direction, 'in_item_cost': a.in_item_cost,
                    'expected_amount': str(_q(a.expected_amount)), 'amount': str(_q(a.amount)),
                    'amount_overridden': a.amount_overridden,
                }
                for a in adjustments
            ],
            'lines': line_results,
        }

    # ── Helpers ──────────────────────────────────────────────────────────────

    @staticmethod
    def available_to_bill(grn_line, exclude_bill_id=None):
        """
        Quantity of a GRN line still available to bill:
            received_quantity − goods on live supplier returns
            − Σ billed_quantity on other live (non-rejected/reversed) bills.
        """
        from procurement.purchase_order.utils.po_costing import debit_note_relief
        from django.db.models import Sum
        from procurement.vendor_bill.models import VendorBillLineItem, BillStatus

        received = Decimal(getattr(grn_line, 'received_quantity', _ZERO) or _ZERO)

        live_statuses = [BillStatus.DRAFT, BillStatus.PENDING_APPROVAL, BillStatus.POSTED]
        qs = VendorBillLineItem.objects.filter(
            grn_line=grn_line,
            vendor_bill__status__in=live_statuses,
        )
        if exclude_bill_id is not None:
            qs = qs.exclude(vendor_bill_id=exclude_bill_id)

        already = qs.aggregate(total=Sum('billed_quantity'))['total'] or _ZERO
        returned = debit_note_relief(grn_line)['returned_qty'] if getattr(grn_line, 'pk', None) else _ZERO
        return received - returned - Decimal(already)
