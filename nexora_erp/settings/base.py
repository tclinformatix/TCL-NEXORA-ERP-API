"""
Django BASE settings for nexora_erp project.

"""
import os
import sys
import json
from pathlib import Path
from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured

# True only while `manage.py test` is running. Deployed environments share
# infrastructure (Redis, in particular) with the test runner, so a few settings must be
# made hermetic for tests without changing how those environments behave when serving.
# Applied at the end of each environment module, after it has defined its own CACHES.
RUNNING_TESTS = sys.argv[1:2] == ['test']


load_dotenv()
# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

def _as_list(env_value: str | None):
    """Accept JSON array or comma-separated string; return list[str]."""
    if not env_value:
        return []
    env_value = env_value.strip()
    try:
        data = json.loads(env_value)
        if isinstance(data, list):
            return [str(x).strip() for x in data]
    except json.JSONDecodeError:
        pass
    # fallback: comma-separated
    return [x.strip() for x in env_value.split(",") if x.strip()]

SECRET_KEY = os.environ.get('SECRET_KEY')
if not SECRET_KEY:
    # Never fall back to a built-in key: anyone who knows it can forge sessions
    # (and, in HRM, login tokens).
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured('SECRET_KEY is not set. Put a long random value in the .env file.')


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django_filters',
    'system_manager',
    'rest_framework',
    'rest_framework.authtoken',
    'django_celery_beat',
    'corsheaders',

    'audit',
    'authentication',
    'cost_center',
    'snapshot',
    'hrm_bridge',
    # Generic bulk upload / bulk submit engine. Module-agnostic: features plug in
    # by registering a BulkUploadSpec (see bulk_operations/spec.py).
    'bulk_operations',
    # Registered so `manage.py export_permission_registry` is discoverable. The
    # app is module-only (no models, migrations dir is empty), so this adds no
    # tables — it was previously imported directly without ever being installed.
    'permission_manager',
    # Domain-neutral section-spec report engine (PDF/Excel/preview renderers)
    # shared by inventory_management and requisition_management. Module-only,
    # no models — registered so Django's app registry resolves it consistently.
    'report_engine',

    # Cross-module analytics + the Approval Center. Module-only (no models);
    # registered so its `@require_hrm_permission` decorators are imported and
    # land in the permission registry that HRM grants from.
    'analytics',

    # The AI assistant's read-only door into `analytics.core`'s governed
    # providers. No models. See `ai_access/views.py`.
    'ai_access',

    'accounting',
    'accounting.bank_management',
    'accounting.cheque_management',
    'accounting.subsidiary_ledger_management',
    'accounting.tax_management',
    'accounting.payment_management',
    'accounting.receipt_management',
    'accounting.bank_reconciliation',
    'accounting.electronic_banking',
    'accounting.cash_management',
    'accounting.treasury_management',
    'accounting.loan_management',
    'accounting.trade_finance',
    'accounting.cash_forecasting',
    'accounting.fx_management',
    'accounting.payroll_accounting',
    'accounting.voucher_attachments',
    'accounting.intercompany',

    'business_company',
    'sync_consumer',
    
    'project_management',
    'project_management.boq_management',
    'project_management.budgeting_and_estimation',
    'project_management.planning_and_forecasting',
    
    'inventory_management',
    'inventory_management.warehouse_management',
    'inventory_management.manage_material_recieve',
    'inventory_management.stock_management',
    'inventory_management.quality_control',
    'inventory_management.material_issue',
    'inventory_management.stock_transfer',
    'inventory_management.stock_adjustment',
    'inventory_management.opening_stock',
    'inventory_management.gl_reconciliation',
    # WIP subledger relocated to project_management.planning_and_forecasting (Phase 11)

    'procurement',
    
    'requisition_management',
    'requisition_management.requisition_summary',
    
    'supplier_management',
    
    'data_migrator',
    
    'asset_management',

    # Sales (order-to-cash) and revenue
    'customer_management',
    'sales',
    'sales.sales_setup',
    'sales.pricing',
    'sales.quotation',
    'sales.sales_order',
    'sales.delivery',
    'sales.sales_invoice',
    'sales.receivables',
    'sales.sales_return',
    'sales.revenue',

    # Production / manufacturing
    'production',
    'production.production_setup',
    'production.bom',
    'production.production_order',
    'production.execution',
    'production.costing',
    'production.mrp',
]

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',  # For Django admin (session-based)
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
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

CORS_ALLOW_ALL_ORIGINS = True
CORS_EXPOSE_HEADERS = ["Content-Disposition", "X-Custom-Header", "X-Page-Fit"]

# CORS Configuration
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_METHODS = [
    'DELETE',
    'GET',
    'OPTIONS',
    'PATCH',
    'POST',
    'PUT',
]
CORS_ALLOW_HEADERS = [
    "accept",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
    "HTTP_X_API_KEY",
]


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

# Django REST Framework Configuration
REST_FRAMEWORK = {
    # Authentication classes (in order of precedence)
    'DEFAULT_AUTHENTICATION_CLASSES': (
        # Your HRM JWT authentication (for API clients)
        'authentication.drf_auth.HRMJWTAuthentication',
        
        # Django session auth (for browsable API and admin)
        'rest_framework.authentication.SessionAuthentication',
    ),
    
    # Default permission (can be overridden per view)
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    
    # Pagination
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    
    # Filtering
    'DEFAULT_FILTER_BACKENDS': (
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ),
    
    # Renderer classes
    'DEFAULT_RENDERER_CLASSES': (
        'rest_framework.renderers.JSONRenderer',
        'rest_framework.renderers.BrowsableAPIRenderer',  # For development
    ),
    
    # Parser classes
    'DEFAULT_PARSER_CLASSES': (
        'rest_framework.parsers.JSONParser',
        'rest_framework.parsers.FormParser',
        'rest_framework.parsers.MultiPartParser',
    ),
    
    # Exception handling
    'EXCEPTION_HANDLER': 'rest_framework.views.exception_handler',
    
    # No global throttling. The defaults read and rewrote a timestamp history in
    # the remote Redis on every request, and because HRM's signed service calls
    # authenticate as no user, all of HRM's sync traffic shared one anonymous
    # bucket, got 429s under load and retried. Users authenticate through HRM,
    # which owns login; edge rate limiting belongs in nginx.
    'DEFAULT_THROTTLE_CLASSES': [],
    'DEFAULT_THROTTLE_RATES': {},
}


AUTH_USER_MODEL = 'authentication.ERPUserModel'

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

# Celery Configuration
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'


# Bulk Operations
# How bulk upload/submit jobs get off the request thread. Deliberately NOT a hard
# Celery dependency: nothing in this repo supervises a worker, so 'auto' uses one
# when it answers a ping and otherwise runs the job in a bounded in-process
# thread pool. Either way the request returns 202 immediately and the job row
# carries live progress. Pin to 'celery' once a worker is supervised; 'eager'
# runs inline and is what the tests use.
#   auto (default) | celery | thread | eager
BULK_OPERATIONS_EXECUTOR = os.environ.get('BULK_OPERATIONS_EXECUTOR', 'auto')
BULK_OPERATIONS_THREAD_WORKERS = int(
    os.environ.get('BULK_OPERATIONS_THREAD_WORKERS', '3')
)


# Default primary key field type

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Logging configuration
LOGS_DIR = BASE_DIR/'logs'
LOGS_DIR.mkdir(exist_ok=True)

# Set directory permissions for web server access (Linux/Unix systems)
try:
    os.chmod(LOGS_DIR, 0o755)  # rwxr-xr-x permissions
except (OSError, AttributeError):
    # Handle Windows or permission errors gracefully
    pass

# Django Logging Configuration Dictionary
# This follows Django's standard logging configuration format
LOGGING = {
    # Configuration version - always set to 1 for current Django versions
    'version': 1,
    
    # Don't disable existing loggers - allows third-party packages to log
    'disable_existing_loggers': False,
    
    # ==========================================================================
    # LOG MESSAGE FORMATTERS
    # ==========================================================================
    # Formatters define how log messages appear in output files and console
    
    'formatters': {
        # Detailed formatter for production file logs
        # Provides comprehensive information for troubleshooting and analysis
        'detailed': {
            'format': '{asctime} | {levelname:8} | {name} | {message}',
            'style': '{',  # Use new-style string formatting
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
        
        # Simple formatter for console output during development
        # Reduces clutter while providing essential information
        'simple': {
            'format': '{asctime} | {levelname} | {message}',
            'style': '{',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
        
        # JSON-compatible formatter for log aggregation systems
        # Includes file path and line number for debugging
        'json': {
            'format': '{asctime} | {levelname} | {name} | {message} | {pathname}:{lineno}',
            'style': '{',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
    },
    
    # ==========================================================================
    # LOG OUTPUT HANDLERS
    # ==========================================================================
    # Handlers determine where log messages are sent (files, console, etc.)
    
    'handlers': {
        # Console handler for development and debugging
        # Shows log messages in terminal/command prompt
        'console': {
            'level': 'INFO',  # Only show INFO level and above in console
            'class': 'logging.StreamHandler',  # Standard output stream
            'formatter': 'simple',  # Use simple format for readability
        },
        
        # HTTP request/response logs with automatic rotation
        # Captures all web traffic for performance and usage analysis
        'requests_file': {
            'level': 'INFO',  # Log all requests (INFO level and above)
            'class': 'system_manager.erp_logger.handlers.SafeRotatingFileHandler',
            'filename': LOGS_DIR / 'requests.log',
            'maxBytes': 10 * 1024 * 1024,  # 10MB maximum file size
            'backupCount': 10,  # Keep 10 backup files (100MB total retention)
            'formatter': 'detailed',  # Use detailed format for analysis
            'encoding': 'utf-8',  # Support international characters
        },
        
        # Error and exception logs with extended retention
        # Critical for debugging and system monitoring
        'errors_file': {
            'level': 'WARNING',  # Log warnings, errors, and critical messages
            'class': 'system_manager.erp_logger.handlers.SafeRotatingFileHandler',
            'filename': LOGS_DIR / 'errors.log',
            'maxBytes': 5 * 1024 * 1024,  # 5MB maximum file size
            'backupCount': 20,  # Keep 20 backup files (errors are important!)
            'formatter': 'detailed',  # Detailed format for debugging
            'encoding': 'utf-8',
        },
        
        # Authentication and security event logs
        # Essential for compliance and security monitoring
        'auth_file': {
            'level': 'INFO',  # Log all authentication events
            'class': 'system_manager.erp_logger.handlers.SafeRotatingFileHandler',
            'filename': LOGS_DIR / 'auth.log',
            'maxBytes': 5 * 1024 * 1024,  # 5MB maximum file size
            'backupCount': 15,  # Keep 15 backup files for audit trail
            'formatter': 'detailed',  # Detailed format for security analysis
            'encoding': 'utf-8',
        },
        
        # General application logs for system events
        # Catches miscellaneous application events and system messages
        'general_file': {
            'level': 'INFO',  # Log general information and above
            'class': 'system_manager.erp_logger.handlers.SafeRotatingFileHandler',
            'filename': LOGS_DIR / 'general.log',
            'maxBytes': 10 * 1024 * 1024,  # 10MB maximum file size
            'backupCount': 5,  # Keep 5 backup files (moderate retention)
            'formatter': 'detailed',  # Detailed format for analysis
            'encoding': 'utf-8',
        },
    },
    
    # ==========================================================================
    # SPECIALIZED LOGGERS
    # ==========================================================================
    # Loggers categorize and route different types of log messages
    
    'loggers': {
        # HTTP request/response logger
        # Used by ERPLoggerMiddleware for all web traffic logging
        'erp.requests': {
            'handlers': ['requests_file', 'console'],  # File + console output
            'level': 'INFO',  # Log INFO level and above
            'propagate': False,  # Don't pass to parent loggers (avoid duplicates)
        },
        
        # Error and exception logger  
        # Used for unhandled exceptions and application errors
        'erp.errors': {
            'handlers': ['errors_file', 'console'],  # File + console output
            'level': 'WARNING',  # Log WARNING level and above
            'propagate': False,  # Independent error handling
        },
        
        # Authentication and security event logger
        # Used for login/logout events and security monitoring
        'erp.auth': {
            'handlers': ['auth_file', 'console'],  # File + console output
            'level': 'INFO',  # Log all auth events
            'propagate': False,  # Separate from general logging
        },
        
        # Django's default logger for framework messages
        # Handles Django internal logging (database, cache, etc.)
        'django': {
            'handlers': ['general_file', 'console'],  # File + console output
            'level': 'INFO',  # Framework information and above
            'propagate': False,  # Don't duplicate Django's internal logging
        },
        
        # Root logger - catches any unrouted log messages
        # Fallback for any logging not handled by specific loggers
        '': {
            'handlers': ['general_file', 'console'],  # Default output
            'level': 'INFO',  # General information level
        },
    },
}

# Maximum log message length (prevents memory issues with very long messages)
LOGGING_MAX_MESSAGE_LENGTH = 8192  # 8KB maximum per log message

# Log file permissions (Unix/Linux systems)
LOGGING_FILE_PERMISSIONS = 0o644  # rw-r--r-- (readable by owner and group)

# Timezone for log timestamps (should match Django's TIME_ZONE setting)
LOGGING_TIMEZONE = 'Asia/Dhaka'  # Use UTC for consistency across servers


SERVICE_NAME = os.environ.get('SERVICE_NAME')
_raw_services=_as_list(os.getenv('ALLOWED_SERVICES'))
ALLOWED_SERVICES = [h for h in _raw_services if h]

SERVICE_AUTH_SECRET = os.environ.get('SERVICE_AUTH_SECRET')

# Service-to-service auth is signed with these two values, so a missing one only
# surfaces as an opaque 403 from HRM at request time. Fail at startup instead.
if not SERVICE_NAME or not SERVICE_AUTH_SECRET:
    raise ImproperlyConfigured(
        "SERVICE_NAME and SERVICE_AUTH_SECRET must be set; they must match "
        "HRM's ALLOWED_SERVICES entry and SERVICE_AUTH_SECRET respectively."
    )

def _env_flag(name, default):
    value = os.environ.get(name)
    if value is None or value.strip() == '':
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


# Accept service calls that carry only the old v1 signature (no nonce). Turn off
# once HRM and ERP both run the v2 signer (authentication/service_signing.py).
SERVICE_AUTH_ACCEPT_LEGACY = _env_flag('SERVICE_AUTH_ACCEPT_LEGACY', True)

# Uploads of browser-executable or program files are refused before they are
# stored (authentication/upload_guard.py); the defaults then handle the rest.
FILE_UPLOAD_HANDLERS = [
    'authentication.upload_guard.BlockedFileTypeUploadHandler',
    'django.core.files.uploadhandler.MemoryFileUploadHandler',
    'django.core.files.uploadhandler.TemporaryFileUploadHandler',
]

# CACHE TTLs and Timeouts (Seconds)
AUTH_CACHE_TTL = int(os.environ.get('AUTH_CACHE_TTL') or 60)
# Token validation runs inline on every uncached request. A long wait here parks
# the worker, and when HRM is slow because the shared database is busy, parked
# workers pile up and make it worse; environments have had this set to 85s.
AUTH_REQUEST_TIMEOUT = min(int(os.environ.get('AUTH_REQUEST_TIMEOUT') or 10), 15)
PERMISSION_CACHE_TTL = 300
PERMISSION_REQUEST_TIMEOUT = 10
PERMISSION_CACHE_FALLBACK_TTL = 3600


SYNC_NOTIFICATION_EMAIL = os.environ.get('SYNC_NOTIFICATION_EMAIL')
FIXER_API_KEY=os.environ.get('FIXER_API_KEY')
SERVICE_SECRET_HRM_TO_ERP=os.environ.get('SERVICE_SECRET_HRM_TO_ERP')

# Requisition summarizer. SUMMARIZER_PROVIDER picks the model service:
#   openai  a hosted model over the OpenAI API (the default; gpt-6-sol, or gpt-6-luna to
#           spend less). Needs SUMMARIZER_API_KEY. Without a key, or with the service
#           unreachable, a run still completes: every line is written from the template.
#   ollama  a local model. "auto" concurrency is then decided per run from where the
#           model is loaded: VRAM allows a few parallel prompts, CPU does not.
_SUMMARIZER_PROVIDER = (os.environ.get('SUMMARIZER_PROVIDER') or 'openai').lower()
REQUISITION_SUMMARIZER = {
    'PROVIDER': _SUMMARIZER_PROVIDER,
    'BASE_URL': (os.environ.get('SUMMARIZER_BASE_URL') or 'https://api.openai.com/v1').rstrip('/'),
    'API_KEY': os.environ.get('SUMMARIZER_API_KEY') or os.environ.get('OPENAI_API_KEY') or '',
    'OLLAMA_BASE_URL': os.environ.get('OLLAMA_BASE_URL', 'http://localhost:11434').rstrip('/'),
    'MODEL': os.environ.get('SUMMARIZER_MODEL') or (
        'gpt-6-sol' if _SUMMARIZER_PROVIDER == 'openai'
        else os.environ.get('model_name') or 'llama3.2:3b'
    ),
    'TIMEOUT': int(os.environ.get('SUMMARIZER_TIMEOUT') or 60),
    'MAX_CONCURRENCY': os.environ.get('SUMMARIZER_MAX_CONCURRENCY', 'auto'),
    'KEEP_ALIVE': os.environ.get('SUMMARIZER_KEEP_ALIVE', '10m'),
    # Items per call. "auto" = 20 hosted, 6 on GPU (small calls run in parallel), 12 on CPU
    # (the shared instructions are re-read per call, so fewer, larger calls finish sooner).
    'CHUNK_SIZE': os.environ.get('SUMMARIZER_CHUNK_SIZE', 'auto'),
    # auto: wherever Ollama places the model. cpu: never offload (servers without a GPU,
    # or a GPU that other workloads need).
    'DEVICE': os.environ.get('SUMMARIZER_DEVICE', 'auto').lower(),
}
