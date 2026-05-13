import json
from typing import Dict, Optional, Any
from pathlib import Path


class COAMigrationMapper:
    """
    Handles bidirectional mappings between old KGeCom COA and new Nexora ERP accounts.

    Tracks:
      - code_mappings : old AccCode (str) → new Account.code (str)
      - id_mappings   : old Id (int)      → new Account.pk (int)

    Persisting to a JSON file allows the migration to be safely resumed without
    re-creating accounts that were already migrated.
    """

    def __init__(self, mapping_file_path: str = 'data_migrator/mappings/coa_mappings.json'):
        self.mapping_file_path = Path(mapping_file_path)

        # old AccCode → new Account.code  (deduplication guard)
        self.code_mappings: Dict[str, str] = {}
        # old Id → new Account.pk  (parent resolution during migration)
        self.id_mappings: Dict[str, str] = {}

    # -----------------------------------------------------------------------
    # Persistence
    # -----------------------------------------------------------------------

    def load_mappings(self) -> Dict[str, str]:
        """
        Load persisted mappings from JSON.
        Returns code_mappings dict (used by COAMigrator to check already-migrated codes).
        Supports both the new nested format and the legacy flat format.
        """
        if self.mapping_file_path.exists():
            try:
                with open(self.mapping_file_path, 'r') as f:
                    data = json.load(f)

                if isinstance(data, dict) and 'code_mappings' in data:
                    # New nested format
                    self.code_mappings = data.get('code_mappings', {})
                    self.id_mappings = data.get('id_mappings', {})
                else:
                    # Legacy flat format: entire file is code_mappings
                    self.code_mappings = data
                    self.id_mappings = {}

                print(f"✅ Loaded existing COA mappings from {self.mapping_file_path}")
                self._print_stats()
                return self.code_mappings

            except Exception as e:
                print(f"⚠️  Error loading COA mappings: {e}. Starting fresh.")
        else:
            print("ℹ️  No existing COA mapping file found. A new one will be created after migration.")

        return {}

    def save_mappings(self) -> None:
        """Persist both mapping dicts to JSON."""
        try:
            self.mapping_file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.mapping_file_path, 'w') as f:
                json.dump(
                    {
                        'code_mappings': self.code_mappings,
                        'id_mappings': self.id_mappings,
                    },
                    f,
                    indent=2,
                )
            print(
                f"💾 COA mappings saved → {self.mapping_file_path} "
                f"({len(self.code_mappings)} code maps, {len(self.id_mappings)} id maps)"
            )
        except Exception as e:
            print(f"❌ Error saving COA mappings: {e}")

    # -----------------------------------------------------------------------
    # Code mappings  (old AccCode → new Account.code)
    # -----------------------------------------------------------------------

    def add_code_mapping(self, old_code: Any, new_code: Any) -> None:
        self.code_mappings[str(old_code)] = str(new_code)

    def get_new_code(self, old_code: Any) -> Optional[str]:
        return self.code_mappings.get(str(old_code))

    def has_code_mapping(self, old_code: Any) -> bool:
        return str(old_code) in self.code_mappings

    # -----------------------------------------------------------------------
    # ID mappings  (old Id → new Account.pk)
    # -----------------------------------------------------------------------

    def add_id_mapping(self, old_id: Any, new_pk: Any) -> None:
        self.id_mappings[str(old_id)] = str(new_pk)

    def get_new_pk(self, old_id: Any) -> Optional[int]:
        pk_str = self.id_mappings.get(str(old_id))
        return int(pk_str) if pk_str is not None else None

    def has_id_mapping(self, old_id: Any) -> bool:
        return str(old_id) in self.id_mappings

    # -----------------------------------------------------------------------
    # Stats / utilities
    # -----------------------------------------------------------------------

    def _print_stats(self) -> None:
        print(f"  • code_mappings : {len(self.code_mappings)} records")
        print(f"  • id_mappings   : {len(self.id_mappings)} records")

    def get_statistics(self) -> Dict[str, int]:
        return {
            'code_mappings': len(self.code_mappings),
            'id_mappings': len(self.id_mappings),
        }
