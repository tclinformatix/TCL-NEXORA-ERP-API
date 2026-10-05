"""
Import every finance provider module, so `@register` fires.

The registry is populated by import side effect, which means a provider in a
module nobody imports is a provider that does not exist -- and the failure is
silent until a request asks for it and gets "No analytics provider registered".
This module is the one place that has to be edited when a provider module is
added, and `tests/analytics/test_provider_registry.py` asserts that every
`FinanceProvider` subclass on disk actually reached `PROVIDERS`, so forgetting
to add a line here fails a test rather than a page.
"""
from . import (  # noqa: F401  (imported for registration)
    alerts,
    budget,
    cashflow,
    ledger,
    liquidity,
    payables,
    performance,
    receivables,
)

__all__ = ['alerts', 'budget', 'cashflow', 'ledger', 'liquidity', 'payables',
           'performance', 'receivables']
