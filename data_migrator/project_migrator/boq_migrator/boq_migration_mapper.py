"""
BOQ Migration Mapper
Tracks old → new ID mappings for:
  project_works  : old_order_master_id (int) → project_work_id (str, char PK)
  boq_headers    : old_order_master_id (int) → boq_header_pk  (int, stored as str)
  boq_line_items : old_order_detail_id (int) → line_item_pk   (int, stored as str)
  budget_headers : boq_line_item_pk_str      → budget_header_uuid (str)
  budget_lines   : old_bom_id (int)          → budget_line_uuid   (str)
"""
import json
from pathlib import Path

ENTITY_TYPES = ('project_works', 'boq_headers', 'boq_line_items', 'budget_headers', 'budget_lines')


class BOQMigrationMapper:
    def __init__(self, mapping_file_path: str):
        self.mapping_file_path = Path(mapping_file_path)
        self.mappings = self._load()

    def _load(self) -> dict:
        if self.mapping_file_path.exists():
            try:
                data = json.loads(self.mapping_file_path.read_text())
                for entity in ENTITY_TYPES:
                    data.setdefault(entity, {})
                return data
            except Exception:
                pass
        return {entity: {} for entity in ENTITY_TYPES}

    def save(self) -> None:
        self.mapping_file_path.parent.mkdir(parents=True, exist_ok=True)
        self.mapping_file_path.write_text(json.dumps(self.mappings, indent=2))

    # ------------------------------------------------------------------
    # project_works
    # ------------------------------------------------------------------
    def has_project_work(self, old_id) -> bool:
        return str(old_id) in self.mappings['project_works']

    def get_project_work(self, old_id):
        return self.mappings['project_works'].get(str(old_id))

    def add_project_work(self, old_id, project_work_id: str) -> None:
        self.mappings['project_works'][str(old_id)] = str(project_work_id)

    # ------------------------------------------------------------------
    # boq_headers  (integer PK stored as string)
    # ------------------------------------------------------------------
    def has_boq_header(self, old_id) -> bool:
        return str(old_id) in self.mappings['boq_headers']

    def get_boq_header_pk(self, old_id):
        v = self.mappings['boq_headers'].get(str(old_id))
        return int(v) if v is not None else None

    def add_boq_header(self, old_id, header_pk: int) -> None:
        self.mappings['boq_headers'][str(old_id)] = str(header_pk)

    # ------------------------------------------------------------------
    # boq_line_items  (integer PK stored as string)
    # ------------------------------------------------------------------
    def has_boq_line_item(self, old_detail_id) -> bool:
        return str(old_detail_id) in self.mappings['boq_line_items']

    def get_boq_line_item_pk(self, old_detail_id):
        v = self.mappings['boq_line_items'].get(str(old_detail_id))
        return int(v) if v is not None else None

    def add_boq_line_item(self, old_detail_id, line_pk: int) -> None:
        self.mappings['boq_line_items'][str(old_detail_id)] = str(line_pk)

    # ------------------------------------------------------------------
    # budget_headers  (keyed by boq_line_item_pk as str → UUID str)
    # ------------------------------------------------------------------
    def has_budget_header(self, boq_line_item_pk: int) -> bool:
        return str(boq_line_item_pk) in self.mappings['budget_headers']

    def get_budget_header_uuid(self, boq_line_item_pk: int):
        return self.mappings['budget_headers'].get(str(boq_line_item_pk))

    def add_budget_header(self, boq_line_item_pk: int, budget_uuid: str) -> None:
        self.mappings['budget_headers'][str(boq_line_item_pk)] = str(budget_uuid)

    # ------------------------------------------------------------------
    # budget_lines  (old_bom_id → UUID str)
    # ------------------------------------------------------------------
    def has_budget_line(self, old_bom_id) -> bool:
        return str(old_bom_id) in self.mappings['budget_lines']

    def get_budget_line_uuid(self, old_bom_id):
        return self.mappings['budget_lines'].get(str(old_bom_id))

    def add_budget_line(self, old_bom_id, line_uuid: str) -> None:
        self.mappings['budget_lines'][str(old_bom_id)] = str(line_uuid)
