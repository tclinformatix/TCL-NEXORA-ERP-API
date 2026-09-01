"""
Wave 7b — ``Erp.OrderDetail`` → ``BOQHeaderLineItem``.

2,902 rows: the priced scope lines of each division's BOQ.

Three things about this source drive the whole migrator.

**``ProductId`` is null on every single row.** BOQ lines here are free-text
scope descriptions ('Cracks > 12.5 mm up to 19 mm width'), not catalogue items,
so only the budget (wave 7c) carries real ``Item`` links. ``BOQItemName`` is
nonetheless the *name of the item* as the old system recorded it, so it is
written to ``item_name`` — which the BOQ item list shows in its 'Item Name'
column — and kept in ``description`` as well, since that column is NOT NULL and
is capped at 200 characters where ``description`` is not.

**``JobOrderNo`` is not unique**, though ``BOQHeaderLineItem.code`` is: 1,479
distinct values across 2,902 rows, and 58 collisions inside a single division
(OM 161, 164 and 176 each reuse ``BOQI-SN2S-0725-0001``). The migrator this
replaces wrote ``code = JobOrderNo`` straight through and would have raised a
unique violation on 1,423 rows. Repeats are suffixed ``-2``, ``-3`` …, the same
answer wave 2 gave for the duplicated ``OrderNo``.

**``Amount`` is 0 on 2,712 rows** while ``Qty × UnitPrice`` is non-zero on 2,350
of them — the old BOQ screen simply never wrote the column back. On all 190
rows where ``Amount`` *is* populated it already equals ``Qty × UnitPrice``, so
recomputing is provably lossless and recovers 2,350 costs that would otherwise
migrate as zero.
"""
from decimal import Decimal

from ...base.quantities import QUANTUM, ZERO as _ZERO, dec as _dec, money, product
from ...base.mapping_store import MappingStore, is_pending
from ...base.upsert_migrator import SkipRow, UpsertMigrator

INVENTORY_MODULE = 'inventory_master'

#: Matches ModelSettings.DECIMAL_PLACES. Qty/UnitPrice are MSSQL ``float``, so
#: every value is quantised to what the column can actually hold *before*
#: estimated_cost is derived — wave 6 lost four journal entries to 0.001 of
#: drift by computing at a precision the model could not store.

#: KGeCom's own 'Not Applicable - N/A' BOQ unit (Erp.Unit.UnitId = 11,
#: IsActive, IsBoQUnit). Used for the 53 lines saved with UnitId 0, because
#: BOQHeaderLineItem.unit is NOT NULL. Deliberately a real, named source unit
#: rather than `UnitOfMeasure.objects.first()`, which is what the migrator this
#: replaces picked — an arbitrary unit that changes with row order.
FALLBACK_OLD_UNIT_ID = 11


class BOQLineItemUpsertMigrator(UpsertMigrator):
    module = 'boq'
    entity = 'boq_line_items'
    update_exclude = ('created_at', 'boq_header', 'code')
    hash_exclude = ('ModifiedDate', 'ModifedDate', 'ModifiedBy', 'CreateDate', 'CreatedBy')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from project_management.boq_management.models import BOQHeaderLineItem
        self.model = BOQHeaderLineItem
        self._units = None
        self._unit_objects: dict[str, object] = {}
        self._fallback_unit = None
        self._seen_codes: dict[str, int] = {}
        self._code_cache: dict[int, str] = {}
        self._headers: dict[int, object] = {}

    # ------------------------------------------------------- cross-module maps

    @property
    def units(self):
        if self._units is None:
            self._units = MappingStore(INVENTORY_MODULE)
            self._units.load('units')
        return self._units

    def unit_for(self, old_unit_id, row):
        """``UnitOfMeasure`` for an old ``Erp.Unit.UnitId``, or the N/A fallback."""
        from inventory_management.models import UnitOfMeasure

        key = str(old_unit_id) if old_unit_id else ''
        if not key or key == '0':
            unit = self.fallback_unit
            if unit is None:
                raise SkipRow('no unit on the line and no fallback unit available',
                              order_detail_id=row['OrderDetailId'])
            self.warn(row, 'line has no unit; used the N/A unit',
                      order_detail_id=row['OrderDetailId'])
            return unit

        if key in self._unit_objects:
            return self._unit_objects[key]

        new_pk = self.units.get('units', key)
        unit = UnitOfMeasure.objects.filter(pk=new_pk).first() if new_pk else None
        if unit is None:
            raise SkipRow('unit not migrated', old_unit_id=key,
                          order_detail_id=row['OrderDetailId'])
        self._unit_objects[key] = unit
        return unit

    @property
    def fallback_unit(self):
        from inventory_management.models import UnitOfMeasure

        if self._fallback_unit is None:
            new_pk = self.units.get('units', FALLBACK_OLD_UNIT_ID)
            self._fallback_unit = (
                UnitOfMeasure.objects.filter(pk=new_pk).first() if new_pk else None
            )
        return self._fallback_unit

    def header_for(self, old_master_id, row):
        from project_management.boq_management.models import BOQHeader

        key = int(old_master_id)
        if key in self._headers:
            return self._headers[key]

        new_pk = self.store.get('boq_headers', key)
        if not new_pk:
            raise SkipRow('parent BOQ header was not migrated',
                          order_master_id=key,
                          order_detail_id=row['OrderDetailId'])
        if is_pending(new_pk):
            # Dry run: the header was validated but never written, so there is
            # nothing to attach to. Nothing is created either, so None is safe
            # and the line still gets fully validated on every other field.
            return None

        header = BOQHeader.objects.filter(pk=new_pk).first()
        if header is None:
            raise SkipRow('mapped BOQ header missing from target',
                          order_master_id=key, header_pk=new_pk,
                          order_detail_id=row['OrderDetailId'])
        self._headers[key] = header
        return header

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        detail = self.config.OLD_DB_TABLES['order_detail']
        master = self.config.OLD_DB_TABLES['order_master']
        self.cursor.execute(
            f"SELECT od.OrderDetailId, od.OrderMasterId, od.JobOrderNo, od.BOQItemName, "
            f"       od.BOQReference, od.Qty, od.UnitPrice, od.Amount, od.UnitId, "
            f"       od.IsActive, od.Status, od.Remarks, "
            f"       od.CreatedBy, od.CreateDate, od.ModifiedBy, od.ModifedDate "
            f"FROM {detail} od "
            f"JOIN {master} om ON od.OrderMasterId = om.OrderMasterId "
            f"WHERE om.CompanyId = ? "
            f"ORDER BY od.OrderDetailId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        rows = [dict(zip(columns, row)) for row in self.cursor.fetchall()]
        self._build_code_map(rows)
        return rows

    def source_pk(self, row):
        return int(row['OrderDetailId'])

    # -------------------------------------------------------------------- code

    def _build_code_map(self, rows):
        """
        Assign every ``code`` eagerly, across the whole result set.

        The counter has to see all 2,902 rows to be stable. If it were fed only
        the rows that reached ``build_payload`` — which on a re-run is just the
        changed ones — a row that was suffixed ``-2`` last time would come back
        claiming the bare code and collide with its own sibling.
        """
        self._seen_codes.clear()
        self._code_cache.clear()
        for row in rows:
            detail_id = int(row['OrderDetailId'])
            job_no = (row.get('JobOrderNo') or '').strip()
            if not job_no:
                # None in this dataset, but a blank must still get a stable key.
                self._code_cache[detail_id] = f"BOQI-MIG-{detail_id}"
                continue
            seen = self._seen_codes.get(job_no, 0) + 1
            self._seen_codes[job_no] = seen
            self._code_cache[detail_id] = job_no if seen == 1 else f"{job_no}-{seen}"

    def code_for(self, row):
        return self._code_cache[int(row['OrderDetailId'])]

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        detail_id = int(row['OrderDetailId'])
        header = self.header_for(row['OrderMasterId'], row)
        unit = self.unit_for(row.get('UnitId'), row)

        item_name = (row.get('BOQItemName') or '').strip()
        description = item_name or f"Item {detail_id}"
        reference = (row.get('BOQReference') or '').strip() or None

        quantity = _dec(row.get('Qty'))
        rate = _dec(row.get('UnitPrice'))
        # Computed at SOURCE precision, not from the rounded factors above.
        # KGeCom multiplies at full precision and its own screens show that
        # answer; quantizing a factor to 3 dp first moves the total by up to
        # 47.60 on a single line here. See base/quantities.product().
        estimated = product(row.get('Qty'), row.get('UnitPrice'))

        if not bool(row.get('IsActive', True)):
            # BOQHeaderLineItem has no deleted/cancelled state, so the only
            # honest record of a KGeCom soft-delete is the run report.
            self.warn(row, 'source line is inactive (no equivalent state in Nexora)',
                      order_detail_id=detail_id, code=self.code_for(row))

        return {
            'boq_header': header,
            'code': self.code_for(row),
            'description': description,
            'reference_to_client_BOQ': reference[:200] if reference else None,
            'unit': unit,
            # CharField(200) — the source name as-is, truncated only where it
            # will not fit. description keeps the untruncated text.
            'item_name': item_name[:200] or None,
            'work_breakdown': None,  # no source; WorkBreakdown is empty in Nexora
            'quantity': quantity,
            'rate': rate,
            'estimated_cost': estimated,
        }

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        """``code`` is unique and deterministic — the re-attach key."""
        return self.model.objects.filter(code=payload['code']).first()

    # ----------------------------------------------------------------- create

    def create(self, row, payload):
        return self.model.objects.create(**payload)

    def extra_for(self, row, obj, payload):
        return {
            'order_master_id': int(row['OrderMasterId']),
            'code': obj.code,
        }
