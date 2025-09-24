"""
Django BASE settings for nexora_erp project.

"""
import os
from pathlib import Path
from dotenv import load_dotenv


load_dotenv()
# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get('SECRET_KEY')


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework.authtoken',
    'authentication',
    'system_manager',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # Logging middleware
    'system_manager.erp_logger.middleware.ERPLoggerMiddleware',
    # Authentication middleware
    'authentication.middleware.HRMAuthenticationMiddleware',
    'authentication.middleware.AuthenticationExceptionMiddleware',
]

ROOT_URLCONF = 'nexora_erp.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'Asia/Dhaka'

USE_I18N = True

USE_TZ = True


# Default primary key field type

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Logging configuration
LOGS_DIR = BASE_DIR/'logs'
LOGS_DIR.mkdir(exist_ok=True)

# Logging Configuration
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'detailed': {
            'format': '{asctime} | {levelname:8} | {name} | {message}',
            'style': '{',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
        'simple': {
            'format': '{asctime} | {levelname} | {message}',
            'style': '{',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
        'json': {
            'format': '{asctime} | {levelname} | {name} | {message} | {pathname}:{lineno}',
            'style': '{',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
    },
    'handlers': {
        # Console handler for development
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': 'simple',
        },
        
        # Request logs with automatic backup
        'requests_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': LOGS_DIR / 'requests.log',
            'maxBytes': 10 * 1024 * 1024,  # 10MB
            'backupCount': 10,  # Keep 10 backup files
            'formatter': 'detailed',
            'encoding': 'utf-8',
        },
        
        # Error logs with automatic backup
        'errors_file': {
            'level': 'WARNING',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': LOGS_DIR / 'errors.log',
            'maxBytes': 5 * 1024 * 1024,  # 5MB
            'backupCount': 20,  # Keep 20 backup files (errors are important)
            'formatter': 'detailed',
            'encoding': 'utf-8',
        },
        
        # Authentication logs with automatic backup
        'auth_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': LOGS_DIR / 'auth.log',
            'maxBytes': 5 * 1024 * 1024,  # 5MB
            'backupCount': 15,  # Keep 15 backup files
            'formatter': 'detailed',
            'encoding': 'utf-8',
        },
        
        # General application logs
        'general_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': LOGS_DIR / 'general.log',
            'maxBytes': 10 * 1024 * 1024,  # 10MB
            'backupCount': 5,  # Keep 5 backup files
            'formatter': 'detailed',
            'encoding': 'utf-8',
        },
    },
    'loggers': {
        # Request logger - logs all HTTP requests/responses
        'erp.requests': {
            'handlers': ['requests_file', 'console'],
            'level': 'INFO',
            'propagate': False,
        },
        
        # Error logger - logs exceptions and errors
        'erp.errors': {
            'handlers': ['errors_file', 'console'],
            'level': 'WARNING',
            'propagate': False,
        },
        
        # Authentication logger - logs auth events
        'erp.auth': {
            'handlers': ['auth_file', 'console'],
            'level': 'INFO',
            'propagate': False,
        },
        
        # Django's default logger for other logs
        'django': {
            'handlers': ['general_file', 'console'],
            'level': 'INFO',
            'propagate': False,
        },
        
        # Root logger - catches anything not caught by specific loggers
        '': {
            'handlers': ['general_file', 'console'],
            'level': 'INFO',
        },
    },
}

SERVICE_NAME = os.environ.get('SERVICE_NAME')
SERVICE_AUTH_SECRET = os.environ.get('SERVICE_AUTH_SECRET')
AUTH_CACHE_TTL = int(os.environ.get('AUTH_CACHE_TTL'))
AUTH_REQUEST_TIMEOUT = int(os.environ.get('AUTH_REQUEST_TIMEOUT'))
