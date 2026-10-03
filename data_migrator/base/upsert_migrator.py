"""
UpsertMigrator — the base every module migrator subclasses.

The old migrators were create-only: ``if mapper.has_x(old_id): skip``. Once a
record was migrated it could never pick up a later correction made in the old
system. The requirement is create-and-update, so this base:

  1. hashes each source row,
  2. skips instantly when the hash matches what was recorded last run,
  3. when the hash moved, builds the payload and updates ONLY the fields whose
     values actually differ (``save(update_fields=...)``),
  4. records every skip with a reason instead of printing it.

A subclass supplies the module-specific parts and nothing else:

    class VendorMigrator(UpsertMigrator):
        module = 'supplier'
        entity = 'vendors'

        def fetch_source(self): ...        -> iterable[dict]
        def source_pk(self, row): ...      -> int | str
        def build_payload(self, row): ...  -> dict of model fields
        def create(self, row, payload): ...-> model instance
        def locate(self, row, payload): ...-> existing instance or None  (optional)
"""
import traceback
from datetime import datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from ..models import MigrationIssue, MigrationRun
from .hashing import hash_row
from .mapping_store import MappingStore, is_pending


def as_aware(value):
    """
    A datetime that can be compared against one read back from the ORM.

    pyodbc hands back **naive** datetimes. With ``USE_TZ = True`` Django reads
    those as local time (Asia/Dhaka, UTC+6) on write and returns them as aware
    UTC on read, so a naive payload value never equals the stored one — the row
    diffs as changed on every single run, is re-saved to the identical value,
    and reports 'updated' forever. Coercing both sides here fixes it for every
    migrator at once rather than one date column at a time.
    """
    if not isinstance(value, datetime):
        return value
    if timezone.is_naive(value):
        if not getattr(timezone.settings, 'USE_TZ', True):
            return value
        return timezone.make_aware(value, timezone.get_default_timezone())
    return value


#: Above this many distinct values, backdate() stops issuing one UPDATE per
#: value and switches to bulk_update. See UpsertMigrator.backdate.
GROUPED_UPDATE_LIMIT = 64

#: Rows per bulk_update statement. Large enough that 7.5k rows is a handful of
#: round trips, small enough that the generated CASE stays sane.
BULK_UPDATE_BATCH = 1000


class SkipRow(Exception):
    """Raised by a subclass to skip one source row with a recorded reason."""

    def __init__(self, reason, **detail):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class UpsertMigrator:
    # -- subclass contract --------------------------------------------------
    module: str = ''
    entity: str = ''
    model = None

    #: Source columns excluded from the hash — churn that carries no meaning.
    hash_exclude: tuple = ('ModifiedDate', 'ModifyDate', 'ModifiedBy', 'ModifyBy')

    #: Payload keys never written on update (creation-time facts).
    update_exclude: tuple = ('created_at', 'created_by')

    def __init__(self, old_cursor, config, *, run=None, dry_run=False,
                 store=None, batch_size=None, limit=None, stdout=None,
                 refresh=False):
        self.cursor = old_cursor
        self.config = config
        self.dry_run = dry_run
        # Bypass the unchanged-hash fast path. Needed when the TARGET side has
        # improved rather than the source: a cost centre whose manager could not
        # be resolved on the first run has an unchanged source hash, so without
        # this it would stay unlinked forever after the employee is back-filled.
        self.refresh = refresh
        self.limit = limit
        self.batch_size = batch_size or getattr(config, 'BATCH_SIZE', 100)
        self.run = run
        self.store = store or MappingStore(self.module, dry_run=dry_run)
        self._stdout = stdout
        self.stats = {
            'source_rows': 0, 'created': 0, 'updated': 0,
            'unchanged': 0, 'skipped': 0, 'failed': 0,
        }
        self._issues: list[dict] = []

    # ------------------------------------------------------------------ hooks

    def fetch_source(self):
        raise NotImplementedError

    def source_pk(self, row):
        raise NotImplementedError

    def build_payload(self, row):
        raise NotImplementedError

    def create(self, row, payload):
        raise NotImplementedError

    def locate(self, row, payload):
        """
        Find an already-existing target for this source row when no mapping is
        recorded — e.g. matching on a natural key like ``requisition_no``.

        This is what stops a lost mapping table from duplicating everything.
        Return None if nothing matches.
        """
        return None

    def apply_update(self, obj, payload, changed):
        """Override when a field needs more than a plain setattr."""
        for field in changed:
            setattr(obj, field, payload[field])
        obj.save(update_fields=sorted(changed))
        return obj

    def new_pk(self, obj):
        return str(obj.pk)

    def extra_for(self, row, obj, payload):
        """Side data to store next to the mapping (e.g. a project_code)."""
        return {}

    def post_migrate(self):
        """Runs once after every row, inside the same run. Override as needed."""

    # ------------------------------------------------------------ back-dating

    def backdate(self, source_values, field='created_at', *, entity=None, model=None):
        """
        Write a source date onto an ``auto_now_add`` column, in bulk.

        ``auto_now_add`` ignores whatever the payload set, so the honest creation
        date has to be an UPDATE after the INSERT. ``.update()`` also bypasses
        ``full_clean()``, which is what makes it safe to back-date a row whose
        model would reject the resulting date ordering on a normal save.

        ``source_values`` is ``{old_pk: value}`` and should be collected in
        ``fetch_source``, NOT in ``build_payload``: an unchanged source hash
        short-circuits before the payload is ever built (see ``_migrate_one``),
        so a payload-collected map is empty on exactly the re-run that is meant
        to repair already-migrated data. Mapping old to new through the store
        keeps this correct however many rows were skipped.

        Two write strategies, because the two callers are shaped differently.
        A *date* column repeats — 191 project works share 2 values — so one
        grouped ``.update()`` per distinct value is a handful of statements. A
        *datetime* column is near-unique: 7.5k vouchers would be 7.5k round
        trips to a remote database. Above ``GROUPED_UPDATE_LIMIT`` distinct
        values it switches to ``bulk_update``, which emits one CASE statement
        per batch regardless of cardinality.

        Returns the number of rows updated.
        """
        if self.dry_run or not source_values:
            return 0

        model = model or self.model
        entity = entity or self.entity
        if model is None:
            return 0

        by_value = {}
        for old_pk, value in source_values.items():
            if value is None:
                continue
            new_pk = self.store.get(entity, old_pk)
            if not new_pk or is_pending(new_pk):
                continue
            by_value.setdefault(value, []).append(new_pk)

        if not by_value:
            return 0

        if len(by_value) <= GROUPED_UPDATE_LIMIT:
            updated = 0
            with transaction.atomic():
                for value, pks in by_value.items():
                    updated += model.objects.filter(pk__in=pks).update(**{field: value})
            how = f"{len(by_value)} grouped statement(s)"
        else:
            # Unsaved instances carrying only pk and the target column: that is
            # all bulk_update reads, and it never calls save() so auto_now_add
            # cannot overwrite what we are setting.
            objs = [
                model(**{'pk': pk, field: value})
                for value, pks in by_value.items() for pk in pks
            ]
            with transaction.atomic():
                model.objects.bulk_update(objs, [field], batch_size=BULK_UPDATE_BATCH)
            updated = len(objs)
            how = f"bulk_update in batches of {BULK_UPDATE_BATCH}"

        self.log(f"[{self.module}.{self.entity}] wrote {field} on {updated} row(s) "
                 f"across {len(by_value)} distinct value(s) via {how}")
        return updated

    # ------------------------------------------------------------------ utils

    def log(self, message):
        if self._stdout is not None:
            self._stdout.write(message)
        else:
            print(message)

    def skip(self, row, reason, severity='skip', **detail):
        """Record a skip. Never silent — this is the point of MigrationIssue."""
        old_pk = ''
        try:
            old_pk = str(self.source_pk(row))
        except Exception:
            pass
        self._issues.append({
            'module': self.module, 'entity': self.entity, 'old_pk': old_pk,
            'severity': severity, 'reason': reason, 'detail': detail,
        })
        if severity == 'skip':
            self.stats['skipped'] += 1
        elif severity == 'error':
            self.stats['failed'] += 1

    def warn(self, row, reason, **detail):
        self.skip(row, reason, severity='warn', **detail)

    # -------------------------------------------------------------- diffing

    @staticmethod
    def _equal(current, incoming):
        """
        Field comparison that does not report spurious changes.

        Decimal('5.00') == Decimal('5.0') is True in Python, but a FK compared
        against a raw pk is not, and None vs '' is not — both show up constantly
        in this data.
        """
        if current is incoming:
            return True
        if current is None or incoming is None:
            return (current or None) == (incoming or None)
        if isinstance(current, datetime) or isinstance(incoming, datetime):
            # One side naive from pyodbc, the other aware from the ORM.
            return as_aware(current) == as_aware(incoming)
        if isinstance(current, Decimal) and isinstance(incoming, (Decimal, int, float, str)):
            try:
                return current == Decimal(str(incoming))
            except Exception:
                return False
        if hasattr(current, 'pk') and not hasattr(incoming, 'pk'):
            return str(current.pk) == str(incoming)
        if hasattr(incoming, 'pk') and not hasattr(current, 'pk'):
            return str(incoming.pk) == str(current)
        if hasattr(current, 'pk') and hasattr(incoming, 'pk'):
            return str(current.pk) == str(incoming.pk)
        return current == incoming

    def diff(self, obj, payload):
        """Field names whose stored value differs from the incoming payload."""
        changed = []
        for field, value in payload.items():
            if field in self.update_exclude:
                continue
            try:
                current = getattr(obj, field)
            except Exception:
                changed.append(field)
                continue
            if not self._equal(current, value):
                changed.append(field)
        return changed

    # ----------------------------------------------------------------- driver

    def migrate(self):
        self.store.load(self.entity)
        rows = list(self.fetch_source())
        if self.limit:
            rows = rows[:self.limit]
        self.stats['source_rows'] = len(rows)

        label = f"{self.module}.{self.entity}"
        mode = 'DRY RUN' if self.dry_run else 'LIVE'
        self.log(f"[{label}] {mode}: {len(rows)} source rows")

        skipped_pks = set()
        for index, row in enumerate(rows, 1):
            try:
                self._migrate_one(row)
            except SkipRow as exc:
                self.skip(row, exc.reason, **exc.detail)
                try:
                    skipped_pks.add(str(self.source_pk(row)))
                except Exception:
                    pass
            except Exception as exc:
                self.skip(
                    row, f"{type(exc).__name__}: {exc}",
                    severity='error', traceback=traceback.format_exc(limit=8),
                )
                if not getattr(self.config, 'CONTINUE_ON_ERROR', True):
                    raise
            if index % self.batch_size == 0:
                self.log(f"[{label}]   {index}/{len(rows)} ... {self._summary()}")

        if not self.limit:
            self.report_stale(rows, skipped_pks)
        self.post_migrate()
        self.flush_issues()
        self.log(f"[{label}] done: {self._summary()}")
        return self.stats

    def report_stale(self, rows, skipped_pks):
        """
        Report target rows whose source has gone: mapped, but the source row is
        missing from this fetch or is now skipped. Report only — it writes nothing.

        A skip only ever prevents *creation*, so a record deleted or deactivated
        at the source after it was migrated stays live in Nexora unless someone
        notices. Wave 6 found 10 such vouchers on the 2026-10-01 merge; this
        makes every module say so instead of relying on a count happening to
        disagree. What to do with them is a per-module decision (wave 6
        archives them).
        """
        try:
            seen = {str(self.source_pk(row)) for row in rows}
        except Exception:
            return
        stale = []
        for old_pk, new_pk in self.store.as_dict(self.entity).items():
            if is_pending(new_pk):
                continue
            old_pk = str(old_pk)
            if old_pk not in seen:
                stale.append((old_pk, 'no longer in the source'))
            elif old_pk in skipped_pks:
                stale.append((old_pk, 'now skipped at the source'))
        self.stats['stale_mapped'] = len(stale)
        if not stale:
            return
        label = f"{self.module}.{self.entity}"
        self.log(f"[{label}] {len(stale)} migrated row(s) whose source has gone: "
                 f"{stale[:20]}")
        for old_pk, why in stale:
            self._issues.append({
                'module': self.module, 'entity': self.entity, 'old_pk': old_pk,
                'severity': 'warn', 'reason': f'migrated earlier but {why}',
                'detail': {'new_pk': self.store.get(self.entity, old_pk)},
            })

    def _migrate_one(self, row):
        old_pk = self.source_pk(row)
        source_hash = hash_row(row, exclude=self.hash_exclude)
        known_hash = self.store.get_hash(self.entity, old_pk)
        mapped_pk = self.store.get(self.entity, old_pk)

        # Fast path: mapped, hash unchanged, target still present.
        if mapped_pk and known_hash == source_hash and not self.refresh:
            if self._target_exists(mapped_pk):
                self.stats['unchanged'] += 1
                return
            # Mapping points at a deleted record — fall through and recreate.
            self.store.forget(self.entity, old_pk)
            mapped_pk = None

        payload = self.build_payload(row)

        obj = None
        if mapped_pk:
            obj = self._get_target(mapped_pk)
        if obj is None:
            obj = self.locate(row, payload)

        if obj is None:
            if self.dry_run:
                self.stats['created'] += 1
                self.store.record(self.entity, old_pk, '', source_hash=source_hash)
                return
            with transaction.atomic():
                obj = self.create(row, payload)
            self.stats['created'] += 1
            self.store.record(
                self.entity, old_pk, self.new_pk(obj),
                source_hash=source_hash, status='migrated',
                extra=self.extra_for(row, obj, payload),
            )
            return

        changed = self.diff(obj, payload)
        if not changed:
            self.stats['unchanged'] += 1
            self.store.record(
                self.entity, old_pk, self.new_pk(obj),
                source_hash=source_hash, status='migrated',
                extra=self.extra_for(row, obj, payload),
            )
            return

        if self.dry_run:
            self.stats['updated'] += 1
            self.warn(row, 'would update', fields=changed)
            return

        with transaction.atomic():
            obj = self.apply_update(obj, payload, changed)
        self.stats['updated'] += 1
        self.store.record(
            self.entity, old_pk, self.new_pk(obj),
            source_hash=source_hash, status='updated',
            extra=self.extra_for(row, obj, payload),
        )

    # ------------------------------------------------------------- target I/O

    def _get_target(self, pk):
        if not pk or self.model is None:
            return None
        return self.model.objects.filter(pk=pk).first()

    def _target_exists(self, pk):
        if not pk:
            return False
        if self.model is None:
            return True
        return self.model.objects.filter(pk=pk).exists()

    # -------------------------------------------------------------- reporting

    def _summary(self):
        s = self.stats
        return (f"created={s['created']} updated={s['updated']} "
                f"unchanged={s['unchanged']} skipped={s['skipped']} failed={s['failed']}")

    def flush_issues(self):
        """Persist accumulated issues. Dry runs keep them in memory only."""
        if not self._issues:
            return
        if self.dry_run or self.run is None:
            return
        MigrationIssue.objects.bulk_create([
            MigrationIssue(run=self.run, **issue) for issue in self._issues
        ])
        self._issues.clear()

    @property
    def issues(self):
        return list(self._issues)


class MigrationRunContext:
    """
    Wraps a module execution in a MigrationRun row so every run is auditable.

        with MigrationRunContext('supplier', dry_run=False) as run:
            VendorMigrator(cursor, config, run=run).migrate()
    """

    def __init__(self, module, *, dry_run=False, triggered_by=''):
        self.module = module
        self.dry_run = dry_run
        self.triggered_by = triggered_by
        self.run = None

    def __enter__(self):
        self.run = MigrationRun.objects.create(
            module=self.module,
            mode='dry_run' if self.dry_run else 'live',
            triggered_by=self.triggered_by or 'unknown',
        )
        return self.run

    def __exit__(self, exc_type, exc, tb):
        self.run.finished_at = timezone.now()
        if exc_type is not None:
            self.run.status = 'failed'
            self.run.error_message = f"{exc_type.__name__}: {exc}"
        else:
            self.run.status = 'completed'
        self.run.save(update_fields=['finished_at', 'status', 'error_message', 'stats'])
        return False
