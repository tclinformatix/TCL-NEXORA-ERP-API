"""Exchange rate for a sales document: base-currency units per one unit of the document currency."""
from decimal import Decimal

from django.core.exceptions import ValidationError

ONE = Decimal('1')


def rate_on(company, currency, on_date):
    """Latest rate dated on or before ``on_date`` (direct pair, else the inverse). Base currency → 1."""
    from accounting.journal.util_funcs.system_voucher_builder import base_currency
    from accounting.models import FxRate
    if currency is None:
        return ONE
    base = base_currency(company)
    if currency.pk == base.pk:
        return ONE
    rates = FxRate.objects.filter(company=company, date__lte=on_date).order_by('-date')
    direct = rates.filter(from_currency=currency, to_currency=base).first()
    if direct is not None and direct.rate:
        return Decimal(direct.rate)
    inverse = rates.filter(from_currency=base, to_currency=currency).first()
    if inverse is not None and inverse.rate:
        return (ONE / Decimal(inverse.rate)).quantize(Decimal('0.000001'))
    raise ValidationError(f'No {currency.code} → {base.code} exchange rate on or before {on_date}. '
                          'Add one under Currency Exchange or enter the rate on the document.')
