"""
JournalMigrationOrchestrator
Coordinates the full journal migration in two ordered steps:
  Step 1 — VoucherType  → Journal          (JournalMigrator)
  Step 2 — Voucher      → JournalEntry + JournalLine  (VoucherMigrator)

Only the old-DB connection is passed in; new-DB writes go through Django ORM.
"""
import os
from datetime import datetime
from typing import Optional

from ...config import DataMigratorConfiguration
from ..coa_migrator.coa_mapper import COAMigrationMapper
from .journal_mapper import JournalMigrationMapper
from .journal_migrator import JournalMigrator
from .voucher_migrator import VoucherMigrator


class JournalMigrationOrchestrator:
    """Orchestrates Journal + Voucher migration from KGeCom → Nexora ERP."""

    def __init__(self, old_connection):
        self.old_connection = old_connection
        self.old_cursor = old_connection.cursor()

        self.config = DataMigratorConfiguration()

        # Build file paths from config
        journal_map_path = os.path.join(
            self.config.MAPPING_FOLDER_PATH,
            self.config.JOURNAL_MAPPING_FILE,
        )
        coa_map_path = os.path.join(
            self.config.MAPPING_FOLDER_PATH,
            self.config.COA_MAPPING_FILE,
        )

        # Mappers
        self.mapper = JournalMigrationMapper(journal_map_path)
        self.coa_mapper = COAMigrationMapper(coa_map_path)
        self.coa_mapper.load_mappings()

        # Migrators (share the same old cursor + mappers)
        self.journal_migrator = JournalMigrator(
            self.old_cursor, self.mapper, self.config
        )
        self.voucher_migrator = VoucherMigrator(
            self.old_cursor, self.mapper, self.coa_mapper, self.config
        )

    # ─── Public entry points ──────────────────────────────────────────────────

    def run_migration(self, batch_size: Optional[int] = None) -> None:
        """Full migration: Journals first, then Vouchers."""
        start = datetime.now()
        bs = batch_size or self.config.BATCH_SIZE

        print("\n" + "=" * 80)
        print("🚀  JOURNAL MIGRATION  —  KGeCom → Nexora ERP")
        print("=" * 80)
        print(f"  Started:     {start:%Y-%m-%d %H:%M:%S}")
        print(f"  Company new: {self.config.COMPANY_ID_NEW}")
        print(f"  Company old: {self.config.COMPANY_ID_OLD}")
        print(f"  Batch size:  {bs}")
        print("=" * 80)

        try:
            # ── Step 1: VoucherType → Journal ──────────────────────────
            self.journal_migrator.migrate_all(bs)
            self.mapper.save_mappings()

            # ── Step 2: Voucher → JournalEntry + Lines ─────────────────
            self.voucher_migrator.migrate_all(bs)
            self.mapper.save_mappings()

        except Exception as exc:
            print(f"\n❌ Migration failed: {exc}")
            import traceback; traceback.print_exc()
            raise
        finally:
            # Always persist whatever was mapped so far
            try:
                self.mapper.save_mappings()
            except Exception:
                pass

        end = datetime.now()
        self._print_summary(start, end)

    def run_journals_only(self, batch_size: Optional[int] = None) -> None:
        """Migrate only VoucherType → Journal."""
        self.journal_migrator.migrate_all(batch_size)
        self.mapper.save_mappings()

    def run_vouchers_only(self, batch_size: Optional[int] = None) -> None:
        """Migrate only Voucher → JournalEntry + Lines (journals must already be migrated)."""
        self.voucher_migrator.migrate_all(batch_size)
        self.mapper.save_mappings()

    def get_stats(self) -> dict:
        return {
            'journals': self.journal_migrator.stats,
            'vouchers': self.voucher_migrator.stats,
        }

    def cleanup(self) -> None:
        try:
            self.old_cursor.close()
            self.old_connection.close()
        except Exception:
            pass

    # ─── Summary ──────────────────────────────────────────────────────────────

    def _print_summary(self, start: datetime, end: datetime) -> None:
        duration = end - start
        js = self.journal_migrator.stats
        vs = self.voucher_migrator.stats

        print("\n" + "=" * 80)
        print("✅  JOURNAL MIGRATION COMPLETED")
        print("=" * 80)
        print(f"  Duration: {duration}")

        print(f"\n  Step 1 — Journals (VoucherType → Journal):")
        print(f"    Migrated : {js['migrated']:>6}  "
              f"Skipped: {js['skipped']:>6}  "
              f"Failed: {js['failed']:>6}")

        print(f"\n  Step 2 — Vouchers (Voucher → JournalEntry + Lines):")
        print(f"    Migrated : {vs['migrated']:>6}  "
              f"Skipped: {vs['skipped']:>6}  "
              f"Failed: {vs['failed']:>6}")
        print(f"    Entries  : {vs['journal_entries']:>6}  "
              f"Lines:   {vs['journal_lines']:>6}")
        print(f"    Accounts not found: {vs['accounts_not_found']:>6}")

        total = js['total'] + vs['total']
        done = js['migrated'] + js['skipped'] + vs['migrated'] + vs['skipped']
        if total:
            print(f"\n  Overall success rate: {done / total * 100:.1f}%")

        print("=" * 80 + "\n")
