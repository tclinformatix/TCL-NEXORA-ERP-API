"""
AssetPostingService
-------------------
Handles all GL postings for the asset management module.

Design rules:
  - Asset module NEVER touches GL tables directly
  - All posting goes through JournalEntryUtils (create_draft_entry → add_lines → submit_journal)
  - Every posting stores a reference in AssetGLLink

Supported event types:
  1. ACQUISITION   — Dr Fixed Asset          / Cr Cash or AP
  2. DEPRECIATION  — Dr Depreciation Expense / Cr Accumulated Depreciation
  3. FUEL          — Dr Fuel Expense         / Cr Cash or AP
  4. MAINTENANCE   — Dr Maintenance Expense  / Cr Cash or AP
  5. DISPOSAL      — Dr Accum Dep + Dr/Cr Gain/Loss / Cr Fixed Asset
"""

import logging
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.contrib.contenttypes.models import ContentType

from ..models import Asset

logger = logging.getLogger(__name__)


class AssetPostingService:
    """
    Pure service layer for asset GL postings.

    Usage:
        service = AssetPostingService(request)
        journal_entry = service.post_acquisition(asset, credit_account, amount, date)

    The `request` is required so that JournalEntryUtils can resolve the
    user's company and record audit / submission info correctly.

    For automated postings (e.g. depreciation scheduler), pass a system
    request object that has a valid authenticated user attached.
    """

    def __init__(self, request):
        self.request = request
        self._je_utils = None  # lazy-loaded

    # ------------------------------------------------------------------
    # Lazy-loaded JournalEntryUtils
    # ------------------------------------------------------------------

    @property
    def je_utils(self):
        if self._je_utils is None:
            from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
            self._je_utils = JournalEntryUtils(self.request)
        return self._je_utils

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_accounting_profile(self, asset:Asset):
        """
        Fetches AssetAccountingProfile for the asset's category.
        Raises ValidationError if not configured.
        """
        from ..models import AssetAccountingProfile
        try:
            return asset.category.accounting_profile
        except AssetAccountingProfile.DoesNotExist:
            raise ValidationError(
                f"No accounting profile configured for asset category "
                f"'{asset.category.name}'. Set it up before posting."
            )

    def _get_accounting_config(self, company):
        """Fetches CompanyAccountingConfig for the company."""
        from accounting.models import CompanyAccountingConfig
        try:
            return CompanyAccountingConfig.objects.select_related(
                "currency", "default_journal"
            ).get(company=company)
        except CompanyAccountingConfig.DoesNotExist:
            raise ValidationError(
                f"No accounting configuration found for company '{company.company_name}'. "
                "Set up accounting configuration first."
            )

    def _get_journal(self, config):
        """
        Returns the journal to post into.
        Uses the company's default_journal from accounting config.
        Raises if not set.
        """
        from accounting.models import Journal
        journal = getattr(config, "default_journal", None)
        if not journal:
            raise ValidationError(
                "No default journal configured in the company's accounting settings. "
                "Set a default journal before posting asset entries."
            )
        return journal

    def _get_period_and_currency(self, company, post_date, config):
        """Returns the open fiscal period and company currency for the given date."""
        period   = self.je_utils._find_period_for_date(company, post_date, require_open=True)
        currency = config.currency
        if not currency:
            raise ValidationError(
                f"No currency configured for company '{company.company_name}'."
            )
        return period, currency

    def _get_user_data(self):
        """Builds user_data dict expected by create_draft_entry."""
        from authentication.user_handler import UserHandler
        return UserHandler(self.request).prepare_user_data(user=self.request.user)

    def _build_header_payload(self, company, journal, period, currency, narration, post_date):
        return {
            "company":    company.id,
            "journal":    str(journal.id),
            "date":       post_date,
            "period":     str(period.id),
            "currency":   str(currency.id),
            "narration":  narration,
            "reference":  "",
            "status":     "DRAFT",
            "coa_entity_type": "",
            "coa_entity_id":   "",
            "reference_id":    "",
        }

    def _create_full_entry(self, company, journal, period, currency,
                           narration, post_date, lines):
        """
        Core helper:
          1. Creates DRAFT entry
          2. Adds all lines
          3. Submits (posts through the engine)
          4. Returns the JournalEntry instance
        """
        from accounting.models import JournalSequence, JournalEntry

        user_data    = self._get_user_data()
        header_payload = self._build_header_payload(
            company, journal, period, currency, narration, post_date
        )

        # Generate doc_no without advancing the sequence yet
        tx_year = post_date.year
        doc_no, _ = self.je_utils.get_next_doc_no_for_journal(journal=journal, tx_year=tx_year)

        # Advance the sequence atomically
        JournalSequence.next_doc_no(journal=journal, tx_year=tx_year)

        # Create DRAFT entry
        entry_data = self.je_utils.create_draft_entry(
            header_payload=header_payload,
            doc_no=doc_no,
            user_data=user_data
        )
        entry_id = entry_data["id"]

        # Add GL lines
        for line in lines:
            self.je_utils.add_lines_to_journal_entry(
                entry=entry_id,
                account_id=line["account_id"],
                cost_center_id=line.get("cost_center_id"),
                description=line.get("description", narration),
                debit=line.get("debit", Decimal("0")),
                credit=line.get("credit", Decimal("0")),
            )

        # Submit → goes through PostingEngine approval flow
        entry_instance = JournalEntry.objects.get(id=entry_id)
        submitted, message = self.je_utils.submit_journal(entry=entry_instance)
        if not submitted:
            raise ValidationError(f"Failed to submit journal entry: {message}")

        # Re-fetch to get updated status after submission
        entry_instance.refresh_from_db()
        logger.info(f"Journal entry {entry_instance.doc_no} created and submitted for asset posting.")
        return entry_instance

    def _store_gl_link(self, asset, event_type, source_instance, journal_entry, display_name):
        """Stores the AssetGLLink record linking the event to the journal entry."""
        from ..models import AssetGLLink
        ct = ContentType.objects.get_for_model(source_instance)
        AssetGLLink.objects.create(
            asset=asset,
            event_type=event_type,
            event_content_type=ct,
            event_ref_id=str(source_instance.pk),
            event_display_name=display_name,
            journal_entry=journal_entry,
        )
        logger.info(
            f"AssetGLLink created: asset={asset.asset_code} | "
            f"event={event_type} | JE={journal_entry.doc_no}"
        )

    def _get_company_context(self, asset):
        """Returns (company, config, journal) for a given asset."""
        company = asset.company
        config  = self._get_accounting_config(company)
        journal = self._get_journal(config)
        return company, config, journal

    # ------------------------------------------------------------------
    # 1. ACQUISITION
    # ------------------------------------------------------------------

    @transaction.atomic
    def post_acquisition(self, asset:Asset, credit_account, post_date, amount=None):
        """
        Dr: Fixed Asset Account (from accounting profile)
        Cr: Cash / AP account  (caller provides credit_account)

        Args:
            asset:          Asset instance
            credit_account: Account instance (Cash or AP)
            post_date:      date of acquisition posting
            amount:         Decimal — defaults to asset.purchase_cost
        """
        from ..models import AssetEventType

        profile = self._get_accounting_profile(asset)
        company, config, journal = self._get_company_context(asset)
        period, currency = self._get_period_and_currency(company, post_date, config)

        amount = Decimal(str(amount)) if amount else asset.purchase_cost
        if amount <= 0:
            raise ValidationError("Acquisition amount must be greater than 0.")

        narration = (
            f"Asset acquisition: {asset.asset_code} — {asset.name} "
            f"({asset.category.name})"
        )
        lines = [
            {
                "account_id":   profile.fixed_asset_account_id,
                "description":  f"Fixed Asset — {asset.asset_code}",
                "debit":        amount,
                "credit":       Decimal("0"),
            },
            {
                "account_id":   credit_account.id,
                "description":  f"Acquisition of {asset.asset_code}",
                "debit":        Decimal("0"),
                "credit":       amount,
            },
        ]

        entry = self._create_full_entry(company, journal, period, currency, narration, post_date, lines)
        self._store_gl_link(
            asset=asset,
            event_type=AssetEventType.ACQUISITION,
            source_instance=asset,
            journal_entry=entry,
            display_name=f"Acquisition of {asset.asset_code} on {post_date}",
        )
        return entry

    # ------------------------------------------------------------------
    # 2. DEPRECIATION
    # ------------------------------------------------------------------

    @transaction.atomic
    def post_depreciation(self, asset, depreciation_amount, post_date):
        """
        Dr: Depreciation Expense Account
        Cr: Accumulated Depreciation Account

        Args:
            asset:                Asset instance
            depreciation_amount:  Decimal — calculated monthly depreciation
            post_date:            date (typically month-end)
        """
        from ..models import AssetEventType

        profile = self._get_accounting_profile(asset)
        company, config, journal = self._get_company_context(asset)
        period, currency = self._get_period_and_currency(company, post_date, config)

        amount = Decimal(str(depreciation_amount))
        if amount <= 0:
            raise ValidationError("Depreciation amount must be greater than 0.")

        narration = (
            f"Monthly depreciation: {asset.asset_code} — {asset.name} "
            f"for period ending {post_date}"
        )
        lines = [
            {
                "account_id":  profile.depreciation_expense_account_id,
                "description": f"Depreciation expense — {asset.asset_code}",
                "debit":       amount,
                "credit":      Decimal("0"),
            },
            {
                "account_id":  profile.accumulated_depreciation_account_id,
                "description": f"Accumulated depreciation — {asset.asset_code}",
                "debit":       Decimal("0"),
                "credit":      amount,
            },
        ]

        entry = self._create_full_entry(company, journal, period, currency, narration, post_date, lines)
        self._store_gl_link(
            asset=asset,
            event_type=AssetEventType.DEPRECIATION,
            source_instance=asset,
            journal_entry=entry,
            display_name=f"Depreciation of {asset.asset_code} for {post_date}",
        )
        return entry

    # ------------------------------------------------------------------
    # 3. FUEL
    # ------------------------------------------------------------------

    @transaction.atomic
    def post_fuel(self, asset, fuel_log, credit_account, post_date=None):
        """
        Dr: Fuel Expense Account
        Cr: Cash / AP / Inventory Issue account (caller provides credit_account)

        Args:
            asset:          Asset instance
            fuel_log:       AssetFuelLog instance
            credit_account: Account instance (Cash, AP, or Inventory issue account)
            post_date:      date — defaults to fuel_log.fuel_date
        """
        from ..models import AssetEventType

        profile = self._get_accounting_profile(asset)
        company, config, journal = self._get_company_context(asset)
        post_date = post_date or fuel_log.fuel_date
        period, currency = self._get_period_and_currency(company, post_date, config)

        amount = Decimal(str(fuel_log.total_cost))
        if amount <= 0:
            raise ValidationError("Fuel log total_cost must be greater than 0 to post.")

        narration = (
            f"Fuel expense: {asset.asset_code} on {fuel_log.fuel_date} "
            f"| {fuel_log.quantity} {fuel_log.unit} @ {fuel_log.rate_per_unit}"
        )
        lines = [
            {
                "account_id":  profile.fuel_expense_account_id,
                "description": f"Fuel — {asset.asset_code} on {fuel_log.fuel_date}",
                "debit":       amount,
                "credit":      Decimal("0"),
            },
            {
                "account_id":  credit_account.id,
                "description": f"Fuel payment — {asset.asset_code}",
                "debit":       Decimal("0"),
                "credit":      amount,
            },
        ]

        entry = self._create_full_entry(company, journal, period, currency, narration, post_date, lines)
        self._store_gl_link(
            asset=asset,
            event_type=AssetEventType.FUEL,
            source_instance=fuel_log,
            journal_entry=entry,
            display_name=f"Fuel log for {asset.asset_code} on {fuel_log.fuel_date}",
        )
        return entry

    # ------------------------------------------------------------------
    # 4. MAINTENANCE
    # ------------------------------------------------------------------

    @transaction.atomic
    def post_maintenance(self, asset, work_order, credit_account, post_date=None):
        """
        Dr: Maintenance Expense Account
        Cr: Cash / AP account (caller provides credit_account)

        Args:
            asset:          Asset instance
            work_order:     AssetWorkOrder instance (must be COMPLETED)
            credit_account: Account instance
            post_date:      date — defaults to work_order.completed_at.date()
        """
        from ..models import AssetEventType, WorkOrderStatus

        if work_order.status != WorkOrderStatus.COMPLETED:
            raise ValidationError(
                f"Work order {work_order.wo_number} must be COMPLETED before posting maintenance expense."
            )

        profile = self._get_accounting_profile(asset)
        company, config, journal = self._get_company_context(asset)

        if post_date is None:
            post_date = (
                work_order.completed_at.date()
                if work_order.completed_at
                else work_order.updated_at.date()
            )
        period, currency = self._get_period_and_currency(company, post_date, config)

        amount = Decimal(str(work_order.total_cost))
        if amount <= 0:
            raise ValidationError(
                f"Work order {work_order.wo_number} total_cost is 0. Nothing to post."
            )

        narration = (
            f"Maintenance expense: WO#{work_order.wo_number} "
            f"for {asset.asset_code} — {work_order.maintenance_type}"
        )
        lines = [
            {
                "account_id":   profile.maintenance_expense_account_id,
                "cost_center_id": work_order.cost_center_id,
                "description":  f"Maintenance — WO#{work_order.wo_number} | {asset.asset_code}",
                "debit":        amount,
                "credit":       Decimal("0"),
            },
            {
                "account_id":   credit_account.id,
                "description":  f"Maintenance payment — WO#{work_order.wo_number}",
                "debit":        Decimal("0"),
                "credit":       amount,
            },
        ]

        entry = self._create_full_entry(company, journal, period, currency, narration, post_date, lines)
        self._store_gl_link(
            asset=asset,
            event_type=AssetEventType.MAINTENANCE,
            source_instance=work_order,
            journal_entry=entry,
            display_name=f"Maintenance WO#{work_order.wo_number} for {asset.asset_code}",
        )
        return entry

    # ------------------------------------------------------------------
    # 5. DISPOSAL / SALE
    # ------------------------------------------------------------------

    @transaction.atomic
    def post_disposal(self, asset, post_date, accumulated_depreciation,
                      proceeds=None, credit_account=None):
        """
        Disposal removes the asset from books and books any gain or loss.

        Entries:
          Dr: Accumulated Depreciation  (full accumulated amount)
          Dr: Loss on Disposal           (if proceeds < NBV) OR
          Cr: Gain on Disposal           (if proceeds > NBV)
          Cr: Fixed Asset Account        (original cost)
          Dr: Cash / Receivable          (if sold — proceeds amount)

        Args:
            asset:                    Asset instance
            post_date:                date of disposal
            accumulated_depreciation: Decimal — total depreciation posted to date
            proceeds:                 Decimal or None — sale proceeds (0 for write-off)
            credit_account:           Account for proceeds (Cash / AR) — required if proceeds > 0
        """
        from ..models import AssetEventType

        profile = self._get_accounting_profile(asset)
        company, config, journal = self._get_company_context(asset)
        period, currency = self._get_period_and_currency(company, post_date, config)

        cost    = Decimal(str(asset.purchase_cost))
        accum_d = Decimal(str(accumulated_depreciation))
        nbv     = cost - accum_d
        proceeds = Decimal(str(proceeds)) if proceeds else Decimal("0")

        if not profile.gain_on_disposal_account or not profile.loss_on_disposal_account:
            raise ValidationError(
                "Gain on Disposal and Loss on Disposal accounts must be configured "
                "in the asset accounting profile before posting a disposal."
            )

        gain_loss = proceeds - nbv  # positive = gain, negative = loss

        narration = (
            f"Asset disposal: {asset.asset_code} — {asset.name} "
            f"| Cost={cost} | Accum Dep={accum_d} | NBV={nbv} | Proceeds={proceeds}"
        )

        lines = []

        # Remove accumulated depreciation
        if accum_d > 0:
            lines.append({
                "account_id":  profile.accumulated_depreciation_account_id,
                "description": f"Remove accum. dep — {asset.asset_code}",
                "debit":       accum_d,
                "credit":      Decimal("0"),
            })

        # Record sale proceeds (if any)
        if proceeds > 0:
            if not credit_account:
                raise ValidationError(
                    "credit_account (Cash / AR) is required when proceeds > 0."
                )
            lines.append({
                "account_id":  credit_account.id,
                "description": f"Disposal proceeds — {asset.asset_code}",
                "debit":       proceeds,
                "credit":      Decimal("0"),
            })

        # Book gain or loss
        if gain_loss > 0:
            # Gain on disposal
            lines.append({
                "account_id":  profile.gain_on_disposal_account_id,
                "description": f"Gain on disposal — {asset.asset_code}",
                "debit":       Decimal("0"),
                "credit":      gain_loss,
            })
        elif gain_loss < 0:
            # Loss on disposal
            lines.append({
                "account_id":  profile.loss_on_disposal_account_id,
                "description": f"Loss on disposal — {asset.asset_code}",
                "debit":       abs(gain_loss),
                "credit":      Decimal("0"),
            })

        # Remove original cost (credit fixed asset)
        lines.append({
            "account_id":  profile.fixed_asset_account_id,
            "description": f"Remove fixed asset cost — {asset.asset_code}",
            "debit":       Decimal("0"),
            "credit":      cost,
        })

        entry = self._create_full_entry(company, journal, period, currency, narration, post_date, lines)
        self._store_gl_link(
            asset=asset,
            event_type=AssetEventType.DISPOSAL,
            source_instance=asset,
            journal_entry=entry,
            display_name=(
                f"Disposal of {asset.asset_code} on {post_date} "
                f"| {'Gain' if gain_loss >= 0 else 'Loss'}: {abs(gain_loss)}"
            ),
        )
        return entry