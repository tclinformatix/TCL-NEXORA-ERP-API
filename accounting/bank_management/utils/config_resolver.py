"""Resolve per-company Treasury accounting configuration + sensible fallbacks."""

from django.core.exceptions import ValidationError

from accounting.models import Journal
from cost_center.models import CostCenter
from accounting.bank_management.models import TreasuryAccountingConfig


def get_treasury_config(company):
    """Return the company's TreasuryAccountingConfig or raise an actionable error."""
    config = TreasuryAccountingConfig.objects.filter(company=company).first()
    if not config:
        raise ValidationError(
            "Treasury accounting is not configured for this company. "
            "Create a TreasuryAccountingConfig (journals + GL accounts) first."
        )
    return config


def resolve_bank_journal(config):
    journal = config.bank_journal
    if not journal:
        # Fall back to any BANK-category journal for the company.
        journal = Journal.objects.filter(company=config.company, category='BANK').first()
    if not journal:
        raise ValidationError("No BANK journal configured for this company (set TreasuryAccountingConfig.bank_journal).")
    return journal


def resolve_payment_journal(config):
    return config.payment_journal or resolve_bank_journal(config)


def resolve_receipt_journal(config):
    return config.receipt_journal or resolve_bank_journal(config)


def get_default_cost_center(company, config=None):
    """Every JournalLine requires a cost center. Resolve a default for the company."""
    if config is None:
        config = TreasuryAccountingConfig.objects.filter(company=company).first()
    if config and config.default_cost_center_id:
        return config.default_cost_center
    # Fall back to any cost center belonging to the company (via its type).
    cc = CostCenter.objects.filter(cost_center_type__company=company).order_by('id').first()
    if not cc:
        raise ValidationError(
            "No cost center available. Configure TreasuryAccountingConfig.default_cost_center."
        )
    return cc
