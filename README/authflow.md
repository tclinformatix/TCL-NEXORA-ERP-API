# NEXORA ERP Authentication System - Complete Documentation

## Table of Contents
1. [System Overview](#1-system-overview)
2. [Dual Authentication Architecture](#2-dual-authentication-architecture)
3. [Component Documentation](#3-component-documentation)
4. [Authentication Workflows](#4-authentication-workflows)
5. [Permission System](#5-permission-system)
6. [Multi-Tenancy & Data Isolation](#6-multi-tenancy--data-isolation)
7. [Security Analysis](#7-security-analysis)
8. [Integration Guide](#8-integration-guide)

---

## 1. System Overview

### Purpose
The authentication system provides a unified interface for handling two distinct types of users:
- **HRM Users**: Employees authenticated via external HRM service using JWT tokens
- **Django Users**: Developers/staff authenticated via Django's built-in session authentication

### Key Features
- ✅ Seamless dual authentication support
- ✅ Automatic JWT token validation with caching
- ✅ Multi-tenancy with company-based data isolation
- ✅ Comprehensive permission system (decorators + DRF permissions)
- ✅ Detailed audit logging for security compliance
- ✅ Service-to-service HMAC authentication
- ✅ Thread-safe, production-ready implementation

---

## 2. Dual Authentication Architecture

### 2.1 User Models

#### ERPUser (Non-Database Class)
```
Location: authentication/models.py (lines 33-405)

Purpose: Represents HRM-authenticated users in memory
Source: Created from JWT token validation response
Lifecycle: Request-scoped (created per request)
Persistence: None (ephemeral, recreated each request)

Key Attributes:
├── Core Identity
│   ├── id: User ID from HRM database
│   ├── username: Login username
│   ├── email: Email address
│   ├── employee_id: Business employee ID
│   └── company_reference_id: Company identifier
│
├── Status Flags
│   ├── is_admin: Business admin status
│   ├── is_blocked: Account blocked
│   ├── is_verified: Email verified
│   ├── is_active: Account active
│   ├── is_staff: Django staff access
│   └── is_superuser: Django superuser
│
└── Authorization
    ├── permissions: List of permission codenames
    └── groups: List of group names

Django Compatibility:
├── is_authenticated = True (always)
├── is_anonymous = False (always)
└── pk = id (primary key alias)

Methods:
├── has_perm(permission) → Check single permission
├── has_perms(permissions) → Check multiple permissions
├── has_module_perms(app_label) → Check app-level permissions
├── in_group(group_name) → Check group membership
└── is_account_active() → Check if active and not blocked
```

#### ERPUserModel (Database Model)
```
Location: authentication/models.py (lines 432-480)

Purpose: Django authentication model for staff/developers
Source: Django database (persistent)
Lifecycle: Persistent across requests
Persistence: PostgreSQL/Database

Extends: AbstractBaseUser + PermissionsMixin

Key Fields:
├── id: UUIDField (primary key)
├── username: CharField (unique)
├── email: EmailField
├── password: Hashed password (Django)
├── groups: ManyToMany to auth.Group
├── user_permissions: ManyToMany to auth.Permission
│
├── Status Flags
│   ├── is_admin: Business admin
│   ├── is_blocked: Account blocked
│   ├── is_verified: Email verified
│   ├── is_staff: Django staff
│   ├── is_superuser: Django superuser
│   └── is_active: Account active
│
└── Timestamps
    ├── date_joined: Account creation
    └── last_login: Last login time

Manager: CustomUserManager
├── create_user(username, email, password)
└── create_superuser(username, email, password)
```

### 2.2 Authentication Flow Comparison

```
┌─────────────────────────────────────────────────────────────────┐
│                    DUAL AUTHENTICATION SYSTEM                   │
└─────────────────────────────────────────────────────────────────┘

HRM JWT AUTHENTICATION                  DJANGO SESSION AUTHENTICATION
─────────────────────────────────────   ─────────────────────────────

1. User logs into HRM system            1. User visits /admin/
   ↓                                       ↓
2. HRM returns JWT token                2. Django login form
   ↓                                       ↓
3. Client stores token                  3. User enters credentials
   ↓                                       ↓
4. Request with header:                 4. Django validates against DB
   Authorization: Bearer <JWT>             ↓
   ↓                                    5. Session created & cookie set
5. HRMAuthenticationMiddleware             ↓
   extracts token                       6. SessionMiddleware handles auth
   ↓                                       ↓
6. HRMAuthClient.validate_token()       7. ERPUserModel loaded from DB
   ↓                                       ↓
7. Request to HRM service with          8. User attached to request.user
   HMAC signature                          ↓
   ↓                                    9. Request continues
8. HRM validates & returns user data
   ↓                                    User Type: ERPUserModel
9. ERPUser() instance created           Persistence: Database-backed
   ↓                                    Expiration: Session timeout
10. Cached for performance              Multi-request: Same instance
   ↓
11. User attached to request.user
   ↓
12. Request continues

User Type: ERPUser
Persistence: Request-scoped
Expiration: Token expiration
Multi-request: Recreated each time
```

---

## 3. Component Documentation

### 3.1 HRMAuthClient (authentication/client.py)

**Purpose**: Validates JWT tokens with external HRM service

```
┌─────────────────────────────────────────────────────────────┐
│                      HRMAuthClient                          │
│              Service-to-Service Authentication              │
└─────────────────────────────────────────────────────────────┘

Configuration (settings.py):
├── HRM_AUTH_URL: "https://hrm.example.com/api/validate-token/"
├── SERVICE_NAME: "ERP_SERVICE"
├── SERVICE_AUTH_SECRET: "shared-secret-key-for-hmac"
├── AUTH_REQUEST_TIMEOUT: 10 (seconds)
└── AUTH_CACHE_TTL: 300 (5 minutes)

Main Method: validate_token(token)
────────────────────────────────────

STEP 1: Input Validation
├── Check token is non-empty string
└── Check HRM_AUTH_URL configured

STEP 2: Cache Check
├── Generate cache key: SHA256(token)
├── Format: "erp_auth:{hash}"
├── Check Redis/Django cache
└── If hit → Return cached result (< 1ms)

STEP 3: Prepare Request (Cache Miss)
├── Generate timestamp: time.time()
├── Create request body: {"token": "<jwt>"}
├── Generate HMAC signature:
│   ├── Message: "SERVICE_NAME:timestamp:body"
│   ├── Secret: SERVICE_AUTH_SECRET
│   └── Algorithm: HMAC-SHA256
└── Build headers:
    ├── Content-Type: application/json
    ├── X-Service-Name: ERP_SERVICE
    ├── X-Service-Signature: <hmac_signature>
    ├── X-Timestamp: <timestamp>
    └── User-Agent: ERP_SERVICE-AuthClient/1.0

STEP 4: Send Request
├── Method: POST
├── URL: HRM_AUTH_URL
├── Timeout: 10 seconds
├── SSL Verification: Enabled
└── Error Handling:
    ├── Timeout → 503 Service Unavailable
    ├── Connection Error → 503 Service Unavailable
    └── Other RequestException → 503

STEP 5: Process Response
├── Status 200 → Parse JSON
│   ├── Validate structure (dict with required fields)
│   ├── Check result['valid'] == True
│   ├── Required fields: user_id, username
│   ├── Cache result for AUTH_CACHE_TTL
│   └── Return user_data
│
├── Status 401 → Invalid/expired token
│   └── Raise AuthenticationError(message, 401)
│
└── Other → Service error
    └── Raise AuthenticationError("Service error", 503)

Response Structure:
{
  "valid": true,
  "user_id": 123,
  "username": "john.doe",
  "email": "john@company.com",
  "employee_id": "EMP001",
  "company_reference_id": "COMP001",
  "is_admin": false,
  "is_blocked": false,
  "is_verified": true,
  "is_active": true,
  "is_staff": false,
  "is_superuser": false,
  "permissions": ["view_orders", "create_orders"],
  "groups": ["sales_team"]
}

Performance:
├── Cache hit: < 1ms
├── Cache miss: 50-200ms (network)
└── Cache significantly reduces HRM load
```

### 3.2 HRMAuthenticationMiddleware (authentication/middleware.py)

**Purpose**: Automatically authenticates requests using JWT tokens

```
┌─────────────────────────────────────────────────────────────┐
│            HRMAuthenticationMiddleware                      │
│              Automatic JWT Authentication                   │
└─────────────────────────────────────────────────────────────┘

Position in Middleware Stack:
├── After: SecurityMiddleware, SessionMiddleware
└── Before: View execution

SKIP_PATHS (No Authentication):
├── /admin/          → Django admin (separate auth)
├── /health/         → Health checks
├── /static/         → Static files
├── /media/          → Media files
├── /favicon.ico     → Browser favicon
├── /robots.txt      → Search engines
└── /api/docs/       → API documentation

Process Flow: process_request(request)
──────────────────────────────────────

STEP 1: Check Skip Paths
├── If path in SKIP_PATHS → Return None (skip auth)
└── Continue to authentication

STEP 2: Check Existing Authentication
├── If request.user.is_authenticated → Return None (already auth)
└── Continue to JWT authentication

STEP 3: Extract JWT Token
├── Get Authorization header: request.META['HTTP_AUTHORIZATION']
├── Check format: "Bearer <token>"
├── Extract token: header[7:].strip()
└── If no token:
    ├── Set request.user = AnonymousUser()
    ├── Log: "auth_no_token"
    └── Return None (continue as anonymous)

STEP 4: Validate Token
├── Call: HRMAuthClient.validate_token(token)
├── Success:
│   ├── Create: request.user = ERPUser(user_data)
│   ├── Set: request.auth_method = 'hrm_jwt'
│   ├── Log: "auth_success" with user details
│   └── Return None (authenticated)
│
└── Failure (AuthenticationError):
    ├── Set: request.user = AnonymousUser()
    ├── Set: request.auth_error = exception
    ├── Log: "auth_failed" with details
    └── Return None (continue as anonymous)

Client IP Extraction: _get_client_ip(request)
├── Priority 1: X-Forwarded-For header (proxy scenario)
│   └── Format: "client_ip, proxy1, proxy2"
│   └── Use first IP (original client)
└── Priority 2: REMOTE_ADDR (direct connection)

Logging Events:
├── auth_success → INFO level
├── auth_failed → WARNING level
├── auth_no_token → INFO level
└── auth_error → ERROR level with traceback

Security Features:
├── Token not logged (only preview in errors)
├── IP address tracking for all events
├── User agent tracking
├── Comprehensive audit trail
└── Graceful error handling (no exceptions to user)
```

### 3.3 Permission Decorators (authentication/decorators.py)

**Purpose**: Function-based view access control

```
┌─────────────────────────────────────────────────────────────┐
│              Permission Decorators                          │
│         Function-Based View Access Control                  │
└─────────────────────────────────────────────────────────────┘

Available Decorators:
──────────────────────

1. @require_auth
   ├── Purpose: Basic authentication requirement
   ├── Check: request.user.is_authenticated
   ├── Error: 401 AUTHENTICATION_REQUIRED
   └── Usage:
       @require_auth
       def my_view(request):
           return JsonResponse({'data': 'protected'})

2. @require_permission(permission)
   ├── Purpose: Specific permission requirement
   ├── Check: request.user.has_perm(permission)
   ├── Auto-includes: Authentication check
   ├── Superuser: Automatic pass
   ├── Error: 401 AUTH_REQUIRED or 403 PERMISSION_DENIED
   └── Usage:
       @require_permission('view_financial_reports')
       def financial_view(request):
           return JsonResponse({'reports': data})

3. @require_staff
   ├── Purpose: Staff status requirement
   ├── Check: request.user.is_staff
   ├── Error: 401 AUTH_REQUIRED or 403 STAFF_REQUIRED
   └── Usage:
       @require_staff
       def admin_dashboard(request):
           return JsonResponse({'admin': 'data'})

4. @require_superuser
   ├── Purpose: Superuser status requirement
   ├── Check: request.user.is_superuser
   ├── Error: 401 AUTH_REQUIRED or 403 SUPERUSER_REQUIRED
   └── Usage:
       @require_superuser
       def critical_operation(request):
           return JsonResponse({'status': 'done'})

5. @require_group(group_name)
   ├── Purpose: Group membership requirement
   ├── Check: request.user.in_group(group_name)
   ├── Error: 401 AUTH_REQUIRED or 403 GROUP_REQUIRED
   └── Usage:
       @require_group('managers')
       def manager_dashboard(request):
           return JsonResponse({'manager': 'data'})

6. @require_admin
   ├── Purpose: Business admin status
   ├── Check: request.user.is_admin (business flag)
   ├── Different from: is_staff, is_superuser
   ├── Error: 401 AUTH_REQUIRED or 403 ADMIN_REQUIRED
   └── Usage:
       @require_admin
       def admin_only_view(request):
           return JsonResponse({'data': 'admin'})

Decorator Chaining:
──────────────────
@require_staff
@require_permission('view_reports')
def staff_reports(request):
    # Must be staff AND have view_reports permission
    return JsonResponse({'reports': []})

Error Response Format:
─────────────────────
{
  "error": "Human-readable message",
  "code": "MACHINE_READABLE_CODE"
}

Status Codes:
├── 400: Invalid request (no request.user)
├── 401: Authentication required
└── 403: Permission denied (authenticated but insufficient)

Security Logging:
────────────────
All denials logged with:
├── Event type (access_denied_permission, etc.)
├── Username and user_id (if authenticated)
├── Required permission/group/status
├── Request path and method
├── Client IP address
└── User agent
```

### 3.4 DRF Permissions (authentication/permissions.py)

**Purpose**: Django REST Framework permission classes

```
┌─────────────────────────────────────────────────────────────┐
│              DRF Permission Classes                         │
│         For Django REST Framework Views                     │
└─────────────────────────────────────────────────────────────┘

Class: IsAuthenticated
─────────────────────
Location: authentication/permissions.py (lines 22-41)

Purpose: Ensure user is authenticated (both HRM and Django)

Usage:
    from authentication.permissions import IsAuthenticated

    class OrderViewSet(viewsets.ModelViewSet):
        permission_classes = [IsAuthenticated]
        queryset = Order.objects.all()
        serializer_class = OrderSerializer

Implementation:
    def has_permission(self, request, view):
        # Check authentication
        is_auth = bool(request.user and request.user.is_authenticated)

        # Log if not authenticated
        if not is_auth:
            logger.warning("Unauthenticated access attempt", ...)

        return is_auth

Works With:
├── ERPUser (HRM JWT users)
├── ERPUserModel (Django session users)
└── Both have is_authenticated property

Logging:
├── Event: "unauthorized_access"
├── Details: path, method, IP, user_agent
└── Level: WARNING


Class: AllowAny
──────────────
Location: authentication/permissions.py (lines 43-52)

Purpose: Allow any access (including anonymous)

Usage:
    class PublicAPIViewSet(viewsets.ReadOnlyModelViewSet):
        permission_classes = [AllowAny]

Note: Alias to DRF's AllowAny for consistency
```

### 3.5 BaseViewSet (authentication/base_viewset.py)

**Purpose**: Multi-tenancy base viewsets with automatic company filtering

```
┌─────────────────────────────────────────────────────────────┐
│                    BaseViewSet                              │
│         Multi-Tenancy & Company-Based Filtering             │
└─────────────────────────────────────────────────────────────┘

Class: BaseViewSet(viewsets.ModelViewSet)
────────────────────────────────────────

Features:
├── Automatic company filtering for HRM users
├── Automatic company assignment on create
├── Comprehensive logging for CRUD operations
└── Clean error handling

Configuration:
└── company_field = 'company'  (override if different)

Usage:
    from authentication.base_viewset import BaseViewSet
    from authentication.permissions import IsAuthenticated

    class OrderViewSet(BaseViewSet):
        queryset = Order.objects.all()
        serializer_class = OrderSerializer
        permission_classes = [IsAuthenticated]

        # Optional: if company field has different name
        company_field = 'organization'  # default is 'company'

Method: get_queryset()
─────────────────────

Flow:
1. Get base queryset
   ↓
2. Check authentication
   ├── Not authenticated → return queryset.none()
   └── Authenticated → Continue
   ↓
3. Check user type
   ├── Superuser → return full queryset (all data)
   │
   ├── HRM User → Filter by company
   │   ├── Get company: UserHandler.get_HRM_user_company(user)[0]
   │   ├── No company → return queryset.none()
   │   ├── Filter: queryset.filter(company=user_company)
   │   └── Return filtered queryset
   │
   └── Django Auth User → return full queryset (all data)

Data Visibility Matrix:
┌──────────────────┬──────────────────┬─────────────────┐
│ User Type        │ Condition        │ Data Access     │
├──────────────────┼──────────────────┼─────────────────┤
│ Anonymous        │ -                │ None            │
│ HRM User         │ Has company      │ Company only    │
│ HRM User         │ No company       │ None            │
│ Django User      │ Regular          │ All data        │
│ Superuser        │ Any type         │ All data        │
└──────────────────┴──────────────────┴─────────────────┘

Method: perform_create(serializer)
──────────────────────────────────

Flow:
1. Check user type
   ↓
2. HRM User → Auto-assign company
   ├── Get company: UserHandler.get_HRM_user_company(user)[0]
   ├── No company → Raise ValueError
   ├── save_kwargs[company_field] = company
   └── Save with company
   ↓
3. Django User → Save without modification
   ↓
4. Log creation event

Method: perform_update(serializer)
──────────────────────────────────
├── Save updates
└── Log update event

Method: perform_destroy(instance)
─────────────────────────────────
├── Log deletion event
└── Delete instance


Class: ReadOnlyBaseViewSet(viewsets.ReadOnlyModelViewSet)
──────────────────────────────────────────────────────────

Same filtering logic as BaseViewSet but read-only:
├── list() - Allowed
├── retrieve() - Allowed
├── create() - Not allowed
├── update() - Not allowed
└── destroy() - Not allowed

Usage:
    class ReportViewSet(ReadOnlyBaseViewSet):
        queryset = Report.objects.all()
        serializer_class = ReportSerializer
        permission_classes = [IsAuthenticated]
```

### 3.6 UserHandler (authentication/user_handler.py)

**Purpose**: Utility class for handling both user types

```
┌─────────────────────────────────────────────────────────────┐
│                    UserHandler                              │
│           Unified User Type Management                      │
└─────────────────────────────────────────────────────────────┘

Constants:
├── DJANGO_AUTH = 'DJANGO_AUTH'
└── HRM_USER = 'HRM_USER'

Usage Pattern:
    from authentication.user_handler import UserHandler

    handler = UserHandler(request)
    user = handler.get_user_from_request()
    user_type = UserHandler.get_user_type(user)
    company = UserHandler.get_HRM_user_company(user)[0]

Methods:
───────

1. get_user_from_request(self)
   ├── Returns: User instance or None
   ├── Handles: ERPUser, ERPUserModel, AnonymousUser
   ├── Checks: is_authenticated (both property and method)
   └── Use case: Get current authenticated user

2. get_user_type(user) [@staticmethod]
   ├── Returns: 'HRM_USER' or 'DJANGO_AUTH' or None
   ├── Detection logic:
   │   ├── Has employee_full_name + employee_status → HRM_USER
   │   ├── Has employee_id but not employee_full_name → HRM_USER (ERPUser)
   │   ├── Has username + is_staff → DJANGO_AUTH
   │   └── Check model name as fallback
   └── Use case: Determine which auth system user came from

3. get_user_display_name(user) [@staticmethod]
   ├── Returns: Human-readable name
   ├── HRM User: "Full Name (EMP001)" or "username (EMP001)"
   ├── Django User: "username (email@example.com)" or "username"
   └── Use case: Display in UI, logs, audit trails

4. get_user_content_type(user) [@staticmethod]
   ├── Returns: ContentType instance
   ├── Special handling: ERPUser → EmployeeModelSnapshot ContentType
   ├── Use case: Generic foreign keys, polymorphic relations
   └── Note: ERPUser is not a model, so returns snapshot model type

5. get_user_id(user) [@staticmethod]
   ├── Returns: String user ID
   ├── ERPUser: Returns employee_id
   ├── Database models: Returns pk
   └── Use case: Audit logging, tracking

6. prepare_user_data(user) [@staticmethod]
   ├── Returns: Dict with all user metadata
   ├── Keys: user_type, user_content_type, user_id, user_display_name
   └── Use case: Comprehensive user info for logging

7. is_HRM_USER(user) [@staticmethod]
   ├── Returns: Boolean
   └── Use case: Quick type check

8. get_HRM_user_company(user)[0] [@staticmethod]
   ├── Returns: CompanyModelSnapShot instance or None
   ├── Looks up: company_reference_id from HRM
   ├── Filter: reference_source='hrm'
   └── Use case: Multi-tenancy filtering

9. is_django_auth_user(user) [@staticmethod]
   ├── Returns: Boolean
   └── Use case: Quick type check

Type Detection Logic:
────────────────────

HRM User Detection:
├── Has employee_full_name AND employee_status
│   └── EmployeeModelSnapshot (from database)
├── Has employee_id but NOT employee_full_name
│   └── ERPUser (from JWT, in-memory)
└── Model name is 'EmployeeModelSnapshot' or 'ERPUser'

Django User Detection:
├── Has username AND is_staff
└── Model name is 'ERPUserModel'

Integration with Multi-Tenancy:
───────────────────────────────

HRM users are automatically scoped to their company:
1. UserHandler.get_HRM_user_company(user)[0]
2. Returns CompanyModelSnapShot from snapshot app
3. BaseViewSet filters all queries by this company
4. Company assigned automatically on create operations
```

---

## 4. Authentication Workflows

### 4.1 Complete HRM JWT Authentication Flow

```
┌─────────────────────────────────────────────────────────────────────────┐
│                   HRM JWT AUTHENTICATION - COMPLETE FLOW                │
└─────────────────────────────────────────────────────────────────────────┘

PHASE 1: Initial Authentication (External - HRM System)
────────────────────────────────────────────────────────
┌──────────┐
│  Client  │
└────┬─────┘
     │ 1. Login request
     │ POST /auth/login
     │ Body: {username, password}
     ↓
┌──────────────┐
│  HRM System  │
└────┬─────────┘
     │ 2. Validate credentials
     │ 3. Generate JWT token
     │ 4. Include user data in token
     ↓
┌──────────┐
│  Client  │ ← JWT Token: "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
└──────────┘
     │ Store token (localStorage, secure cookie, etc.)


PHASE 2: ERP Request with JWT Token
───────────────────────────────────
┌──────────┐
│  Client  │
└────┬─────┘
     │ 5. API Request to ERP
     │ GET /api/orders/
     │ Header: Authorization: Bearer <JWT_TOKEN>
     ↓
┌─────────────────────────────────────────────────────────────┐
│                    ERP Django Application                   │
│                                                             │
│  ┌────────────────────────────────────────────────────┐     │
│  │  HRMAuthenticationMiddleware.process_request()     │     │
│  └────────────────────────────────────────────────────┘     │
│       │                                                     |
│       │ 6. Check if path should skip auth                   │
│       ├─ If /admin/, /health/, /static/ → Skip              │
│       │                                                     │
│       │ 7. Extract token from Authorization header          │
│       ├─ Check format: "Bearer <token>"                     │
│       ├─ Extract: token = header[7:].strip()                │
│       │                                                     │
│       │ 8. Validate token                                   │
│       ↓                                                     │
│  ┌────────────────────────────────────────────────────┐     │
│  │       HRMAuthClient.validate_token(token)          │     │
│  └────────────────────────────────────────────────────┘     │
│       │                                                     │
│       │ 9. Generate cache key                               │
│       ├─ SHA256(token) → "erp_auth:{hash}"                  │
│       │                                                     │
│       │ 10. Check Redis/Django cache                        │
│       ├─ Cache HIT → Return cached user_data (< 1ms) ─────┐ │
│       │                                                   │ │
│       │ 11. Cache MISS → Validate with HRM                │ │
│       ↓                                                   | |
│  ┌────────────────────────────────────────────────────┐   │ │
│  │     Prepare HMAC-signed request to HRM             │   │ │
│  │     1. timestamp = time.time()                     │   │ │
│  │     2. body = json.dumps({"token": token})         │   │ │
│  │     3. message = "SERVICE_NAME:timestamp:body"     │   │ │
│  │     4. signature = HMAC-SHA256(secret, message)    │   │ │
│  │     5. Headers:                                    │   │ │
│  │        - X-Service-Name: ERP_SERVICE               │   │ │
│  │        - X-Service-Signature: {signature}          │   │ │
│  │        - X-Timestamp: {timestamp}                  │   │ │
│  └────────────────────────────────────────────────────┘   │ │
│       │                                                   │ │
│       │ 12. POST to HRM_AUTH_URL                          │ │
│       ↓                                                   │ │
└───────┼───────────────────────────────────────────────────│─┘
        │                                                   │
        ↓                                                   │
┌────────────────────────────────────────────────┐          │
│          HRM Backend Validation Service        │          │
└────────────────────────────────────────────────┘          │
        │                                                   │
        │ 13. Verify HMAC signature                         │
        │ 14. Check timestamp (prevent replay)              │
        │ 15. Decode & validate JWT token                   │
        │ 16. Check token expiration                        │
        │ 17. Load user from database                       │
        │ 18. Check user is active, not blocked             │
        │ 19. Load permissions & groups                     │
        │ 20. Build response                                │
        ↓                                                   │
┌────────────────────────────────────────────────┐          │
│  Response: {                                   │          │
│    "valid": true,                              │          │
│    "user_id": 123,                             │          │
│    "username": "john.doe",                     │          │
│    "email": "john@company.com",                │          │
│    "employee_id": "EMP001",                    │          │
│    "company_reference_id": "COMP001",          │          │
│    "is_admin": false,                          │          │
│    "is_blocked": false,                        │          │
│    "is_verified": true,                        │          │
│    "is_active": true,                          │          │
│    "is_staff": false,                          │          │
│    "is_superuser": false,                      │          │
│    "permissions": ["view_orders"],             │          │
│    "groups": ["sales_team"]                    │          │
│  }                                             │          │
└────────────────────────────────────────────────┘          │
        │                                                   │
        ↓                                                   │
┌───────────────────────────────────────────────────────────│──-┐
│                    ERP Django Application                 |   │
│                                                           |   │
│       21. Receive response from HRM                       |   │
│       22. Cache result for AUTH_CACHE_TTL (300s)          |   │
│       ├───────────────────────────────────────────────────┤   |
│       23. Create ERPUser instance                             │
│       │    user = ERPUser(user_data)                          │
│       │                                                       │
│       24. Attach to request                                   │
│       │    request.user = user                                │
│       │    request.auth_method = 'hrm_jwt'                    |
│       │                                                       │
│       25. Log authentication success                          │
│       │    Event: 'auth_success'                              │
│       │    Data: username, user_id, employee_id, IP, etc.     │
│       │                                                       | 
│       26. Continue to view                                    │
│       ↓                                                       │
│  ┌────────────────────────────────────────────────────┐       │
│  │              View Execution (e.g., OrderViewSet)   │       │
│  └────────────────────────────────────────────────────┘       │
│       │                                                       │
│       │ 27. Permission checks                                 │
│       │     - IsAuthenticated: request.user.is_authenticated  │
│       │     - has_perm(): Check user.permissions list         │
│       │                                                       │
│       │ 28. Multi-tenancy filtering (BaseViewSet)             │
│       │     - get_queryset()                                  │
│       │     - UserHandler.get_HRM_user_company(user)[0]       │
│       │     - Filter: Order.objects.filter(company=company)   │
│       │                                                       │
│       │ 29. Execute view logic                                │
│       │ 30. Return response                                   │
│       ↓                                                       │
└───────┼──────────────────────────────────────────────────────-┘
        │
        ↓
┌──────────┐
│  Client  │ ← JSON Response: {orders: [...]}
└──────────┘


SUBSEQUENT REQUESTS (Cached)
────────────────────────────
┌──────────┐
│  Client  │ → Same JWT token
└────┬─────┘
     ↓
┌─────────────────────────────────┐
│  HRMAuthenticationMiddleware    │
└────┬────────────────────────────┘
     │ Extract token
     ↓
┌─────────────────────────────────┐
│  HRMAuthClient.validate_token() │
└────┬────────────────────────────┘
     │ Check cache
     ↓
┌─────────────────────────────────┐
│  CACHE HIT (< 1ms)              │
│  Return cached user_data        │
└────┬────────────────────────────┘
     │ No HRM service call!
     ↓
┌─────────────────────────────────┐
│  Create ERPUser & continue      │
└─────────────────────────────────┘

Performance:
├── First request (cache miss): 50-200ms
├── Cached requests: < 1ms
└── Cache expiration: 300s (configurable)
```

### 4.2 Django Session Authentication Flow

```
┌─────────────────────────────────────────────────────────────────────────┐
│              DJANGO SESSION AUTHENTICATION - COMPLETE FLOW              │
└─────────────────────────────────────────────────────────────────────────┘

PHASE 1: Initial Login
──────────────────────
┌──────────┐
│  Admin   │
└────┬─────┘
     │ 1. Navigate to /admin/
     ↓
┌─────────────────────────────────────────────────────────────┐
│               Django Admin Login Page                       │
└────┬────────────────────────────────────────────────────────┘
     │ 2. Enter credentials
     │    Username: admin_user
     │    Password: ********
     │
     │ 3. POST /admin/login/
     ↓
┌─────────────────────────────────────────────────────────────┐
│          Django Authentication Backend                      │
│                                                             │
│  4. Authenticate against ERPUserModel                       │
│     - Query: ERPUserModel.objects.get(username='admin_user')│
│     - Check password: user.check_password(password)         │
│     - Verify is_staff=True (required for admin)             │
│     - Verify is_active=True                                 │
│                                                             │
│  5. Create session                                          │
│     - Generate session key                                  │
│     - Store in django_session table                         │
│     - Set session cookie                                    │
└────┬────────────────────────────────────────────────────────┘
     │ 6. Redirect to /admin/ (logged in)
     ↓
┌──────────┐
│  Admin   │ ← Session Cookie: sessionid=abc123...
└──────────┘


PHASE 2: Authenticated Request
───────────────────────────────
┌──────────┐
│  Admin   │
└────┬─────┘
     │ 7. API Request
     │ GET /api/orders/
     │ Cookie: sessionid=abc123...
     ↓
┌─────────────────────────────────────────────────────────────┐
│                    Django Middleware Stack                  │
│                                                             │
│  ┌────────────────────────────────────────────────────┐     │
│  │  1. SessionMiddleware                              │     │
│  │     - Load session from cookie                     │     │
│  │     - Get user_id from session                     │     │
│  └────────────────────────────────────────────────────┘     │
│                           ↓                                 │
│  ┌────────────────────────────────────────────────────┐     │
│  │  2. AuthenticationMiddleware                       │     │
│  │     - Load ERPUserModel from database              │     │
│  │     - Query: ERPUserModel.objects.get(pk=user_id)  │     │
│  │     - Set: request.user = user_instance            │     │
│  └────────────────────────────────────────────────────┘     │
│                           ↓                                 │
│  ┌────────────────────────────────────────────────────┐     │
│  │  3. HRMAuthenticationMiddleware                    │     │
│  │     - Check: request.user.is_authenticated         │     │
│  │     - Already authenticated → Skip JWT validation  │     │
│  │     - Return None (continue)                       │     │
│  └────────────────────────────────────────────────────┘     │
│                           ↓                                 │
│  ┌────────────────────────────────────────────────────┐     │
│  │  4. View Execution                                 │     │
│  │     - request.user = ERPUserModel instance         │     │
│  │     - Type: Database-backed Django user            │     │
│  └────────────────────────────────────────────────────┘     │
└─────────────────────────────────────────────────────────────┘

User Object (ERPUserModel):
├── Loaded from database
├── Persistent across requests (same instance)
├── Has all Django user methods
└── Can have groups & permissions via ManyToMany


PHASE 3: Multi-Tenancy Behavior
────────────────────────────────

Django auth users are NOT restricted by company:

┌─────────────────────────────────────────────────┐
│  BaseViewSet.get_queryset()                     │
└────┬────────────────────────────────────────────┘
     │ Check user type
     ↓
┌─────────────────────────────────────────────────┐
│  UserHandler.get_user_type(user)                │
│  Returns: 'DJANGO_AUTH'                         │
└────┬────────────────────────────────────────────┘
     │ Not HRM user
     ↓
┌─────────────────────────────────────────────────┐
│  Return FULL queryset (no company filtering)    │
│  Order.objects.all()  ← ALL companies visible   │
└─────────────────────────────────────────────────┘

Django auth users (staff/developers) can see ALL data across ALL companies.
This is intentional for administrative purposes.
```

### 4.3 Permission Check Workflow

```
┌─────────────────────────────────────────────────────────────────────────┐
│                    PERMISSION CHECK WORKFLOW                            │
└─────────────────────────────────────────────────────────────────────────┘

SCENARIO 1: Function-Based View with Decorator
──────────────────────────────────────────────

Code:
    @require_permission('view_financial_reports')
    def financial_reports(request):
        return JsonResponse({'reports': get_reports()})

Request: GET /api/financial-reports/
User: ERPUser (HRM authenticated)

Flow:
┌──────────────────────────────────────────────────────────┐
│  @require_permission('view_financial_reports')           │
└────┬─────────────────────────────────────────────────────┘
     │ Decorator wrapper executes
     ↓
┌──────────────────────────────────────────────────────────┐
│  STEP 1: Authentication Check                            │
│  ├─ Check: request.user.is_authenticated                 │
│  ├─ Result: True (middleware already authenticated)      │
│  └─ Continue                                             │
└────┬─────────────────────────────────────────────────────┘
     ↓
┌──────────────────────────────────────────────────────────┐
│  STEP 2: Permission Check                                │
│  ├─ Check: request.user.has_perm('view_financial_reports │
│  │   ↓                                                   │
│  │  ┌────────────────────────────────────────────┐       │
│  │  │  ERPUser.has_perm() method                 │       │
│  │  │  1. If is_superuser → return True          │       │
│  │  │  2. Check: 'view_financial_reports' in     │       │
│  │  │            self.permissions list           │       │
│  │  │  3. Return True/False                      │       │
│  │  └────────────────────────────────────────────┘       │
│  │                                                       │
│  ├─ User permissions: ['view_orders', 'create_orders']   │
│  ├─ Required: 'view_financial_reports'                   │
│  ├─ Match: NO                                            │
│  └─ Result: DENIED                                       │
└────┬─────────────────────────────────────────────────────┘
     ↓
┌──────────────────────────────────────────────────────────┐
│  STEP 3: Log Denial                                      │
│  ├─ Event: 'access_denied_permission'                    │
│  ├─ Level: WARNING                                       │
│  └─ Data: username, user_id, required_permission, etc.   │
└────┬─────────────────────────────────────────────────────┘
     ↓
┌─────────────────────────────────────────────────────────────┐
│  STEP 4: Return Error Response                              │
│  ├─ Status: 403 Forbidden                                   │
│  └─ Body: {                                                 │
│       "error": "Permission required: view_financial_reports"|
│       "code": "PERMISSION_DENIED"                           │
│     }                                                       │
└─────────────────────────────────────────────────────────────┘


SCENARIO 2: DRF ViewSet with Permission Class
──────────────────────────────────────────────

Code:
    class OrderViewSet(BaseViewSet):
        permission_classes = [IsAuthenticated]
        queryset = Order.objects.all()
        serializer_class = OrderSerializer

Request: GET /api/orders/
User: ERPUser (HRM authenticated, company_reference_id='COMP001')

Flow:
┌──────────────────────────────────────────────────────────┐
│  DRF View Dispatch                                       │
└────┬─────────────────────────────────────────────────────┘
     ↓
┌──────────────────────────────────────────────────────────┐
│  STEP 1: Permission Check (IsAuthenticated)              │
│  ├─ has_permission(request, view)                        │
│  ├─ Check: request.user.is_authenticated                 │
│  ├─ Result: True                                         │
│  └─ Continue                                             │
└────┬─────────────────────────────────────────────────────┘
     ↓
┌──────────────────────────────────────────────────────────┐
│  STEP 2: Get Queryset (BaseViewSet.get_queryset)         │
│  ├─ Base: Order.objects.all()                            │
│  ├─ Check: User type                                     │
│  │   ↓                                                   │
│  │  ┌────────────────────────────────────────────┐       │
│  │  │  UserHandler.is_HRM_USER(user)             │       │
│  │  │  Returns: True                             │       │
│  │  └────────────────────────────────────────────┘       │
│  │   ↓                                                   │
│  │  ┌────────────────────────────────────────────┐       │
│  │  │  UserHandler.get_HRM_user_company(user)[0] |       │       
│  │  │  1. Get: user.company_reference_id         │       │
│  │  │     = 'COMP001'                            │       │
│  │  │  2. Query: CompanyModelSnapShot.objects    │       │
│  │  │     .get(reference_id='COMP001',           │       │
│  │  │          reference_source='hrm')           │       │
│  │  │  3. Return: Company instance               │       │
│  │  └────────────────────────────────────────────┘       │
│  │                                                       │
│  ├─ Filter: queryset.filter(company=user_company)        │
│  └─ Result: Only orders for COMP001                      │
└────┬─────────────────────────────────────────────────────┘
     ↓
┌──────────────────────────────────────────────────────────┐
│  STEP 3: Execute View Logic                              │
│  ├─ list() method executes                               │
│  ├─ Serializes filtered queryset                         │
│  └─ Returns JSON response                                │
└────┬─────────────────────────────────────────────────────┘
     ↓
┌──────────────────────────────────────────────────────────┐
│  Response: 200 OK                                        │
│  Body: {                                                 │
│    "results": [                                          │
│      {                                                   │
│        "id": 1,                                          │
│        "company": "COMP001",  ← Only their company       │
│        "order_number": "ORD-001",                        │
│        ...                                               │
│      }                                                   │
│    ]                                                     │
│  }                                                       │
└──────────────────────────────────────────────────────────┘


SCENARIO 3: Superuser Permission Check
──────────────────────────────────────

User: ERPUser with is_superuser=True

Flow:
┌──────────────────────────────────────────────────────────┐
│  @require_permission('any_permission_name')              │
└────┬─────────────────────────────────────────────────────┘
     ↓
┌──────────────────────────────────────────────────────────┐
│  request.user.has_perm('any_permission_name')            │
│  ├─ Check: self.is_superuser                             │
│  ├─ Result: True                                         │
│  └─ Return: True (skip permission check)                 │
└────┬─────────────────────────────────────────────────────┘
     ↓
┌──────────────────────────────────────────────────────────┐
│  View executes (no permission denial)                    │
└──────────────────────────────────────────────────────────┘

Superusers automatically pass ALL permission checks.
This matches Django's standard behavior.
```

---

## 5. Permission System

### 5.1 Permission Architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         PERMISSION SYSTEM                                │
└─────────────────────────────────────────────────────────────────────────┘

Permission Flow for HRM Users:
───────────────────────────────

HRM System (External)
  ├── User has permissions assigned
  ├── User belongs to groups
  └── JWT token validation returns permissions & groups
       ↓
ERP System
  ├── ERPUser instance created with:
  │   ├── permissions: ['view_orders', 'create_orders', 'delete_orders']
  │   └── groups: ['sales_team', 'managers']
  │
  └── Permission checks use these lists:
      ├── has_perm('view_orders') → Check in permissions list
      ├── in_group('sales_team') → Check in groups list
      └── is_superuser → Bypass all checks

Permission Flow for Django Users:
──────────────────────────────────

Django Database
  ├── ERPUserModel has ManyToMany to:
  │   ├── auth.Permission (via user_permissions)
  │   └── auth.Group (via groups)
  │
  └── Permission checks use Django ORM:
      ├── has_perm('view_orders') → Query permissions
      ├── in_group('sales_team') → Query groups
      └── is_superuser → Bypass all checks


Permission Storage Comparison:
───────────────────────────────

┌─────────────────────┬──────────────────┬──────────────────┐
│ Aspect              │ HRM Users        │ Django Users     │
├─────────────────────┼──────────────────┼──────────────────┤
│ Storage             │ In-memory list   │ Database M2M     │
│ Source              │ HRM service      │ Django admin     │
│ Persistence         │ Request-scoped   │ Permanent        │
│ Modification        │ Via HRM system   │ Via Django admin │
│ Performance         │ Very fast (list) │ Fast (cached)    │
│ Sync                │ Real-time (JWT)  │ N/A              │
└─────────────────────┴──────────────────┴──────────────────┘
```

### 5.2 Permission Methods

```
┌─────────────────────────────────────────────────────────────────────────┐
│                      PERMISSION METHODS                                 │
└─────────────────────────────────────────────────────────────────────────┘

ERPUser Permission Methods (models.py lines 182-363):
─────────────────────────────────────────────────────

1. has_perm(permission)
   ├── Purpose: Check single permission
   ├── Args: permission (str) - e.g., 'view_orders'
   ├── Returns: bool
   └── Logic:
       if self.is_superuser:
           return True
       return permission in self.permissions

2. has_perms(permissions)
   ├── Purpose: Check multiple permissions (ALL required)
   ├── Args: permissions (list) - e.g., ['view_orders', 'create_orders']
   ├── Returns: bool
   └── Logic:
       if self.is_superuser:
           return True
       return all(perm in self.permissions for perm in permissions)

3. has_module_perms(app_label)
   ├── Purpose: Check if user has ANY permission for Django app
   ├── Args: app_label (str) - e.g., 'orders', 'customers'
   ├── Returns: bool
   └── Logic:
       if self.is_superuser:
           return True
       permission_prefix = f'{app_label}.'
       return any(perm.startswith(permission_prefix) for perm in self.permissions)

4. in_group(group_name)
   ├── Purpose: Check group membership
   ├── Args: group_name (str) - e.g., 'managers'
   ├── Returns: bool
   └── Logic:
       return group_name in self.groups

5. get_user_permissions()
   ├── Purpose: Get all user permissions
   ├── Returns: list
   └── Logic:
       return self.permissions

6. get_all_permissions()
   ├── Purpose: Get all permissions (as set)
   ├── Returns: set
   └── Logic:
       return set(self.permissions)


Permission Format Examples:
──────────────────────────

Simple format (custom):
├── 'view_orders'
├── 'create_orders'
├── 'delete_invoices'
└── 'export_reports'

Django format (with app label):
├── 'orders.view_order'
├── 'orders.add_order'
├── 'customers.change_customer'
└── 'inventory.delete_product'


Superuser Behavior:
──────────────────

ALL permission check methods return True for superusers:

if user.is_superuser:
    user.has_perm('any_permission') → True
    user.has_perms(['perm1', 'perm2', 'perm3']) → True
    user.has_module_perms('any_app') → True

This matches Django's standard superuser behavior.
```

### 5.3 Decorator-Based Access Control

```
┌─────────────────────────────────────────────────────────────────────────┐
│                  DECORATOR-BASED ACCESS CONTROL                         │
└─────────────────────────────────────────────────────────────────────────┘

Usage Patterns:
──────────────

Pattern 1: Single Decorator
    @require_auth
    def my_view(request):
        return JsonResponse({'data': 'protected'})

Pattern 2: Multiple Decorators (Nested)
    @require_staff
    @require_permission('view_reports')
    def staff_reports(request):
        # Must be staff AND have view_reports permission
        return JsonResponse({'reports': []})

Pattern 3: Multiple Decorators (Stacked)
    @require_group('managers')
    @require_permission('approve_requests')
    def approve_request(request):
        # Must be in managers group AND have approve_requests permission
        return JsonResponse({'status': 'approved'})


Decorator Combinations:
───────────────────────

Common Combinations:

1. Staff + Permission
   @require_staff
   @require_permission('manage_users')
   def user_management(request):
       pass

2. Group + Permission
   @require_group('accounting')
   @require_permission('view_financial_data')
   def financial_reports(request):
       pass

3. Admin Only
   @require_admin
   def admin_dashboard(request):
       pass

4. Superuser Only
   @require_superuser
   def system_config(request):
       pass


Execution Order:
───────────────

When decorators are stacked, they execute from bottom to top:

@decorator_1      ← Executes THIRD
@decorator_2      ← Executes SECOND
@decorator_3      ← Executes FIRST
def view(request):
    pass

Example:
@require_staff           ← Check 2: Staff status
@require_permission('x') ← Check 1: Auth + Permission
def view(request):
    pass

The innermost decorator (@require_permission) runs first and checks auth.
Then @require_staff checks staff status.


Error Handling:
──────────────

Decorators return JSON error responses:

Status 401 (Unauthorized):
{
  "error": "Authentication required",
  "code": "AUTHENTICATION_REQUIRED"
}

Status 403 (Forbidden):
{
  "error": "Permission required: view_reports",
  "code": "PERMISSION_DENIED"
}

{
  "error": "Staff access required",
  "code": "STAFF_REQUIRED"
}

{
  "error": "Superuser access required",
  "code": "SUPERUSER_REQUIRED"
}

{
  "error": "Group membership required: managers",
  "code": "GROUP_REQUIRED"
}

{
  "error": "Administrator access required",
  "code": "ADMIN_REQUIRED"
}
```

---

## 6. Multi-Tenancy & Data Isolation

### 6.1 Company-Based Data Isolation

```
┌─────────────────────────────────────────────────────────────────────────┐
│              MULTI-TENANCY & DATA ISOLATION SYSTEM                      │
└─────────────────────────────────────────────────────────────────────────┘

Concept:
────────
HRM users can only access data belonging to their company.
Django users can access data across all companies (for admin purposes).

Company Resolution:
──────────────────

HRM User → company_reference_id → CompanyModelSnapShot
                                    ↓
                        Filter all queries by this company


Data Access Matrix:
──────────────────

┌────────────────┬─────────────────┬──────────────────┬─────────────┐
│ User Type      │ Company         │ Data Access      │ Filter      │
├────────────────┼─────────────────┼──────────────────┼─────────────┤
│ Anonymous      │ N/A             │ None             │ .none()     │
│ HRM User       │ Has company     │ Company only     │ .filter()   │
│ HRM User       │ No company      │ None             │ .none()     │
│ Django User    │ N/A             │ All companies    │ .all()      │
│ Superuser      │ N/A             │ All companies    │ .all()      │
└────────────────┴─────────────────┴──────────────────┴─────────────┘


BaseViewSet Implementation:
──────────────────────────

def get_queryset(self):
    queryset = super().get_queryset()
    user = self.request.user

    # 1. Check authentication
    if not user or not user.is_authenticated:
        return queryset.none()

    # 2. Superusers see everything
    if getattr(user, 'is_superuser', False):
        return queryset

    # 3. HRM users: filter by company
    if UserHandler.is_HRM_USER(user):
        company = UserHandler.get_HRM_user_company(user)[0]
        if not company:
            return queryset.none()

        filter_kwargs = {self.company_field: company}
        return queryset.filter(**filter_kwargs)

    # 4. Django users: see everything
    return queryset


Automatic Company Assignment:
────────────────────────────

When HRM users create objects, company is auto-assigned:

def perform_create(self, serializer):
    user = self.request.user
    save_kwargs = {}

    if UserHandler.is_HRM_USER(user):
        company = UserHandler.get_HRM_user_company(user)[0]
        if not company:
            raise ValueError("User has no associated company")

        save_kwargs[self.company_field] = company

    instance = serializer.save(**save_kwargs)
    return instance


Example Scenario:
────────────────

User: john.doe (HRM user, COMP001)
Request: GET /api/orders/

Before filtering:
Order.objects.all() → [
  Order(id=1, company=COMP001),
  Order(id=2, company=COMP002),
  Order(id=3, company=COMP001),
  Order(id=4, company=COMP002),
]

After filtering:
Order.objects.filter(company=COMP001) → [
  Order(id=1, company=COMP001),
  Order(id=3, company=COMP001),
]

User sees only orders from their company.


Custom Company Field:
────────────────────

If your model uses a different field name:

class OrderViewSet(BaseViewSet):
    queryset = Order.objects.all()
    serializer_class = OrderSerializer
    company_field = 'organization'  # Instead of 'company'

BaseViewSet will filter using the specified field.


Security Guarantees:
───────────────────

✅ HRM users CANNOT access other companies' data
✅ HRM users CANNOT create objects for other companies
✅ Filtering happens at queryset level (not view level)
✅ Works with all DRF features (pagination, filtering, etc.)
✅ Logging for all multi-tenancy operations
```

---

## 7. Security Analysis

### 7.1 Security Features

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         SECURITY FEATURES                               │
└─────────────────────────────────────────────────────────────────────────┘

1. Service-to-Service Authentication
────────────────────────────────────

Feature: HMAC-SHA256 Signed Requests
├── Implementation: HRMAuthClient._generate_signature()
├── Algorithm: HMAC-SHA256
├── Secret: SERVICE_AUTH_SECRET (shared between ERP and HRM)
├── Message Format: "SERVICE_NAME:timestamp:body"
└── Security:
    ├── ✅ Prevents request tampering
    ├── ✅ Proves request from authorized service
    ├── ✅ Timestamp prevents replay attacks
    └── ✅ Body hash ensures integrity

Threat Protection:
├── ❌ Unauthorized services cannot call HRM API
├── ❌ Cannot forge signatures without secret
├── ❌ Cannot replay old requests (timestamp check)
└── ❌ Cannot modify request body (signature mismatch)


2. Token Caching & Performance
───────────────────────────────

Feature: Redis/Django Cache for Token Validation
├── Cache Key: SHA256 hash of token
├── TTL: 300 seconds (configurable)
└── Security:
    ├── ✅ Token itself not stored in cache key (hashed)
    ├── ✅ Cache TTL prevents stale data
    ├── ✅ Reduces load on HRM service
    └── ⚠️  Cached validation means token revocation has delay

Considerations:
├── Revoked tokens remain valid until cache expires (max 5 min)
└── Mitigation: Set lower AUTH_CACHE_TTL for high-security apps


3. Comprehensive Audit Logging
───────────────────────────────

Feature: Detailed Logging for All Auth Events
├── Logger: 'erp.auth' (dedicated auth logger)
├── Events Logged:
│   ├── auth_success (INFO)
│   ├── auth_failed (WARNING)
│   ├── auth_no_token (INFO)
│   ├── auth_error (ERROR)
│   ├── access_denied_permission (WARNING)
│   ├── access_denied_staff (WARNING)
│   ├── access_denied_superuser (WARNING)
│   └── access_denied_group (WARNING)
│
└── Data Captured:
    ├── Username & user_id
    ├── Employee_id
    ├── IP address (X-Forwarded-For aware)
    ├── User agent
    ├── Request path & method
    ├── Timestamp
    ├── Required permission/group
    └── User's permissions list

Security Value:
├── ✅ Complete audit trail for compliance
├── ✅ Detect suspicious access patterns
├── ✅ Investigate security incidents
├── ✅ Monitor failed authentication attempts
└── ✅ Track permission denials


4. Multi-Tenancy Data Isolation
────────────────────────────────

Feature: Automatic Company-Based Filtering
├── Implementation: BaseViewSet.get_queryset()
├── HRM users: Filtered to company automatically
└── Security:
    ├── ✅ Users cannot access other companies' data
    ├── ✅ Filter at queryset level (not view level)
    ├── ✅ Works with all DRF features
    ├── ✅ No developer action required (automatic)
    └── ✅ Cannot bypass with query parameters

Threat Protection:
├── ❌ Cannot use ?company=other_id to access other data
├── ❌ Cannot modify company field in requests
└── ❌ Queryset already filtered before view logic


5. Request Timeout Management
──────────────────────────────

Feature: Configurable Timeouts for HRM Requests
├── Timeout: AUTH_REQUEST_TIMEOUT (default 10s)
├── Prevents: Hanging requests
└── Security:
    ├── ✅ Prevents DoS via slow HRM responses
    ├── ✅ Fails fast on network issues
    └── ✅ User notified of service unavailability

Error Handling:
├── Timeout → 503 Service Unavailable
├── Connection Error → 503 Service Unavailable
└── User set to AnonymousUser (graceful degradation)


6. SSL Certificate Verification
────────────────────────────────

Feature: Enforce SSL for HRM Communication
├── Implementation: requests.post(..., verify=True)
└── Security:
    ├── ✅ Prevents man-in-the-middle attacks
    ├── ✅ Ensures HRM service authenticity
    └── ✅ Protects JWT tokens in transit

Configuration:
├── verify=True (production - ALWAYS enabled)
└── ⚠️  Never use verify=False in production


7. IP Address Tracking
───────────────────────

Feature: Client IP Extraction & Logging
├── Priority: X-Forwarded-For → REMOTE_ADDR
├── Used for: All auth logs
└── Security:
    ├── ✅ Track geographic access patterns
    ├── ✅ Detect IP-based attacks
    ├── ✅ Correlation with other security events
    └── ⚠️  X-Forwarded-For can be spoofed (use with caution)

Consideration:
├── For security decisions: Validate X-Forwarded-For against trusted proxies
└── For logging: Acceptable to use as-is


8. Error Information Control
─────────────────────────────

Feature: Consistent Error Messages
├── Generic messages to users
├── Detailed logs for administrators
└── Security:
    ├── ✅ No sensitive data in error responses
    ├── ✅ No stack traces to users
    ├── ✅ No system details exposed
    └── ✅ Prevents information leakage

Example:
├── User sees: "Authentication required"
├── Log contains: Full error details, token preview, etc.
└── Prevents: Enumeration attacks, system fingerprinting


9. Token Extraction Security
─────────────────────────────

Feature: Header-Only Token Extraction
├── Source: Authorization header only
├── Format: "Bearer <token>"
└── Security:
    ├── ✅ Tokens not in URLs (prevents log leakage)
    ├── ✅ Tokens not in query params (prevents cache/proxy leakage)
    ├── ✅ Standard Bearer token format
    └── ✅ Tokens in request body (HTTPS protects)

Threat Protection:
├── ❌ Tokens not in browser history
├── ❌ Tokens not in server access logs (URL)
└── ❌ Tokens not cached by CDN/proxies


10. Path-Based Authentication Skipping
───────────────────────────────────────

Feature: SKIP_PATHS Configuration
├── Paths: /admin/, /health/, /static/, /media/, etc.
├── Purpose: Separate auth for admin, public access for static files
└── Security:
    ├── ✅ Django admin has separate auth (session-based)
    ├── ✅ Health checks don't require auth (monitoring)
    ├── ✅ Static files publicly accessible (performance)
    └── ⚠️  Ensure sensitive endpoints NOT in SKIP_PATHS

Review Regularly:
└── Ensure only appropriate paths are skipped
```

### 7.2 Security Risks & Mitigations

```
┌─────────────────────────────────────────────────────────────────────────┐
│                    SECURITY RISKS & MITIGATIONS                         │
└─────────────────────────────────────────────────────────────────────────┘

Risk 1: Token Revocation Delay
───────────────────────────────

Issue:
├── Cached token validations remain valid until cache expiry
├── Revoked/invalidated tokens work for up to AUTH_CACHE_TTL (5 min)
└── User's permission changes delayed

Severity: MEDIUM

Mitigation:
├── ✅ Reduce AUTH_CACHE_TTL for high-security applications
├── ✅ Implement cache invalidation on critical events
├── ✅ Use short JWT expiration times
└── ✅ Monitor for suspicious activity during cache window

Recommendation:
├── Standard apps: AUTH_CACHE_TTL = 300 (5 min)
├── High-security apps: AUTH_CACHE_TTL = 60 (1 min)
└── Real-time requirements: AUTH_CACHE_TTL = 0 (no cache)


Risk 2: X-Forwarded-For Spoofing
─────────────────────────────────

Issue:
├── X-Forwarded-For header can be spoofed by clients
├── Used for IP logging in auth events
└── Could lead to misleading audit logs

Severity: LOW (logging only, not used for auth decisions)

Mitigation:
├── ✅ Not used for security decisions (only logging)
├── ⚠️  If used for security: Validate against trusted proxy IPs
└── ✅ Log includes user_agent as additional identifier

Recommendation:
├── Current implementation: Acceptable (logging only)
└── For IP-based security: Implement trusted proxy validation


Risk 3: Service Secret Compromise
──────────────────────────────────

Issue:
├── SERVICE_AUTH_SECRET compromise allows service impersonation
├── Attacker could call HRM API as ERP service
└── Could validate arbitrary tokens

Severity: HIGH

Mitigation:
├── ✅ Use strong, randomly-generated secret (256-bit minimum)
├── ✅ Store in environment variables (not in code)
├── ✅ Rotate secrets periodically
├── ✅ Monitor HRM service for unusual validation patterns
└── ✅ Use different secrets per environment

Recommendation:
├── Generate: openssl rand -hex 32
├── Store: Environment variable or secrets manager
├── Rotate: Every 90 days
└── Monitor: HRM service logs for validation spikes


Risk 4: Anonymous User Downgrade
─────────────────────────────────

Issue:
├── Auth errors set user to AnonymousUser
├── Request continues (not blocked)
└── Views must check authentication

Severity: LOW (by design, but requires vigilance)

Mitigation:
├── ✅ Use decorators: @require_auth
├── ✅ Use DRF permissions: IsAuthenticated
├── ✅ Never rely on user existence alone
└── ✅ Always check: user.is_authenticated

Recommendation:
├── ALL protected views MUST use @require_auth or IsAuthenticated
├── Code review checklist: Verify all views have auth
└── Consider: Middleware that blocks unauthenticated requests (opt-in)


Risk 5: HRM Service Availability
─────────────────────────────────

Issue:
├── HRM service downtime blocks all authentication
├── Network issues prevent token validation
└── Users cannot access ERP system

Severity: MEDIUM (availability impact)

Mitigation:
├── ✅ Caching reduces HRM dependency (cache hits work)
├── ✅ Timeout prevents hanging requests (10s default)
├── ✅ Graceful error handling (503 Service Unavailable)
├── ⚠️  Consider: Fallback to local validation (complex)
└── ⚠️  Consider: Emergency bypass mode (high risk)

Recommendation:
├── Monitor: HRM service uptime and response times
├── Alert: On HRM service failures
├── SLA: Define acceptable HRM downtime
└── Business decision: Balance security vs. availability


Risk 6: Permission List Tampering
──────────────────────────────────

Issue:
├── ERPUser permissions from JWT token payload
├── If JWT signing is weak: Attacker could modify permissions
└── If HRM service compromised: Attacker could grant permissions

Severity: CRITICAL (depends on JWT security)

Mitigation:
├── ✅ HRM service MUST use strong JWT signing (RS256 or HS256)
├── ✅ HRM service MUST validate JWT signatures
├── ✅ ERP trusts HRM service completely (by design)
├── ✅ HMAC signature on ERP→HRM requests prevents MitM
└── ✅ SSL/TLS for all communication

Recommendation:
├── Verify: HRM JWT implementation is secure
├── Audit: HRM permission grant process
├── Monitor: Unusual permission changes
└── Review: HRM security posture regularly


Risk 7: Multi-Tenancy Bypass
─────────────────────────────

Issue:
├── Developer creates view without using BaseViewSet
├── Manual queryset construction might skip company filtering
└── Accidental cross-company data access

Severity: HIGH (data leak risk)

Mitigation:
├── ✅ Always use BaseViewSet for multi-tenant models
├── ✅ Code review: Check all custom querysets
├── ✅ Testing: Verify company isolation
├── ✅ Documentation: Clear guidelines for developers
└── ⚠️  Consider: Queryset manager that enforces filtering

Recommendation:
├── Policy: ALL models with company field MUST use BaseViewSet
├── Review: Every custom queryset construction
├── Test: Company isolation for all views
└── Monitor: Log queries for cross-company access patterns


Risk 8: Superuser Privilege Escalation
───────────────────────────────────────

Issue:
├── Superusers bypass all permission checks
├── HRM service assigns is_superuser flag
└── Compromise of HRM admin = full ERP access

Severity: CRITICAL

Mitigation:
├── ✅ Strictly limit superuser accounts
├── ✅ Audit all superuser actions
├── ✅ Monitor superuser access patterns
├── ✅ Two-factor authentication for superuser accounts (HRM side)
└── ✅ Regular review of superuser list

Recommendation:
├── Superusers: Maximum 2-3 accounts
├── Purpose: Emergency access only
├── Monitoring: Real-time alerts on superuser actions
└── Review: Quarterly audit of superuser activity
```

### 7.3 Security Scorecard

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        SECURITY SCORECARD                                │
└─────────────────────────────────────────────────────────────────────────┘

Category: Authentication
────────────────────────
✅ JWT token validation: STRONG
✅ Service-to-service auth (HMAC): STRONG
✅ SSL/TLS enforcement: STRONG
✅ Token extraction (header only): STRONG
⚠️  Token caching delay: ACCEPTABLE (configurable)
⚠️  HRM service dependency: ACCEPTABLE (cached)

Score: 9/10


Category: Authorization
───────────────────────
✅ Permission checking: STRONG
✅ Superuser privilege handling: STRONG
✅ Decorator-based access control: STRONG
✅ DRF permission integration: STRONG
✅ Multi-tenancy isolation: STRONG

Score: 10/10


Category: Audit & Monitoring
────────────────────────────
✅ Comprehensive logging: STRONG
✅ Event categorization: STRONG
✅ IP address tracking: GOOD
✅ User agent tracking: GOOD
⚠️  X-Forwarded-For spoofing: ACCEPTABLE (logging only)

Score: 9/10


Category: Data Isolation
────────────────────────
✅ Company-based filtering: STRONG
✅ Automatic enforcement: STRONG
✅ Queryset-level security: STRONG
⚠️  Manual queryset risk: ACCEPTABLE (requires developer discipline)

Score: 9/10


Category: Error Handling
────────────────────────
✅ Graceful degradation: STRONG
✅ Information hiding: STRONG
✅ Timeout management: STRONG
✅ Consistent error format: STRONG

Score: 10/10


Category: Secret Management
───────────────────────────
✅ SERVICE_AUTH_SECRET usage: STRONG
⚠️  Secret rotation: NOT IMPLEMENTED (manual)
⚠️  Environment-based config: DEPENDS ON DEPLOYMENT

Score: 7/10


OVERALL SECURITY SCORE: 9/10
────────────────────────────

Strengths:
├── ✅ Comprehensive authentication system
├── ✅ Strong multi-tenancy isolation
├── ✅ Excellent audit logging
├── ✅ Robust permission system
└── ✅ Defense-in-depth approach

Areas for Improvement:
├── ⚠️  Implement automatic secret rotation
├── ⚠️  Add cache invalidation on critical events
├── ⚠️  Consider backup auth during HRM downtime
└── ⚠️  Implement trusted proxy validation for IP logging


Recommendation: PRODUCTION READY
───────────────────────────────
This authentication system is secure and suitable for production use.
The identified risks are manageable with proper operational practices.
```

---

## 8. Integration Guide

### 8.1 Quick Start for Developers

```python
# ============================================
# SCENARIO 1: Function-Based View
# ============================================

from django.http import JsonResponse
from authentication.decorators import require_auth, require_permission

# Simple authentication
@require_auth
def my_protected_view(request):
    user = request.user
    return JsonResponse({
        'username': user.username,
        'employee_id': user.employee_id
    })

# With specific permission
@require_permission('view_financial_reports')
def financial_reports(request):
    # User automatically has 'view_financial_reports' permission
    return JsonResponse({'reports': get_reports()})

# Multiple requirements
@require_staff
@require_permission('manage_system')
def system_management(request):
    # User must be staff AND have 'manage_system' permission
    return JsonResponse({'status': 'ok'})


# ============================================
# SCENARIO 2: DRF ViewSet (Multi-Tenant)
# ============================================

from authentication.base_viewset import BaseViewSet
from authentication.permissions import IsAuthenticated
from rest_framework import serializers

class OrderSerializer(serializers.ModelSerializer):
    class Meta:
        model = Order
        fields = ['id', 'order_number', 'amount', 'company']

class OrderViewSet(BaseViewSet):
    """
    HRM users will only see orders from their company.
    Django users will see all orders.
    """
    queryset = Order.objects.all()
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated]

    # Optional: if your model uses different field name
    # company_field = 'organization'


# ============================================
# SCENARIO 3: Custom Business Logic
# ============================================

from authentication.user_handler import UserHandler

def process_order(request, order_id):
    user = request.user

    # Get user type
    user_type = UserHandler.get_user_type(user)

    if user_type == UserHandler.HRM_USER:
        # HRM user - get their company
        company = UserHandler.get_HRM_user_company(user)[0]

        # Verify order belongs to user's company
        order = Order.objects.get(id=order_id, company=company)

    elif user_type == UserHandler.DJANGO_AUTH:
        # Django user - can access any order
        order = Order.objects.get(id=order_id)

    # Process order...
    return JsonResponse({'status': 'processed'})


# ============================================
# SCENARIO 4: Checking Permissions in Code
# ============================================

def conditional_logic(request):
    user = request.user

    # Check single permission
    if user.has_perm('view_sensitive_data'):
        data = get_sensitive_data()
    else:
        data = get_public_data()

    # Check multiple permissions
    if user.has_perms(['create_order', 'approve_order']):
        # User can both create and approve
        pass

    # Check group membership
    if user.in_group('managers'):
        # Manager-specific logic
        pass

    # Check business admin
    if hasattr(user, 'is_admin') and user.is_admin:
        # Business admin logic
        pass

    return JsonResponse({'data': data})


# ============================================
# SCENARIO 5: Custom ViewSet Override
# ============================================

class CustomOrderViewSet(BaseViewSet):
    queryset = Order.objects.all()
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        # Start with base filtering (company-based)
        queryset = super().get_queryset()

        # Add custom filtering
        status = self.request.query_params.get('status')
        if status:
            queryset = queryset.filter(status=status)

        return queryset

    def perform_create(self, serializer):
        # Base class auto-assigns company for HRM users
        instance = super().perform_create(serializer)

        # Custom logic after creation
        send_notification(instance)

        return instance
```

### 8.2 Configuration Checklist

```python
# ============================================
# settings.py Configuration
# ============================================

# Required Settings
# -----------------

# HRM service endpoint for token validation
HRM_API_BASE_URL=os.environ.get('HRM_DEV_API_BASE_URL')
HRM_AUTH_URL = os.environ.get('HRM_DEV_AUTH_URL')

# Service identification for HRM
SERVICE_NAME = os.environ.get('SERVICE_NAME')

# Shared secret for HMAC signatures (KEEP SECURE!)
SERVICE_AUTH_SECRET = os.environ.get('SERVICE_AUTH_SECRET')

# Optional Settings (with defaults)
# ----------------------------------

# Request timeout for HRM service calls (seconds)
AUTH_REQUEST_TIMEOUT = int(os.environ.get('AUTH_REQUEST_TIMEOUT'))

# Cache TTL for token validation (seconds)
AUTH_CACHE_TTL = int(os.environ.get('AUTH_CACHE_TTL'))

# Middleware Configuration
# ------------------------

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

# Cache Configuration
# -------------------
CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/2",
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
            }
        }
    }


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
            'class': 'logging.handlers.RotatingFileHandler',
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
            'class': 'logging.handlers.RotatingFileHandler',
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
            'class': 'logging.handlers.RotatingFileHandler',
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
            'class': 'logging.handlers.RotatingFileHandler',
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

# Auth User Model
# ---------------

AUTH_USER_MODEL = 'authentication.ERPUserModel'
```

---

## Conclusion

This authentication system provides:

✅ **Dual Authentication**: Seamlessly supports HRM JWT and Django session auth
✅ **Multi-Tenancy**: Automatic company-based data isolation
✅ **Comprehensive Permissions**: Decorators, DRF permissions, and programmatic checks
✅ **Production-Ready Security**: HMAC signatures, caching, audit logging
✅ **Developer-Friendly**: Easy to use, well-documented, extensible

**Security Score**: 9/10 - Production ready with manageable operational considerations.

---

**Document Version**: 1.0
**Last Updated**: 2025-01-20
**Maintained By**: TCL ERP Development Team
