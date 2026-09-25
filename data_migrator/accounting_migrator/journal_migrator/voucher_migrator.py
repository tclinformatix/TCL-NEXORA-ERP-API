"""
VoucherMigrator
Migrates Voucher → JournalEntry  and  VoucherDetail → JournalLine
using Django ORM for all new-DB writes; raw cursor for old-DB reads.

Account resolution chain:
  old AccountHeadId
    → old AccCode        (from Head1–Head5 + HeadGL cache)
    → new Account.code   (via COAMigrationMapper.get_new_code)
    → Account object     (via Django ORM lookup + local cache)
"""
from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from ...config import DataMigratorConfiguration
from ..coa_migrator.coa_mapper import COAMigrationMapper
from .journal_mapper import JournalMigrationMapper


class VoucherMigrator:
    """Migrates Voucher + VoucherDetail → JournalEntry + JournalLine."""

    def __init__(
        self,
        old_cursor,
        journal_mapper: JournalMigrationMapper,
        coa_mapper: COAMigrationMapper,
        config: DataMigratorConfiguration,
    ):
        self.old_cursor = old_cursor
        self.journal_mapper = journal_mapper
        self.coa_mapper = coa_mapper
        self.config = config

        self._company = None
        self._default_currency = None
        self._default_cost_center = None

        # old AccountHeadId (int) → old AccCode (str)
        self._old_account_code_cache: Dict[int, str] = {}
        # new Account.code (str) → Account ORM object
        self._account_obj_cache: Dict[str, Any] = {}

        self.stats: Dict[str, int] = {
            'total': 0,
            'migrated': 0,
            'skipped': 0,
            'failed': 0,
            'journal_entries': 0,
            'journal_lines': 0,
            'accounts_not_found': 0,
            'lines_skipped_no_account': 0,
        }

    # ─── Lazy-loaded Django objects ───────────────────────────────────────────

    def _get_company(self):
        if self._company is None:
            from snapshot.models import CompanyModelSnapShot
            self._company = CompanyModelSnapShot.objects.get(pk=self.config.COMPANY_ID_NEW)
        return self._company

    def _get_default_currency(self):
        if self._default_currency is not None:
            return self._default_currency
        from accounting.models import CompanyAccountingConfig, Currency
        try:
            cfg = CompanyAccountingConfig.objects.get(company_id=self.config.COMPANY_ID_NEW)
            if cfg.currency:
                self._default_currency = cfg.currency
                return self._default_currency
        except CompanyAccountingConfig.DoesNotExist:
            pass
        self._default_currency = Currency.objects.filter(
            company_id=self.config.COMPANY_ID_NEW
        ).first()
        return self._default_currency

    def _get_default_cost_center(self):
        """
        Return the first CostCenter associated with this company.
        JournalLine.cost_center is NOT NULL so we need a fallback.
        """
        if self._default_cost_center is not None:
            return self._default_cost_center
        from cost_center.models import CostCenter
        cc = CostCenter.objects.filter(
            cost_center_type__company_id=self.config.COMPANY_ID_NEW
        ).first()
        if cc:
            self._default_cost_center = cc
            print(f"  ℹ  Default cost center: {cc.cost_center_name}")
        else:
            print(f"  ⚠  No cost center found for company {self.config.COMPANY_ID_NEW}")
        return self._default_cost_center

    # ─── Old account code cache ───────────────────────────────────────────────

    def _load_old_account_codes(self) -> None:
        """Populate cache from Head1–Head5 + HeadGL in the old MSSQL DB."""
        print("  ℹ  Loading old account code cache from Head tables…")
        total = 0
        for layer in range(1, 6):
            try:
                self.old_cursor.execute(
                    f"SELECT Id, AccCode FROM Head{layer} "
                    f"WHERE CompanyId = {self.config.COMPANY_ID_OLD}"
                )
                for acc_id, acc_code in self.old_cursor.fetchall():
                    if acc_code:
                        self._old_account_code_cache[acc_id] = str(acc_code).strip()
                        total += 1
            except Exception as e:
                print(f"    ⚠  Head{layer}: {e}")
        try:
            self.old_cursor.execute(
                f"SELECT Id, AccCode FROM HeadGL "
                f"WHERE CompanyId = {self.config.COMPANY_ID_OLD}"
            )
            for acc_id, acc_code in self.old_cursor.fetchall():
                if acc_code:
                    self._old_account_code_cache[acc_id] = str(acc_code).strip()
                    total += 1
        except Exception as e:
            print(f"    ⚠  HeadGL: {e}")
        print(f"  ✅ Cached {total} old account codes")

    # ─── Account resolution ───────────────────────────────────────────────────

    def _get_account(self, old_head_id: int):
        """Return Account object for old AccountHeadId, or None."""
        from accounting.models import Account

        old_code = self._old_account_code_cache.get(old_head_id)
        if not old_code:
            return None

        new_code = self.coa_mapper.get_new_code(old_code)
        if not new_code:
            return None

        if new_code in self._account_obj_cache:
            return self._account_obj_cache[new_code]

        acc = Account.objects.filter(
            company_id=self.config.COMPANY_ID_NEW, code=new_code
        ).first()
        if acc:
            self._account_obj_cache[new_code] = acc
        return acc

    # ─── Fiscal period ────────────────────────────────────────────────────────

    def _get_or_create_fiscal_period(self, voucher_date: date):
        """Return FiscalPeriod covering voucher_date; create year + period if needed."""
        from accounting.models import FiscalPeriod, FiscalYear

        company = self._get_company()

        # Try to find existing period
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=company,
            start_date__lte=voucher_date,
            end_date__gte=voucher_date,
        ).first()
        if period:
            return period

        year = voucher_date.year
        month = voucher_date.month

        # Find fiscal year by date range — NOT by start_date year, because a fiscal
        # year may start mid-year (e.g. 2026-07-20 to 2027-07-20) and a voucher
        # dated 2026-01-01 would fall in a DIFFERENT fiscal year.
        fy = FiscalYear.objects.filter(
            company=company,
            start_date__lte=voucher_date,
            end_date__gte=voucher_date,
        ).first()
        if not fy:
            fy = FiscalYear.objects.create(
                company=company,
                start_date=date(year, 1, 1),
                end_date=date(year, 12, 31),
                is_active=False,
                is_closed=False,
            )
            print(f"    ℹ  Created FiscalYear {year}-01-01 to {year}-12-31")

        # Clamp the period start/end to the fiscal year bounds so the model
        # validator never rejects it (e.g. FY starts July 20; first period
        # start should be July 20, not July 1).
        last_day = monthrange(year, month)[1]
        period_start = max(date(year, month, 1), fy.start_date)
        period_end = min(date(year, month, last_day), fy.end_date)

        period_name = f"{period_start.year}-{period_start.month:02d}"
        # Idempotency: another thread/run may have created it already
        existing = FiscalPeriod.objects.filter(
            fiscal_year=fy, start_date=period_start
        ).first()
        if existing:
            return existing

        period = FiscalPeriod.objects.create(
            fiscal_year=fy,
            name=period_name,
            start_date=period_start,
            end_date=period_end,
            status='OPEN',
        )
        print(f"    ℹ  Created FiscalPeriod {period_name} ({period_start} – {period_end})")
        return period

    # ─── Journal sequence ─────────────────────────────────────────────────────

    def _update_journal_sequence(self, journal_obj, period_key: int, current_no: int) -> None:
        from accounting.models import JournalSequence

        seq, created = JournalSequence.objects.get_or_create(
            journal=journal_obj,
            defaults={'reset': 'MONTH', 'current_no': current_no, 'last_reset_year': period_key},
        )
        if not created:
            if period_key > seq.last_reset_year or (
                period_key == seq.last_reset_year and current_no > seq.current_no
            ):
                seq.current_no = current_no
                seq.last_reset_year = period_key
                seq.save(update_fields=['current_no', 'last_reset_year'])

    # ─── Voucher number parsing ───────────────────────────────────────────────

    @staticmethod
    def _parse_voucher_no(voucher_no: str) -> Dict[str, Any]:
        """Parse 'CPV-2502-0001' → {prefix, period_key, current_no}."""
        try:
            parts = voucher_no.split('-')
            if len(parts) == 3:
                return {
                    'prefix': parts[0],
                    'period_key': int(parts[1]),
                    'current_no': int(parts[2]),
                }
        except Exception:
            pass
        return {'prefix': '', 'period_key': 0, 'current_no': 0}

    # ─── Old DB fetch ─────────────────────────────────────────────────────────

    def fetch_old_vouchers(self) -> List[Dict[str, Any]]:
        query = f"""
            SELECT *
            FROM Voucher
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
              AND IsActive = '1'
            ORDER BY VoucherId
        """
        print(f"\n🔍 Fetching Voucher records…")
        self.old_cursor.execute(query)
        cols = [c[0] for c in self.old_cursor.description]
        results = [dict(zip(cols, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} Voucher records")
        return results

    def _fetch_voucher_details(self, voucher_id: int) -> List[Dict[str, Any]]:
        self.old_cursor.execute(
            f"SELECT * FROM VoucherDetail "
            f"WHERE VoucherId = {voucher_id} AND IsActive = '1' "
            f"ORDER BY VoucherDetailId"
        )
        cols = [c[0] for c in self.old_cursor.description]
        return [dict(zip(cols, row)) for row in self.old_cursor.fetchall()]

    # ─── Single voucher migration ─────────────────────────────────────────────

    def migrate_voucher(self, old_voucher: Dict[str, Any]) -> Optional[str]:
        """Migrate one Voucher → JournalEntry + its VoucherDetails → JournalLines."""
        from accounting.models import Journal, JournalEntry, JournalLine

        old_id = old_voucher['VoucherId']

        # Already migrated?
        if self.journal_mapper.has_voucher_mapping(old_id):
            self.stats['skipped'] += 1
            return self.journal_mapper.get_voucher_uuid(old_id)

        try:
            # ── Resolve Journal ──────────────────────────────────────────
            voucher_type_id = old_voucher.get('VoucherTypeId')
            journal_uuid = self.journal_mapper.get_journal_uuid(voucher_type_id)
            if not journal_uuid:
                print(f"  ❌ Voucher {old_id}: no journal mapping for VoucherTypeId={voucher_type_id}")
                self.stats['failed'] += 1
                return None
            journal_obj = Journal.objects.get(pk=journal_uuid)

            # ── Date ────────────────────────────────────────────────────
            voucher_date = old_voucher.get('VoucherDate')
            if not voucher_date:
                print(f"  ❌ Voucher {old_id}: no VoucherDate")
                self.stats['failed'] += 1
                return None
            if hasattr(voucher_date, 'date'):          # datetime → date
                voucher_date = voucher_date.date()

            # ── Currency ─────────────────────────────────────────────────
            currency = self._get_default_currency()
            if not currency:
                print(f"  ❌ Voucher {old_id}: no currency")
                self.stats['failed'] += 1
                return None

            # ── Fiscal period ─────────────────────────────────────────────
            period = self._get_or_create_fiscal_period(voucher_date)

            # ── Voucher number ────────────────────────────────────────────
            voucher_no = (old_voucher.get('VoucherNo') or '').strip()
            parsed = self._parse_voucher_no(voucher_no)

            company = self._get_company()

            # ── Create JournalEntry ───────────────────────────────────────
            entry = JournalEntry.objects.create(
                company=company,
                journal=journal_obj,
                date=voucher_date,
                period=period,
                doc_no=voucher_no,
                status='POSTED',
                reference=(old_voucher.get('ChqNo') or '').strip(),
                narration=(old_voucher.get('Narration') or '').strip(),
                currency=currency,
                can_resubmit=False,
            )

            # ── Update JournalSequence ────────────────────────────────────
            if parsed['period_key'] > 0 and parsed['current_no'] > 0:
                self._update_journal_sequence(journal_obj, parsed['period_key'], parsed['current_no'])

            # ── Migrate VoucherDetail → JournalLine ───────────────────────
            details = self._fetch_voucher_details(old_id)
            lines_created = 0

            default_cc = self._get_default_cost_center()

            for detail in details:
                old_head_id = detail.get('AccountHeadId')
                if not old_head_id:
                    continue

                account = self._get_account(old_head_id)
                if not account:
                    self.stats['accounts_not_found'] += 1
                    self.stats['lines_skipped_no_account'] += 1
                    continue

                if not default_cc:
                    # Can't create a line without a cost center
                    self.stats['lines_skipped_no_account'] += 1
                    continue

                debit = Decimal(str(detail.get('DebitAmount') or 0))
                credit = Decimal(str(detail.get('CreditAmount') or 0))

                # JournalLine.save() auto-assigns line_no; pass 0 as placeholder
                JournalLine.objects.create(
                    entry=entry,
                    line_no=0,          # overridden by JournalLine.save()
                    account=account,
                    cost_center=default_cc,
                    description=(detail.get('Particular') or '').strip(),
                    debit=debit,
                    credit=credit,
                )
                lines_created += 1
                self.stats['journal_lines'] += 1

            self.journal_mapper.add_voucher_mapping(old_id, entry.id)
            print(f"  ✅ Voucher {old_id} → {entry.id}  ({lines_created} lines)")
            self.stats['migrated'] += 1
            self.stats['journal_entries'] += 1
            return str(entry.id)

        except Exception as exc:
            print(f"  ❌ Voucher {old_id}: {exc}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    # ─── Batch migration ──────────────────────────────────────────────────────

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        batch_size = batch_size or self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("🔄 STEP 2/2 — VOUCHER MIGRATION  (Voucher → JournalEntry + Lines)")
        print("=" * 70)

        if not self._get_default_currency():
            print("❌ Aborted: no currency for company")
            return

        if not self._get_default_cost_center():
            print("⚠  Warning: no cost center found — journal lines will be skipped")

        self._load_old_account_codes()

        vouchers = self.fetch_old_vouchers()
        self.stats['total'] = len(vouchers)
        if not vouchers:
            print("⚠  No Voucher records found")
            return

        total_batches = (len(vouchers) + batch_size - 1) // batch_size
        for bn in range(total_batches):
            start = bn * batch_size
            end = min(start + batch_size, len(vouchers))
            batch = vouchers[start:end]
            print(f"\n📦 Batch {bn + 1}/{total_batches}  ({start + 1}–{end})")
            print("-" * 70)
            for v in batch:
                self.migrate_voucher(v)

        self._print_stats()

    # ─── Stats ────────────────────────────────────────────────────────────────

    def _print_stats(self) -> None:
        s = self.stats
        print("\n" + "=" * 70)
        print("📊 VOUCHER MIGRATION STATS")
        print("=" * 70)
        print(f"  Total Vouchers:       {s['total']}")
        print(f"  ✅ Migrated:          {s['migrated']}")
        print(f"  ⭐ Skipped:           {s['skipped']}")
        print(f"  ❌ Failed:            {s['failed']}")
        print(f"  Journal Entries:      {s['journal_entries']}")
        print(f"  Journal Lines:        {s['journal_lines']}")
        print(f"  Accounts Not Found:   {s['accounts_not_found']}")
        print(f"  Lines Skipped:        {s['lines_skipped_no_account']}")
        if s['total']:
            rate = (s['migrated'] + s['skipped']) / s['total'] * 100
            print(f"  Success Rate:         {rate:.1f}%")
        print("=" * 70)
