"""
Tax Summary Service
===================
Produces a uniform tax-breakdown block from any procurement document's lines, so
PO, GRN, Purchase Payable and Vendor Bill all expose taxes the same way — the
"see taxes at every stage" deliverable.

A "row" is a dict describing one document line's VAT (recoverable) and AIT
(withholding) contribution:
    {
      'vat_code': 'VAT15'|None, 'vat_rate': Decimal, 'vat_base': Decimal, 'vat_amount': Decimal,
      'ait_code': 'AIT5'|None,  'ait_rate': Decimal, 'ait_base': Decimal, 'ait_amount': Decimal,
    }
Missing keys default to zero / None.
"""

from decimal import Decimal, ROUND_HALF_UP

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


def _q(v):
    return (Decimal(v) if v is not None else _ZERO).quantize(_THREE, rounding=ROUND_HALF_UP)


class TaxSummaryService:

    @staticmethod
    def summarize(rows):
        """
        Group rows by (tax_type, code, rate) and roll up base + amount.
        Returns a dict with `lines` (breakdown) and totals.
        """
        groups = {}  # key -> aggregate

        def _accumulate(tax_type, is_withholding, code, rate, base, amount):
            base = _q(base)
            amount = _q(amount)
            if amount == _ZERO and base == _ZERO:
                return
            rate = (Decimal(rate) if rate is not None else _ZERO)
            key = (tax_type, code or '', str(rate))
            g = groups.setdefault(key, {
                'tax_code': code, 'tax_type': tax_type, 'is_withholding': is_withholding,
                'rate': rate, 'base': _ZERO, 'amount': _ZERO,
            })
            g['base'] += base
            g['amount'] += amount

        for r in rows:
            _accumulate(
                'VAT_INPUT', False, r.get('vat_code'),
                r.get('vat_rate'), r.get('vat_base'), r.get('vat_amount'),
            )
            _accumulate(
                'WITHHOLDING_AIT', True, r.get('ait_code'),
                r.get('ait_rate'), r.get('ait_base'), r.get('ait_amount'),
            )

        lines = []
        total_vat = _ZERO
        total_withholding = _ZERO
        for g in groups.values():
            lines.append({
                'tax_code': g['tax_code'],
                'tax_type': g['tax_type'],
                'is_withholding': g['is_withholding'],
                'rate': str(_q(g['rate'])),
                'base': str(_q(g['base'])),
                'amount': str(_q(g['amount'])),
            })
            if g['is_withholding']:
                total_withholding += g['amount']
            else:
                total_vat += g['amount']

        lines.sort(key=lambda x: (x['is_withholding'], x['tax_code'] or '', x['rate']))
        return {
            'lines': lines,
            'total_vat': str(_q(total_vat)),
            'total_withholding_ait': str(_q(total_withholding)),
            'total_tax_added': str(_q(total_vat)),
            'total_tax_withheld': str(_q(total_withholding)),
        }
