"""
Requisition Migration Mapper
Persists old_id → new_uuid mappings for:
  - requisitions            : RequisitionId → Requisition UUID
  - requisition_line_items  : ReqItemDetailId → RequisitionLineItem UUID
  - consumption_updates     : budget_line_uuid → {total_added, requisitions:[...]}

Integer PKs (RequisitionId, ReqItemDetailId) are stored as strings in JSON.
"""
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path


class RequisitionMigrationMapper:
    ENTITY_TYPES = ('requisitions', 'requisition_line_items', 'consumption_updates')

    def __init__(self, mapping_file_path: str):
        self.mapping_file_path = mapping_file_path
        self.mappings: dict = {k: {} for k in self.ENTITY_TYPES}
        self._load()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _load(self) -> None:
        path = Path(self.mapping_file_path)
        if path.exists():
            try:
                loaded = json.loads(path.read_text())
                for k in self.ENTITY_TYPES:
                    if k in loaded:
                        self.mappings[k] = loaded[k]
                print(f"  [ReqMapper] Loaded mappings: "
                      f"reqs={len(self.mappings['requisitions'])}, "
                      f"items={len(self.mappings['requisition_line_items'])}, "
                      f"consumption={len(self.mappings['consumption_updates'])}")
            except Exception as exc:
                print(f"  [ReqMapper] Warning: could not load {path}: {exc}")

    def save(self) -> None:
        path = Path(self.mapping_file_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.mappings, indent=2))

    # ------------------------------------------------------------------
    # Requisitions
    # ------------------------------------------------------------------

    def has_requisition(self, old_id) -> bool:
        return str(old_id) in self.mappings['requisitions']

    def add_requisition(self, old_id, uuid_str: str) -> None:
        self.mappings['requisitions'][str(old_id)] = uuid_str

    def get_requisition_uuid(self, old_id) -> str | None:
        return self.mappings['requisitions'].get(str(old_id))

    # ------------------------------------------------------------------
    # Line items
    # ------------------------------------------------------------------

    def has_line_item(self, old_id) -> bool:
        return str(old_id) in self.mappings['requisition_line_items']

    def add_line_item(self, old_id, uuid_str: str) -> None:
        self.mappings['requisition_line_items'][str(old_id)] = uuid_str

    def get_line_item_uuid(self, old_id) -> str | None:
        return self.mappings['requisition_line_items'].get(str(old_id))

    # ------------------------------------------------------------------
    # Consumption tracking
    # ------------------------------------------------------------------

    def has_consumption_update(self, budget_line_uuid: str, req_id) -> bool:
        entry = self.mappings['consumption_updates'].get(budget_line_uuid)
        if not entry:
            return False
        return any(str(r['requisition_id']) == str(req_id)
                   for r in entry.get('requisitions', []))

    def add_consumption_update(self, budget_line_uuid: str, req_id, qty: Decimal) -> None:
        if budget_line_uuid not in self.mappings['consumption_updates']:
            self.mappings['consumption_updates'][budget_line_uuid] = {
                'total_added': '0',
                'requisitions': [],
            }
        entry = self.mappings['consumption_updates'][budget_line_uuid]
        entry['total_added'] = str(Decimal(entry['total_added']) + qty)
        entry['requisitions'].append({
            'requisition_id': str(req_id),
            'quantity': str(qty),
        })

    def get_all_consumption_updates(self) -> dict:
        return self.mappings['consumption_updates']
