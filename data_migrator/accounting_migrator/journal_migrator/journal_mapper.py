"""
JournalMigrationMapper
Tracks ID/UUID mappings for the journal migration:
  journals  : old VoucherTypeId (int) → new Journal.id (UUID str)
  vouchers  : old VoucherId (int)     → new JournalEntry.id (UUID str)
"""
import json
from pathlib import Path
from typing import Any, Dict, Optional


class JournalMigrationMapper:
    """Bidirectional mapper for KGeCom journals / vouchers → Nexora ERP."""

    ENTITY_TYPES = ('journals', 'vouchers')

    def __init__(self, mapping_file_path: str = 'data_migrator/mappings/migration_journal_mappings.json'):
        self.mapping_file_path = Path(mapping_file_path)
        self.mappings: Dict[str, Dict[str, str]] = {et: {} for et in self.ENTITY_TYPES}
        self.load_mappings()

    # ─── Persistence ──────────────────────────────────────────────────────────

    def load_mappings(self) -> None:
        if not self.mapping_file_path.exists():
            print(f"  ℹ  No existing journal mapping file at {self.mapping_file_path}")
            return
        try:
            with open(self.mapping_file_path, 'r') as f:
                data = json.load(f)
            for et in self.ENTITY_TYPES:
                if et in data:
                    self.mappings[et] = data[et]
            print(f"  ✅ Loaded journal mappings from {self.mapping_file_path}")
            self._print_stats()
        except Exception as e:
            print(f"  ⚠  Error loading journal mappings: {e}")

    def save_mappings(self) -> None:
        self.mapping_file_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(self.mapping_file_path, 'w') as f:
                json.dump(self.mappings, f, indent=2)
            print(f"  💾 Journal mappings saved → {self.mapping_file_path}")
        except Exception as e:
            print(f"  ❌ Error saving journal mappings: {e}")

    def _print_stats(self) -> None:
        for et, m in self.mappings.items():
            print(f"    • {et}: {len(m)} entries")

    def get_statistics(self) -> Dict[str, int]:
        return {et: len(m) for et, m in self.mappings.items()}

    # ─── Generic helpers ──────────────────────────────────────────────────────

    def _add(self, entity_type: str, old_id: Any, new_uuid: Any) -> None:
        self.mappings[entity_type][str(old_id)] = str(new_uuid)

    def _get(self, entity_type: str, old_id: Any) -> Optional[str]:
        return self.mappings[entity_type].get(str(old_id))

    def _has(self, entity_type: str, old_id: Any) -> bool:
        return str(old_id) in self.mappings[entity_type]

    # ─── Journal  (VoucherType → Journal) ─────────────────────────────────────

    def add_journal_mapping(self, old_id: Any, new_uuid: Any) -> None:
        self._add('journals', old_id, new_uuid)

    def get_journal_uuid(self, old_id: Any) -> Optional[str]:
        return self._get('journals', old_id)

    def has_journal_mapping(self, old_id: Any) -> bool:
        return self._has('journals', old_id)

    # ─── Voucher  (Voucher → JournalEntry) ────────────────────────────────────

    def add_voucher_mapping(self, old_id: Any, new_uuid: Any) -> None:
        self._add('vouchers', old_id, new_uuid)

    def get_voucher_uuid(self, old_id: Any) -> Optional[str]:
        return self._get('vouchers', old_id)

    def has_voucher_mapping(self, old_id: Any) -> bool:
        return self._has('vouchers', old_id)
