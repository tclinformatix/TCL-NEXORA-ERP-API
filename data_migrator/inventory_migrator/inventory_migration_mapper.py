"""
Inventory Migration Mapper
Persists old_id → new_uuid mappings for inventory entities:
  units, categories, subcategories, items, warehouses
"""
import json
import uuid
from typing import Dict, Optional, Any
from pathlib import Path


class InventoryMigrationMapper:
    """Manages ID mappings for the inventory migration pipeline."""

    ENTITY_TYPES = ('units', 'categories', 'subcategories', 'items', 'warehouses')

    def __init__(self, mapping_file_path: str = 'data_migrator/mappings/inventory_mappings.json'):
        self.mapping_file_path = Path(mapping_file_path)
        self.mappings: Dict[str, Dict[str, str]] = {et: {} for et in self.ENTITY_TYPES}
        self._load_mappings()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _load_mappings(self) -> None:
        """Load existing mappings from JSON file if it exists."""
        if self.mapping_file_path.exists():
            try:
                with open(self.mapping_file_path, 'r') as f:
                    loaded = json.load(f)
                for key in self.mappings:
                    if key in loaded:
                        self.mappings[key] = loaded[key]
                print(f"✅ Loaded inventory mappings from {self.mapping_file_path}")
                self._print_stats()
            except Exception as e:
                print(f"⚠️  Error loading inventory mappings: {e}. Starting fresh.")
        else:
            print(f"ℹ️  No inventory mapping file found. Starting fresh.")

    def save(self) -> None:
        """Persist current mappings to JSON file."""
        try:
            self.mapping_file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.mapping_file_path, 'w') as f:
                json.dump(self.mappings, f, indent=2)
            print(f"💾 Inventory mappings saved to {self.mapping_file_path}")
        except Exception as e:
            print(f"❌ Error saving inventory mappings: {e}")

    # ------------------------------------------------------------------
    # Core mapping operations
    # ------------------------------------------------------------------

    def add_mapping(self, entity_type: str, old_id: Any, new_uuid: uuid.UUID) -> None:
        if entity_type not in self.mappings:
            raise ValueError(f"Invalid entity type: {entity_type}. Valid: {self.ENTITY_TYPES}")
        self.mappings[entity_type][str(old_id)] = str(new_uuid)

    def get_new_uuid(self, entity_type: str, old_id: Any) -> Optional[uuid.UUID]:
        if entity_type not in self.mappings:
            return None
        uuid_str = self.mappings[entity_type].get(str(old_id))
        return uuid.UUID(uuid_str) if uuid_str else None

    def has_mapping(self, entity_type: str, old_id: Any) -> bool:
        return self.get_new_uuid(entity_type, old_id) is not None

    # ------------------------------------------------------------------
    # Convenience helpers
    # ------------------------------------------------------------------

    def get_unit_uuid(self, old_id: Any) -> Optional[uuid.UUID]:
        return self.get_new_uuid('units', old_id)

    def get_category_uuid(self, old_id: Any) -> Optional[uuid.UUID]:
        return self.get_new_uuid('categories', old_id)

    def get_subcategory_uuid(self, old_id: Any) -> Optional[uuid.UUID]:
        return self.get_new_uuid('subcategories', old_id)

    def get_item_uuid(self, old_id: Any) -> Optional[uuid.UUID]:
        return self.get_new_uuid('items', old_id)

    def get_warehouse_uuid(self, old_id: Any) -> Optional[uuid.UUID]:
        return self.get_new_uuid('warehouses', old_id)

    # ------------------------------------------------------------------
    # Stats / Utilities
    # ------------------------------------------------------------------

    def get_statistics(self) -> Dict[str, int]:
        return {et: len(self.mappings[et]) for et in self.ENTITY_TYPES}

    def _print_stats(self) -> None:
        print("\n📊 Inventory Mapping Statistics:")
        for et, count in self.get_statistics().items():
            print(f"  • {et}: {count} records")
        print()
