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
                totals['po_value'] += _q(Decimal(line.billed_quantity or _ZERO) * Decimal(line.po_unit_price or _ZERO))
                totals['received_value'] += _q(Decimal(line.received_quantity or _ZERO) * Decimal(line.po_unit_price or _ZERO))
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

        # Overall match status = worst line status
        if counts[MatchStatus.EXCEPTION] > 0:
            overall = MatchStatus.EXCEPTION
        elif counts[MatchStatus.VARIANCE] > 0:
            overall = MatchStatus.VARIANCE
        else:
            overall = MatchStatus.MATCHED

        gross = _q(totals['gross'])
        discount = _q(totals['discount'])
        vat = _q(totals['vat'])
        ait = _q(totals['ait'])
        other = _q(bill.other_charges)
        total_payable = _q(gross - discount + vat - ait + other)
        total_payable_base = _q(total_payable * exchange_rate)
        price_variance = _q(totals['price_variance'])

        if persist:
            VendorBill.objects.filter(pk=bill.pk).update(
                gross_amount=gross,
                discount_amount=discount,
                vat_amount=vat,
                ait_amount=ait,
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
                'other_charges': str(other),
                'total_payable': str(total_payable),
                'total_payable_base': str(total_payable_base),
                'price_variance_amount': str(price_variance),
                'matched_lines': counts[MatchStatus.MATCHED],
                'variance_lines': counts[MatchStatus.VARIANCE],
                'exception_lines': counts[MatchStatus.EXCEPTION],
                'total_lines': len(lines),
            },
            'tax_summary': tax_summary,
            'lines': line_results,
        }

    # ── Helpers ──────────────────────────────────────────────────────────────

    @staticmethod
    def available_to_bill(grn_line, exclude_bill_id=None):
        """
        Quantity of a GRN line still available to bill:
            received_quantity − Σ billed_quantity on other live (non-rejected/reversed) bills.
        """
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
        return received - Decimal(already)
