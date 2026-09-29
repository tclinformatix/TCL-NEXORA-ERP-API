"""
Import every procurement provider module, so `@register` fires.

The twin of `analytics.finance.registry` / `analytics.inventory.registry`: a
provider in a module nobody imports does not exist, and the failure is "No
analytics provider registered" on the widget rather than anything at startup.
This is the one place that has to be edited when a provider module is added.
"""
from . import (  # noqa: F401  (imported for registration)
    payables,
    prices,
    service,
    work,
)

__all__ = ['payables', 'prices', 'service', 'work']
