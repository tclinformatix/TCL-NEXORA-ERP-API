"""
Management command: run_depreciation

Usage:
    python manage.py run_depreciation --year 2025 --month 6
    python manage.py run_depreciation --year 2025 --month 6 --company <company_uuid>
    python manage.py run_depreciation --year 2025 --month 6 --dry-run
    
The `--dry-run` flag is especially useful before the first real run — it shows exactly what would be posted and flags any misconfigured assets.


Runs the monthly depreciation scheduler for the given period.
Uses the first superuser as the acting user for journal entry creation.
"""

import calendar
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth import get_user_model

User = get_user_model()


class Command(BaseCommand):
    help = "Run monthly asset depreciation posting for a given year and month."

    def add_arguments(self, parser):
        current = date.today()
        parser.add_argument(
            "--year",
            type=int,
            default=current.year,
            help="4-digit year (default: current year)",
        )
        parser.add_argument(
            "--month",
            type=int,
            default=current.month,
            help="Month 1–12 (default: current month)",
        )
        parser.add_argument(
            "--company",
            type=str,
            default=None,
            help="Optional company UUID — restricts run to a single company.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Simulate the run without posting any GL entries.",
        )

    def handle(self, *args, **options):
        year    = options["year"]
        month   = options["month"]
        company = options.get("company")
        dry_run = options["dry_run"]

        # Validate
        if not (1 <= month <= 12):
            raise CommandError("--month must be between 1 and 12.")
        if not (2000 <= year <= 2100):
            raise CommandError("--year must be a realistic 4-digit year.")

        self.stdout.write(
            self.style.NOTICE(
                f"\nDepreciation run: {year}-{month:02d} "
                f"| company={'all' if not company else company} "
                f"| dry_run={dry_run}\n"
            )
        )

        if dry_run:
            self._dry_run(year, month, company)
            return

        # Build a minimal request-like object so AssetPostingService
        # and JournalEntryUtils can resolve company and user context.
        request = self._build_system_request(company)

        from asset_management.services.depreciation_scheduler import DepreciationScheduler
        scheduler = DepreciationScheduler(request=request, company_id=company)
        result    = scheduler.run(year=year, month=month)

        # Print summary
        self.stdout.write(self.style.SUCCESS("\n--- Depreciation Run Summary ---"))
        self.stdout.write(f"  Period      : {result.year}-{result.month:02d} (post date: {result.post_date})")
        self.stdout.write(f"  Total assets: {result.total_assets}")
        self.stdout.write(f"  Posted      : {result.posted}")
        self.stdout.write(f"  Skipped (fully depreciated): {result.skipped_zero}")
        self.stdout.write(f"  Skipped (already posted)   : {result.skipped_posted}")
        self.stdout.write(f"  Errors      : {result.skipped_error}")

        if result.errors:
            self.stdout.write(self.style.ERROR("\nErrors:"))
            for err in result.errors:
                self.stdout.write(self.style.ERROR(f"  - {err}"))

        if result.skipped_error > 0:
            self.stdout.write(
                self.style.WARNING(
                    "\nRun completed with errors. Check logs for details."
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS("\nRun completed successfully."))

    def _build_system_request(self, company_id):
        """
        Builds a minimal fake request object so the posting service
        can access request.user and (if needed) request.query_params.

        Uses the first active superuser as the system actor.
        Adjust this to your preferred system user strategy.
        """
        user = User.objects.filter(is_superuser=True, is_active=True).first()
        if not user:
            raise CommandError(
                "No active superuser found. Create one with "
                "`python manage.py createsuperuser` before running depreciation."
            )

        class _QueryParams(dict):
            def get(self, key, default=None):
                return super().get(key, default)

        class _SystemRequest:
            def __init__(self, u, co_id):
                self.user         = u
                self.query_params = _QueryParams(
                    {"company_id": str(co_id)} if co_id else {}
                )
                self.data = {}
                self.method = "POST"

        return _SystemRequest(user, company_id)

    def _dry_run(self, year, month, company_id):
        """
        Prints which assets would be deprecated without posting anything.
        """
        from asset_management.models import Asset, AssetStatus, AssetGLLink, AssetEventType
        from asset_management.services.depreciation_calculator import DepreciationCalculator
        from django.db.models import Sum
        from decimal import Decimal

        qs = Asset.objects.filter(
            status=AssetStatus.ACTIVE, purchase_cost__gt=0
        ).select_related("category", "category__accounting_profile", "company")
        if company_id:
            qs = qs.filter(company_id=company_id)

        self.stdout.write(f"\nDry run — {qs.count()} active assets found:\n")

        for asset in qs:
            method      = asset.effective_depreciation_method
            useful_life = asset.effective_useful_life_months
            residual    = asset.effective_residual_value
            annual_rate = asset.effective_depreciation_rate_annual

            if not method:
                self.stdout.write(f"  [{asset.asset_code}] SKIP — no depreciation method")
                continue

            already = AssetGLLink.objects.filter(
                asset=asset,
                event_type=AssetEventType.DEPRECIATION,
                posted_at__year=year,
                posted_at__month=month,
            ).exists()

            if already:
                self.stdout.write(f"  [{asset.asset_code}] SKIP — already posted for {year}-{month:02d}")
                continue

            from accounting.models import JournalLine
            try:
                profile = asset.category.accounting_profile
                dep_ids = AssetGLLink.objects.filter(
                    asset=asset, event_type=AssetEventType.DEPRECIATION
                ).values_list("journal_entry_id", flat=True)
                accumulated = Decimal(str(
                    JournalLine.objects.filter(
                        entry_id__in=dep_ids,
                        account_id=profile.accumulated_depreciation_account_id,
                    ).aggregate(total=Sum("credit"))["total"] or "0"
                ))
            except Exception:
                accumulated = Decimal("0")

            try:
                amount = DepreciationCalculator.monthly_amount(
                    method=method,
                    cost=asset.purchase_cost,
                    residual_value=residual,
                    useful_life_months=useful_life,
                    annual_rate_percent=annual_rate or Decimal("0"),
                    accumulated_depreciation=accumulated,
                )
                if amount > 0:
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"  [{asset.asset_code}] WOULD POST {amount} "
                            f"(method={method}, accum={accumulated})"
                        )
                    )
                else:
                    self.stdout.write(f"  [{asset.asset_code}] SKIP — fully depreciated")
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"  [{asset.asset_code}] ERROR — {e}"))

        self.stdout.write(self.style.NOTICE("\nDry run complete. No entries posted."))