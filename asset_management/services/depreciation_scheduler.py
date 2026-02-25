"""
DepreciationScheduler
---------------------
Monthly runner that:
  1. Finds all ACTIVE assets for a company (or all companies)
  2. Checks if depreciation has already been posted for the target month
  3. Calculates the monthly amount using DepreciationCalculator
  4. Calls AssetPostingService.post_depreciation() to create the GL entry
  5. Returns a run summary for logging / admin review

Intended to be called from:
  - A management command:  python manage.py run_depreciation --year 2025 --month 6
  - A Celery beat task (wrap the scheduler call in a task)
  - A Django-Q scheduled task
"""

import logging
from dataclasses import dataclass, field
from decimal import Decimal
from datetime import date, timedelta
from typing import Optional

from django.db import transaction
from django.db.models import Sum

from ..models import Asset, AssetGLLink, AssetStatus, AssetEventType
from .depreciation_calculator import DepreciationCalculator

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class DepreciationRunResult:
    """Summary returned after a depreciation run."""
    year:             int
    month:            int
    company_id:       Optional[str]
    total_assets:     int = 0
    posted:           int = 0
    skipped_zero:     int = 0   # monthly amount = 0 (fully depreciated)
    skipped_posted:   int = 0   # already posted for this month
    skipped_error:    int = 0   # calculation or posting error
    errors:           list = field(default_factory=list)

    @property
    def post_date(self) -> date:
        """Last day of the target month."""
        # Go to first day of next month then back one day
        if self.month == 12:
            return date(self.year + 1, 1, 1) - timedelta(days=1)
        return date(self.year, self.month + 1, 1) - timedelta(days=1)


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

class DepreciationScheduler:
    """
    Runs monthly depreciation for all eligible assets.

    Args:
        request:    A Django request object with an authenticated user.
                    Required so AssetPostingService can create journal entries
                    under the correct user context.
        company_id: Optional — restricts run to a single company.
                    Pass None to run for all companies.
    """

    def __init__(self, request, company_id: Optional[str] = None):
        self.request    = request
        self.company_id = company_id

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(self, year: int, month: int) -> DepreciationRunResult:
        """
        Run depreciation for the given year/month.
        Safe to call multiple times — already-posted months are skipped per asset.
        """
        result = DepreciationRunResult(
            year=year, month=month, company_id=str(self.company_id) if self.company_id else None
        )

        assets = self._get_eligible_assets()
        result.total_assets = assets.count()

        logger.info(
            f"Depreciation run started: {year}-{month:02d} | "
            f"company={'all' if not self.company_id else self.company_id} | "
            f"assets={result.total_assets}"
        )

        for asset in assets:
            self._process_asset(asset, result)

        logger.info(
            f"Depreciation run complete: posted={result.posted} "
            f"skipped_zero={result.skipped_zero} "
            f"skipped_posted={result.skipped_posted} "
            f"errors={result.skipped_error}"
        )
        return result

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_eligible_assets(self):
        """
        Returns ACTIVE assets that have a purchase_cost > 0
        and a configured depreciation method.
        """
        qs = Asset.objects.filter(
            status=AssetStatus.ACTIVE,
            purchase_cost__gt=0,
        ).select_related("category", "category__accounting_profile", "company")

        if self.company_id:
            qs = qs.filter(company_id=self.company_id)

        return qs

    def _already_posted_for_month(self, asset: Asset, year: int, month: int) -> bool:
        """
        Returns True if a DEPRECIATION GL link already exists for this asset
        in the target month. Prevents double-posting.
        """
        return AssetGLLink.objects.filter(
            asset=asset,
            event_type=AssetEventType.DEPRECIATION,
            posted_at__year=year,
            posted_at__month=month,
        ).exists()

    def _accumulated_depreciation(self, asset: Asset) -> Decimal:
        """
        Sums the credit side of all posted depreciation journal entries
        for this asset from AssetGLLink.

        We do this by summing the JournalLine credits on the accumulated
        depreciation account. Falls back to counting GL links if line-level
        access is complex.

        Simplified approach: query all DEPRECIATION GL links and sum their
        journal entry lines on the accumulated_depreciation_account.
        """
        from accounting.models import JournalLine

        try:
            profile = asset.category.accounting_profile
        except Exception:
            # No accounting profile — assume 0
            return Decimal("0")

        dep_entry_ids = AssetGLLink.objects.filter(
            asset=asset,
            event_type=AssetEventType.DEPRECIATION,
        ).values_list("journal_entry_id", flat=True)

        total = JournalLine.objects.filter(
            entry_id__in=dep_entry_ids,
            account_id=profile.accumulated_depreciation_account_id,
        ).aggregate(total=Sum("credit"))["total"]

        return Decimal(str(total or "0"))

    def _process_asset(self, asset: Asset, result: DepreciationRunResult):
        """Processes a single asset — calculates and posts if eligible."""
        try:
            # Skip if already posted for this month
            if self._already_posted_for_month(asset, result.year, result.month):
                logger.debug(
                    f"Skipping {asset.asset_code} — already posted for "
                    f"{result.year}-{result.month:02d}"
                )
                result.skipped_posted += 1
                return

            method      = asset.effective_depreciation_method
            useful_life = asset.effective_useful_life_months
            residual    = asset.effective_residual_value
            annual_rate = asset.effective_depreciation_rate_annual
            accumulated = self._accumulated_depreciation(asset)

            if not method:
                logger.warning(
                    f"Skipping {asset.asset_code} — no depreciation method configured."
                )
                result.skipped_zero += 1
                return

            monthly_amount = DepreciationCalculator.monthly_amount(
                method=method,
                cost=asset.purchase_cost,
                residual_value=residual,
                useful_life_months=useful_life,
                annual_rate_percent=annual_rate or Decimal("0"),
                accumulated_depreciation=accumulated,
            )

            if monthly_amount <= 0:
                logger.debug(
                    f"Skipping {asset.asset_code} — fully depreciated "
                    f"(monthly amount = {monthly_amount})."
                )
                result.skipped_zero += 1
                return

            # Post to GL inside an atomic block so a single failure
            # doesn't roll back the whole run
            with transaction.atomic():
                from .asset_posting_service import AssetPostingService
                service = AssetPostingService(self.request)
                service.post_depreciation(
                    asset=asset,
                    depreciation_amount=monthly_amount,
                    post_date=result.post_date,
                )

            result.posted += 1
            logger.info(
                f"Depreciation posted: {asset.asset_code} | "
                f"{result.year}-{result.month:02d} | amount={monthly_amount}"
            )

        except Exception as e:
            result.skipped_error += 1
            error_msg = f"{asset.asset_code}: {str(e)}"
            result.errors.append(error_msg)
            logger.error(
                f"Depreciation error for {asset.asset_code}: {e}",
                exc_info=True
            )