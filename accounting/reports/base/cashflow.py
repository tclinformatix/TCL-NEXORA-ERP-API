"""
Classifying every account as operating, investing, financing or cash.

The chart of accounts carries no such field, so the classification is *derived* — and derived
from the account mappings the system already maintains rather than from account names, which are
free text and would make the statement quietly wrong the first time someone renamed a head.

The sources, in the order they are applied (later wins):

* **CASH** — every ``BankAccount.tagged_ledger_account``, plus the cash-in-transit and default
  cash accounts named on ``TreasuryAccountingConfig`` and ``PayrollAccountingConfig``.
* **INVESTING** — the fixed-asset cost, disposal gain/loss, revaluation and impairment accounts
  named on ``AssetCategoryGLConfig`` and ``AssetAccountingProfile``, plus treasury instrument
  asset accounts.
* **FINANCING** — every equity account, plus the loan liability accounts named on
  ``LoanAccount``.
* **OPERATING** — everything else, which is the right default: revenue, expenditure and working
  capital are the bulk of any chart.

Accumulated depreciation is classified **operating**, not investing, on purpose. Its movement
*is* the depreciation add-back that the indirect method opens with, and putting it in investing
would show a phantom investing inflow offsetting a phantom operating outflow of the same size.

Why the statement always reconciles
------------------------------------
For any account, the cash effect of its period movement is ``-Δ`` where ``Δ`` is the signed
``debit − credit`` movement: an asset that grew consumed cash, a liability that grew provided it,
and a credit-nature account's own sign already encodes the direction. Because double entry makes
``Σ Δ = 0`` across every account, ``Δ(cash accounts) = −Σ Δ(non-cash accounts) = Σ (cash
effects)``. So the sections cannot fail to add up to the actual movement in cash — the statement
reports where the classification puts each flow, never whether it balances. The report states the
reconciliation anyway, because a non-zero variance would mean a bug in this module.

A per-account override model is planned; :func:`classify` takes ``overrides`` so that landing it
is a change to its caller and not to this logic.
"""

import logging

from django.db.utils import OperationalError, ProgrammingError

from .domain import EQUITY_TYPES, PROFIT_LOSS_TYPES

logger = logging.getLogger(__name__)

OPERATING = 'OPERATING'
INVESTING = 'INVESTING'
FINANCING = 'FINANCING'
CASH = 'CASH'

ACTIVITIES = (OPERATING, INVESTING, FINANCING, CASH)

ACTIVITY_LABELS = {
    OPERATING: 'Operating activities',
    INVESTING: 'Investing activities',
    FINANCING: 'Financing activities',
    CASH: 'Cash and cash equivalents',
}


def classify(company, account_ids, overrides=None):
    """
    ``{account_id: activity}`` for every id given.

    ``overrides`` is an optional ``{account_id: activity}`` mapping applied last — the seam the
    planned per-account override model plugs into.
    """
    wanted = set(account_ids)
    classification = {account_id: OPERATING for account_id in wanted}

    for account_id in _investing_accounts(company) & wanted:
        classification[account_id] = INVESTING
    for account_id in _financing_accounts(company, wanted) & wanted:
        classification[account_id] = FINANCING
    # Cash last among the derived rules: an account tagged to a bank account is cash whatever
    # else it may also have been named on.
    for account_id in _cash_accounts(company) & wanted:
        classification[account_id] = CASH

    for account_id, activity in (overrides or {}).items():
        if account_id in classification and activity in ACTIVITIES:
            classification[account_id] = activity
    return classification


def _ids(queryset, *fields):
    """
    Non-null account ids drawn from several FK columns of one queryset, in a single query.

    Every table read here belongs to an optional subsystem — treasury instruments, loans, the
    second asset-accounting profile — and a deployment that has never run those migrations has no
    such table. A missing table means "this company has none of these accounts", which is a
    perfectly good answer, so it degrades the classification instead of taking the whole
    statement down. It is logged, because a table missing in production is worth knowing about.
    """
    try:
        found = set()
        for row in queryset.values(*fields):
            found.update(value for value in row.values() if value)
        return found
    except (ProgrammingError, OperationalError) as error:
        logger.warning(
            'Cash-flow classification skipped %s: %s. Accounts that table would have classified '
            'fall back to operating.', queryset.model._meta.label, error)
        return set()


def _cash_accounts(company):
    from accounting.bank_management.models import BankAccount, TreasuryAccountingConfig
    from accounting.payroll_accounting.models import PayrollAccountingConfig

    found = set(
        BankAccount.objects.filter(bank__company=company)
        .exclude(tagged_ledger_account__isnull=True)
        .values_list('tagged_ledger_account_id', flat=True)
    )
    found |= _ids(TreasuryAccountingConfig.objects.filter(company=company),
                  'cash_in_transit_id')
    found |= _ids(PayrollAccountingConfig.objects.filter(company=company),
                  'default_cash_account_id')
    return found


def _investing_accounts(company):
    from accounting.asset_management.models import AssetCategoryGLConfig
    from accounting.treasury_management.models import TreasuryInstrument

    found = _ids(
        AssetCategoryGLConfig.objects.filter(category__company=company),
        'asset_account_id', 'gain_on_disposal_account_id', 'loss_on_disposal_account_id',
        'revaluation_surplus_account_id', 'impairment_loss_account_id',
    )
    found |= _ids(TreasuryInstrument.objects.filter(company=company), 'gl_asset_account_id')

    # asset_management carries a second, parallel account-mapping model to the one in
    # accounting.asset_management. Both are read, because a company may have configured either.
    from asset_management.models import AssetAccountingProfile
    found |= _ids(
        AssetAccountingProfile.objects.filter(category__company=company),
        'fixed_asset_account_id', 'gain_on_disposal_account_id', 'loss_on_disposal_account_id',
    )
    return found


def _financing_accounts(company, wanted):
    from accounting.models import Account
    from accounting.loan_management.models import LoanAccount

    found = set(
        Account.objects.filter(company=company, account_type__in=EQUITY_TYPES, id__in=wanted)
        .values_list('id', flat=True)
    )
    found |= _ids(LoanAccount.objects.filter(company=company), 'gl_loan_liability_account_id')
    return found


def is_profit_loss(account):
    return (getattr(account, 'account_type', '') or '') in PROFIT_LOSS_TYPES


def cash_effect(signed_movement):
    """
    The cash a period movement provided (positive) or consumed (negative).

    See the module docstring: it is always ``-Δ``, whatever the account's nature, and that single
    rule is what makes the sections reconcile to the movement in cash.
    """
    return -(signed_movement or 0)
