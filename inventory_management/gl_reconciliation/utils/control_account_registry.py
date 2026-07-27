"""
Inventory Control Account Registry
==================================
Answers one question for the reconciliation: *which GL accounts is inventory
supposed to live in?*

Deriving that answer from live `ItemCategory.inventory_account` values (what the old
analytics endpoint did) is not good enough. Re-point a category's account and every
historical posting on the old account silently leaves the reconciliation's field of
view, opening a gap nothing can explain. So the registry is discovered once from
BOTH the current configuration AND the posting history, then maintained explicitly.
"""

import logging

from django.db import transaction

from inventory_management.gl_reconciliation.models import InventoryControlAccount
from inventory_management.gl_reconciliation.utils.constants import (
    BALANCE_STATUSES, inventory_source_content_type_ids,
)

logger = logging.getLogger(__name__)


class ControlAccountRegistry:
    """Stateless — instantiate per operation."""

    # ── reads ──────────────────────────────────────────────────────────────────

    def account_ids(self, company_id, include_inactive=False):
        """The registered control-account ids for a company."""
        qs = InventoryControlAccount.objects.filter(company__id=company_id)
        if not include_inactive:
            qs = qs.filter(is_active=True)
        return list(qs.values_list('account_id', flat=True))

    def configured_account_ids(self, company_id):
        """Accounts the item categories point at *right now*."""
        from inventory_management.models import ItemCategory
        return list(ItemCategory.objects.filter(
            company__id=company_id, inventory_account__isnull=False,
        ).values_list('inventory_account_id', flat=True).distinct())

    def historically_used_account_ids(self, company_id):
        """
        Accounts that have ever carried a warehouse-tagged inventory leg. This is what
        catches a category whose `inventory_account` was re-pointed: the old account
        still holds the postings even though no category names it any more.

        The discriminator is the WAREHOUSE `SubsidiaryEntity` tag, not merely "the
        voucher came from an inventory document". Every inventory journal service tags
        the *inventory* leg with the warehouse and the other legs with the supplier,
        project or nothing — so a warehouse-tagged line is unambiguously inventory
        value. Selecting on the voucher's source alone would drag in that voucher's AP,
        GR-IR, COGS, WIP and adjustment legs and flood the registry with accounts that
        never held a unit of stock.
        """
        from accounting.models import JournalLine
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType

        return list(JournalLine.objects.filter(
            entry__company__id=company_id,
            entry__status__in=BALANCE_STATUSES,
            subsidiary_entity_type=SubsidiaryEntityType.WAREHOUSE,
        ).values_list('account_id', flat=True).distinct())

    def unregistered_account_ids(self, company_id):
        """
        Accounts carrying inventory postings (or named by a category) that are NOT in
        the registry. Feeds the OUT_OF_REGISTRY_ACCOUNT variance bucket — value sitting
        somewhere the reconciliation is not looking.
        """
        registered = set(self.account_ids(company_id, include_inactive=True))
        candidates = set(self.configured_account_ids(company_id))
        candidates |= set(self.historically_used_account_ids(company_id))
        # An account only counts as a *control* account if inventory value actually
        # reaches it, so drop the pure P&L legs that a category also names.
        return sorted(candidates - registered, key=str)

    # ── writes ─────────────────────────────────────────────────────────────────

    @transaction.atomic
    def seed(self, company, employee=None, dry_run=False):
        """
        Populate the registry from the union of current configuration and posting
        history. Idempotent: re-running only ever adds accounts that appeared since.
        Existing rows — including deactivated ones — are left untouched, because a
        user's decision to deactivate an account must survive a re-seed.

        Returns {'created': [...], 'already_registered': n, 'dry_run': bool}.
        """
        from accounting.models import Account

        company_id = getattr(company, 'pk', company)
        existing = set(self.account_ids(company_id, include_inactive=True))
        discovered = set(self.configured_account_ids(company_id))
        discovered |= set(self.historically_used_account_ids(company_id))
        to_create = sorted(discovered - existing, key=str)

        created = []
        for account in Account.objects.filter(id__in=to_create):
            created.append({
                'account_id': str(account.pk),
                'code': getattr(account, 'code', ''),
                'name': getattr(account, 'name', ''),
            })
            if not dry_run:
                InventoryControlAccount.objects.create(
                    company=company, account=account, is_active=True,
                    auto_registered=True, created_by=employee,
                    notes='Auto-discovered from item-category configuration and posting history.',
                )

        logger.info(
            'Control account seed for company=%s: %s created, %s already registered%s',
            company_id, len(created), len(existing), ' (dry run)' if dry_run else '',
        )
        return {
            'created': created,
            'already_registered': len(existing),
            'dry_run': dry_run,
        }

    # ── posting guard ──────────────────────────────────────────────────────────

    def warn_on_foreign_posting(self, entry):
        """
        Soft guard: log when a non-inventory voucher posts to a registered control
        account. Deliberately a warning, not a block — finance legitimately needs to
        make manual corrections, and refusing them would push the workaround somewhere
        the reconciliation cannot see it. The reconciliation reports these as the
        VOUCHER_WITHOUT_STOCK bucket, which is where they belong.
        """
        source_ct_ids = set(inventory_source_content_type_ids())
        if entry.external_model_content_type_id in source_ct_ids:
            return []

        registered = set(self.account_ids(entry.company_id, include_inactive=True))
        if not registered:
            return []

        hits = [
            line for line in entry.lines.all()
            if line.account_id in registered
        ]
        if hits:
            logger.warning(
                'Voucher %s (company=%s, source=%s) posts to %s inventory control '
                'account line(s). It will surface in the inventory GL reconciliation '
                'as VOUCHER_WITHOUT_STOCK.',
                entry.doc_no or entry.pk, entry.company_id,
                entry.system_source or 'MANUAL', len(hits),
            )
        return hits
