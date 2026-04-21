"""
Project Migration Mapper
Persists dual-table mappings for project / cost-center migration:
  cc_types     : old CostCenterTypeId → {project_type_uuid, cost_center_type_uuid}
  cost_centers : old CostCenterId     → {project_code, cost_center_uuid}

Also writes compatibility files consumed by the bank migration mapper:
  COST_CENTER_MAPPING_FILE  → {old_id: cost_center_uuid}  (flat)
  PROJECT_MAPPING_FILE      → {old_id: project_code}      (flat)
"""
import json
import uuid
from typing import Dict, Optional, Any, Tuple
from pathlib import Path


class ProjectMigrationMapper:
    """Manages dual-table ID mappings for the project / cost-center migration pipeline."""

    def __init__(self, mapping_file_path: str, cc_compat_file: str = None, proj_compat_file: str = None):
        self.mapping_file_path = Path(mapping_file_path)
        # Optional compatibility paths for the bank migrator
        self.cc_compat_path = Path(cc_compat_file) if cc_compat_file else None
        self.proj_compat_path = Path(proj_compat_file) if proj_compat_file else None

        self.mappings: Dict[str, Dict[str, Any]] = {
            'cc_types': {},     # str(old_id) → {"project_type_uuid": ..., "cost_center_type_uuid": ...}
            'cost_centers': {}, # str(old_id) → {"project_code": ..., "cost_center_uuid": ...}
        }
        self._load_mappings()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _load_mappings(self) -> None:
        if self.mapping_file_path.exists():
            try:
                with open(self.mapping_file_path, 'r') as f:
                    loaded = json.load(f)
                for key in self.mappings:
                    if key in loaded:
                        self.mappings[key] = loaded[key]
                print(f"✅ Loaded project mappings from {self.mapping_file_path}")
                self._print_stats()
            except Exception as e:
                print(f"⚠️  Error loading project mappings: {e}. Starting fresh.")
        else:
            print(f"ℹ️  No project mapping file found. Starting fresh.")

    def save(self) -> None:
        try:
            self.mapping_file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.mapping_file_path, 'w') as f:
                json.dump(self.mappings, f, indent=2)
            print(f"💾 Project mappings saved to {self.mapping_file_path}")
        except Exception as e:
            print(f"❌ Error saving project mappings: {e}")

        # Write flat compatibility files for the bank migration mapper
        self._write_compat_files()

    def _write_compat_files(self) -> None:
        """Write flat {old_id: uuid/code} files for the bank mapper to consume."""
        # Cost centers: old_id → cost_center_uuid
        if self.cc_compat_path:
            try:
                flat = {k: v['cost_center_uuid']
                        for k, v in self.mappings['cost_centers'].items()
                        if v.get('cost_center_uuid')}
                self.cc_compat_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.cc_compat_path, 'w') as f:
                    json.dump(flat, f, indent=2)
                print(f"💾 Cost-center compat file updated: {self.cc_compat_path}")
            except Exception as e:
                print(f"⚠️  Could not write CC compat file: {e}")

        # Projects: old_id → project_code
        if self.proj_compat_path:
            try:
                flat = {k: v['project_code']
                        for k, v in self.mappings['cost_centers'].items()
                        if v.get('project_code')}
                self.proj_compat_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.proj_compat_path, 'w') as f:
                    json.dump(flat, f, indent=2)
                print(f"💾 Project compat file updated: {self.proj_compat_path}")
            except Exception as e:
                print(f"⚠️  Could not write project compat file: {e}")

    def clear(self, entity_type: str = None) -> None:
        """Clear all or specific entity mappings and re-save."""
        if entity_type:
            if entity_type in self.mappings:
                self.mappings[entity_type] = {}
        else:
            for key in self.mappings:
                self.mappings[key] = {}
        self.save()

    # ------------------------------------------------------------------
    # CostCenterType (dual → ProjectType + CostCenterType)
    # ------------------------------------------------------------------

    def add_type_mapping(self, old_id: Any, project_type_uuid: uuid.UUID, cc_type_uuid: uuid.UUID) -> None:
        self.mappings['cc_types'][str(old_id)] = {
            'project_type_uuid': str(project_type_uuid),
            'cost_center_type_uuid': str(cc_type_uuid),
        }

    def get_type_mapping(self, old_id: Any) -> Optional[Dict[str, uuid.UUID]]:
        raw = self.mappings['cc_types'].get(str(old_id))
        if not raw:
            return None
        return {
            'project_type_uuid': uuid.UUID(raw['project_type_uuid']),
            'cost_center_type_uuid': uuid.UUID(raw['cost_center_type_uuid']),
        }

    def has_type_mapping(self, old_id: Any) -> bool:
        return str(old_id) in self.mappings['cc_types']

    # ------------------------------------------------------------------
    # CostCenter (dual → Project + CostCenter)
    # ------------------------------------------------------------------

    def add_center_mapping(self, old_id: Any, project_code: str, cc_uuid: uuid.UUID) -> None:
        self.mappings['cost_centers'][str(old_id)] = {
            'project_code': project_code,
            'cost_center_uuid': str(cc_uuid),
        }

    def get_center_mapping(self, old_id: Any) -> Optional[Dict]:
        raw = self.mappings['cost_centers'].get(str(old_id))
        if not raw:
            return None
        return {
            'project_code': raw['project_code'],
            'cost_center_uuid': uuid.UUID(raw['cost_center_uuid']),
        }

    def has_center_mapping(self, old_id: Any) -> bool:
        return str(old_id) in self.mappings['cost_centers']

    # ------------------------------------------------------------------
    # Stats / Utilities
    # ------------------------------------------------------------------

    def get_statistics(self) -> Dict[str, int]:
        return {k: len(v) for k, v in self.mappings.items()}

    def _print_stats(self) -> None:
        print("\n📊 Project Mapping Statistics:")
        for k, count in self.get_statistics().items():
            print(f"  • {k}: {count} records")
        print()
