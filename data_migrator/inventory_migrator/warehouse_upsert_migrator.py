"""
Wave 2d — Erp.StockInfo → Warehouse.

The old menu calls ``Erp.StockInfo`` "Project Location"; 10 rows for
CompanyId = 2. Nexora's ``Warehouse`` carries optional ``project`` and
``cost_center`` links that the old table has no column for, so they are
resolved by **exact name match** against the cost centres migrated in wave 2b
('Kendua Netrokona', 'Dummy Project', 'Test Tcl Info' all match). Anything that
does not match exactly keeps a null ``cost_center`` and is reported — no fuzzy
guessing — but is given the company's default **project**, because a warehouse
without one is invisible in every stock list and the UI makes it mandatory.

``StockType`` is 'D' on 5 rows and NULL on the other 5. The existing
``STOCK_TYPE_MAPPING`` covers 'D' and '' but not NULL, so a NULL would have
fallen through to whatever ``.get()`` returned; NULL is treated as CENTRAL here
and the assumption is recorded on each affected row.
"""
from ..base.upsert_migrator import SkipRow, UpsertMigrator


class WarehouseUpsertMigrator(UpsertMigrator):
    module = 'project_cost_center'
    entity = 'warehouses'
    # Warehouse.code is unique and referenced by stock documents.
    update_exclude = ('created_at', 'code')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory_management.warehouse_management.models import Warehouse
        self.model = Warehouse
        self._by_name = None
        self._project_warned = False

    @property
    def default_project(self):
        """Fallback project for a warehouse whose name matches no cost centre."""
        project = self.config.DEFAULT_PROJECT
        if project is None and not self._project_warned:
            self._project_warned = True
            self.log(
                "  WARNING: no default project for this company. Unmatched "
                "warehouses will be invisible in every stock list - set "
                "MIGRATION_DEFAULT_PROJECT_CODE."
            )
        return project

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['stock_info']
        self.cursor.execute(
            f"SELECT StockInfoId, Name, Code, StockType, IsActive, "
            f"DepotInchargeEmpId FROM {table} "
            f"WHERE CompanyId = ? ORDER BY StockInfoId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['StockInfoId'])

    # ------------------------------------------------------------ name lookup

    @property
    def cost_centres_by_name(self):
        """Lower-cased cost-centre name → CostCenter, only where unambiguous."""
        if self._by_name is None:
            from cost_center.models import CostCenter
            seen: dict[str, object] = {}
            ambiguous = set()
            for centre in CostCenter.objects.select_related('cost_center_project'):
                key = (centre.cost_center_name or '').strip().lower()
                if not key:
                    continue
                if key in seen:
                    # 'Dummy Project' and 'TEST Project' each exist twice —
                    # an ambiguous name is not a match.
                    ambiguous.add(key)
                    continue
                seen[key] = centre
            for key in ambiguous:
                seen.pop(key, None)
            self._by_name = seen
        return self._by_name

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        name = (row.get('Name') or '').strip()
        if not name:
            raise SkipRow('stock location has no name',
                          stock_info_id=row['StockInfoId'])

        stock_type = row.get('StockType')
        if stock_type is None:
            warehouse_type = 'CENTRAL'
            self.warn(row, 'StockType is NULL, defaulted to CENTRAL',
                      stock_info_id=row['StockInfoId'], name=name)
        else:
            warehouse_type = self.config.STOCK_TYPE_MAPPING.get(
                (stock_type or '').strip().upper(), 'CENTRAL'
            )

        centre = self.cost_centres_by_name.get(name.lower())
        if centre is None:
            self.warn(row, 'no cost centre matches this warehouse name',
                      stock_info_id=row['StockInfoId'], name=name)

        # A warehouse with no project is invisible everywhere: every stock,
        # GRN, issue and transfer list scopes by
        # ``warehouse__project__project_location__in=<user's locations>``, and
        # ``validate_project`` makes it mandatory in the UI. So an unmatched
        # warehouse falls back to the company default rather than to NULL.
        #
        # ``cost_center`` deliberately does *not* fall back. It decides where a
        # count variance posts, which is finance's call, not a default's - the
        # stock-count file carries an optional ``cost_center`` column for it.
        project = centre.cost_center_project if centre else self.default_project

        return {
            'name': name[:255],
            'warehouse_type': warehouse_type,
            'project': project,
            'cost_center': centre,
            'address': '',
            'is_active': bool(row.get('IsActive', True)),
        }

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        return self.model.objects.filter(code=self._code_for(row)).first()

    def _code_for(self, row):
        """
        Old ``Code`` values are short and not globally unique ('001'..'008',
        '0100', '692'), so they are namespaced rather than used raw — Nexora's
        ``Warehouse.code`` is unique across the whole install.
        """
        raw = (row.get('Code') or '').strip()
        suffix = raw or str(row['StockInfoId'])
        return f"WH-{suffix}"[:50]

    def create(self, row, payload):
        return self.model.objects.create(code=self._code_for(row), **payload)

    def extra_for(self, row, obj, payload):
        centre = payload.get('cost_center')
        return {
            'warehouse_uuid': str(obj.pk),
            'code': obj.code,
            'old_code': (row.get('Code') or '').strip(),
            'linked_cost_center': str(centre.pk) if centre else None,
        }
