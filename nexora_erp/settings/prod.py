"""
Django PRODUCTION settings for nexora_erp project.
"""
from .base import *
from nexora_erp.settings.base import _as_list

# DEBUG
DEBUG = False

# Hosts
ALLOWED_HOSTS = ['*']

# CORS Allowed origins for development
_raw_cors=_as_list(os.getenv('PROD_CORS_ALLOWED_ORIGINS'))
CORS_ALLOWED_ORIGINS = [h for h in _raw_cors if h]
CORS_ALLOW_ALL_ORIGINS = True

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
CELERY_BROKER_URL = f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@localhost:{os.environ.get('REDIS_SERVER_PORT')}/3"
CELERY_RESULT_BACKEND = f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@localhost:{os.environ.get('REDIS_SERVER_PORT')}/3"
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