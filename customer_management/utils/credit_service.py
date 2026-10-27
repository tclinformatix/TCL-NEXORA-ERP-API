"""
Credit exposure and the credit check.

Exposure is the sum of registered *providers*, each answering "how much could this customer owe
us because of X". The ledger provider lives here; the sales order and delivery apps register
"ordered, not yet invoiced" and "delivered, not yet invoiced" when they load, so this module never
imports them:

    register_exposure_provider('open_orders', 'Open sales orders', open_order_value)
"""
from dataclasses import dataclass, field
from decimal import Decimal

from customer_management.utils.customer_ledger import ledger_balance

ZERO = Decimal('0')
_PROVIDERS = {}


def register_exposure_provider(key, label, func):
    """``func(customer, exclude=None) -> Decimal``; ``exclude`` is a document being re-checked."""
    _PROVIDERS[key] = (label, func)


def _ledger(customer, exclude=None):
    return ledger_balance(customer)


register_exposure_provider('ledger', 'Receivable balance (net of advances)', _ledger)


def customer_exposure(customer, exclude=None):
    parts = []
    for key, (label, func) in _PROVIDERS.items():
        parts.append({'key': key, 'label': label, 'amount': Decimal(str(func(customer, exclude=exclude) or 0))})
    total = sum((p['amount'] for p in parts), ZERO)
    limit = customer.credit_limit or ZERO
    return {'parts': parts, 'total': total, 'credit_limit': limit, 'available': limit - total,
            'credit_hold': customer.credit_hold, 'credit_hold_reason': customer.credit_hold_reason}


@dataclass
class CreditDecision:
    allowed: bool
    needs_release: bool
    message: str
    exposure: dict = field(default_factory=dict)


def check_credit(customer, additional, mode=None, exclude=None):
    """
    Would ``additional`` more push the customer over its limit (or is it on hold)?

    mode NONE  → always allowed.
    mode WARN  → allowed, with a warning message.
    mode BLOCK → refused until someone with the override permission releases it.
    A walk-in / cash customer with no limit is checked like any other: zero limit, zero credit.
    """
    from sales.sales_setup.models import CreditCheckMode, SalesAccountingConfig
    if mode is None:
        config = SalesAccountingConfig.objects.filter(company=customer.company).first()
        mode = config.credit_check_mode if config else CreditCheckMode.BLOCK
    exposure = customer_exposure(customer, exclude=exclude)
    if mode == CreditCheckMode.NONE:
        return CreditDecision(True, False, '', exposure)
    additional = Decimal(str(additional or 0))
    problems = []
    if customer.credit_hold:
        problems.append(f'{customer.customer_name} is on credit hold'
                        + (f' ({customer.credit_hold_reason})' if customer.credit_hold_reason else '') + '.')
    projected = exposure['total'] + additional
    if projected > exposure['credit_limit']:
        problems.append(f'Exposure {projected:,.2f} would exceed the credit limit {exposure["credit_limit"]:,.2f}.')
    if not problems:
        return CreditDecision(True, False, '', exposure)
    message = ' '.join(problems)
    if mode == CreditCheckMode.WARN:
        return CreditDecision(True, False, message, exposure)
    return CreditDecision(False, True, message, exposure)
