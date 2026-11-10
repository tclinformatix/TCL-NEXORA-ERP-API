"""
Import every sales provider module, so `@register` fires -- the twin of
`analytics.procurement.registry`. Edit this when a provider module is added.
"""
from . import service  # noqa: F401  (imported for registration)

__all__ = ['service']
