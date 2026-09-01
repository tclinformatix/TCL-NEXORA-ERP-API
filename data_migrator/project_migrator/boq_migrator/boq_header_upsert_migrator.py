"""
Wave 7a — ``Erp.OrderMaster`` → ``BOQHeader``.

The same 191 rows wave 2 turned into ``ProjectWorks``. Each is a division/work
package under a cost centre; this pass gives it the BOQ that wave 7b fills with
line items.

``BOQHeader`` carries ``unique_together (project, project_work)`` and wave 2
created exactly one ``ProjectWorks`` per ``OrderMaster``, so the pair is unique
by construction — which is also why ``locate()`` matches on the project work
rather than on ``code``. A header whose ``OrderNo`` was edited in KGeCom is then
updated in place instead of being duplicated under a second code.

Status, per the wave 7 decisions:
    Status = 1  → approved   (90 rows — the division's BOQ was signed off)
    Status = 0  → draft      (101 rows)
    IsActive = 0 → draft     (15 rows; the cancellation is recorded on the
                              parent ProjectWorks, which does have that state)

``OrderDate`` becomes ``created_at``, written after the INSERT because the field
is ``auto_now_add``. It is not cosmetic: ``BOQHeader.Meta.ordering`` is
``['-created_at']``, so without it the BOQ list is in migration order.
"""
from datetime import date as _date, datetime, time

from ...base.mapping_store import MappingStore
from ...base.upsert_migrator import SkipRow, UpsertMigrator, as_aware

PROJECT_MODULE = 'project_cost_center'

STATUS_BY_FLAG = {1: 'approved', 0: 'draft'}
INACTIVE_STATUS = 'draft'


def _stamp(value):
    """BOQHeader.created_at is a DateTimeField; a source date becomes midnight."""
    if isinstance(value, datetime):
        return as_aware(value)
    if isinstance(value, _date):
        return as_aware(datetime.combine(value, time.min))
    return None


class BOQHeaderUpsertMigrator(UpsertMigrator):
    module = 'boq'
    entity = 'boq_headers'
    # project/project_work are this header's identity, not editable data.
    update_exclude = ('created_at', 'project', 'project_work')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreateDate', 'CreatedBy')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from project_management.boq_management.models import BOQHeader
        self.model = BOQHeader
        self._works = None
        #: OrderNo -> times seen, for the one OrderNo used by two divisions.
        self._seen_codes: dict[str, int] = {}
        self._code_cache: dict[int, str] = {}
        #: {OrderMasterId: OrderDate}, filled by fetch_source so post_migrate can
        #: back-date every header, not just the ones whose hash moved this run.
        self._order_dates: dict[int, object] = {}

    # ------------------------------------------------------- cross-module maps

    @property
    def works(self):
        """Wave 2's ``OrderMasterId`` → ``ProjectWorks.pk`` mapping."""
        if self._works is None:
            self._works = MappingStore(PROJECT_MODULE)
            self._works.load('project_works')
        return self._works

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['order_master']
        self.cursor.execute(
            f"SELECT OrderMasterId, CostCenterId, OrderNo, CustomerPONo, "
            f"OrderDate, Status, IsActive, Remarks, "
            f"CreatedBy, CreateDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY OrderMasterId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        rows = [dict(zip(columns, row)) for row in self.cursor.fetchall()]
        self._build_code_map(rows)
        for row in rows:
            stamp = _stamp(row.get('OrderDate')) or _stamp(row.get('CreateDate'))
            if stamp is not None:
                self._order_dates[int(row['OrderMasterId'])] = stamp
        return rows

    def source_pk(self, row):
        return int(row['OrderMasterId'])

    # -------------------------------------------------------------------- code

    def _build_code_map(self, rows):
        """
        Assign every ``code`` up front, over the whole result set.

        Deriving it lazily inside ``build_payload`` would be wrong: on a re-run
        the unchanged rows take the fast path and never reach that method, so
        the duplicate counter would restart and the row that got ``-2`` last
        time would claim the bare code this time — a unique-constraint failure
        against its own sibling. Wave 3 had exactly this latent bug.
        """
        self._seen_codes.clear()
        self._code_cache.clear()
        for row in rows:
            order_no = (row.get('OrderNo') or '').strip()
            if not order_no:
                continue
            seen = self._seen_codes.get(order_no, 0) + 1
            self._seen_codes[order_no] = seen
            code = order_no if seen == 1 else f"{order_no}-{seen}"
            self._code_cache[int(row['OrderMasterId'])] = code[:50]

    def code_for(self, row):
        code = self._code_cache.get(int(row['OrderMasterId']))
        if not code:
            raise SkipRow('OrderMaster has no OrderNo',
                          order_master_id=row['OrderMasterId'])
        return code

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        from project_management.models import ProjectWorks

        old_id = int(row['OrderMasterId'])
        work_pk = self.works.get('project_works', old_id)
        if not work_pk:
            raise SkipRow('OrderMaster has no migrated ProjectWorks',
                          order_master_id=old_id)

        work = (
            ProjectWorks.objects
            .select_related('project')
            .filter(pk=work_pk)
            .first()
        )
        if work is None:
            raise SkipRow('mapped ProjectWorks missing from target',
                          project_work_id=work_pk, order_master_id=old_id)
        if work.project is None:
            raise SkipRow('ProjectWorks is not attached to a project',
                          project_work_id=work_pk, order_master_id=old_id)

        # CustomerPONo holds the division's actual title, not a PO number —
        # 'Division-2 Strengthening of Runway and Taxiway'. Populated on all 191.
        title = (row.get('CustomerPONo') or '').strip()
        if not title:
            title = (row.get('OrderNo') or '').strip() or f"BOQ {old_id}"

        if not bool(row.get('IsActive', True)):
            status = INACTIVE_STATUS
            self.warn(row, 'inactive division migrated as draft',
                      order_master_id=old_id, code=self.code_for(row))
        else:
            status = STATUS_BY_FLAG.get(row.get('Status'), 'draft')

        return {
            'code': self.code_for(row),
            'project': work.project,
            'project_work': work,
            'title': title[:100],
            'status': status,
        }

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        return self.model.objects.filter(project_work=payload['project_work']).first()

    # ----------------------------------------------------------------- create

    def create(self, row, payload):
        header = self.model(**payload)
        header.save()  # code is set, so no auto-generation; full_clean() runs
        return header

    def extra_for(self, row, obj, payload):
        return {
            'order_master_id': int(row['OrderMasterId']),
            'code': obj.code,
            'project_work_id': str(payload['project_work'].pk),
        }

    # -------------------------------------------------------------- finishing

    def post_migrate(self):
        """Back-date ``created_at`` to ``OrderDate`` — see the module docstring."""
        self.stats['created_at_backdated'] = self.backdate(self._order_dates)
