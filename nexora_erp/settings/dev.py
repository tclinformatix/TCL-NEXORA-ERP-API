"""
Django DEVELOPMENT settings for nexora_erp project.
"""
from .base import *
from nexora_erp.settings.base import _as_list

# DEBUG
DEBUG = True

# Hosts
ALLOWED_HOSTS = ['*']

# CORS Allowed origins for development
_raw_cors=_as_list(os.getenv('DEV_CORS_ALLOWED_ORIGINS'))
CORS_ALLOWED_ORIGINS = [h for h in _raw_cors if h]
CORS_ALLOW_ALL_ORIGINS = True

# WSGI APPLICATION
WSGI_APPLICATION = 'nexora_erp.wsgi.application'

# Database
DATABASES = {
    'default': {
        'ENGINE': os.environ.get('DEV_DATABASE_ENGINE'),
        'NAME': os.environ.get('DEV_DATABASE_NAME'),
        'USER': os.environ.get('DEV_DATABASE_USER'),
        'PASSWORD': os.environ.get('DEV_DATABASE_PASSWORD'),
        'HOST': os.environ.get('DEV_DATABASE_HOST'),
        'PORT': os.environ.get('DEV_DATABASE_PORT'),
    }
}

# Non-prod Redis is local: the VPS Redis DB 3 is prod's cache and broker, and a test cache.clear() flushes it.
# Containers (Kubernetes) point DEV_REDIS_HOST / DEV_REDIS_PASSWORD at the cluster Redis.
_redis_host = os.environ.get('DEV_REDIS_HOST') or '127.0.0.1'
_redis_auth = f":{os.environ['DEV_REDIS_PASSWORD']}@" if os.environ.get('DEV_REDIS_PASSWORD') else ''
# Cache Configuration
CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": f"redis://{_redis_auth}{_redis_host}:{os.environ.get('REDIS_SERVER_PORT', '6379')}/3",
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "SOCKET_CONNECT_TIMEOUT": 2,
                "SOCKET_TIMEOUT": 2,
            }
        }
    }

#Celery Configuration
CELERY_BROKER_URL = f"redis://{_redis_auth}{_redis_host}:{os.environ.get('REDIS_SERVER_PORT', '6379')}/3"
CELERY_RESULT_BACKEND = f"redis://{_redis_auth}{_redis_host}:{os.environ.get('REDIS_SERVER_PORT', '6379')}/3"
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'Asia/Dhaka'
CELERY_TASK_DEFAULT_QUEUE = f"{os.environ.get('PROJECT_ENVIRONMENT')}_erp_queue"


# Static files (CSS, JavaScript, Images)
STATIC_URL = 'static/'
# static root
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATICFILES_DIRS = [
        os.path.join(BASE_DIR, 'static'),
    ]
# Media files
MEDIA_ROOT = os.path.join(BASE_DIR, 'Media_Files/')
MEDIA_URL = "/media_files/"


# Resized Image Fields
DJANGORESIZED_DEFAULT_SCALE = 0.5
DJANGORESIZED_DEFAULT_QUALITY = 75
DJANGORESIZED_DEFAULT_KEEP_META = True
DJANGORESIZED_DEFAULT_NORMALIZE_ROTATION = True

# HRM Service Configuration
HRM_API_BASE_URL=os.environ.get('HRM_DEV_API_BASE_URL')
# HRM Auth Configuration
HRM_AUTH_URL = os.environ.get('HRM_DEV_AUTH_URL')

# ── Test-runner isolation ──────────────────────────────────────────────────────
# `manage.py test` must not depend on shared infrastructure.
#
# DRF keeps throttle counters in the Django cache, and every deployed environment
# points that cache at the SAME remote Redis. Running the suite therefore burns the
# real anon/user hourly quota, and because the counters outlive the process, each
# subsequent run starts closer to the limit — tests begin returning 429 and the suite
# appears to "fail more the more you run it". Nothing to do with the database.
#
# Under the test runner only: use a private in-memory cache and disable throttling, so
# runs are hermetic and repeatable. Serving behaviour in this environment is unchanged.
if RUNNING_TESTS:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'nexora-test-cache',
        }
    }
    REST_FRAMEWORK = {
        **REST_FRAMEWORK,
        # 'DEFAULT_THROTTLE_CLASSES': [],
        # 'DEFAULT_THROTTLE_RATES': {},
    }
    # Rotating file logs are worse than useless under test: on Windows the rotation
    # fails with PermissionError whenever another process (a dev server, a second test
    # run) holds the file, and the resulting tracebacks bury the actual assertion
    # failures. Send test logs to a single console handler instead.
    LOGGING = {
        'version': 1,
        'disable_existing_loggers': False,
        'formatters': {'simple': {'format': '{levelname} | {message}', 'style': '{'}},
        'handlers': {
            'console': {'class': 'logging.StreamHandler', 'formatter': 'simple'},
        },
        'root': {'handlers': ['console'], 'level': 'ERROR'},
    }
