"""
Django PRODUCTION settings for nexora_erp project.
"""
from .base import *
from nexora_erp.settings.base import _as_list, _env_flag

# Production refuses Django's placeholder keys and short keys: a known or
# guessable key lets anyone forge sessions.
from django.core.exceptions import ImproperlyConfigured
for _key_name in ('SECRET_KEY',):
    _key = globals()[_key_name]
    if _key.startswith('django-insecure') or len(_key) < 50:
        raise ImproperlyConfigured(
            f'{_key_name} is a placeholder or shorter than 50 characters. Generate one with: '
            'python -c "import secrets; print(secrets.token_urlsafe(64))"'
        )

# DEBUG
DEBUG = False

# Hosts. Set PROD_ALLOWED_HOSTS (the API's public host names). '*' remains only
# as the fallback for a deployment that has not set it yet.
_raw_hosts = _as_list(os.getenv('PROD_ALLOWED_HOSTS'))
ALLOWED_HOSTS = [h for h in _raw_hosts if h] or ['*']

# CORS Allowed origins for development
_raw_cors=_as_list(os.getenv('PROD_CORS_ALLOWED_ORIGINS'))
CORS_ALLOWED_ORIGINS = [h for h in _raw_cors if h]
# Only the listed origins may call with credentials. Allow-all is kept as a
# fallback for a deployment that has not set the list yet; set it.
CORS_ALLOW_ALL_ORIGINS = not CORS_ALLOWED_ORIGINS

# JSON only: the browsable API is a development aid.
REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    'DEFAULT_RENDERER_CLASSES': ('rest_framework.renderers.JSONRenderer',),
}

# --- Transport / cookie / header hardening -----------------------------------
# Set behind a TLS-terminating proxy (nginx) that sends X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SESSION_COOKIE_SECURE = _env_flag('SESSION_COOKIE_SECURE', True)
CSRF_COOKIE_SECURE = _env_flag('CSRF_COOKIE_SECURE', True)
SESSION_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
X_FRAME_OPTIONS = 'DENY'
# HSTS pins browsers to HTTPS; enable (e.g. 31536000) only once every host
# serving this API is on HTTPS.
SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS') or 0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = bool(SECURE_HSTS_SECONDS)
_raw_csrf_origins = _as_list(os.getenv('PROD_CSRF_TRUSTED_ORIGINS'))
if _raw_csrf_origins:
    CSRF_TRUSTED_ORIGINS = [h for h in _raw_csrf_origins if h]

# WSGI APPLICATION
WSGI_APPLICATION = 'nexora_erp.wsgi.application'

# Database
DATABASES = {
    'default': {
        'ENGINE': os.environ.get('PROD_DATABASE_ENGINE'),
        'NAME': os.environ.get('PROD_DATABASE_NAME'),
        'USER': os.environ.get('PROD_DATABASE_USER'),
        'PASSWORD': os.environ.get('PROD_DATABASE_PASSWORD'),
        'HOST': os.environ.get('PROD_DATABASE_HOST'),
        'PORT': os.environ.get('PROD_DATABASE_PORT'),
        # ERP is served over WSGI, so a worker thread can keep its connection
        # instead of opening a new Postgres backend on every request.
        'CONN_MAX_AGE': int(os.environ.get('PROD_DATABASE_CONN_MAX_AGE', 60)),
        'CONN_HEALTH_CHECKS': True,
        # Required behind PgBouncer in transaction mode, harmless without it.
        'DISABLE_SERVER_SIDE_CURSORS': True,
        'OPTIONS': {
            'connect_timeout': 5,
        },
    }
}

# Cache Configuration
CACHES = {
        
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/3",
            'OPTIONS': {
                'CLIENT_CLASS': 'django_redis.client.DefaultClient',
                'SOCKET_CONNECT_TIMEOUT': 5,
                'SOCKET_TIMEOUT': 5,
                'CONNECTION_POOL_KWARGS': {
                    'max_connections': 50,
                    'retry_on_timeout': True
                },
                'COMPRESSOR': 'django_redis.compressors.zlib.ZlibCompressor',
                'SERIALIZER': 'django_redis.serializers.json.JSONSerializer',
            },
            'KEY_PREFIX': 'erp',
            'TIMEOUT': 300,
        }
    }

# Celery Configuration
CELERY_BROKER_URL = f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/3"
CELERY_RESULT_BACKEND = f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/3"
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

# Additional Settings for Production for logging
if not DEBUG:
    # In production, don't log to console, only to files
    for logger_config in LOGGING['loggers'].values():
        if 'console' in logger_config.get('handlers', []):
            logger_config['handlers'].remove('console')

# HRM Service Configuration
HRM_API_BASE_URL=os.environ.get('HRM_PROD_API_BASE_URL')          
# HRM Auth Configuration
HRM_AUTH_URL = os.environ.get('HRM_PROD_AUTH_URL')