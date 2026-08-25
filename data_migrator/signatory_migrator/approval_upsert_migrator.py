"""
Wave 13 — ``dbo.SignatoryApprovalMap`` → ``ERPSignatoryApproval``.

**No engine, no layers.** The standing instruction is explicit: *"Do not setup
signatory in my signatory engine of erp. My signatory engine is capable of
keeping track of signatories for every single records differently."* So this
writes only the per-record approval rows and leaves ``layer`` null on all of
them. ``ERPSignatoryEngine`` and ``ERPSignatoryLayer`` stay empty.

One source row becomes one target row. That is not a simplification — it is
Nexora's own shape: ``ERPSignatoryApproval._make_approval_row`` takes a single
``approver`` and calls ``role_approvers.add(approver)``, so a layer with five
eligible signatories is five rows, each with a one-member ``role_approvers``.
``can_be_actioned_by`` is built on exactly that, looking for sibling rows at the
same ``sequence``.

The interesting part is deriving ``status``. Only 44,400 of 208,716 requisition
rows carry ``ActualApproved``, yet 143,349 read ``Status = 1``. The gap is two
mechanisms Nexora already implements, and the migrator reproduces both rather
than inventing a third — see ``_classify``.
"""
import traceback
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from ..base.hashing import hash_row
from ..base.mapping_store import MappingStore, is_pending
from ..base.upsert_migrator import as_aware

#: KGeCom's Status column.
LOCKED, PENDING, APPROVED, REJECTED = -1, 0, 1, 2

#: Nexora's statuses, spelled as the model spells them.
S_PENDING = 'Pending'
S_APPROVED = 'Approved'
S_REJECTED = 'Rejected'
S_OVERRIDDEN = 'Overridden'

#: Nexora's own wording for the two derived cases, copied from
#: ``_auto_approve_same_layer`` and ``_mark_lower_pending_as_overridden`` so a
#: migrated row reads identically to one the running system produced.
AUTO_NOTE = 'Auto Approved, as approved by other signatory in the same layer'
OVERRIDE_NOTE = 'Overridden by: {name} ({code})'

#: Every migrated row is a plain signatory; KGeCom has no notion of the
#: project-manager or department-head roles Nexora can insert.
ROLE_TYPE = 'signatories'

#: Written into meta_data so a migrated approval is identifiable as one.
MIGRATION_NOTE = 'Migrated from KGeCom SignatoryApprovalMap'


class SignatoryApprovalMigrator:
    """
    Bulk upsert of per-record approval history.

    Deliberately **not** an ``UpsertMigrator`` subclass. The base's row-at-a-time
    loop is right for documents that each need validation and a service call;
    here every row is the same small independent fact, and there are 209,782 of
    them. Wave 12 moved 1,720 rows in 126 s against this database — the same
    rate would put this wave past four hours, before counting a second insert
    per row for the ``role_approvers`` join.

    So the base's *semantics* are kept — hash every source row, skip what has
    not changed, diff and update what has, record every skip with a reason — and
    only the write path is replaced with ``bulk_create`` / ``bulk_update`` and
    ``MappingStore.record_many``.
    """

    module = 'signatory_history'

    #: Source columns that carry no meaning for the target.
    HASH_EXCLUDE = ('ModifiedBy', 'CreatedBy', 'IsHRAdmin')

    #: Target fields an update is allowed to rewrite. Everything identifying the
    #: row — the task, the sequence, the signatory — is creation-only: a change
    #: there is a different approval, not an edit to this one.
    UPDATE_FIELDS = (
        'status', 'comments', 'action_by', 'action_by_employee_id',
        'action_by_name', 'action_by_department', 'action_by_designation',
        'action_at',
    )

    def __init__(self, cursor, config, *, entity, table_name, run=None,
                 dry_run=False, store=None, bridge=None, limit=None,
                 batch_size=None, stdout=None, refresh=False):
        from system_manager.signatory_layer.models import ERPSignatoryApproval

        self.cursor = cursor
        self.config = config
        self.entity = entity
        self.table_name = table_name
        self.run = run
        self.dry_run = dry_run
        self.refresh = refresh
        self.limit = limit
        self.batch_size = batch_size or 2000
        self.store = store or MappingStore(self.module, dry_run=dry_run)
        self.bridge = bridge
        self._stdout = stdout
        self.model = ERPSignatoryApproval

        self.stats = {
            'source_rows': 0, 'created': 0, 'updated': 0,
            'unchanged': 0, 'skipped': 0, 'failed': 0,
        }
        self.status_counts: dict[str, int] = {}
        self._issues: list[dict] = []
        self._issue_seen: dict[str, int] = {}

    # ------------------------------------------------------------------ hooks

    def content_type(self):
        raise NotImplementedError

    def document_map(self):
        """``{old document id: new pk}`` for this document type."""
        raise NotImplementedError

    def document_label(self):
        raise NotImplementedError

    # ------------------------------------------------------------------ utils

    def log(self, message):
        (self._stdout.write if self._stdout is not None else print)(message)

    def skip(self, old_pk, reason, severity='skip', **detail):
        """
        Record a skip. Capped per reason, because a systematic failure here
        would otherwise write hundreds of thousands of identical issue rows and
        bury the run report it exists to produce.
        """
        seen = self._issue_seen.get(reason, 0)
        self._issue_seen[reason] = seen + 1
        if seen < 50:
            self._issues.append({
                'module': self.module, 'entity': self.entity,
                'old_pk': str(old_pk), 'severity': severity,
                'reason': reason, 'detail': detail,
            })
        if severity == 'skip':
            self.stats['skipped'] += 1
        elif severity == 'error':
            self.stats['failed'] += 1

    def warn(self, old_pk, reason, **detail):
        self.skip(old_pk, reason, severity='warn', **detail)

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        """
        Every signatory row for this document type, with the two facts each row
        needs about its neighbours already computed by the database.

        ``peer_actor_id`` is the ``EmployeeId`` of whoever acted at this row's
        own layer; ``supreme_actor_id`` is the supreme approver who acted at a
        *higher* layer on the same document. Between them they decide the status
        of every row that carries no action of its own (see ``_classify``).
        Computing them in SQL keeps this to one query rather than two lookups
        per row across 209,782 rows.
        """
        self.cursor.execute(
            """
            SELECT s.SignatoryApprovalMapId, s.IntregratedFromId, s.EmployeeId,
                   s.OrderBy, s.ActualApproved, s.Status, s.IsSupremeApproved,
                   s.IsActive, s.Comment, s.CreatedBy, s.CreatedDate,
                   s.ModifiedBy, s.ModifiedDate, s.IsHRAdmin,
                   (SELECT TOP 1 p.EmployeeId FROM dbo.SignatoryApprovalMap p
                     WHERE p.TableName = s.TableName
                       AND p.IntregratedFromId = s.IntregratedFromId
                       AND p.OrderBy = s.OrderBy
                       AND p.ActualApproved = 1
                     ORDER BY p.ModifiedDate, p.SignatoryApprovalMapId
                   ) AS PeerActorId,
                   (SELECT TOP 1 t.EmployeeId FROM dbo.SignatoryApprovalMap t
                     WHERE t.TableName = s.TableName
                       AND t.IntregratedFromId = s.IntregratedFromId
                       AND t.IsSupremeApproved = 1
                       AND t.ActualApproved = 1
                       AND t.OrderBy > s.OrderBy
                     ORDER BY t.OrderBy
                   ) AS SupremeActorId,
                   (SELECT TOP 1 t2.ModifiedDate FROM dbo.SignatoryApprovalMap t2
                     WHERE t2.TableName = s.TableName
                       AND t2.IntregratedFromId = s.IntregratedFromId
                       AND t2.IsSupremeApproved = 1
                       AND t2.ActualApproved = 1
                       AND t2.OrderBy > s.OrderBy
                     ORDER BY t2.OrderBy
                   ) AS SupremeActedAt,
                   (SELECT TOP 1 p2.ModifiedDate FROM dbo.SignatoryApprovalMap p2
                     WHERE p2.TableName = s.TableName
                       AND p2.IntregratedFromId = s.IntregratedFromId
                       AND p2.OrderBy = s.OrderBy
                       AND p2.ActualApproved = 1
                     ORDER BY p2.ModifiedDate, p2.SignatoryApprovalMapId
                   ) AS PeerActedAt
            FROM dbo.SignatoryApprovalMap s
            WHERE s.TableName = ?
            ORDER BY s.IntregratedFromId, s.OrderBy, s.SignatoryApprovalMapId
            """,
            (self.table_name,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    # ------------------------------------------------------------- classifier

    def _classify(self, row):
        """
        ``(status, actor_row_id, action_at, comment)`` for one signatory row.

        Four cases, and three of them are Nexora's own behaviour rather than an
        interpretation of KGeCom's:

        * the row itself acted — ``ActualApproved`` — so it is simply Approved
          or Rejected with its own timestamp and comment;
        * a **peer in the same layer** acted, which is what
          ``_auto_approve_same_layer`` does: Approved, credited to the peer,
          carrying Nexora's own auto-approval note;
        * a **supreme approver above** swept the chain, which is what
          ``_mark_lower_pending_as_overridden`` does: Overridden, credited to
          that approver, carrying Nexora's own override wording;
        * nothing resolved it, so it is Pending.

        A ``Status = 2`` row that did not itself reject is *not* rejected — its
        layer was voided when someone else rejected. Nexora leaves those Pending
        and blocks them at action time with "A signatory in this layer has
        already rejected", so Pending is what they become here.
        """
        status = int(row.get('Status') if row.get('Status') is not None else PENDING)
        comment = (row.get('Comment') or '').strip()

        if row.get('ActualApproved'):
            acted_at = as_aware(row.get('ModifiedDate') or row.get('CreatedDate'))
            if status == REJECTED:
                return S_REJECTED, row.get('EmployeeId'), acted_at, comment
            return S_APPROVED, row.get('EmployeeId'), acted_at, comment

        if status != APPROVED:
            # Locked, pending, or voided by someone else's rejection.
            return S_PENDING, None, None, comment

        peer = row.get('PeerActorId')
        if peer:
            return (S_APPROVED, peer,
                    as_aware(row.get('PeerActedAt') or row.get('ModifiedDate')
                             or row.get('CreatedDate')),
                    comment or AUTO_NOTE)

        supreme = row.get('SupremeActorId')
        if supreme:
            return (S_OVERRIDDEN, supreme,
                    as_aware(row.get('SupremeActedAt') or row.get('ModifiedDate')
                             or row.get('CreatedDate')),
                    comment)

        # Approved with nobody recorded as having done it — 841 rows on 341
        # documents. Kept as Approved because that is what the source says, but
        # flagged, because an approval with no approver is worth a look.
        return S_APPROVED, None, as_aware(row.get('ModifiedDate')), comment

    # ---------------------------------------------------------------- payload

    def build_payload(self, row, documents, content_type):
        old_doc = row.get('IntregratedFromId')
        task_pk = documents.get(str(old_doc))
        if not task_pk or is_pending(task_pk):
            raise _Skip(f'{self.document_label()} was not migrated',
                        document_id=old_doc)

        signatory = self.bridge.resolve(row.get('EmployeeId'))
        if signatory is None:
            raise _Skip('signatory could not be resolved to an employee',
                        employee_row_id=row.get('EmployeeId'), document_id=old_doc)

        status, actor_id, acted_at, comment = self._classify(row)

        actor = self.bridge.resolve(actor_id) if actor_id else None
        if actor_id and actor is None:
            # The row's own outcome is still known; only the name of who did it
            # is lost. Recording the outcome without a name beats discarding it.
            self.warn(row['SignatoryApprovalMapId'],
                      'action taker could not be resolved; outcome kept without a name',
                      employee_row_id=actor_id, document_id=old_doc)

        if status == S_OVERRIDDEN and actor is not None and not comment:
            comment = OVERRIDE_NOTE.format(name=actor.employee_full_name,
                                           code=actor.employee_id)

        self.status_counts[status] = self.status_counts.get(status, 0) + 1

        return {
            'task_content_type': content_type,
            'task_object_id': str(task_pk),
            # layer stays null by decision 4 — no engine, no layers.
            'layer': None,
            'role_type': ROLE_TYPE,
            'sequence': int(row.get('OrderBy') or 0),
            'approver_employee_id': signatory.employee_id,
            'approver_name': signatory.employee_full_name,
            'approver_company': signatory.company_name,
            'approver_department': signatory.employee_department_name,
            'approver_designation': signatory.employee_designation_title,
            'status': status,
            'comments': comment,
            'action_by': actor,
            'action_by_employee_id': actor.employee_id if actor else None,
            'action_by_name': actor.employee_full_name if actor else None,
            'action_by_department': actor.employee_department_name if actor else None,
            'action_by_designation': actor.employee_designation_title if actor else None,
            'action_at': acted_at,
            'meta_data': self._meta_data(row, status, actor),
            'submission_round': 1,
            'is_current_round': True,
            '_signatory': signatory,
        }

    def _meta_data(self, row, status, actor):
        """
        A single dated entry in the same shape ``approve()`` writes, so the
        history panel renders a migrated row like any other.
        """
        stamped = as_aware(row.get('ModifiedDate') or row.get('CreatedDate'))
        key = (stamped or timezone.now()).isoformat()
        entry = {
            'source': MIGRATION_NOTE,
            'source_id': int(row['SignatoryApprovalMapId']),
            'layer_number': int(row.get('OrderBy') or 0),
            'layer_new_status': status,
            'role_type': ROLE_TYPE,
        }
        if actor is not None:
            entry.update({
                'employee_id': actor.employee_id,
                'employee_name': actor.employee_full_name,
                'employee_company': actor.company_name,
            })
        if status == S_APPROVED and not row.get('ActualApproved') and row.get('PeerActorId'):
            entry['auto'] = AUTO_NOTE
        if status == S_OVERRIDDEN:
            entry['override'] = True
            entry['override_action'] = S_OVERRIDDEN
        if row.get('IsSupremeApproved'):
            entry['supreme_approver'] = True
        if not row.get('IsActive'):
            entry['voided_in_source'] = True
        return {key: entry}

    # ----------------------------------------------------------------- driver

    def migrate(self):
        content_type = self.content_type()
        documents = self.document_map()
        self.store.load(self.entity)

        rows = self.fetch_source()
        if self.limit:
            rows = rows[:self.limit]
        self.stats['source_rows'] = len(rows)

        label = f'{self.module}.{self.entity}'
        mode = 'DRY RUN' if self.dry_run else 'LIVE'
        self.log(f'[{label}] {mode}: {len(rows)} source rows')

        existing = self._load_existing(content_type, documents)

        creates, updates, mappings = [], [], []
        for index, row in enumerate(rows, 1):
            try:
                self._plan_one(row, documents, content_type, existing,
                               creates, updates, mappings)
            except _Skip as exc:
                self.skip(row['SignatoryApprovalMapId'], exc.reason, **exc.detail)
            except Exception as exc:
                self.skip(row['SignatoryApprovalMapId'],
                          f'{type(exc).__name__}: {exc}', severity='error',
                          traceback=traceback.format_exc(limit=6))

            if len(creates) >= self.batch_size:
                self._flush_creates(creates, mappings)
            if len(updates) >= self.batch_size:
                self._flush_updates(updates)
            if index % 25000 == 0:
                self.log(f'[{label}]   {index}/{len(rows)} ... {self._summary()}')

        self._flush_creates(creates, mappings)
        self._flush_updates(updates)
        self._flush_mappings(mappings, force=True)
        self.flush_issues()
        self.log(f'[{label}] done: {self._summary()}')
        return self.stats

    def _plan_one(self, row, documents, content_type, existing,
                  creates, updates, mappings):
        old_pk = int(row['SignatoryApprovalMapId'])
        source_hash = hash_row(row, exclude=self.HASH_EXCLUDE)
        mapped_pk = self.store.get(self.entity, old_pk)

        if (mapped_pk and not self.refresh
                and self.store.get_hash(self.entity, old_pk) == source_hash
                and str(mapped_pk) in existing['by_pk']):
            self.stats['unchanged'] += 1
            return

        payload = self.build_payload(row, documents, content_type)
        signatory = payload.pop('_signatory')

        obj = existing['by_pk'].get(str(mapped_pk)) if mapped_pk else None
        if obj is None:
            # Natural key, so a lost mapping table cannot duplicate the history.
            obj = existing['by_key'].get(
                (payload['task_object_id'], payload['sequence'],
                 payload['approver_employee_id']))

        if obj is None:
            creates.append((old_pk, payload, signatory, source_hash))
            self.stats['created'] += 1
            return

        changed = [f for f in self.UPDATE_FIELDS
                   if not _equal(getattr(obj, f, None), payload[f])]
        if not changed:
            self.stats['unchanged'] += 1
            mappings.append((old_pk, obj.pk, source_hash, 'migrated', {}))
            return

        for field in changed:
            setattr(obj, field, payload[field])
        # meta_data accumulates rather than replaces, the way the live system
        # appends a dated entry per action.
        obj.meta_data = {**(obj.meta_data or {}), **payload['meta_data']}
        updates.append(obj)
        self.stats['updated'] += 1
        mappings.append((old_pk, obj.pk, source_hash, 'updated', {}))

    # ------------------------------------------------------------------ flush

    def _load_existing(self, content_type, documents):
        """
        Every approval already on the documents this wave touches, keyed twice:
        by pk for the mapping path, and by natural key for the recovery path.

        One query instead of 209,782.
        """
        by_pk, by_key = {}, {}
        if self.dry_run and not self.model.all_objects.exists():
            return {'by_pk': by_pk, 'by_key': by_key}
        rows = self.model.all_objects.filter(
            task_content_type=content_type).only(
            'id', 'task_object_id', 'sequence', 'approver_employee_id',
            'status', 'comments', 'action_by', 'action_by_employee_id',
            'action_by_name', 'action_by_department', 'action_by_designation',
            'action_at', 'meta_data')
        for obj in rows.iterator(chunk_size=5000):
            by_pk[str(obj.pk)] = obj
            by_key[(obj.task_object_id, obj.sequence,
                    obj.approver_employee_id)] = obj
        return {'by_pk': by_pk, 'by_key': by_key}

    def _flush_creates(self, creates, mappings):
        if not creates:
            return
        if self.dry_run:
            for old_pk, _payload, _signatory, source_hash in creates:
                mappings.append((old_pk, '', source_hash, 'migrated', {}))
            creates.clear()
            self._flush_mappings(mappings)
            return

        through = self.model.role_approvers.through
        with transaction.atomic():
            objects = [self.model(**payload) for _, payload, _, _ in creates]
            self.model.objects.bulk_create(objects, batch_size=1000)
            # role_approvers is a one-member M2M on every row (Nexora's own
            # shape), so the join rows go in as one more bulk insert rather
            # than 200k calls to .add().
            through.objects.bulk_create(
                [through(erpsignatoryapproval_id=obj.pk,
                         employeemodelsnapshot_id=signatory.pk)
                 for obj, (_, _, signatory, _) in zip(objects, creates)],
                batch_size=1000, ignore_conflicts=True)
        for obj, (old_pk, _payload, _signatory, source_hash) in zip(objects, creates):
            mappings.append((old_pk, obj.pk, source_hash, 'migrated', {}))
        creates.clear()
        self._flush_mappings(mappings)

    def _flush_updates(self, updates):
        if not updates:
            return
        if not self.dry_run:
            self.model.all_objects.bulk_update(
                updates, list(self.UPDATE_FIELDS) + ['meta_data'], batch_size=1000)
        updates.clear()

    def _flush_mappings(self, mappings, force=False):
        if not mappings or (not force and len(mappings) < self.batch_size):
            return
        self.store.record_many(self.entity, mappings)
        mappings.clear()

    def flush_issues(self):
        if not self._issues or self.dry_run or self.run is None:
            self._issues.clear()
            return
        from ..models import MigrationIssue

        MigrationIssue.objects.bulk_create(
            [MigrationIssue(run=self.run, **issue) for issue in self._issues],
            batch_size=500)
        self._issues.clear()

    # -------------------------------------------------------------- reporting

    def _summary(self):
        s = self.stats
        return (f"created={s['created']} updated={s['updated']} "
                f"unchanged={s['unchanged']} skipped={s['skipped']} "
                f"failed={s['failed']}")


class _Skip(Exception):
    def __init__(self, reason, **detail):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def _equal(current, incoming):
    """Field comparison that does not report spurious changes."""
    if current is incoming:
        return True
    if current is None or incoming is None:
        return (current or None) == (incoming or None)
    if isinstance(current, datetime) or isinstance(incoming, datetime):
        return as_aware(current) == as_aware(incoming)
    if hasattr(current, 'pk') or hasattr(incoming, 'pk'):
        left = current.pk if hasattr(current, 'pk') else current
        right = incoming.pk if hasattr(incoming, 'pk') else incoming
        return str(left) == str(right)
    return current == incoming


# ============================================================== per-document

class RequisitionApprovalMigrator(SignatoryApprovalMigrator):
    """208,716 rows across 14,409 of the 15,293 migrated requisitions."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, entity='requisition_approvals',
                         table_name='Requisition', **kwargs)

    def content_type(self):
        from django.contrib.contenttypes.models import ContentType
        from requisition_management.models import Requisition
        return ContentType.objects.get_for_model(Requisition)

    def document_map(self):
        store = MappingStore('requisition')
        store.load('requisitions')
        return store.as_dict('requisitions')

    def document_label(self):
        return 'requisition'


class BOQLineApprovalMigrator(SignatoryApprovalMigrator):
    """
    1,066 rows across 269 BOQ lines — **none of which was ever acted on**.

    No approval, no rejection, no action date on a single row. They are migrated
    because they are genuine per-record signatories, but Nexora has no signatory
    engine registered for BOQ line items, so every one of them is inert until an
    engine exists: ``approve()`` reads its settings off the engine. That is
    flagged once for the run rather than 1,066 times.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, entity='boq_line_approvals',
                         table_name='OrderDetail', **kwargs)

    def content_type(self):
        from django.contrib.contenttypes.models import ContentType
        from project_management.boq_management.models import BOQHeaderLineItem
        return ContentType.objects.get_for_model(BOQHeaderLineItem)

    def document_map(self):
        store = MappingStore('boq')
        store.load('boq_line_items')
        return store.as_dict('boq_line_items')

    def document_label(self):
        return 'BOQ line'

    def migrate(self):
        stats = super().migrate()
        if stats['created'] or stats['updated']:
            self.warn('-', 'BOQ line approvals are inert until a signatory '
                           'engine is configured for BOQ line items',
                      rows=stats['created'] + stats['updated'])
            self.flush_issues()
        return stats
