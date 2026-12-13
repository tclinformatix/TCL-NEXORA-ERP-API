"""Settings for the staging environment: production's settings on staging's own data.

Staging shares a host with production, so the .env on the staging server uses the same
variable names as production's (PROD_DATABASE_NAME, PROD_ALLOWED_HOSTS, ...) with staging
values. That is one copied file away from running on production's data, and staging can be
wiped and reseeded at any time, so this module refuses to load unless the database and the
Redis index are staging's own.
"""
from .prod import *

if os.environ.get('PROJECT_ENVIRONMENT') != 'staging':
    raise ImproperlyConfigured("Staging settings need PROJECT_ENVIRONMENT='staging'.")

if not (DATABASES['default']['NAME'] or '').endswith('-STAGING'):
    raise ImproperlyConfigured(
        f"Staging will not run on database {DATABASES['default']['NAME']!r}: "
        "its name must end in -STAGING.")

# Production hard-codes index 3 for its cache and Celery queue; staging has its own, so
# that a cache.clear() here cannot empty production's.
_redis_db = os.environ.get('STAGING_REDIS_DB') or '14'
if _redis_db != '14':
    raise ImproperlyConfigured(f"STAGING_REDIS_DB={_redis_db}: ERP staging's Redis index is 14.")
_redis_auth = f":{os.environ['REDIS_SERVER_PASSWORD']}@" if os.environ.get('REDIS_SERVER_PASSWORD') else ''
_redis_url = (f"redis://{_redis_auth}{os.environ.get('VPS_SERVER_IP') or '127.0.0.1'}"
              f":{os.environ.get('REDIS_SERVER_PORT') or '6379'}/{_redis_db}")
CELERY_BROKER_URL = CELERY_RESULT_BACKEND = _redis_url
CACHES = {'default': {**CACHES['default'], 'LOCATION': _redis_url, 'KEY_PREFIX': 'erp_staging'}}
CELERY_TASK_DEFAULT_QUEUE = 'staging_erp_queue'

EMAIL_BACKEND = 'django.core.mail.backends.dummy.EmailBackend'
