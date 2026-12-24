"""
Wave 8 — ``Erp.Requisition`` (+ ``Erp.RequisitionItemDetail``) → ``Requisition``
(+ ``RequisitionLineItem``).

The largest table in the migration: 15,293 headers and 56,896 lines spanning
2023-01-10 → 2026-08-02, and the document waves 10, 11 and 13 all hang off.

A header and its lines migrate as **one** source row, with the lines attached as
``_lines``. Three reasons, in order of importance:

1. The hash then covers the lines, so an edited quantity re-opens its parent.
2. 15,293 source rows instead of 72,189.
3. ``RequisitionLineItem.save()`` calls ``requisition.calculate_total_amount()``
   every time. At 52,162 lines that is 52,162 redundant UPDATEs against the
   header; done this way the total is recomputed once per requisition.

Two things in the source are not what their names say.

**``FromRequisitionId`` / ``ToRequisitionId`` are warehouses**, not requisitions
— their values are ``Erp.StockInfo.StockInfoId`` (3 = TCL Central Store on
15,183 of 15,293 rows). This matters because ``from_store`` and ``to_store`` are
NOT NULL and KGeCom otherwise appears to record no warehouse at all. Same trap
as wave 5, where ``dbo.BankBranch`` held the bank *account*.

**``RTotalQty`` is 0 or NULL on all 56,896 rows.** The real quantity is ``RQty``;
``RExtraQty`` is 0 throughout.
"""
from collections import OrderedDict
from decimal import Decimal

from django.db import transaction
from django.db.models import F

from ...base.quantities import QUANTUM, ZERO as _ZERO, dec as _dec, money, product
from ...base.mapping_store import MappingStore, is_pending
from ...base.upsert_migrator import SkipRow, UpsertMigrator

PROJECT_MODULE = 'project_cost_center'
INVENTORY_MODULE = 'inventory_master'
BOQ_MODULE = 'boq'


#: Erp.StockInfo.StockInfoId of 'TCL Central Store' — the store 15,183 of the
#: 15,293 requisitions already use, and the fallback for the single row whose
#: store id is 0.
DEFAULT_OLD_STORE_ID = 3

BUDGETED = 'BUDGETED_BOQ_ITEMS'
GENERAL = 'GENERAL_ITEMS'

# Foreign keys excluded from ``full_clean``'s *field* validation. Django's
# ForeignKey.validate() issues a SELECT to prove the target exists; the migrator
# already holds the model instances, so that is 12 provably-redundant round
# trips per document against a remote database — 15,293 headers and 52,162
# lines make it hours. Model.clean() still runs in full and its errors are never
# filtered by ``exclude`` (django/db/models/base.py:1653), so the budget-linkage
# invariant on RequisitionLineItem is enforced exactly as before.
HEADER_FK_EXCLUDE = (
    'project', 'cost_center', 'from_store', 'to_store',
    'requested_by', 'created_by', 'submitted_by',
    'requisition_approved_by', 'rejected_by',
)
LINE_FK_EXCLUDE = (
    'requisition', 'requisition_item', 'unit',
    'boq_budgeting_line', 'project_work',
)

#: ApprovalStatus 0 = pending, 1 = approved, 2 = rejected. ``StatusId`` is
#: deliberately not consulted — see the wave 8 plan, section 2.
APPROVED, REJECTED = 1, 2


def _stamp(value):
    """
    A source timestamp as an aware datetime.

    pyodbc returns naive values and ``RequisitionApprovedDate`` is a plain
    ``date``. Django would accept both and interpret them in ``TIME_ZONE``
    (``Asia/Dhaka``), which is the right reading — these are Dhaka wall-clock
    times — but it does it with a ``RuntimeWarning`` per row, and leaving the
    assumption implicit is how a later TIME_ZONE change silently shifts four
    years of history by six hours. Made explicit here instead.
    """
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


class RequisitionUpsertMigrator(UpsertMigrator):
    module = 'requisition'
    entity = 'requisitions'
    #: Never rewritten after creation. The last two are wave 10's to own: this
    #: migrator seeds them false/empty because at creation time no purchase
    #: order exists, but a later --refresh here would otherwise reset a flag
    #: wave 10 had correctly set, silently un-raising 267 requisitions.
    update_exclude = ('created_at', 'created_by', 'requisition_no',
                      'project', 'cost_center',
                      'raised_for_purchase_order', 'purchase_order_no')
    hash_exclude = ('ModifyDate', 'ModifyBy')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from requisition_management.models import Requisition
        self.model = Requisition
        self.resolver = resolver
        self._projects = None
        self._inventory = None
        self._boq = None
        self._project_objs: dict[str, object] = {}
        self._cost_centre_objs: dict[str, object] = {}
        self._warehouse_objs: dict[str, object] = {}
        self._item_objs: dict[str, object] = {}
        self._budget_objs: dict[str, object] = {}
        self._seen_numbers: dict[str, int] = {}
        self._number_cache: dict[int, str] = {}
        #: requisition pk -> (total_amount, RequisitionDate), written in bulk
        #: by post_migrate() because created_at is auto_now_add.
        self._finalisations: dict[str, tuple] = {}
        #: (old_pk, new_pk, hash, status, extra) tuples queued for record_many.
        self._line_mappings: list[tuple] = []
        #: Soft-deleted line ids that a purchase order points at — kept anyway.
        self._ordered_inactive: set[int] = set()
        self.line_stats = {
            'created': 0, 'updated': 0, 'unchanged': 0,
            'removed': 0, 'skipped': 0, 'budgeted': 0, 'general': 0,
        }

    # ------------------------------------------------------- cross-module maps

    @property
    def projects(self):
        if self._projects is None:
            self._projects = MappingStore(PROJECT_MODULE)
            self._projects.load('projects', 'cost_centers', 'warehouses', 'project_works')
        return self._projects

    @property
    def inventory(self):
        if self._inventory is None:
            self._inventory = MappingStore(INVENTORY_MODULE)
            self._inventory.load('items')
        return self._inventory

    @property
    def boq(self):
        if self._boq is None:
            self._boq = MappingStore(BOQ_MODULE)
            self._boq.load('budget_lines')
        return self._boq

    def project_for(self, old_cc_id, row):
        from project_management.models import Project

        key = str(old_cc_id or '')
        if key in self._project_objs:
            return self._project_objs[key]
        code = self.projects.get('projects', key)
        if not code or is_pending(code):
            raise SkipRow('cost centre is not mapped to a project',
                          cost_center_id=old_cc_id)
        project = Project.objects.filter(pk=code).first()
        if project is None:
            raise SkipRow('mapped project missing from target', project_code=code)
        self._project_objs[key] = project
        return project

    def cost_centre_for(self, old_cc_id):
        """
        ``Requisition.clean()`` insists the cost centre belongs to the project.
        All 54 cost centres these requisitions use satisfy that, but a mismatch
        must leave the FK null rather than fail the whole document — the field
        is optional and the project is the one that matters.
        """
        from cost_center.models import CostCenter

        key = str(old_cc_id or '')
        if key in self._cost_centre_objs:
            return self._cost_centre_objs[key]
        new_pk = self.projects.get('cost_centers', key)
        centre = CostCenter.objects.filter(pk=new_pk).first() if new_pk else None
        self._cost_centre_objs[key] = centre
        return centre

    def warehouse_for(self, old_store_id, row, field):
        from inventory_management.warehouse_management.models import Warehouse

        key = str(old_store_id or '')
        if key and key != '0' and key in self._warehouse_objs:
            return self._warehouse_objs[key]

        new_pk = self.projects.get('warehouses', key) if key and key != '0' else None
        warehouse = Warehouse.objects.filter(pk=new_pk).first() if new_pk else None

        if warehouse is None:
            fallback_pk = self.projects.get('warehouses', DEFAULT_OLD_STORE_ID)
            warehouse = Warehouse.objects.filter(pk=fallback_pk).first()
            if warehouse is None:
                raise SkipRow('no warehouse for the requisition and no fallback',
                              field=field, old_store_id=old_store_id)
            self.warn(row, 'unknown store id; used TCL Central Store',
                      field=field, old_store_id=old_store_id)
            return warehouse

        self._warehouse_objs[key] = warehouse
        return warehouse

    def item_for(self, old_product_id):
        from inventory_management.models import Item

        key = str(old_product_id or '')
        if key in self._item_objs:
            return self._item_objs[key]
        new_pk = self.inventory.get('items', key) if key and key != '0' else None
        item = (
            Item.objects.select_related('base_uom').filter(pk=new_pk).first()
            if new_pk else None
        )
        self._item_objs[key] = item
        return item

    def budget_line_for(self, old_bom_id):
        """Wave 7's ``BOQBudgetingLine`` for an old ``FinishProductBOM.ID``."""
        from project_management.budgeting_and_estimation.models import BOQBudgetingLine

        key = str(old_bom_id or '')
        if key in self._budget_objs:
            return self._budget_objs[key]
        new_pk = self.boq.get('budget_lines', key) if key and key != '0' else None
        line = None
        if new_pk and not is_pending(new_pk):
            line = (
                BOQBudgetingLine.objects
                .select_related('boq_budgeting_header__boq_header_line__boq_header')
                .filter(pk=new_pk)
                .first()
            )
        self._budget_objs[key] = line
        return line

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        header_table = self.config.OLD_DB_TABLES['requisition']
        line_table = self.config.OLD_DB_TABLES['requisition_item_detail']

        self.cursor.execute(
            f"SELECT RequisitionId, RequisitionNo, RequisitionBy, RequisitionDate, "
            f"       Description, FromRequisitionId, ToRequisitionId, IsSubmitted, "
            f"       CreatedBy, CreatedDate, ModifyBy, ModifyDate, "
            f"       RequisitionApprovedDate, IsActive, RequisitionStatus, "
            f"       DeliveredBy, DeliveredDate, DeliveryNo, RequisitionType, "
            f"       ApprovalStatus, CostCenterId, StatusId "
            f"FROM {header_table} WHERE CompanyId = ? ORDER BY RequisitionId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        headers = OrderedDict()
        for raw in self.cursor.fetchall():
            row = dict(zip(columns, raw))
            row['_lines'] = []
            headers[int(row['RequisitionId'])] = row

        # Lines in one pass. Ordering by ReqItemDetailId makes line_no stable
        # across runs, which unique_together (requisition, line_no) depends on.
        self.cursor.execute(
            f"SELECT d.ReqItemDetailId, d.RequisitionId, d.RProductId, d.RQty, "
            f"       d.RUnitPrice, d.FinishProductBOMId, d.IsActive, d.IsRejected, "
            f"       d.Remarks "
            f"FROM {line_table} d "
            f"JOIN {header_table} r ON d.RequisitionId = r.RequisitionId "
            f"WHERE r.CompanyId = ? "
            f"ORDER BY d.RequisitionId, d.ReqItemDetailId",
            (self.config.COMPANY_ID_OLD,),
        )
        line_columns = [c[0] for c in self.cursor.description]
        for raw in self.cursor.fetchall():
            line = dict(zip(line_columns, raw))
            header = headers.get(int(line['RequisitionId']))
            if header is not None:
                header['_lines'].append(line)

        self._load_ordered_lines()
        rows = list(headers.values())
        self._build_number_map(rows)
        return rows

    def _load_ordered_lines(self):
        """
        Soft-deleted requisition lines that a purchase order was nevertheless
        raised against.

        KGeCom's own requisition screen excludes ``IsActive = 0`` lines from the
        total, so they are dropped here too — but 11 of them are referenced by
        ``Erp.PurchaseOrderDetail.RequisitionItemDetailId``. Dropping those would
        leave wave 10 with 14 purchase-order rows whose requisition line does not
        exist, breaking the requisition-to-PO chain. They are kept, and flagged.
        """
        po_detail = self.config.OLD_DB_TABLES['purchase_order_detail']
        line_table = self.config.OLD_DB_TABLES['requisition_item_detail']
        header_table = self.config.OLD_DB_TABLES['requisition']
        self.cursor.execute(
            f"SELECT DISTINCT pod.RequisitionItemDetailId "
            f"FROM {po_detail} pod "
            f"JOIN {line_table} d ON pod.RequisitionItemDetailId = d.ReqItemDetailId "
            f"JOIN {header_table} r ON d.RequisitionId = r.RequisitionId "
            f"WHERE r.CompanyId = ? AND d.IsActive = 0",
            (self.config.COMPANY_ID_OLD,),
        )
        self._ordered_inactive = {int(row[0]) for row in self.cursor.fetchall()}

    def source_pk(self, row):
        return int(row['RequisitionId'])

    # ------------------------------------------------------------ requisition no

    def _build_number_map(self, rows):
        """
        Assign every ``requisition_no`` up front, over the whole result set.

        The de-duplication counter must see all 15,293 rows to be stable: on a
        re-run only changed rows reach ``build_payload``, so a lazily-derived
        counter would restart and the row suffixed ``-2`` last time would claim
        the bare number and collide with its own sibling. Waves 3 and 7 both hit
        this shape of bug.
        """
        self._seen_numbers.clear()
        self._number_cache.clear()
        for row in rows:
            old_id = int(row['RequisitionId'])
            number = (row.get('RequisitionNo') or '').strip()
            if not number:
                # 8 rows. A synthetic key keyed on the source PK is stable and
                # obviously synthetic to anyone reading it.
                self._number_cache[old_id] = f"MIG-REQ-{old_id}"
                continue
            seen = self._seen_numbers.get(number, 0) + 1
            self._seen_numbers[number] = seen
            self._number_cache[old_id] = (
                number if seen == 1 else f"{number}-{seen}"
            )[:100]

    def number_for(self, row):
        return self._number_cache[int(row['RequisitionId'])]

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        old_id = int(row['RequisitionId'])
        project = self.project_for(row.get('CostCenterId'), row)
        centre = self.cost_centre_for(row.get('CostCenterId'))
        if centre is not None and centre.cost_center_project_id != project.pk:
            self.warn(row, 'cost centre belongs to another project; left unset',
                      cost_center_id=row.get('CostCenterId'))
            centre = None

        requested_by = self.resolver.resolve(row.get('RequisitionBy'), required=True)
        created_by = self.resolver.resolve(row.get('CreatedBy')) or requested_by

        status = self.status_for(row)
        submitted_at = _stamp(row.get('CreatedDate')) if bool(row.get('IsSubmitted')) else None

        remarks = ' | '.join(
            part for part in (
                (row.get('DeliveryNo') or '').strip() and
                f"Delivery No: {row['DeliveryNo'].strip()}",
                (row.get('DeliveredBy') or '').strip() and
                f"Delivered by: {row['DeliveredBy'].strip()}",
            ) if part
        ) or None

        if not bool(row.get('IsActive', True)):
            self.warn(row, 'source requisition is inactive (no equivalent state in Nexora)',
                      requisition_id=old_id, status=status)

        payload = {
            'requisition_no': self.number_for(row),
            'project': project,
            'cost_center': centre,
            'from_store': self.warehouse_for(row.get('FromRequisitionId'), row, 'from_store'),
            'to_store': self.warehouse_for(row.get('ToRequisitionId'), row, 'to_store'),
            'priority': 'MEDIUM',            # KGeCom has no priority
            'description': (row.get('Description') or '').strip() or None,
            'remarks': remarks,
            # required_by_date stays null: there is no source column, and
            # Requisition.clean() rejects a past date on creation — which every
            # one of these historical documents would carry.
            'required_by_date': None,
            'expected_delivery_date': row.get('DeliveredDate'),
            'requested_by': requested_by,
            'created_by': created_by,
            'requisition_status': status,
            'submitted_by': created_by if submitted_at else None,
            'submitted_at': submitted_at,
            'requisition_approval_date': (
                _stamp(row.get('RequisitionApprovedDate')) if status == 'APPROVED' else None
            ),
            # requisition_approved_by / rejected_by have no source column.
            # Wave 13 fills them from SignatoryApprovalMap.
            'rejected_at': _stamp(row.get('ModifyDate')) if status == 'REJECTED' else None,
            # Seeded false; wave 10 sets it and owns it from then on, which is
            # why it is in update_exclude.
            'raised_for_purchase_order': False,
            '_lines': row['_lines'],
            '_requisition_date': row.get('RequisitionDate'),
        }

        self.project_lines(payload)
        return payload

    def status_for(self, row):
        """
        DRAFT / SUBMITTED / APPROVED / REJECTED.

        ``StatusId`` is not consulted. Nothing supports a reading of it:
        ``StatusId = 4`` is 100% approved but ``StatusId = 3`` is 98%
        *un*approved, and neither correlates with a delivery date (36 rows in
        15,293 have one). ``RECIEVED`` is left to wave 11, which replays the
        receipts and can set it from quantities that exist.
        """
        if not bool(row.get('IsSubmitted')):
            return 'DRAFT'
        approval = row.get('ApprovalStatus')
        if approval == REJECTED:
            return 'REJECTED'
        if approval == APPROVED:
            return 'APPROVED'
        return 'SUBMITTED'

    # ------------------------------------------------- payload without markers

    @staticmethod
    def _model_payload(payload):
        return {k: v for k, v in payload.items() if not k.startswith('_')}

    #: Sentinel appended to ``changed`` when only the lines moved. Never a real
    #: field name, so ``apply_update`` strips it before writing.
    LINES_CHANGED = '_lines_changed'

    def diff(self, obj, payload):
        """
        Header fields that moved, plus a sentinel when only the *lines* did.

        Without the sentinel a line-only edit is detected and then discarded: the
        source hash covers ``_lines``, so an edited quantity does re-open the
        requisition — but every header field then compares equal, ``changed``
        comes back empty, and ``_migrate_one`` records the row as unchanged
        without ever calling ``sync_lines``. The corrected quantity would never
        be written, which is exactly the create-and-update guarantee this
        migration exists to provide.
        """
        changed = super().diff(obj, self._model_payload(payload))
        if self._lines_moved(obj, payload):
            changed.append(self.LINES_CHANGED)
        return changed

    def _lines_moved(self, obj, payload):
        """
        True when what is stored no longer matches what the source now says.

        One aggregate per requisition, and only for rows that already failed the
        hash check (or a --refresh), so a plain re-run pays nothing. Count plus
        summed line total catches an added, removed, re-quantified or re-priced
        line; an item swapped at an identical quantity and price would slip
        through, which is why the source hash — not this — is the primary guard.
        """
        from django.db.models import Count, Sum
        from requisition_management.models import RequisitionLineItem

        stored = RequisitionLineItem.objects.filter(requisition=obj).aggregate(
            n=Count('id'), total=Sum('line_total'),
        )
        expected_total = payload.get('_line_total', _ZERO)
        expected_count = payload.get('_line_count', 0)
        return (
            (stored['n'] or 0) != expected_count
            or money(stored['total'] or _ZERO) != money(expected_total)
        )

    def apply_update(self, obj, payload, changed):
        fields = [f for f in changed if f != self.LINES_CHANGED]
        for field in fields:
            setattr(obj, field, payload[field])
        if fields:
            obj.full_clean(exclude=HEADER_FK_EXCLUDE)
            super(self.model, obj).save(update_fields=sorted(fields))
        self.sync_lines(obj, payload, is_new=False)
        self.finalise(obj, payload)
        return obj

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        return self.model.objects.filter(
            requisition_no=payload['requisition_no']
        ).first()

    # ----------------------------------------------------------------- create

    def create(self, row, payload):
        requisition = self.model(**self._model_payload(payload))
        # Requisition.save() calls full_clean() with no exclusions. Validate
        # explicitly first, then write — see HEADER_FK_EXCLUDE.
        requisition.full_clean(exclude=HEADER_FK_EXCLUDE)
        super(self.model, requisition).save()
        self.sync_lines(requisition, payload, is_new=True)
        self.finalise(requisition, payload)
        return requisition

    def finalise(self, requisition, payload):
        """
        Stamp the header total and queue the ``created_at`` back-date.

        ``calculate_total_amount()`` would do the total with a SELECT plus an
        UPDATE per requisition; the lines were just built here, so summing them
        in Python and folding the value into the same batched UPDATE as
        ``created_at`` costs nothing. The number is identical — the model
        computes ``Sum(quantity * unit_price)`` quantized to 3 dp.
        """
        total = payload.get('_line_total', _ZERO)
        requisition.total_amount = total
        self._finalisations[str(requisition.pk)] = (
            total, payload.get('_requisition_date'),
        )

    # ------------------------------------------------------------------ lines

    def line_fields(self, source):
        """
        Model fields for one source line, or None if it cannot be migrated.

        Kept separate from ``sync_lines`` so a dry run can resolve every line
        without writing one — waves 6 and 7 both shipped dry runs that reported
        zero for tallies living in a path only ``create()`` reached.
        """
        detail_id = int(source['ReqItemDetailId'])

        item = self.item_for(source.get('RProductId'))
        if item is None:
            self._skip_line(detail_id, 'line has no resolvable item',
                            product_id=source.get('RProductId'))
            return None

        quantity = _dec(source.get('RQty'))
        if quantity <= _ZERO:
            # RequisitionLineItem.clean() rejects quantity <= 0. 4,403 rows.
            self._skip_line(detail_id, 'line quantity is zero or negative',
                            quantity=str(quantity))
            return None

        unit = item.base_uom
        if unit is None:
            self._skip_line(detail_id, 'item has no base unit of measure',
                            product_id=source.get('RProductId'))
            return None

        # Decided before budget_linkage() so the budgeted/general tallies count
        # only lines that are actually written.
        if not bool(source.get('IsActive', True)):
            if detail_id not in self._ordered_inactive:
                # KGeCom's requisition screen leaves these out of the total, so
                # they are not part of what the document says. Migrating them
                # inflated 2,528 requisitions and left 6,471 lines that waves 10
                # and 11 could raise a PO or GRN against.
                self._skip_line(
                    detail_id,
                    'line is soft-deleted in KGeCom (excluded from its total there)',
                    rejected=bool(source.get('IsRejected')),
                )
                return None
            self._warn_line(
                detail_id,
                'line is soft-deleted but carries a purchase order; kept for wave 10',
            )
        elif bool(source.get('IsRejected')):
            self._warn_line(detail_id, 'source line is flagged rejected (no per-line field in Nexora)')

        item_type, budget_line, project_work = self.budget_linkage(source, item)
        rate = _dec(source.get('RUnitPrice'))
        # The line total is computed at SOURCE precision, not from the two
        # rounded values above. KGeCom's own requisition screen shows
        # 0.5715 x 350000 as 200,025.00; rounding the quantity to 0.572 first
        # and then multiplying gives 200,200.00 — 175 Taka wrong on one line.
        # 174 of these 56,896 lines carry a quantity finer than 3 dp, and
        # requisition_quantity cannot hold it, so the quantity is the value that
        # gives, not the money. See base/quantities.product().
        line_total = product(source.get('RQty'), source.get('RUnitPrice'))

        return {
            # 'requisition' is filled in by sync_lines once the header exists.
            'requisition': None,
            'requisition_item': item,
            'requisition_item_type': item_type,
            'boq_budgeting_line': budget_line,
            'project_work': project_work,
            'unit': unit,
            'requisition_quantity': quantity,
            'unit_price': rate,
            'line_total': line_total,
            'requisition_remarks': (source.get('Remarks') or '').strip() or None,
        }

    def budget_linkage(self, source, item):
        """
        ``(item_type, boq_budgeting_line, project_work)``.

        BUDGETED_BOQ_ITEMS requires *both* a migrated budget line and that the
        budget line's item is this line's item — ``RequisitionLineItem.clean()``
        rejects the pair otherwise. On 154 lines KGeCom disagrees with itself
        there; those become GENERAL_ITEMS, keeping what the document says was
        requested (which waves 10 and 11 reference downstream) rather than
        rewriting it to match a link the old system already contradicts.
        """
        detail_id = int(source['ReqItemDetailId'])
        old_bom_id = source.get('FinishProductBOMId')
        if not old_bom_id:
            self.line_stats['general'] += 1
            return GENERAL, None, None

        budget_line = self.budget_line_for(old_bom_id)
        if budget_line is None:
            self._warn_line(detail_id, 'BOM row was not migrated as a budget line',
                            bom_id=old_bom_id)
            self.line_stats['general'] += 1
            return GENERAL, None, None

        if budget_line.boq_item_id != item.pk:
            self._warn_line(detail_id, 'budget item differs from the requisition item',
                            bom_id=old_bom_id)
            self.line_stats['general'] += 1
            return GENERAL, None, None

        header_line = budget_line.boq_budgeting_header.boq_header_line
        project_work = header_line.boq_header.project_work if header_line else None
        if project_work is None:
            # project_work is mandatory for BUDGETED; without it the line cannot
            # be budget-tracked, so it is honest to fall back rather than fail.
            self._warn_line(detail_id, 'budget line has no project work; treated as general',
                            bom_id=old_bom_id)
            self.line_stats['general'] += 1
            return GENERAL, None, None

        self.line_stats['budgeted'] += 1
        return BUDGETED, budget_line, project_work

    def project_lines(self, payload):
        """
        Resolve every line **once**, up front, and cache the result on the payload.

        Two callers need the resolved lines before anything is written: a dry
        run, to report the counts it would produce, and ``diff()``, to know
        whether the stored lines still match the source. ``sync_lines`` then
        reuses the same list rather than resolving again — resolving twice would
        double every skip tally and file every issue twice.
        """
        total = _ZERO
        resolved = []
        for source in payload['_lines']:
            fields = self.line_fields(source)
            if fields is None:
                continue
            resolved.append((int(source['ReqItemDetailId']), fields))
            total += fields['line_total']

        payload['_resolved'] = resolved
        payload['_line_total'] = total
        payload['_line_count'] = len(resolved)
        if self.dry_run:
            self.line_stats['created'] += len(resolved)

    def sync_lines(self, requisition, payload, *, is_new=False):
        """
        Bring one requisition's lines in step with the source.

        Lines are validated individually with
        ``full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)`` — so
        ``clean()``'s budget-linkage invariant and every field rule still apply
        — and written with ``bulk_create``. Two exclusions, both provably safe:

        * ``validate_unique`` covers only ``(requisition, line_no)``, which this
          method assigns itself and so cannot collide.
        * ``LINE_FK_EXCLUDE`` skips ForeignKey existence SELECTs for targets the
          migrator already holds as model instances.

        Together they remove roughly six round trips per line across 52,162
        lines without weakening a single rule the model enforces.
        """
        from requisition_management.models import RequisitionLineItem

        existing = {} if is_new else {
            str(line.pk): line
            for line in RequisitionLineItem.objects.filter(requisition=requisition)
        }

        if not is_new:
            self._clear_the_way(requisition, payload, existing)

        kept = set()
        to_create = []
        line_no = 0

        for detail_id, fields in payload['_resolved']:
            line_no += 1
            fields['line_no'] = line_no
            fields['requisition'] = requisition
            mapped_pk = None if is_new else self.store.get(
                'requisition_line_items', detail_id
            )
            line = existing.get(str(mapped_pk)) if mapped_pk else None

            if line is None:
                line = RequisitionLineItem(**fields)
                self._apply_start_state(line)
                line.full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)
                to_create.append((detail_id, line))
                continue

            changed = [
                name for name, value in fields.items()
                if not self._equal(getattr(line, name, None), value)
            ]
            if changed:
                for name in changed:
                    setattr(line, name, fields[name])
                changed += self._hold_within_request(detail_id, line)
                line.full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)
                # Bypass RequisitionLineItem.save(), which re-runs full_clean
                # with no exclusions and then recomputes the header total.
                super(RequisitionLineItem, line).save(
                    update_fields=sorted(set(changed))
                )
                self.line_stats['updated'] += 1
            else:
                self.line_stats['unchanged'] += 1
            kept.add(line.pk)
            self._line_mappings.append(
                (detail_id, str(line.pk), '', 'migrated', {})
            )

        if to_create:
            RequisitionLineItem.objects.bulk_create([line for _, line in to_create])
            for detail_id, line in to_create:
                kept.add(line.pk)
                self.line_stats['created'] += 1
                self._line_mappings.append(
                    (detail_id, str(line.pk), '', 'migrated', {})
                )

        # Flush in batches so a long run does not hold 52,162 tuples in memory
        # and so a crash leaves most of the mappings already durable.
        if len(self._line_mappings) >= 5000:
            self._flush_line_mappings()

    def _forget_line_mappings(self, requisition, stale_pks):
        """Delete the ``requisition_line_items`` mappings for removed lines."""
        from ...models import MigrationMap

        MigrationMap.objects.filter(
            module=self.module, entity='requisition_line_items',
            new_pk__in=sorted(stale_pks),
        ).delete()
        bucket = self.store._cache.get('requisition_line_items')
        if bucket:
            for old_pk in [k for k, v in bucket.items() if v.new_pk in stale_pks]:
                bucket.pop(old_pk, None)

    #: Added to every surviving line_no before renumbering. Any value larger
    #: than the biggest line count in the data works; 100000 is unmistakable if
    #: one ever leaks into a report.
    LINE_NO_OFFSET = 100000

    def _clear_the_way(self, requisition, payload, existing):
        """
        Delete the lines the source no longer has, then move the survivors out
        of the way so they can be renumbered.

        Both steps have to happen *before* anything is written.
        ``unique_together (requisition, line_no)`` means a survivor moving from
        line 3 to line 1 collides with whatever still holds line 1 — either a
        row about to be deleted, or another survivor that has not moved yet.
        Deleting first removes the first case; offsetting every remaining
        line_no by a constant removes the second, since adding the same number
        to all of them cannot create a duplicate.
        """
        from requisition_management.models import RequisitionLineItem

        wanted = {
            str(self.store.get('requisition_line_items', detail_id))
            for detail_id, _ in payload['_resolved']
        }
        stale = [line for pk, line in existing.items() if pk not in wanted]
        if stale:
            stale_pks = {str(line.pk) for line in stale}
            RequisitionLineItem.objects.filter(
                pk__in=[line.pk for line in stale]
            ).delete()
            for line in stale:
                existing.pop(str(line.pk), None)
                self.line_stats['removed'] += 1
            # Drop their mappings too. A mapping left pointing at a deleted row
            # is worse than no mapping: wave 10 resolves
            # PurchaseOrderDetail.RequisitionItemDetailId through this table, and
            # would attach a purchase order to a line that no longer exists.
            self._forget_line_mappings(requisition, stale_pks)

        if existing:
            RequisitionLineItem.objects.filter(
                pk__in=[line.pk for line in existing.values()]
            ).update(line_no=F('line_no') + self.LINE_NO_OFFSET)
            for line in existing.values():
                line.line_no += self.LINE_NO_OFFSET

    def _hold_within_request(self, detail_id, line):
        """
        Keep the fulfilment quantities inside a request KGeCom has since cut.

        After the 2026-10-01 merge KGeCom users lowered quantities on lines that
        were already ordered (SN2S-REQ-260421-12953: 2.07 -> 2, with 2.07 ordered),
        and ``clean()`` refuses ordered or received above what is requested — 3
        requisitions failed on the 2026-12-23 rehearsal. These fields are not
        wave 8's: wave 10 rewrites ``ordered_quantity`` from every purchase order
        on each run, capped at the request, and wave 11 does the same for
        ``received_quantity``. So they are only held at the new request here,
        for this save, and the waves that own them settle them later in the run.
        Returns the extra fields to write.
        """
        held = []
        limit = line.requisition_quantity
        ceilings = [('ordered_quantity', limit)]
        if line.requisition_item_type == GENERAL:
            ceilings.append(('received_quantity', limit))
        else:
            ceilings.append(('received_quantity', min(limit, line.ordered_quantity or _ZERO)))
        for name, ceiling in ceilings:
            value = getattr(line, name, None) or _ZERO
            if value > ceiling:
                setattr(line, name, ceiling)
                held.append(name)
                self._warn_line(detail_id, f'requisition quantity lowered in KGeCom below {name}; '
                                           'held at the request until waves 10 and 11 recompute it',
                                requested=str(limit), previous=str(value))
        return held

    @staticmethod
    def _apply_start_state(line):
        """
        The fulfilment state a freshly migrated line starts in.

        ``bulk_create`` does not call ``save()``, so these would keep their field
        defaults — which happen to be the same values, but relying on that is
        how a default change becomes a silent data change.

        Set on **creation only**. Wave 10 owns ``order_status`` and wave 11 owns
        the rest; re-deriving them whenever a line is corrected would let a
        price fix silently un-order a line that has a purchase order against it.

        ``line_total`` is not derived here either. It arrives already computed
        at source precision, and recomputing it from the stored 3-dp quantity
        and price is precisely the defect the wave 10 cross-check exposed.
        """
        line.order_status = 'NOT_ORDERED'
        line.receive_status = 'NOT_RECEIVED'
        line.issue_status = 'NOT_ISSUED'
        line.transfer_status = 'NOT_TRANSFERRED'

    # ------------------------------------------------------------ line issues

    def _skip_line(self, detail_id, reason, **detail):
        self._issues.append({
            'module': self.module, 'entity': 'requisition_line_items',
            'old_pk': str(detail_id), 'severity': 'skip',
            'reason': reason, 'detail': detail,
        })
        self.line_stats['skipped'] += 1

    def _warn_line(self, detail_id, reason, **detail):
        self._issues.append({
            'module': self.module, 'entity': 'requisition_line_items',
            'old_pk': str(detail_id), 'severity': 'warn',
            'reason': reason, 'detail': detail,
        })

    # -------------------------------------------------------------- finishing

    def post_migrate(self):
        """
        Write ``total_amount`` and back-date ``created_at``, in bulk.

        ``created_at`` is ``auto_now_add``, which ignores anything set before
        INSERT — so it has to be an UPDATE. Both fields are written together,
        grouped by date so 15,293 rows become one statement per distinct
        requisition date rather than 15,293 round trips.
        """
        self._flush_line_mappings()
        self._prune_orphan_line_mappings()
        if self.dry_run or not self._finalisations:
            return

        from requisition_management.models import Requisition

        by_date: dict = {}
        totals: dict = {}
        for pk, (total, raised) in self._finalisations.items():
            totals.setdefault(total, []).append(pk)
            if raised is None:
                continue
            by_date.setdefault(_stamp(raised), []).append(pk)

        with transaction.atomic():
            for stamp, pks in by_date.items():
                Requisition.objects.filter(pk__in=pks).update(created_at=stamp)
            for total, pks in totals.items():
                Requisition.objects.filter(pk__in=pks).update(total_amount=total)

        self.log(f"[{self.module}.{self.entity}] back-dated created_at on "
                 f"{len(by_date and self._finalisations)} requisition(s) across "
                 f"{len(by_date)} date(s); wrote {len(totals)} distinct total(s)")
        self._finalisations.clear()

    def _prune_orphan_line_mappings(self):
        """
        Delete ``requisition_line_items`` mappings whose target no longer exists.

        ``_clear_the_way`` forgets a mapping at the moment it deletes the line,
        but that only covers lines removed by *this* run. Mappings orphaned by
        an earlier run — or by anything that deleted a line outside the migrator
        — would survive forever, and wave 10 resolves
        ``PurchaseOrderDetail.RequisitionItemDetailId`` through this table. A
        mapping pointing at a deleted row would attach a purchase order to a
        line that is not there. Sweeping on every run makes that self-healing
        rather than something to remember.
        """
        if self.dry_run:
            return 0

        from requisition_management.models import RequisitionLineItem

        from ...models import MigrationMap

        mapped = set(
            MigrationMap.objects
            .filter(module=self.module, entity='requisition_line_items')
            .exclude(new_pk='')
            .values_list('new_pk', flat=True)
        )
        if not mapped:
            return 0

        alive = {
            str(pk) for pk in
            RequisitionLineItem.objects.values_list('pk', flat=True)
        }
        orphans = mapped - alive
        if not orphans:
            return 0

        MigrationMap.objects.filter(
            module=self.module, entity='requisition_line_items',
            new_pk__in=sorted(orphans),
        ).delete()
        bucket = self.store._cache.get('requisition_line_items')
        if bucket:
            for old_pk in [k for k, v in bucket.items() if v.new_pk in orphans]:
                bucket.pop(old_pk, None)
        self.log(f"[{self.module}.{self.entity}] pruned {len(orphans)} mapping(s) "
                 f"pointing at deleted line items")
        return len(orphans)

    # -------------------------------------------------------- line mappings

    def _flush_line_mappings(self):
        """
        Write the queued line mappings in one statement.

        ``store.record()`` is a SELECT plus a write per call. At 52,162 lines
        that is 104,000 round trips to a remote database — the single largest
        cost in this wave before it was batched.
        """
        if not self._line_mappings:
            return
        self.store.record_many('requisition_line_items', self._line_mappings)
        self._line_mappings.clear()

    def extra_for(self, row, obj, payload):
        return {
            'requisition_no': obj.requisition_no,
            'status': obj.requisition_status,
            'line_count': len(payload['_lines']),
        }

    # -------------------------------------------------------------- reporting

    def _summary(self):
        base = super()._summary()
        s = self.line_stats
        return (f"{base} | lines created={s['created']} updated={s['updated']} "
                f"unchanged={s['unchanged']} skipped={s['skipped']} "
                f"(budgeted={s['budgeted']} general={s['general']})")
