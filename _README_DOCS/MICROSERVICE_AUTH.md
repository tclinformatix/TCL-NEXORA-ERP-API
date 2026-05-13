# Microservice Authentication — ERP (Auth Consumer + Data Sync)

ERP delegates all user authentication to HRM.  It has no local user password
store.  Instead it maintains **read-only snapshot tables** of HRM entities
(companies, locations, employees) and authenticates every API request by
validating the bearer JWT against HRM's token-validation endpoint.

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Request Authentication Flow](#2-request-authentication-flow)
3. [ERPUser — The In-Memory User Object](#3-erpuser--the-in-memory-user-object)
4. [Data Synchronisation from HRM](#4-data-synchronisation-from-hrm)
5. [Outgoing Service Calls to HRM](#5-outgoing-service-calls-to-hrm)
6. [Incoming Webhook Calls from HRM](#6-incoming-webhook-calls-from-hrm)
7. [Security Model](#7-security-model)
8. [Configuration Reference](#8-configuration-reference)
9. [Key Files](#9-key-files)

---

## 1. Architecture Overview

```
                  ┌──────────────────────────────────────────────┐
                  │                    HRM                        │
                  │   Issues JWTs / Hosts validate-token API      │
                  │   Pushes webhooks on entity changes           │
                  └───────────────┬──────────────────────────────┘
                                  │
              ┌───────────────────┼───────────────────┐
              │                   │                   │
              │ 1. Token validation│  2. Pull sync     │ 3. Webhook push
              │    (per request)   │    (scheduled)    │    (real-time)
              ▼                   ▼                   ▼
┌─────────────────────────────────────────────────────────────┐
│                         ERP                                 │
│                                                             │
│  HRMAuthenticationMiddleware   SyncService        WebhookReceiverView │
│  ┌─────────────────────┐  ┌──────────────┐  ┌──────────────────────┐ │
│  │ HRMAuthClient       │  │ Companies    │  │ Validates HMAC sig   │ │
│  │ validates token +   │  │ Locations    │  │ from HRM             │ │
│  │ builds ERPUser      │  │ Employees    │  │ Updates snapshots    │ │
│  └─────────────────────┘  └──────────────┘  └──────────────────────┘ │
│                                                             │
│  Snapshot tables (read-only mirrors):                       │
│    CompanyModelSnapShot  LocationModelSnapshot              │
│    EmployeeModelSnapshot                                    │
└─────────────────────────────────────────────────────────────┘
```

---

## 2. Request Authentication Flow

Every authenticated API request goes through this chain:

```
Incoming request  (Authorization: Bearer <JWT>)
        │
        ▼
HRMAuthenticationMiddleware
  ├─ Path in SKIP_PATHS?  ──yes──▶  skip (pass through as anonymous)
  ├─ Already authenticated?  ──yes──▶  pass through
  ├─ Extract Bearer token from Authorization header
  │
  ▼
HRMAuthClient.validate_token(token)
  ├─ Redis cache hit?  ──yes──▶  return cached user data
  │
  └─ Cache miss:
       Build signed POST request to HRM:
         URL:  HRM_AUTH_URL
         Body: { "token": "<jwt>" }
         Headers:
           X-Service-Name:      erp_service
           X-Service-Signature: HMAC-SHA256(SERVICE_AUTH_SECRET,
                                  "erp_service:<ts>:<body>")
           X-Timestamp:         <unix_float>
       │
       ▼
     HRM validates signature, timestamp, JWT
       │
       ▼
     Returns: { valid, user_id, username, employee_id,
                company_reference_id, location_reference_id,
                permissions, groups, is_admin, ... }
       │
       ▼
     Cache result  key: erp_auth:<sha256(token)>
                   TTL: AUTH_CACHE_TTL seconds (default 300)
        │
        ▼
ERPUser(user_data)  ──────▶  request.user = ERPUser(...)
                              request.auth_method = 'hrm_jwt'
        │
        ▼
DRF HRMJWTAuthentication (redundant safety layer — same logic)
        │
        ▼
View executes  (request.user is an ERPUser instance)
```

---

## 3. ERPUser — The In-Memory User Object

`ERPUser` (defined in `authentication/models.py`) is **not a database model**.
It is constructed fresh from the HRM response on every un-cached request
and stored only in memory for the duration of the request.

```python
class ERPUser:
    # Identity
    id                   # UUID from HRM
    pk                   # alias for id
    username             # HRM login name
    email
    employee_id          # business employee ID (e.g. "EMP001")
    company_reference_id # for multi-tenant data scoping
    location_reference_id

    # Status
    is_admin, is_blocked, is_verified
    is_active, is_staff, is_superuser

    # Authorization (from HRM)
    permissions          # list of codenames
    groups               # list of group names

    # Django interface
    is_authenticated = True
    is_anonymous     = False
```

**Using in views:**

```python
def my_view(request):
    user = request.user          # ERPUser instance
    if user.has_perm('view_payroll'):
        ...
    if user.in_group('managers'):
        ...
    company_id = user.company_reference_id   # scope DB queries
```

---

## 4. Data Synchronisation from HRM

ERP keeps local snapshot tables so views can do fast JOIN queries without
hitting HRM on every read.

### 4.1 Pull Sync (scheduled / manual)

```
python manage.py sync_from_hrm --entity all
# or: --entity companies  --entity locations  --entity employees
```

Internally, `SyncService` (in `sync_consumer/services.py`):
1. Calls `HRMServiceClient.get(endpoint)` — a signed GET to HRM's sync provider API
2. Creates or updates snapshot rows
3. Records counts in `SyncAuditLog`

HRM sync-provider endpoints:
```
GET /api/sync_provider/companies/
GET /api/sync_provider/locations/
GET /api/sync_provider/employees/
GET /api/sync_provider/health/   ← no auth required
```

### 4.2 Push Sync via Webhooks (real-time)

HRM pushes change notifications to:
```
POST /api/sync_consumer/webhook/
```

Payload structure:
```json
{
  "entity_type": "employee",     // "company" | "location" | "employee"
  "action":      "updated",      // "created" | "updated" | "deleted"
  "data":        { ...full_entity_object... }
}
```

The endpoint validates the HMAC signature (using `SERVICE_SECRET_HRM_TO_ERP`)
before processing, then delegates to `WebhookService` which updates the relevant
snapshot table. Deleted entities are soft-deleted (marked inactive).

### 4.3 Snapshot Table Summary

| Model | HRM Source | Purpose |
|-------|-----------|---------|
| `CompanyModelSnapShot` | `/sync_provider/companies/` | Multi-tenant scoping |
| `LocationModelSnapshot` | `/sync_provider/locations/` | Location-level filtering |
| `EmployeeModelSnapshot` | `/sync_provider/employees/` | Employee lookups without calling HRM |

---

## 5. Outgoing Service Calls to HRM

`HRMServiceClient` (in `sync_consumer/utils.py`) wraps all outgoing HTTP calls
with HMAC signing:

```python
from sync_consumer.utils import HRMServiceClient

client = HRMServiceClient()
data   = client.get('sync_provider/employees/')   # signed GET
result = client.post('some/endpoint/', payload)   # signed POST
```

Under the hood it adds:
```
X-Service-Name:      erp_service
X-Service-Signature: HMAC-SHA256(SERVICE_SECRET_ERP_TO_HRM, "erp_service:<ts>:<body>")
X-Timestamp:         <unix_float>
```

> **Note:** `SERVICE_SECRET_ERP_TO_HRM` and `SERVICE_AUTH_SECRET` are separate
> secrets.  `SERVICE_AUTH_SECRET` is used for the validate-token call;
> `SERVICE_SECRET_ERP_TO_HRM` is used for sync/data calls.

---

## 6. Incoming Webhook Calls from HRM

HRM signs its webhook POST requests using `SERVICE_SECRET_HRM_TO_ERP`.
ERP's `ServiceAuthentication` class (in `sync_consumer/authentication.py`)
validates the signature before passing control to the view:

```
Incoming webhook from HRM
        │
        ▼
ServiceAuthentication.authenticate()
  ├─ Read X-Service-Name, X-Service-Signature, X-Timestamp
  ├─ Check X-Service-Name == 'hrm'  (in ALLOWED_SERVICES)
  ├─ Check |now - timestamp| < 300 s
  ├─ Reconstruct expected HMAC using SERVICE_SECRET_HRM_TO_ERP
  └─ hmac.compare_digest(expected, received)
        │
        ▼ (passes)
WebhookReceiverView → WebhookService → snapshot update
```

---

## 7. Security Model

| Threat | Mitigation |
|--------|-----------|
| Requests with no JWT | `HRMAuthenticationMiddleware` sets `AnonymousUser`; DRF `IsAuthenticated` rejects the request |
| Tampered / expired JWT | HRM's token validation rejects; ERP gets `valid: false` → `AuthenticationError(401)` |
| Rogue service calling ERP webhook | HMAC signature checked with `SERVICE_SECRET_HRM_TO_ERP`; wrong secret → 401 |
| Replay of old webhook | Timestamp window ±5 minutes |
| Cache poisoning | Cache key is `sha256(token)` — attacker cannot predict key without knowing the token |
| Stale cached credentials | TTL = 300 s; blocked/deactivated users stop working within 5 minutes |
| Timing attacks | All HMAC comparisons use `hmac.compare_digest()` |

---

## 8. Configuration Reference

### `.env` (ERP)

```ini
# Microservice identity
SERVICE_NAME        = 'erp_service'
SERVICE_AUTH_SECRET = '<shared_hmac_secret>'   # same as HRM's SERVICE_AUTH_SECRET

# Only HRM is allowed to call ERP as a service (webhooks)
ALLOWED_SERVICES    = '["hrm"]'

# Directional secrets for sync calls
SERVICE_SECRET_ERP_TO_HRM = '...'   # ERP signs requests it sends to HRM
SERVICE_SECRET_HRM_TO_ERP = '...'   # HRM signs webhooks it sends to ERP

# HRM endpoint
HRM_DEV_AUTH_URL    = 'http://127.0.0.1:8000/api/auth/service/validate-token/'
HRM_PROD_AUTH_URL   = 'https://hrm-api.tclinformatix.com/api/auth/service/validate-token/'
HRM_DEV_API_BASE_URL  = 'http://127.0.0.1:8000/api/'
HRM_PROD_API_BASE_URL = 'https://hrm-api.tclinformatix.com/api/'

# Cache
AUTH_CACHE_TTL      = '300'
AUTH_REQUEST_TIMEOUT = '85'
```

### `settings/base.py` (key middleware & DRF config)

```python
MIDDLEWARE = [
    ...
    'authentication.middleware.HRMAuthenticationMiddleware',
    'authentication.middleware.AuthenticationExceptionMiddleware',
]

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'authentication.drf_auth.HRMJWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',  # admin panel
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
}
```

---

## 9. Key Files

| File | Role |
|------|------|
| `authentication/client.py` | `HRMAuthClient` — signs and sends validate-token requests, manages Redis cache |
| `authentication/middleware.py` | `HRMAuthenticationMiddleware`, `AuthenticationExceptionMiddleware` |
| `authentication/drf_auth.py` | `HRMJWTAuthentication` DRF authentication backend |
| `authentication/models.py` | `ERPUser` (in-memory), `ERPUserModel` (Django admin users) |
| `authentication/user_handler.py` | `UserHandler` — detects whether user is HRM or local Django type |
| `sync_consumer/authentication.py` | `ServiceAuthentication` — validates incoming HRM webhook signatures |
| `sync_consumer/utils.py` | `HRMServiceClient` — makes signed GET/POST requests to HRM |
| `sync_consumer/services.py` | `SyncService` — pulls companies/locations/employees from HRM |
| `sync_consumer/webhook_service.py` | `WebhookService` — processes HRM push notifications |
| `sync_consumer/views.py` | `WebhookReceiverView` — the `/api/sync_consumer/webhook/` endpoint |
| `system_manager/management/commands/sync_from_hrm.py` | Manual sync management command |
