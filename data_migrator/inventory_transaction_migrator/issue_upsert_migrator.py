"""
Wave 11, part 2 — ``Erp.IssueMasterInfo`` (+ ``IssueDetailInfo``) →
``MaterialIssue`` (+ ``MaterialIssueLineItem``).

48 issues and 96 lines. Small, but it is the only consumption in the whole
migration: 2 607 receipts against 48 issues is why wave 14 has to force the
balances to a physical count afterwards.

Two things the source does not say plainly:

**``FromDepartmentId`` and ``ToDepartmentId`` are warehouses, not departments.**
Their values are ``Erp.StockInfo.StockInfoId`` — 3 (TCL Central Store) on every
row. This is the third time in this migration a column has been named for
something it does not hold: wave 5's ``dbo.BankBranch`` held the bank *account*,
wave 8's ``FromRequisitionId`` held a store.

**``IssueDetailInfo.RequisitionItemDetailId`` is a ``uniqueidentifier``.** It
joins ``Erp.RequisitionItemDetail.RequistionItemDetailId`` — the GUID column,
note the missing 'i' — and **not** ``ReqItemDetailId``, which is what every
other table in the old schema means by that name. All 96 lines resolve through
it.

Like the GRN migrator, this writes documents only; ``stock_replay`` posts the
ledger afterwards so receipts and issues are applied in one chronological pass.
"""
from collections import OrderedDict

from django.db import transaction

from ..base.mapping_store import MappingStore, is_pending
from ..base.quantities import ZERO as _ZERO, dec as _dec, money, product
from ..base.upsert_migrator import SkipRow, UpsertMigrator

REQUISITION_MODULE = 'requisition'
PROJECT_MODULE = 'project_cost_center'
INVENTORY_MODULE = 'inventory_master'

LINE_NO_OFFSET = 100000
LINES_CHANGED = '_lines_changed'

#: KGeCom records no GRN behind an issue, and the stock it draws on is
#: commingled weighted-average — so provenance is genuinely unknowable and
#: ``MaterialIssueLineSource`` rows are deliberately not written.
UNTRACEABLE = 'UNTRACEABLE'

HEADER_FK_EXCLUDE = (
    'company', 'warehouse', 'project', 'cost_center', 'requisition',
    'source_grn', 'purchase_order', 'issued_by', 'approved_by', 'rejected_by',
    'journal_entry', 'reversal_of', 'created_by', 'last_updated_by',
)
LINE_FK_EXCLUDE = (
    'material_issue', 'item', 'requisition_line', 'grn_line',
    'purchase_order_line', 'entered_uom', 'bin', 'batch',
    'created_by', 'last_updated_by',
)


def _stamp(value):
    if value is None:
        return None
    from datetime import date, datetime, time

    from django.utils import timezone

    stamp = value
    if isinstance(stamp, date) and not isinstance(stamp, datetime):
        stamp = datetime.combine(stamp, time.min)
    if timezone.is_naive(stamp):
        stamp = timezone.make_aware(stamp, timezone.get_default_timezone())
    return stamp


def _as_date(value):
    from datetime import date, datetime

    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


class MaterialIssueUpsertMigrator(UpsertMigrator):
    module = 'inventory_transactions'
    entity = 'material_issues'
    update_exclude = ('created_at', 'created_by', 'issue_no', 'company')
    hash_exclude = ('ModifiedDate', 'ModifedBy')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory_management.material_issue.models import MaterialIssue
        self.model = MaterialIssue
        self.resolver = resolver
        self._requisitions = None
        self._projects = None
        self._inventory = None
        self._warehouse_objs: dict[str, object] = {}
        self._item_objs: dict[str, object] = {}
        self._req_line_objs: dict[str, object] = {}
        self._company = None
        self._number_cache: dict[int, str] = {}
        self._backdates: dict[str, object] = {}
        self._line_mappings: list[tuple] = []
        #: (date, 'OUT', item, warehouse, quantity) — see the GRN migrator.
        self.planned_movements: list[tuple] = []
        self.line_stats = {
            'created': 0, 'updated': 0, 'unchanged': 0,
            'removed': 0, 'skipped': 0,
        }

    # ------------------------------------------------------- cross-module maps

    @property
    def requisitions(self):
        if self._requisitions is None:
            self._requisitions = MappingStore(REQUISITION_MODULE)
            self._requisitions.load('requisitions', 'requisition_line_items')
        return self._requisitions

    @property
    def projects(self):
        if self._projects is None:
            self._projects = MappingStore(PROJECT_MODULE)
            self._projects.load('warehouses')
        return self._projects

    @property
    def inventory(self):
        if self._inventory is None:
            self._inventory = MappingStore(INVENTORY_MODULE)
            self._inventory.load('items')
        return self._inventory

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    def warehouse_for(self, old_store_id):
        from inventory_management.warehouse_management.models import Warehouse

        key = str(old_store_id or '')
        if key in self._warehouse_objs:
            return self._warehouse_objs[key]
        new_pk = self.projects.get('warehouses', key) if key and key != '0' else None
        obj = Warehouse.objects.filter(pk=new_pk).first() if new_pk else None
        self._warehouse_objs[key] = obj
        return obj

    def item_for(self, old_product_id):
        from inventory_management.models import Item

        key = str(old_product_id or '')
        if key in self._item_objs:
            return self._item_objs[key]
        new_pk = self.inventory.get('items', key) if key and key != '0' else None
        obj = Item.objects.filter(pk=new_pk).first() if new_pk else None
        self._item_objs[key] = obj
        return obj

    def requisition_for(self, old_req_id):
        from requisition_management.models import Requisition

        key = str(old_req_id or '')
        if not key or key == '0':
            return None
        new_pk = self.requisitions.get('requisitions', key)
        if not new_pk or is_pending(new_pk):
            return None
        return (Requisition.objects
                .select_related('project', 'cost_center')
                .filter(pk=new_pk).first())

    def requisition_line_for(self, guid):
        """
        Wave 8's ``RequisitionLineItem`` for an ``IssueDetailInfo`` GUID.

        The GUID is looked up in ``_req_line_guids``, built once in
        ``fetch_source`` — the source column holds
        ``RequistionItemDetailId``, and only ``ReqItemDetailId`` is what wave 8
        keyed its mappings by.
        """
        from requisition_management.models import RequisitionLineItem

        key = str(guid or '').lower()
        if not key:
            return None
        if key in self._req_line_objs:
            return self._req_line_objs[key]
        old_pk = self._req_line_guids.get(key)
        new_pk = (self.requisitions.get('requisition_line_items', old_pk)
                  if old_pk else None)
        obj = None
        if new_pk and not is_pending(new_pk):
            obj = RequisitionLineItem.objects.filter(pk=new_pk).first()
        self._req_line_objs[key] = obj
        return obj

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        head = self.config.OLD_DB_TABLES['issue_master']
        detail = self.config.OLD_DB_TABLES['issue_detail']
        req_line = self.config.OLD_DB_TABLES['requisition_item_detail']

        self.cursor.execute(
            f"SELECT IssueMasterId, IssueNo, IssueDate, IssuedBy, "
            f"       FromDepartmentId, ToDepartmentId, RequisitionId, "
            f"       CreatedBy, CreatedDate, ModifedBy, ModifiedDate, "
            f"       Achknolagement, AchknologeBy, AcknologeDate, IsActive "
            f"FROM {head} WHERE CompanyId = ? ORDER BY IssueMasterId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        headers = OrderedDict()
        for raw in self.cursor.fetchall():
            row = dict(zip(columns, raw))
            row['_lines'] = []
            headers[int(row['IssueMasterId'])] = row

        self.cursor.execute(
            f"SELECT d.IssueDetailId, d.IssueMasterId, d.RProductId, d.RMQ, "
            f"       d.CostingPrice, d.RequisitionItemDetailId, d.IsActive "
            f"FROM {detail} d "
            f"JOIN {head} i ON i.IssueMasterId = d.IssueMasterId "
            f"WHERE i.CompanyId = ? "
            f"ORDER BY d.IssueMasterId, d.IssueDetailId",
            (self.config.COMPANY_ID_OLD,),
        )
        line_columns = [c[0] for c in self.cursor.description]
        for raw in self.cursor.fetchall():
            line = dict(zip(line_columns, raw))
            header = headers.get(int(line['IssueMasterId']))
            if header is not None:
                header['_lines'].append(line)

        # GUID -> ReqItemDetailId, so an issue line can reach wave 8's mapping.
        self.cursor.execute(
            f"SELECT RequistionItemDetailId, ReqItemDetailId FROM {req_line} "
            f"WHERE RequistionItemDetailId IS NOT NULL")
        self._req_line_guids = {
            str(guid).lower(): int(pk) for guid, pk in self.cursor.fetchall()
        }

        rows = list(headers.values())
        self._build_number_map(rows)
        return rows

    def source_pk(self, row):
        return int(row['IssueMasterId'])

    def _build_number_map(self, rows):
        """Assign every ``issue_no`` up front — see wave 8 on why eagerly."""
        self._number_cache.clear()
        seen: dict[str, int] = {}
        for row in rows:
            old_id = int(row['IssueMasterId'])
            number = (row.get('IssueNo') or '').strip()
            if not number:
                self._number_cache[old_id] = f"MIG-MI-{old_id}"
                continue
            count = seen.get(number, 0) + 1
            seen[number] = count
            self._number_cache[old_id] = (
                number if count == 1 else f"{number}-{count}")[:50]

    def number_for(self, row):
        return self._number_cache[int(row['IssueMasterId'])]

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        old_id = int(row['IssueMasterId'])

        warehouse = self.warehouse_for(row.get('FromDepartmentId'))
        if warehouse is None:
            raise SkipRow('issuing store is not mapped to a warehouse',
                          from_department_id=row.get('FromDepartmentId'))

        requisition = self.requisition_for(row.get('RequisitionId'))
        project = getattr(requisition, 'project', None) if requisition else None
        cost_center = getattr(requisition, 'cost_center', None) if requisition else None

        created_by = self.resolver.resolve(row.get('CreatedBy'), required=True)
        issued_by = (self.resolver.resolve(row.get('IssuedBy'), fallback=False)
                     or created_by)

        issue_date = _as_date(row.get('IssueDate')) or _as_date(row.get('CreatedDate'))
        if issue_date is None:
            raise SkipRow('issue has no date', issue_master_id=old_id)

        status, approver, approved_at = self.status_for(row)
        if not bool(row.get('IsActive', True)):
            self.warn(row, 'source issue is soft-deleted '
                           '(no equivalent state in Nexora)',
                      issue_master_id=old_id, status=status)

        payload = {
            'issue_no': self.number_for(row),
            'company': self.company,
            'warehouse': warehouse,
            'project': project,
            'cost_center': cost_center,
            'requisition': requisition,
            # KGeCom links an issue to a requisition, never to a receipt or a
            # purchase order.
            'source_grn': None,
            'purchase_order': None,
            'status': status,
            'issue_date': issue_date,
            'issued_by': issued_by,
            'approved_by': approver,
            'approved_at': approved_at,
            'rejected_by': None, 'rejected_at': None, 'rejection_reason': None,
            # Wave 6 owns the general ledger.
            'journal_entry': None,
            'is_reversed': False, 'reversal_of': None,
            'purpose': None,
            'remarks': None,
            'created_by': created_by,
            '_lines': row['_lines'],
            '_created_at': _stamp(row.get('IssueDate') or row.get('CreatedDate')),
        }

        self.project_lines(payload)
        payload['issue_value_base'] = payload['_line_total']
        return payload

    def status_for(self, row):
        """
        ``(status, approved_by, approved_at)``.

        Unlike the goods receipt, an issue *does* carry its approver:
        ``AchknologeBy`` and ``AcknologeDate`` are populated on all 43
        acknowledged rows, so nothing has to be inferred here. The 5
        unacknowledged issues stay DRAFT.
        """
        if not bool(row.get('Achknolagement')):
            return 'DRAFT', None, None
        approver = self.resolver.resolve(row.get('AchknologeBy'), fallback=False)
        if approver is None:
            # MaterialIssue.clean() requires an approver for APPROVED.
            return 'DRAFT', None, None
        return 'APPROVED', approver, _stamp(row.get('AcknologeDate'))

    # ------------------------------------------------------------------ lines

    def line_fields(self, source):
        detail_id = int(source['IssueDetailId'])

        if not bool(source.get('IsActive')):
            self._skip_line(detail_id,
                            'line is soft-deleted in KGeCom '
                            '(excluded from the issue there)')
            return None

        item = self.item_for(source.get('RProductId'))
        if item is None:
            self._skip_line(detail_id, 'line has no resolvable item',
                            product_id=source.get('RProductId'))
            return None

        quantity = _dec(source.get('RMQ'))
        if quantity <= _ZERO:
            # MaterialIssueLineItem.clean() rejects a non-positive quantity.
            self._skip_line(detail_id, 'issue quantity is zero or negative',
                            quantity=str(quantity))
            return None

        unit_cost = _dec(source.get('CostingPrice'))
        requisition_line = self.requisition_line_for(
            source.get('RequisitionItemDetailId'))

        return {
            'material_issue': None,        # filled in by sync_lines
            'item': item,
            'requisition_line': requisition_line,
            # KGeCom records no receipt behind an issue and the stock is
            # commingled weighted-average, so provenance is genuinely unknowable.
            'grn_line': None,
            'purchase_order_line': None,
            'source_link_basis': UNTRACEABLE,
            'quantity': quantity,
            'entered_quantity': None,
            'entered_uom': None,
            'bin': None, 'batch': None,
            'serial_numbers': [],
            'unit_cost': unit_cost,
            'total_cost': product(source.get('RMQ'), source.get('CostingPrice')),
            'remarks': None,
        }

    def project_lines(self, payload):
        resolved = []
        total = _ZERO
        for source in payload['_lines']:
            fields = self.line_fields(source)
            if fields is None:
                continue
            resolved.append((int(source['IssueDetailId']), fields))
            total += fields['total_cost']
        payload['_resolved'] = resolved
        payload['_line_total'] = total
        payload['_line_count'] = len(resolved)

        warehouse = payload['warehouse']
        date = payload['issue_date']
        for _, fields in resolved:
            self.planned_movements.append(
                (date, 'OUT', fields['item'], warehouse, fields['quantity']))

        if self.dry_run:
            self.line_stats['created'] += len(resolved)

    # ------------------------------------------------------------ target I/O

    @staticmethod
    def _model_payload(payload):
        return {k: v for k, v in payload.items() if not k.startswith('_')}

    def locate(self, row, payload):
        return self.model.objects.filter(issue_no=payload['issue_no']).first()

    def create(self, row, payload):
        issue = self.model(**self._model_payload(payload))
        issue.full_clean(exclude=HEADER_FK_EXCLUDE)
        super(self.model, issue).save()
        self.sync_lines(issue, payload, is_new=True)
        self._backdates[str(issue.pk)] = payload['_created_at']
        return issue

    def apply_update(self, obj, payload, changed):
        fields = [f for f in changed if not f.startswith('_')]
        for field in fields:
            setattr(obj, field, payload[field])
        if fields:
            obj.full_clean(exclude=HEADER_FK_EXCLUDE)
            super(self.model, obj).save(update_fields=sorted(fields))
        self.sync_lines(obj, payload, is_new=False)
        self._backdates[str(obj.pk)] = payload['_created_at']
        return obj

    def diff(self, obj, payload):
        changed = super().diff(obj, self._model_payload(payload))
        if self._lines_moved(obj, payload):
            changed.append(LINES_CHANGED)
        return changed

    def _lines_moved(self, obj, payload):
        from django.db.models import Count, Sum
        from inventory_management.material_issue.models import MaterialIssueLineItem

        stored = MaterialIssueLineItem.objects.filter(material_issue=obj).aggregate(
            n=Count('id'), total=Sum('total_cost'))
        return (
            (stored['n'] or 0) != payload.get('_line_count', 0)
            or money(stored['total'] or _ZERO) != money(payload.get('_line_total', _ZERO))
        )

    def sync_lines(self, issue, payload, *, is_new=False):
        from django.db.models import F
        from inventory_management.material_issue.models import MaterialIssueLineItem

        existing = {} if is_new else {
            str(line.pk): line
            for line in MaterialIssueLineItem.objects.filter(material_issue=issue)
        }
        if not is_new:
            self._clear_the_way(issue, payload, existing)

        to_create = []
        line_no = 0
        author = payload['created_by']

        for detail_id, fields in payload['_resolved']:
            line_no += 1
            fields = dict(fields)
            fields['line_no'] = line_no
            fields['material_issue'] = issue
            fields['created_by'] = author

            mapped_pk = None if is_new else self.store.get('issue_line_items', detail_id)
            line = existing.get(str(mapped_pk)) if mapped_pk else None

            if line is None:
                line = MaterialIssueLineItem(**fields)
                line.full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)
                to_create.append((detail_id, line))
                continue

            comparable = {k: v for k, v in fields.items() if k != 'created_by'}
            changed = [name for name, value in comparable.items()
                       if not self._equal(getattr(line, name, None), value)]
            if changed:
                for name in changed:
                    setattr(line, name, comparable[name])
                line.full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)
                super(MaterialIssueLineItem, line).save(update_fields=sorted(changed))
                self.line_stats['updated'] += 1
            else:
                self.line_stats['unchanged'] += 1
            self._line_mappings.append((detail_id, str(line.pk), '', 'migrated', {}))

        if to_create:
            MaterialIssueLineItem.objects.bulk_create([line for _, line in to_create])
            for detail_id, line in to_create:
                self.line_stats['created'] += 1
                self._line_mappings.append(
                    (detail_id, str(line.pk), '', 'migrated', {}))

    def _clear_the_way(self, issue, payload, existing):
        from django.db.models import F
        from inventory_management.material_issue.models import MaterialIssueLineItem
        from inventory_management.stock_management.models import InventoryStockLedger

        wanted = {str(self.store.get('issue_line_items', detail_id))
                  for detail_id, _ in payload['_resolved']}
        stale = [line for pk, line in existing.items() if pk not in wanted]
        if stale:
            posted = set(
                InventoryStockLedger.objects
                .filter(material_issue_line__in=[line.pk for line in stale])
                .values_list('material_issue_line_id', flat=True))
            removable = [line for line in stale if line.pk not in posted]
            if removable:
                MaterialIssueLineItem.objects.filter(
                    pk__in=[line.pk for line in removable]).delete()
                for line in removable:
                    existing.pop(str(line.pk), None)
                    self.line_stats['removed'] += 1
                self._forget_line_mappings({str(line.pk) for line in removable})

        if existing:
            MaterialIssueLineItem.objects.filter(
                pk__in=[line.pk for line in existing.values()]
            ).update(line_no=F('line_no') + LINE_NO_OFFSET)
            for line in existing.values():
                line.line_no += LINE_NO_OFFSET

    def _forget_line_mappings(self, stale_pks):
        from ..models import MigrationMap

        if not stale_pks:
            return
        MigrationMap.objects.filter(
            module=self.module, entity='issue_line_items',
            new_pk__in=sorted(stale_pks)).delete()
        bucket = self.store._cache.get('issue_line_items')
        if bucket:
            for old_pk in [k for k, v in bucket.items() if v.new_pk in stale_pks]:
                bucket.pop(old_pk, None)

    # ------------------------------------------------------------ line issues

    def _skip_line(self, detail_id, reason, **detail):
        self._issues.append({
            'module': self.module, 'entity': 'issue_line_items',
            'old_pk': str(detail_id), 'severity': 'skip',
            'reason': reason, 'detail': detail,
        })
        self.line_stats['skipped'] += 1

    def _warn_line(self, detail_id, reason, **detail):
        self._issues.append({
            'module': self.module, 'entity': 'issue_line_items',
            'old_pk': str(detail_id), 'severity': 'warn',
            'reason': reason, 'detail': detail,
        })

    # -------------------------------------------------------------- finishing

    def extra_for(self, row, obj, payload):
        return {
            'issue_no': obj.issue_no,
            'status': obj.status,
            'issue_date': str(obj.issue_date),
            'line_count': payload.get('_line_count', 0),
        }

    def post_migrate(self):
        if self._line_mappings:
            self.store.record_many('issue_line_items', self._line_mappings)
            self._line_mappings.clear()
        if self.dry_run or not self._backdates:
            return
        by_date: dict = {}
        for pk, stamp in self._backdates.items():
            if stamp is not None:
                by_date.setdefault(stamp, []).append(pk)
        with transaction.atomic():
            for stamp, pks in by_date.items():
                self.model.objects.filter(pk__in=pks).update(created_at=stamp)
        self.log(f"[{self.module}.{self.entity}] back-dated created_at on "
                 f"{sum(len(v) for v in by_date.values())} issue(s) across "
                 f"{len(by_date)} date(s)")
        self._backdates.clear()

    def _summary(self):
        base = super()._summary()
        s = self.line_stats
        return (f"{base} | lines created={s['created']} updated={s['updated']} "
                f"unchanged={s['unchanged']} skipped={s['skipped']}")
