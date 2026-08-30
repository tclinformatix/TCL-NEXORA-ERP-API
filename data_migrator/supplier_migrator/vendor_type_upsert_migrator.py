"""
Wave 4a — Erp.VendorType → supplier_management.VendorType.

Three rows: Supplier (330 vendors), Customer (3), Rent Production Company (0).

The old table is a **global lookup with no CompanyId**; Nexora's ``VendorType``
is company-scoped with ``unique(company, code)``. All three migrate into the
migration company.

Codes follow Nexora's own house style (``{company[:3]}-{name[:3]}-{seq}``) but
the old id goes in the sequence slot instead of a running counter. That keeps
``TCL-SUP-001`` looking exactly like a hand-created type while making it
deterministic — a re-run re-attaches on the code rather than on the name, and
two types whose names share a three-letter prefix cannot collide.

``is_system`` stays False: these are legacy types carried over, not types Nexora
seeded, so they remain editable and deletable like any other.
"""
import re

from ..base.upsert_migrator import SkipRow, UpsertMigrator


def house_style_code(company, name, old_id):
    """Nexora's ``VendorType._generate_code`` shape, made deterministic.

    The model builds ``{company short name[:3]}-{name[:3]}-{running seq}``.
    Substituting the old id for the running sequence keeps the shape and the
    readability while guaranteeing the same source row always produces the same
    code.
    """
    company_part = re.sub(r'[^A-Za-z0-9]', '', company.company_short_name or '')[:3].upper() or 'CMP'
    name_part = re.sub(r'[^A-Za-z0-9]', '', name or '')[:3].upper() or 'VTP'
    return f"{company_part}-{name_part}-{int(old_id):03d}"


class VendorTypeUpsertMigrator(UpsertMigrator):
    module = 'supplier'
    entity = 'vendor_types'
    # The code is the re-attach key and is embedded in nothing else; never
    # rewrite it from a later payload.
    update_exclude = ('created_at', 'code', 'company')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from supplier_management.models import VendorType
        self.model = VendorType
        self._company = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['vendor_type']
        # No CompanyId column — this lookup is shared by every company.
        self.cursor.execute(
            f"SELECT VendorTypeId, Name FROM {table} ORDER BY VendorTypeId"
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['VendorTypeId'])

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        name = (row.get('Name') or '').strip()
        if not name:
            raise SkipRow('vendor type has no name', vendor_type_id=row['VendorTypeId'])
        return {
            'company': self.company,
            'name': name[:150],
            'description': f"Migrated from KGeCom Erp.VendorType {row['VendorTypeId']}.",
            'is_system': False,
            'is_active': True,
        }

    def _code_for(self, row):
        return house_style_code(
            self.company, (row.get('Name') or '').strip(), row['VendorTypeId'],
        )

    def locate(self, row, payload):
        return self.model.objects.filter(
            company=self.company, code=self._code_for(row)
        ).first()

    def create(self, row, payload):
        return self.model.objects.create(code=self._code_for(row), **payload)

    def extra_for(self, row, obj, payload):
        return {
            'vendor_type_uuid': str(obj.pk),
            'code': obj.code,
            'name': obj.name,
        }
