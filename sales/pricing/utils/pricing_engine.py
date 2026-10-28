"""
The one function that answers "what does this item sell for?" — used by quotations, sales orders,
invoices, inter-company documents and the AI tools alike.

    resolve_price(company, customer, item, uom=None, quantity=1, on_date=None)

Resolution order (first list that prices the item wins):
  1. an explicitly chosen price list
  2. approved lists of the customer        ─┐ within a tier: lower ``priority`` first,
  3. approved lists of the customer's group ├ then the latest ``valid_from``
  4. company-wide approved lists           ─┘
Only lists of the requested kind, valid on ``on_date``, in the requested currency count.
SUPERSEDED versions still price the dates they were valid for, so back-dated documents keep the
price that was in force then.

Inside a list the line in the requested unit is preferred; a line in another unit of the item is
converted through the item's UoM conversions. Among the quantity breaks the largest
``min_quantity`` not above the ordered quantity applies.
"""
from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from sales.pricing.models import PriceList, PriceListKind, PriceListStatus

ZERO = Decimal('0')
PRICING_STATUSES = (PriceListStatus.APPROVED, PriceListStatus.SUPERSEDED)
UNIT_PRICE_PLACES = Decimal('0.001')


@dataclass
class PriceResult:
    found: bool
    unit_price: Decimal = ZERO
    discount_percent: Decimal = ZERO
    source: str = 'none'            # explicit | customer | group | company | none
    price_list_id: str = None
    price_list_code: str = ''
    price_list_name: str = ''
    price_list_version: int = None
    line_id: str = None
    min_quantity: Decimal = ZERO
    uom_id: str = None
    currency_id: str = None

    def to_dict(self):
        # Decimals as strings, like serializer fields, so a price never passes through a float.
        return {k: str(v) if isinstance(v, Decimal) else v for k, v in asdict(self).items()}


def _uom_factor(item, uom):
    """Base units in one ``uom`` of ``item``."""
    from inventory_management.stock_management.utils.uom_resolver import to_base_quantity
    factor = to_base_quantity(item, Decimal('1'), uom)
    if factor <= ZERO:
        raise ValidationError(f'The unit conversion for {item} gives a non-positive quantity.')
    return factor


def _currency_filter(company, currency):
    """Lists priced in ``currency``; a blank list currency means the company base currency."""
    from accounting.journal.util_funcs.system_voucher_builder import base_currency
    try:
        base = base_currency(company)
    except ValidationError:
        base = None
    if currency is None or (base is not None and currency.pk == base.pk):
        return Q(currency__isnull=True) | Q(currency=base) if base is not None else Q(currency__isnull=True)
    return Q(currency=currency)


def candidate_lists(company, customer=None, on_date=None, kind=PriceListKind.SALES, currency=None):
    """[(scope, PriceList)] in the order they are tried."""
    on_date = on_date or timezone.localdate()
    base = (PriceList.objects.filter(company=company, kind=kind, status__in=PRICING_STATUSES,
                                     valid_from__lte=on_date)
            .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=on_date))
            .filter(_currency_filter(company, currency))
            .order_by('priority', '-valid_from', '-version'))
    tiers = []
    if customer is not None:
        tiers.append(('customer', base.filter(customer=customer)))
        if customer.customer_group_id:
            tiers.append(('group', base.filter(customer_group_id=customer.customer_group_id)))
    tiers.append(('company', base.filter(customer__isnull=True, customer_group__isnull=True)))
    return [(scope, price_list) for scope, qs in tiers for price_list in qs]


def price_from_list(price_list, item, uom, quantity):
    """(line, unit price in ``uom``) from one list, or (None, None) when it does not price the item."""
    lines = list(price_list.lines.filter(item=item).select_related('uom'))
    if not lines:
        return None, None
    same_unit = [line for line in lines if line.uom_id == uom.pk]
    if same_unit:
        pool, ratio = same_unit, Decimal('1')
    else:
        # Prefer the item's sale unit, then any unit the item has a price in.
        units = sorted({line.uom_id for line in lines}, key=lambda pk: (pk != item.sale_uom_id, str(pk)))
        pool = [line for line in lines if line.uom_id == units[0]]
        ratio = _uom_factor(item, uom) / _uom_factor(item, pool[0].uom)
    quantity_in_line_unit = quantity * ratio
    eligible = [line for line in pool if line.min_quantity <= quantity_in_line_unit]
    if not eligible:
        return None, None
    line = max(eligible, key=lambda line: line.min_quantity)
    return line, (line.unit_price * ratio).quantize(UNIT_PRICE_PLACES, ROUND_HALF_UP)


def resolve_price(company, customer, item, uom=None, quantity=1, on_date=None, price_list=None,
                  kind=PriceListKind.SALES, currency=None):
    uom = uom or item.sale_uom
    quantity = Decimal(str(quantity if quantity not in (None, '') else 1))
    if price_list is not None:
        if price_list.company_id != company.pk:
            raise ValidationError('The price list belongs to another company.')
        if price_list.status not in PRICING_STATUSES:
            raise ValidationError(f'Price list {price_list.code} is not approved.')
        candidates = [('explicit', price_list)]
    else:
        candidates = candidate_lists(company, customer, on_date, kind, currency)
    for scope, candidate in candidates:
        line, unit_price = price_from_list(candidate, item, uom, quantity)
        if line is None:
            continue
        return PriceResult(
            found=True, unit_price=unit_price, discount_percent=line.discount_percent, source=scope,
            price_list_id=str(candidate.pk), price_list_code=candidate.code, price_list_name=candidate.name,
            price_list_version=candidate.version, line_id=str(line.pk), min_quantity=line.min_quantity,
            uom_id=str(uom.pk), currency_id=str(candidate.currency_id) if candidate.currency_id else None)
    return PriceResult(found=False, uom_id=str(uom.pk))


# ── Discount gate (P-03) ────────────────────────────────────────────────────────────────────────

def max_discount_percent(company):
    from sales.sales_setup.models import SalesAccountingConfig
    config = SalesAccountingConfig.objects.filter(company=company).only('max_discount_percent').first()
    return config.max_discount_percent if config else Decimal('100')


def check_discount(company, gross, discount, can_override=False, label='The discount'):
    """
    Refuse a discount above the company's ``max_discount_percent`` of ``gross`` unless the caller
    holds the override permission. Returns the effective percentage.
    """
    gross, discount = Decimal(str(gross or 0)), Decimal(str(discount or 0))
    if discount < ZERO:
        raise ValidationError(f'{label} cannot be negative.')
    if discount > gross:
        raise ValidationError(f'{label} ({discount:,.2f}) is more than the amount it discounts ({gross:,.2f}).')
    percent = (discount / gross * 100) if gross else ZERO
    limit = max_discount_percent(company)
    if percent > limit and not can_override:
        raise ValidationError(
            f'{label} is {percent:.2f}%, above the {limit:.2f}% you may give. '
            f'Someone with the discount override permission has to enter it.')
    return percent
