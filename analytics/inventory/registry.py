"""
Import every inventory provider module, so `@register` fires.

The twin of `analytics.finance.registry`: a provider in a module nobody
imports does not exist, and the failure is "No analytics provider registered"
on the widget rather than anything at startup. This is the one place that has
to be edited when a provider module is added.
"""
from . import (  # noqa: F401  (imported for registration)
    flow,
    inbound,
    service,
    summary,
    work,
)

__all__ = ['flow', 'inbound', 'service', 'summary', 'work']
