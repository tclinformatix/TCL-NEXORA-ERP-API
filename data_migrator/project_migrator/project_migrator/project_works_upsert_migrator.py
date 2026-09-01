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

``OrderDate`` becomes ``created_at``. It has to be written after the INSERT
because the field is ``auto_now_add`` — see ``post_migrate`` — and doing so also
recovers the ``expected_delivery_date`` that ``create()`` is forced to drop.
"""
from datetime import date as _date, datetime

from ...base.mapping_store import is_pending
from ...base.upsert_migrator import SkipRow, UpsertMigrator

STATUS_BY_FLAG = {1: 'in_progress', 0: 'pending'}
INACTIVE_STATUS = 'cancelled'


def _as_date(value):
    """ProjectWorks.created_at is a DateField, so a source datetime is narrowed."""
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, _date) else None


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
        #: {OrderMasterId: OrderDate}, filled by fetch_source so post_migrate can
        #: back-date every work, not just the ones whose hash moved this run.
        self._order_dates: dict[int, object] = {}
        #: {OrderMasterId: ExpectedDeliveryDate} straight from the source, so
        #: post_migrate can restore the dates create() had to drop — including
        #: the ones a PREVIOUS run dropped, which is why this is not a record of
        #: what this run happened to drop.
        self._delivery_dates: dict[int, object] = {}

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
        rows = [dict(zip(columns, row)) for row in self.cursor.fetchall()]
        for row in rows:
            old_pk = int(row['OrderMasterId'])
            stamp = _as_date(row.get('OrderDate')) or _as_date(row.get('CreateDate'))
            if stamp is not None:
                self._order_dates[old_pk] = stamp
            delivery = _as_date(row.get('ExpectedDeliveryDate'))
            if delivery is not None:
                self._delivery_dates[old_pk] = delivery
        return rows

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
        # created_at. created_at is auto_now_add, so at INSERT time it is today
        # and a historical work's delivery date always trips it — drop the date
        # rather than lose the work, and say so. post_migrate() puts it back once
        # created_at holds OrderDate, which is the ordering the check is really
        # asking about.
        try:
            work.save()
        except Exception:
            if payload.get('expected_delivery_date') is None:
                raise
            self.warn(row, 'expected_delivery_date rejected by clean(), dropped '
                           'pending the created_at back-date',
                      expected_delivery_date=str(payload['expected_delivery_date']))
            work = self.model(
                project_work_id=self._work_id_cache(row),
                **{**payload, 'expected_delivery_date': None},
            )
            work.save()
        return work

    def apply_update(self, obj, payload, changed):
        """
        Same degradation as ``create()``, for the same rule.

        ``ProjectWorks.save()`` runs ``full_clean()`` on every path, so a work
        whose source dates really are inverted would fail the whole row here
        rather than just losing the date it already does not have.
        """
        try:
            return super().apply_update(obj, payload, changed)
        except Exception:
            if 'expected_delivery_date' not in changed:
                raise
            # No source row reaches this hook; skip() records old_pk as blank
            # and the work id in the detail identifies the row just as well.
            self.warn({}, 'expected_delivery_date rejected by clean() on update, '
                          'left unset',
                      project_work_id=obj.project_work_id,
                      expected_delivery_date=str(payload.get('expected_delivery_date')))
            return super().apply_update(
                obj,
                {**payload, 'expected_delivery_date': None},
                changed,
            )

    def new_pk(self, obj):
        return obj.project_work_id

    def extra_for(self, row, obj, payload):
        return {
            'project_work_id': obj.project_work_id,
            'order_no': (row.get('OrderNo') or '').strip(),
            'project_code': payload['project'].project_code if payload.get('project') else None,
        }

    # -------------------------------------------------------------- finishing

    def post_migrate(self):
        """
        Back-date ``created_at`` to ``OrderDate``, then restore the delivery
        dates that were dropped because it was not.

        Order matters: the restore is only legitimate once ``created_at`` is the
        real order date, since that is the value ``ProjectWorks.clean()``
        compares against. Both are bulk ``.update()``s, which bypass
        ``full_clean()`` — deliberately, because the rule being worked around
        was never about these rows.
        """
        if self.dry_run:
            return

        self.stats['created_at_backdated'] = self.backdate(self._order_dates)

        restore, inverted = {}, {}
        for old_pk, delivery in self._delivery_dates.items():
            order_date = self._order_dates.get(old_pk)
            if order_date is not None and delivery < order_date:
                # Genuinely inverted in KGeCom, not an artefact of auto_now_add.
                inverted[old_pk] = (delivery, order_date)
                continue
            restore[old_pk] = delivery

        self.stats['expected_delivery_dates_restored'] = self.backdate(
            restore, field='expected_delivery_date')
        self.stats['expected_delivery_dates_cleared'] = self._clear_inverted(inverted)

    def _clear_inverted(self, inverted):
        """
        Null the delivery date on works whose source dates are inverted.

        Skipping them is not enough. ``created_at`` has just moved back to
        ``OrderDate``, so a delivery date the old migration-dated ``created_at``
        happened to satisfy can now sit *before* it — and ``ProjectWorks.clean()``
        forbids exactly that, so the row would be unsaveable from the UI. Nulling
        is what ``create()`` already does for the same rule; the source values are
        recorded on the warning so nothing is lost silently.
        """
        if not inverted:
            return 0

        pks = []
        for old_pk, (delivery, order_date) in inverted.items():
            new_pk = self.store.get(self.entity, old_pk)
            if not new_pk or is_pending(new_pk):
                continue
            pks.append(new_pk)
            self.warn({'OrderMasterId': old_pk},
                      'delivery date precedes the order date in KGeCom, cleared',
                      expected_delivery_date=str(delivery), order_date=str(order_date))

        if not pks:
            return 0
        cleared = self.model.objects.filter(
            pk__in=pks, expected_delivery_date__isnull=False,
        ).update(expected_delivery_date=None)
        self.log(f"[{self.module}.{self.entity}]   cleared {cleared} delivery date(s) that "
                 f"precede their order date in the source ({len(pks)} such work(s))")
        return cleared
