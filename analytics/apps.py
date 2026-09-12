from django.apps import AppConfig


class AnalyticsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'analytics'
    verbose_name = 'Analytics Workspace'

    def ready(self):
        """
        Connect cache invalidation, and populate the provider registry.

        Both are import side effects, and both are needed before the first
        request rather than lazily: a provider module nobody imported is a
        provider that does not exist, and an unconnected signal is a dashboard
        that shows a fifteen-minute-old balance after a posting.

        Wrapped because `ready()` runs during `manage.py` commands too --
        including `migrate` on an empty database, where importing a provider
        that touches a model is fine but importing one that touches a TABLE
        would not be. Failing here would make the app unstartable rather than
        merely uncached.
        """
        import logging

        logger = logging.getLogger(__name__)

        try:
            from . import signals  # noqa: F401
        except Exception:  # pragma: no cover - startup resilience
            logger.exception('Analytics cache invalidation could not be connected.')

        try:
            from .finance import registry  # noqa: F401
        except Exception:  # pragma: no cover - startup resilience
            logger.exception('Analytics providers could not be registered.')
