"""
Wave 2c — Erp.OrderMaster → ProjectWorks.

The old menu calls ``Erp.OrderMaster`` the "Project Division List": each row is a
division/work package under a cost centre, and ``Erp.OrderDetail`` holds its BOQ
line items (migrated in wave 7).

191 rows for CompanyId = 2 across 47 cost centres.

``CustomerPONo`` — despite the name — holds the division's actual title
('Division-2 Strengthening of Runway and Taxiway Including Shoulder') and is
populated on all 191 rows, so it becomes ``project_work_name``. The migrator
this replaces fell back to ``f'Work {old_id}'`` whenever it was blank, which
would have been the visible name for every work had the column been empty.

``project_work_id`` preserves ``OrderNo`` (max 22 chars, field allows 30) —
these are document references the site teams recognise, not a numbering scheme.

Status mapping, per the migration decisions:
    IsActive = 0  → cancelled       (15 rows)
    Status   = 1  → in_progress     (90 rows, BOQ budget approved)
    Status   = 0  → pending        (101 rows)
"""
from ...base.mapping_store import is_pending
from ...base.upsert_migrator import SkipRow, UpsertMigrator

STATUS_BY_FLAG = {1: 'in_progress', 0: 'pending'}
INACTIVE_STATUS = 'cancelled'


class ProjectWorksUpsertMigrator(UpsertMigrator):
    module = 'project_cost_center'
    entity = 'project_works'
    # project_work_id is the primary key.
    update_exclude = ('created_at', 'project_work_id', 'project')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreateDate', 'CreatedBy')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from project_management.models import ProjectWorks
        self.model = ProjectWorks
        #: OrderNo -> count seen, for the one duplicated OrderNo in this data.
        self._seen_work_ids: dict[str, int] = {}

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['order_master']
        self.cursor.execute(
            f"SELECT OrderMasterId, CostCenterId, OrderNo, CustomerPONo, "
            f"OrderDate, ExpectedDeliveryDate, Status, IsActive, TotalAmount, "
            f"Remarks, CreatedBy, CreateDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY OrderMasterId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['OrderMasterId'])

    # ------------------------------------------------------------- work id

    def work_id_for(self, row):
        """
        ``OrderNo``, de-duplicated.

        'TST-260704-2' is used by two OrderMasters (215 and 217) under different
        cost centres, so the second occurrence gets a ``-2`` suffix rather than
        colliding on the primary key. Ordering by OrderMasterId makes which one
        gets suffixed deterministic across runs.
        """
        order_no = (row.get('OrderNo') or '').strip()
        if not order_no:
            raise SkipRow('OrderMaster has no OrderNo',
                          order_master_id=row['OrderMasterId'])

        seen = self._seen_work_ids.get(order_no, 0) + 1
        self._seen_work_ids[order_no] = seen
        if seen == 1:
            return order_no[:30]

        suffixed = f"{order_no}-{seen}"[:30]
        self.warn(row, 'duplicate OrderNo suffixed',
                  order_no=order_no, work_id=suffixed,
                  order_master_id=row['OrderMasterId'])
        return suffixed

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        from project_management.models import Project

        old_cc_id = row.get('CostCenterId')
        if not old_cc_id:
            raise SkipRow('OrderMaster has no CostCenterId',
                          order_master_id=row['OrderMasterId'])

        project_code = self.store.get('projects', old_cc_id)
        if not project_code:
            raise SkipRow('cost centre not mapped to a project',
                          cost_center_id=old_cc_id,
                          order_master_id=row['OrderMasterId'])

        project = None
        if not is_pending(project_code):
            project = Project.objects.filter(pk=project_code).first()
            if project is None:
                raise SkipRow('project missing from target',
                              project_code=project_code)

        name = (row.get('CustomerPONo') or '').strip()
        if not name:
            name = (row.get('OrderNo') or '').strip() or f"Work {row['OrderMasterId']}"

        if not bool(row.get('IsActive', True)):
            status = INACTIVE_STATUS
        else:
            status = STATUS_BY_FLAG.get(row.get('Status'), 'pending')

        return {
            'project': project,
            'project_work_name': name[:100],
            'project_work_status': status,
            'expected_delivery_date': row.get('ExpectedDeliveryDate'),
        }

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        work_id = self._work_id_cache(row)
        return self.model.objects.filter(pk=work_id).first()

    def _work_id_cache(self, row):
        """
        work_id_for() has a side effect (the duplicate counter), so it must run
        exactly once per source row. locate() and create() both need the value,
        hence the per-row cache.
        """
        key = int(row['OrderMasterId'])
        cached = getattr(self, '_work_ids', None)
        if cached is None:
            cached = self._work_ids = {}
        if key not in cached:
            cached[key] = self.work_id_for(row)
        return cached[key]

    def create(self, row, payload):
        work = self.model(project_work_id=self._work_id_cache(row), **payload)
        # ProjectWorks.clean() rejects an expected_delivery_date earlier than
        # created_at. created_at is auto_now_add, so on a historical work whose
        # delivery date is in the past that check always fires — drop the date
        # rather than lose the work, and say so.
        try:
            work.save()
        except Exception:
            if payload.get('expected_delivery_date') is None:
                raise
            self.warn(row, 'expected_delivery_date rejected by clean(), dropped',
                      expected_delivery_date=str(payload['expected_delivery_date']))
            work = self.model(
                project_work_id=self._work_id_cache(row),
                **{**payload, 'expected_delivery_date': None},
            )
            work.save()
        return work

    def new_pk(self, obj):
        return obj.project_work_id

    def extra_for(self, row, obj, payload):
        return {
            'project_work_id': obj.project_work_id,
            'order_no': (row.get('OrderNo') or '').strip(),
            'project_code': payload['project'].project_code if payload.get('project') else None,
        }
