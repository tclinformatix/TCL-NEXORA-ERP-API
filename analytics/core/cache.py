"""
Analytics result cache.

The ERP twin of `TCL HRM API/dashboard/core/cache.py`, and the same trick:
invalidation without key enumeration, by embedding version counters in every
key.

Three versions are embedded:

  * the analytics version -- a manual global flush, for a deploy that changes
    how a metric is computed;
  * the PERMISSION version -- so revoking a role retires every cached widget as
    a side effect. Without it, a user stripped of a company keeps being served
    that company's numbers until the TTL expires;
  * a per-DOMAIN version -- bumped when the underlying data changes. Seven
    counters rather than a signal per model, so "I posted a voucher and the
    dashboard still shows the old balance for fifteen minutes" cannot happen,
    at a cost of one INCR per write.

Keys are scoped by COMPANY/COST CENTRE/window, not by user. Two accountants
with the same grant share an entry, so the cache is O(distinct scopes) rather
than O(users). That is only safe because a provider's `requires` is checked
against the caller BEFORE the cache is read -- the cache never decides who sees
what, only whether a number is recomputed.

## Three deliberate differences from HRM's

**No `department`.** ERP has no department dimension; it has a cost centre,
which is on every journal line and is what a finance reader slices by.

**`include_unposted` is in the key.** It changes every figure a provider
returns -- the same window with drafts included is a different answer, not a
different presentation -- and two callers who differ only in that flag sharing
an entry would show one of them the other's basis.

**The permission version comes over HTTP.** HRM owns the permission tables, so
ERP asks it. `HRMPermissionClient.get_permission_version()` is itself cached
for 30 seconds; when HRM is unreachable this degrades to a constant, which
means a revoked grant can survive until the entry's own TTL rather than being
retired instantly. That is the right trade: the alternative is failing every
dashboard read because the permission service blinked, and the per-request
`@require_hrm_permission` decorator is still the hard gate either way.
"""
import hashlib
import logging

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

CACHE_ENABLED = getattr(settings, 'ANALYTICS_CACHE_ENABLED', True)

_VERSION_KEY = 'erp:analytics:version'
_DOMAIN_KEY = 'erp:analytics:domain:{domain}'
_VERSION_TTL = None  # never expires

# The domains a provider can declare as its inputs. A provider lists what it
# reads, and any write to one of them invalidates it.
DOMAIN_LEDGER = 'ledger'                  # JournalEntry, JournalLine, Account
DOMAIN_PAYABLES = 'payables'              # VendorBill, PurchasePayableRecord
DOMAIN_CASH = 'cash'                      # BankAccount, Cheque, restricted cash
DOMAIN_BUDGET = 'budget'                  # BudgetVariance and friends
DOMAIN_APPROVAL = 'approval'              # ERPSignatoryApproval, Payment, Receipt
DOMAIN_RECONCILIATION = 'reconciliation'  # BankStatement, Reconciliation
DOMAIN_CONFIG = 'config'                  # TreasuryAccountingConfig, FiscalPeriod
DOMAIN_PROCUREMENT = 'procurement'        # PO, raise, RFQ, comparison, GRN, bill
DOMAIN_INVENTORY = 'inventory'            # stock documents, warehouses, items
DOMAIN_SALES = 'sales'                    # quotation, order, delivery, invoice, notes, settlements
DOMAIN_PRODUCTION = 'production'          # production orders, issues, logs, receipts, cost sheets, setup

DOMAINS = (
    DOMAIN_LEDGER, DOMAIN_PAYABLES, DOMAIN_CASH, DOMAIN_BUDGET,
    DOMAIN_APPROVAL, DOMAIN_RECONCILIATION, DOMAIN_CONFIG, DOMAIN_PROCUREMENT,
    DOMAIN_INVENTORY, DOMAIN_SALES, DOMAIN_PRODUCTION,
)

# Standard TTLs, referenced by providers so the volatility policy is stated in
# one place instead of as a magic number on a dozen classes.
TTL_LIVE = 60          # approval queues, action lists
TTL_TODAY = 120        # anything covering today -- alerts, cash position
TTL_SERIES = 600       # trends over a closed window
TTL_HISTORICAL = 900   # closed periods that cannot change


def _permission_version():
    """
    HRM's permission-cache version, or a constant when HRM cannot be reached.

    Never raises. See the module docstring for why degrading is correct here.
    """
    try:
        from permission_manager.client import HRMPermissionClient

        return HRMPermissionClient.get_permission_version()
    except Exception:  # pragma: no cover - network/service failure path
        logger.debug('Permission version unavailable; analytics cache keys will '
                     'not track permission changes until it returns.')
        return 'na'


def _counter(key):
    """Read a version counter, creating it on first use."""
    value = cache.get(key)
    if value is None:
        value = 1
        cache.set(key, value, _VERSION_TTL)
    return value


def _bump(key):
    """
    Increment a version counter.

    Seeds to 2 rather than 1 when the key is absent, so an entry written against
    the assumed default of 1 is not silently reused after an eviction.
    """
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 2, _VERSION_TTL)
        return 2


def get_version():
    return _counter(_VERSION_KEY)


def bump_version():
    """Retire every cached analytics result. For deploys that change a formula."""
    return _bump(_VERSION_KEY)


def get_domain_version(domain):
    return _counter(_DOMAIN_KEY.format(domain=domain))


def bump_domain(domain):
    """
    Invalidate every widget that reads `domain`.

    Called from post_save/post_delete on the models feeding each domain. One
    counter per domain, not per model, so the fan-out is a single INCR no
    matter how many tables a domain covers.
    """
    if domain not in DOMAINS:
        raise ValueError(
            f"Unknown analytics domain: {domain!r}. Expected one of {DOMAINS}.")
    return _bump(_DOMAIN_KEY.format(domain=domain))


def bump_domains(domains):
    for domain in domains:
        bump_domain(domain)


def _domain_fingerprint(domains):
    """A compact composite of the domain versions a provider depends on."""
    if not domains:
        return '0'
    return '.'.join(str(get_domain_version(domain)) for domain in sorted(domains))


def key_for(provider_key, context, domains=(), extra=None):
    """
    The cache key for one provider under one caller's scope and window.

    Includes every input that can change the answer, and nothing that cannot.
    The caller's identity is deliberately absent -- see the module docstring.
    """
    parts = [
        'erp:analytics',
        f'v{get_version()}',
        f'perm{_permission_version()}',
        f'dom{_domain_fingerprint(domains)}',
        provider_key,
        f'c{context.company_id or "all"}',
        f'cc{context.cost_center_id or "all"}',
        context.date_from.isoformat() if context.date_from else 'na',
        context.date_to.isoformat() if context.date_to else 'na',
        context.as_of.isoformat() if context.as_of else 'na',
        context.granularity or 'na',
        f'u{int(bool(context.include_unposted))}',
    ]

    # The scoped id set matters too: two callers can both have selected no
    # company while holding different grants, and must not share an entry.
    grant = ','.join(str(i) for i in sorted(context.scoped_company_ids))
    parts.append(hashlib.sha1(grant.encode()).hexdigest()[:12])

    if extra:
        rendered = repr(sorted(extra.items())) if isinstance(extra, dict) else repr(extra)
        parts.append(hashlib.sha1(rendered.encode()).hexdigest()[:12])

    return ':'.join(parts)


def get(key):
    if not CACHE_ENABLED:
        return None
    try:
        return cache.get(key)
    except Exception:
        # A cache outage must degrade to "recompute", never to an error page.
        logger.exception('Analytics cache read failed for %s', key)
        return None


def set(key, value, ttl):  # noqa: A001 - mirrors the django cache API deliberately
    if not CACHE_ENABLED or not ttl:
        return
    try:
        cache.set(key, value, ttl)
    except Exception:
        logger.exception('Analytics cache write failed for %s', key)
