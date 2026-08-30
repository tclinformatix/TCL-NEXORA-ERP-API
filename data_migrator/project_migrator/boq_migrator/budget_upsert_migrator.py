"""
Wave 7c — ``Erp.FinishProductBOM`` → ``BOQBudgetingHeader`` + ``BOQBudgetVersion``
+ ``BOQBudgetingLine``.

The material budget behind a BOQ line: 'to deliver this scope item we plan to
consume 200,000 units of item 261'. 4,570 BOM rows in scope, spread across
**738** distinct ``OrderDetailId``s — and ``BOQBudgetingHeader.boq_header_line``
is a FK to a single BOQ line, so 738 is the number of budgets. The other 2,164
BOQ lines were never budgeted in KGeCom and get nothing here; inventing empty
budgets for them would be noise, not migration.

One source "row" for this migrator is therefore a **whole budget**: the BOQ line
plus every BOM row under it, attached as ``_lines`` so the hash covers the lines
and an edited quantity re-opens the parent for update.

Notes on the source, all measured rather than assumed:

* ``CalculationUnit`` is 0 on all 4,570 rows, so the unit comes from
  ``Erp.Product.UnitId`` — as the previous migrator also did.
* ``Consumption`` **exists** and is non-zero on 33 rows. The previous migrator's
  docstring claimed the column was absent (it was looking for the ``Comsumption``
  typo, which lives on ``Erp.OrderDetail``) and hard-coded 0.
* ``RProductFK = 0`` on 21 rows — no item was ever chosen. ``boq_item`` is NOT
  NULL, so those are skipped and itemised. Every other product and unit in this
  set resolves against waves 3's mappings.
* ``RProcessLoss``, ``COGS``, ``SupplierId`` and ``FProductFK`` are 0 throughout.
"""
from collections import OrderedDict
from decimal import Decimal

from ...base.quantities import QUANTUM, ZERO as _ZERO, dec as _dec, money, product
from ...base.mapping_store import MappingStore, is_pending
from ...base.upsert_migrator import SkipRow, UpsertMigrator

INVENTORY_MODULE = 'inventory_master'


#: Every BOM row is a material requirement; KGeCom has no service/overhead
#: distinction on this table.
DEFAULT_ITEM_TYPE = 'raw_material'

STATUS_BY_MASTER_FLAG = {1: 'approved', 0: 'draft'}
DELETED_STATUS = 'deleted'


class BudgetUpsertMigrator(UpsertMigrator):
    module = 'boq'
    entity = 'budget_headers'
    update_exclude = ('created_at', 'created_by', 'boq_header_line')
    hash_exclude = ('ModifiedDate', 'ModifiedBy')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from project_management.budgeting_and_estimation.models import BOQBudgetingHeader
        self.model = BOQBudgetingHeader
        self.resolver = resolver
        self._inventory = None
        self._items: dict[str, object] = {}
        self._units: dict[str, object] = {}
        self.line_stats = {
            'created': 0, 'updated': 0, 'unchanged': 0,
            'removed': 0, 'skipped': 0,
        }

    # ------------------------------------------------------- cross-module maps

    @property
    def inventory(self):
        if self._inventory is None:
            self._inventory = MappingStore(INVENTORY_MODULE)
            self._inventory.load('items', 'units')
        return self._inventory

    def item_for(self, old_product_id):
        from inventory_management.models import Item

        key = str(old_product_id or '')
        if key in self._items:
            return self._items[key]
        new_pk = self.inventory.get('items', key) if key and key != '0' else None
        item = Item.objects.filter(pk=new_pk).first() if new_pk else None
        self._items[key] = item
        return item

    def unit_for(self, old_unit_id):
        from inventory_management.models import UnitOfMeasure

        key = str(old_unit_id or '')
        if key in self._units:
            return self._units[key]
        new_pk = self.inventory.get('units', key) if key and key != '0' else None
        unit = UnitOfMeasure.objects.filter(pk=new_pk).first() if new_pk else None
        self._units[key] = unit
        return unit

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        """
        One dict per budget: the BOQ line's context plus its BOM rows.

        Headers and lines come back in a single query and are grouped in memory
        — 738 extra round trips is the alternative, and the lines have to be in
        the hash anyway.
        """
        bom = self.config.OLD_DB_TABLES['finish_product_bom']
        product = self.config.OLD_DB_TABLES['product']
        detail = self.config.OLD_DB_TABLES['order_detail']
        master = self.config.OLD_DB_TABLES['order_master']

        self.cursor.execute(
            f"SELECT b.ID, b.OrderDetailId, b.RProductFK, b.RequiredQuantity, "
            f"       b.UnitPrice, b.Consumption, b.IsActive, b.Status, "
            f"       b.CreatedBy, b.CreatedDate, b.Remarks, "
            f"       p.UnitId, "
            f"       od.OrderMasterId, od.BOQItemName, "
            f"       om.Status AS MasterStatus, om.IsActive AS MasterActive "
            f"FROM {bom} b "
            f"JOIN {detail} od ON b.OrderDetailId = od.OrderDetailId "
            f"JOIN {master} om ON od.OrderMasterId = om.OrderMasterId "
            f"LEFT JOIN {product} p ON b.RProductFK = p.ProductId "
            f"WHERE om.CompanyId = ? "
            f"ORDER BY b.OrderDetailId, b.ID",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        raw = [dict(zip(columns, row)) for row in self.cursor.fetchall()]

        budgets: "OrderedDict[int, dict]" = OrderedDict()
        for line in raw:
            detail_id = int(line['OrderDetailId'])
            budget = budgets.get(detail_id)
            if budget is None:
                budget = {
                    'OrderDetailId': detail_id,
                    'OrderMasterId': line['OrderMasterId'],
                    'BOQItemName': line['BOQItemName'],
                    'MasterStatus': line['MasterStatus'],
                    'MasterActive': line['MasterActive'],
                    '_lines': [],
                }
                budgets[detail_id] = budget
            budget['_lines'].append({
                key: line[key] for key in (
                    'ID', 'RProductFK', 'RequiredQuantity', 'UnitPrice',
                    'Consumption', 'IsActive', 'Status', 'CreatedBy', 'UnitId',
                )
            })

        self._report_orphans(bom, detail, master)
        return list(budgets.values())

    def _report_orphans(self, bom, detail, master):
        """BOM rows whose OrderDetailId matches no in-scope BOQ line."""
        self.cursor.execute(
            f"SELECT b.ID, b.OrderDetailId FROM {bom} b "
            f"WHERE NOT EXISTS ("
            f"  SELECT 1 FROM {detail} od "
            f"  JOIN {master} om ON od.OrderMasterId = om.OrderMasterId "
            f"  WHERE od.OrderDetailId = b.OrderDetailId AND om.CompanyId = ?)",
            (self.config.COMPANY_ID_OLD,),
        )
        for bom_id, detail_id in self.cursor.fetchall():
            self._issues.append({
                'module': self.module, 'entity': 'budget_lines',
                'old_pk': str(bom_id), 'severity': 'warn',
                'reason': 'BOM row references an OrderDetail outside company 2',
                'detail': {'order_detail_id': detail_id},
            })

    def source_pk(self, row):
        return int(row['OrderDetailId'])

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        from project_management.boq_management.models import BOQHeaderLineItem

        detail_id = int(row['OrderDetailId'])
        line_pk = self.store.get('boq_line_items', detail_id)
        if not line_pk:
            raise SkipRow('BOQ line item was not migrated', order_detail_id=detail_id)

        if is_pending(line_pk):
            # Dry run — the line was validated but not written. See the same
            # guard in BOQLineItemUpsertMigrator.header_for().
            boq_line = None
        else:
            boq_line = BOQHeaderLineItem.objects.filter(pk=line_pk).first()
            if boq_line is None:
                raise SkipRow('mapped BOQ line item missing from target',
                              order_detail_id=detail_id, line_pk=line_pk)

        description = (row.get('BOQItemName') or '').strip() or f"Item {detail_id}"

        payload = {
            'boq_header_line': boq_line,
            'title': f"Budget — {description}"[:100],
            'status': self.status_for(row),
            'vat': _ZERO,          # KGeCom records no VAT on a BOM
            'created_by': self.author_for(row),
            '_lines': row['_lines'],
        }
        self.project_lines(payload)
        return payload

    def status_for(self, row):
        """
        Inherited from the parent BOQ, not read off ``FinishProductBOM.Status``.

        That column is 2 on 695 rows and NULL on 3,875, and nothing in the old
        schema documents what 2 means. Taking it at face value would mark 487
        budget rows approved under divisions that are themselves unapproved. The
        parent's ``Status`` already has a meaning wave 2 established, and using
        it keeps a budget from reading *approved* under a *draft* BOQ.

        A budget every one of whose BOM rows is soft-deleted is 'deleted' —
        the one KGeCom state Nexora's budget models can express directly.
        """
        lines = row['_lines']
        if lines and not any(bool(line.get('IsActive', True)) for line in lines):
            return DELETED_STATUS
        if not bool(row.get('MasterActive', True)):
            return 'draft'
        return STATUS_BY_MASTER_FLAG.get(row.get('MasterStatus'), 'draft')

    def author_for(self, row):
        """
        ``created_by`` is NOT NULL on both budget models, so this must return
        somebody. 40% of ``CreatedBy`` values on this table are typed-in names
        ('Anisul Haque', 'Engr. Imran Islam') rather than employee codes; the
        resolver handles code → old row id → name, then falls back to the
        visible migration system employee.
        """
        for line in row['_lines']:
            employee = self.resolver.resolve(line.get('CreatedBy'))
            if employee is not None:
                return employee
        first = row['_lines'][0].get('CreatedBy') if row['_lines'] else None
        return self.resolver.resolve(first, required=True)

    # ------------------------------------------------- payload without markers

    @staticmethod
    def _model_payload(payload):
        """Model fields only — ``_lines`` is carried on the payload, not stored."""
        return {k: v for k, v in payload.items() if not k.startswith('_')}

    #: Sentinel appended to ``changed`` when only the lines moved. Never a real
    #: field name, so ``apply_update`` strips it before writing.
    LINES_CHANGED = '_lines_changed'

    def diff(self, obj, payload):
        """
        Header fields that moved, plus a sentinel when only the *lines* did.

        Without the sentinel a line-only correction is detected and then thrown
        away: the source hash covers ``_lines``, so an edited quantity does
        re-open the budget — but every header field then compares equal,
        ``changed`` comes back empty, and ``_migrate_one`` records the row as
        unchanged without ever calling ``sync_lines``, because ``sync_lines``
        only runs from ``apply_update``. Wave 8 shipped exactly this bug, and it
        is why a ``--refresh`` after the precision fix reported 0 budget lines
        updated when 18 of them were wrong.
        """
        changed = super().diff(obj, self._model_payload(payload))
        if self._lines_moved(obj, payload):
            changed.append(self.LINES_CHANGED)
        return changed

    def _lines_moved(self, obj, payload):
        """
        True when what is stored no longer matches what the source now says.

        One aggregate per budget, and only for rows that already failed the hash
        check (or a ``--refresh``), so a plain re-run pays nothing. Count plus
        summed planned cost catches an added, removed, re-quantified or re-priced
        line.
        """
        from django.db.models import Count, Sum
        from project_management.budgeting_and_estimation.models import BOQBudgetingLine

        expected = [fields for _, fields in payload['_resolved']]
        stored = BOQBudgetingLine.objects.filter(
            boq_budgeting_header=obj
        ).aggregate(n=Count('id'), total=Sum('planned_cost'))
        expected_total = sum((f['planned_cost'] for f in expected), _ZERO)
        return (
            (stored['n'] or 0) != len(expected)
            or money(stored['total'] or _ZERO) != money(expected_total)
        )

    def apply_update(self, obj, payload, changed):
        fields = [f for f in changed if f != self.LINES_CHANGED]
        if fields:
            obj = super().apply_update(obj, self._model_payload(payload), fields)
        self.sync_lines(obj, payload)
        return obj

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        line = payload['boq_header_line']
        if line is None:
            return None
        return self.model.objects.filter(boq_header_line=line).first()

    # ----------------------------------------------------------------- create

    def create(self, row, payload):
        from project_management.budgeting_and_estimation.models import BOQBudgetVersion

        header = self.model.objects.create(**self._model_payload(payload))
        BOQBudgetVersion.objects.create(
            budget_header=header,
            version_no=1,
            version_status=payload['status'],
            description='Migrated from KGeCom FinishProductBOM',
            created_by=payload['created_by'],
        )
        self.sync_lines(header, payload)
        return header

    # ------------------------------------------------------------------ lines

    def version_for(self, header, payload):
        from project_management.budgeting_and_estimation.models import BOQBudgetVersion

        version = (
            BOQBudgetVersion.objects
            .filter(budget_header=header)
            .order_by('version_no')
            .first()
        )
        if version is None:
            version = BOQBudgetVersion.objects.create(
                budget_header=header,
                version_no=1,
                version_status=payload['status'],
                description='Migrated from KGeCom FinishProductBOM',
                created_by=payload['created_by'],
            )
        elif version.version_status != payload['status']:
            version.version_status = payload['status']
            version.save(update_fields=['version_status'])
        return version

    def line_fields(self, source, *, status=''):
        """
        Model fields for one BOM row, or None if it cannot be migrated.

        Split out of ``sync_lines`` so a dry run can resolve every line without
        writing one. Wave 6 shipped a dry run that reported zero balancing plugs
        for exactly this reason — the tally lived in a method ``create()`` was
        the only caller of, and a dry run never calls ``create()``.
        """
        bom_id = int(source['ID'])

        item = self.item_for(source.get('RProductFK'))
        if item is None:
            self._issues.append({
                'module': self.module, 'entity': 'budget_lines',
                'old_pk': str(bom_id), 'severity': 'skip',
                'reason': 'BOM row has no resolvable item',
                'detail': {'product_id': source.get('RProductFK')},
            })
            self.line_stats['skipped'] += 1
            return None

        unit = self.unit_for(source.get('UnitId')) or item.base_uom
        if unit is None:
            self._issues.append({
                'module': self.module, 'entity': 'budget_lines',
                'old_pk': str(bom_id), 'severity': 'skip',
                'reason': 'BOM row has no resolvable unit',
                'detail': {'unit_id': source.get('UnitId')},
            })
            self.line_stats['skipped'] += 1
            return None

        if not bool(source.get('IsActive', True)):
            self._issues.append({
                'module': self.module, 'entity': 'budget_lines',
                'old_pk': str(bom_id), 'severity': 'warn',
                'reason': 'BOM row is soft-deleted in KGeCom',
                'detail': {'budget_status': status},
            })

        quantity = _dec(source.get('RequiredQuantity'))
        rate = _dec(source.get('UnitPrice'))
        # Computed at SOURCE precision, not from the rounded factors above.
        # KGeCom multiplies at full precision and its own screens show that
        # answer; quantizing a factor to 3 dp first moves the total by up to
        # 47.60 on a single line here. See base/quantities.product().
        planned = product(source.get('RequiredQuantity'), source.get('UnitPrice'))
        return {
            'boq_item': item,
            'boq_item_type': DEFAULT_ITEM_TYPE,
            'unit': unit,
            'planned_quantity': quantity,
            'planned_rate': rate,
            'planned_cost': planned,
            'consumption': _dec(source.get('Consumption')),
        }

    def project_lines(self, payload):
        """
        Resolve every line **once**, up front, and cache it on the payload.

        Three callers need the resolved lines: a dry run, to report the counts
        it would produce; ``diff()``, to know whether the stored lines still
        match; and ``sync_lines``, to write them. Resolving per caller would
        file every warning two or three times over.
        """
        resolved = []
        for source in payload['_lines']:
            fields = self.line_fields(source, status=payload['status'])
            if fields is not None:
                resolved.append((int(source['ID']), fields))
        payload['_resolved'] = resolved
        if self.dry_run:
            self.line_stats['created'] += len(resolved)

    def sync_lines(self, header, payload):
        """
        Bring one budget's lines in step with the source: create what is new,
        update what moved, delete what the old system removed.

        Rebuilding the whole set would be simpler but would break instruction 4
        — a re-run must report nothing changed, and delete-then-recreate churns
        every primary key and every mapping on every run.
        """
        from project_management.budgeting_and_estimation.models import BOQBudgetingLine

        version = self.version_for(header, payload)
        kept = set()

        for bom_id, fields in payload['_resolved']:
            fields = dict(fields)
            fields['boq_budgeting_header'] = header
            fields['version_id'] = version

            existing_pk = self.store.get('budget_lines', bom_id)
            line = (
                BOQBudgetingLine.objects.filter(pk=existing_pk).first()
                if existing_pk else None
            )

            if line is None:
                line = BOQBudgetingLine.objects.create(**fields)
                self.line_stats['created'] += 1
            else:
                changed = [
                    name for name, value in fields.items()
                    if not self._equal(getattr(line, name, None), value)
                ]
                if changed:
                    for name in changed:
                        setattr(line, name, fields[name])
                    line.save(update_fields=sorted(changed))
                    self.line_stats['updated'] += 1
                else:
                    self.line_stats['unchanged'] += 1

            kept.add(line.pk)
            self.store.record('budget_lines', bom_id, str(line.pk),
                              status='migrated', extra={'order_detail_id': header_line_id(header)})

        stale = BOQBudgetingLine.objects.filter(
            boq_budgeting_header=header
        ).exclude(pk__in=kept)
        for line in stale:
            self.line_stats['removed'] += 1
            line.delete()

    def extra_for(self, row, obj, payload):
        return {
            'order_detail_id': int(row['OrderDetailId']),
            'order_master_id': int(row['OrderMasterId']),
            'line_count': len(payload['_lines']),
        }

    # -------------------------------------------------------------- reporting

    def _summary(self):
        base = super()._summary()
        lines = self.line_stats
        return (f"{base} | lines created={lines['created']} updated={lines['updated']} "
                f"unchanged={lines['unchanged']} removed={lines['removed']} "
                f"skipped={lines['skipped']}")


def header_line_id(header):
    """The BOQ line a budget hangs off, for the mapping artifact."""
    return str(header.boq_header_line_id) if header.boq_header_line_id else ''
