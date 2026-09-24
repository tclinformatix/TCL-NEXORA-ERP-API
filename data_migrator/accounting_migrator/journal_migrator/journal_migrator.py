"""
JournalMigrator
Migrates VoucherType records from the old KGeCom MSSQL database into
the Nexora ERP Journal model using Django ORM.

Old DB:  VoucherType  (VoucherTypeId, Name, Code, IsBankOrCash, CompanyId, IsActive)
New DB:  accounting_journal
"""
import re
from typing import Any, Dict, List, Optional

from ...config import DataMigratorConfiguration
from .journal_mapper import JournalMigrationMapper


class JournalMigrator:
    """Migrates VoucherType → Journal."""

    # keyword → CATEGORY  (checked in order; first match wins)
    _CATEGORY_KEYWORDS: List[tuple] = [
        ('bank',     'BANK'),
        ('cash',     'CASH'),
        ('sales',    'SALES'),
        ('sale',     'SALES'),
        ('purchase', 'PURCHASE'),
        ('buy',      'PURCHASE'),
        ('payroll',  'PAYROLL'),
        ('salary',   'PAYROLL'),
    ]

    def __init__(
        self,
        old_cursor,
        mapper: JournalMigrationMapper,
        config: DataMigratorConfiguration,
    ):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config

        self._company = None
        self._default_currency = None

        self.stats: Dict[str, int] = {
            'total': 0,
            'migrated': 0,
            'skipped': 0,
            'failed': 0,
            'currency_not_found': 0,
        }

    # ─── Django helpers ───────────────────────────────────────────────────────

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
                print(f"  ℹ  Default currency: {cfg.currency.code}")
                return self._default_currency
        except CompanyAccountingConfig.DoesNotExist:
            pass

        # Fallback: any currency for this company
        currency = Currency.objects.filter(company_id=self.config.COMPANY_ID_NEW).first()
        if currency:
            self._default_currency = currency
            print(f"  ⚠  Fallback currency: {currency.code}")
        else:
            print(f"  ❌ No currency found for company {self.config.COMPANY_ID_NEW}")
        return self._default_currency

    # ─── Category detection ───────────────────────────────────────────────────

    def _determine_category(self, name: str, is_bank_or_cash: bool) -> str:
        if is_bank_or_cash:
            return 'BANK' if 'bank' in name.lower() else 'CASH'
        name_lower = name.lower()
        for keyword, category in self._CATEGORY_KEYWORDS:
            if keyword in name_lower:
                return category
        return 'GENERAL'

    # ─── Old DB fetch ─────────────────────────────────────────────────────────

    def fetch_old_journals(self) -> List[Dict[str, Any]]:
        query = f"""
            SELECT *
            FROM VoucherType
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY VoucherTypeId
        """
        print(f"\n🔍 Fetching VoucherType records…")
        self.old_cursor.execute(query)
        cols = [c[0] for c in self.old_cursor.description]
        results = [dict(zip(cols, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} VoucherType records")
        return results

    # ─── Single record ────────────────────────────────────────────────────────

    def migrate_journal(self, old_journal: Dict[str, Any]) -> Optional[str]:
        """Migrate one VoucherType → Journal. Returns new UUID str or None."""
        from accounting.models import Journal, JournalSequence

        old_id = old_journal['VoucherTypeId']

        # Already done?
        if self.mapper.has_journal_mapping(old_id):
            self.stats['skipped'] += 1
            return self.mapper.get_journal_uuid(old_id)

        try:
            name = (old_journal.get('Name') or '').strip()
            code = (old_journal.get('Code') or '').strip() or f'JRNL{old_id}'
            is_bank_or_cash = bool(old_journal.get('IsBankOrCash', False))

            if not name:
                print(f"  ⚠  Skipping VoucherTypeId={old_id}: empty name")
                self.stats['failed'] += 1
                return None

            currency = self._get_default_currency()
            if not currency:
                print(f"  ⚠  Skipping VoucherTypeId={old_id}: no default currency")
                self.stats['currency_not_found'] += 1
                self.stats['failed'] += 1
                return None

            company = self._get_company()
            category = self._determine_category(name, is_bank_or_cash)

            # Idempotent: journal with same code already in new DB?
            existing = Journal.objects.filter(company=company, code=code).first()
            if existing:
                print(f"  ℹ  Journal '{code}' exists → mapping old {old_id} → {existing.id}")
                self.mapper.add_journal_mapping(old_id, existing.id)
                self.stats['skipped'] += 1
                return str(existing.id)

            # Sequence prefix: first 3 alphanumeric chars, uppercase
            seq_prefix = re.sub(r'[^A-Za-z0-9]', '', name.upper())[:3].ljust(3, 'X')

            journal = Journal.objects.create(
                company=company,
                code=code,
                name=name,
                category=category,
                allow_manual=True,
                sequence_prefix=seq_prefix,
                default_currency=currency,
            )

            # Ensure a JournalSequence row exists
            JournalSequence.objects.get_or_create(
                journal=journal,
                defaults={'reset': 'MONTH', 'current_no': 0, 'last_reset_year': 0},
            )

            self.mapper.add_journal_mapping(old_id, journal.id)
            print(f"  ✅ VoucherTypeId={old_id} → Journal {journal.id} | {code} [{category}]")
            self.stats['migrated'] += 1
            return str(journal.id)

        except Exception as exc:
            print(f"  ❌ VoucherTypeId={old_id}: {exc}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    # ─── Batch migration ──────────────────────────────────────────────────────

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        batch_size = batch_size or self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("🔄 STEP 1/2 — JOURNAL MIGRATION  (VoucherType → Journal)")
        print("=" * 70)

        if not self._get_default_currency():
            print("❌ Aborted: no default currency configured for company")
            return

        records = self.fetch_old_journals()
        self.stats['total'] = len(records)

        if not records:
            print("⚠  No VoucherType records found")
            return

        total_batches = (len(records) + batch_size - 1) // batch_size
        for bn in range(total_batches):
            batch = records[bn * batch_size : (bn + 1) * batch_size]
            print(f"\n📦 Batch {bn + 1}/{total_batches}")
            print("-" * 70)
            for rec in batch:
                self.migrate_journal(rec)

        self._print_stats()

    # ─── Stats ────────────────────────────────────────────────────────────────

    def _print_stats(self) -> None:
        s = self.stats
        print("\n" + "=" * 70)
        print("📊 JOURNAL MIGRATION STATS")
        print("=" * 70)
        print(f"  Total:             {s['total']}")
        print(f"  ✅ Migrated:       {s['migrated']}")
        print(f"  ⭐ Skipped:        {s['skipped']}")
        print(f"  ❌ Failed:         {s['failed']}")
        print(f"  ⚠  Currency N/A:  {s['currency_not_found']}")
        if s['total']:
            rate = (s['migrated'] + s['skipped']) / s['total'] * 100
            print(f"  Success rate:      {rate:.1f}%")
        print("=" * 70)
