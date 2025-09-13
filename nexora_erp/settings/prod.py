"""
Django PRODUCTION settings for nexora_erp project.
"""
from .base import *

# DEBUG
DEBUG = False

# Hosts
ALLOWED_HOSTS = ['*']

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
    }
}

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