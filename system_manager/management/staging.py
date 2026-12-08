"""Guards for the commands that only make sense on staging."""
import os

from django.conf import settings
from django.core.management.base import CommandError


def require_staging():
    """Stop unless this is staging: the settings module, the environment and the database."""
    name = settings.DATABASES['default']['NAME'] or ''
    if not (settings.SETTINGS_MODULE.endswith('.staging')
            and os.environ.get('PROJECT_ENVIRONMENT') == 'staging'
            and name.endswith('-STAGING')):
        raise CommandError(f'This only runs on staging. Settings {settings.SETTINGS_MODULE}, database {name!r}.')
