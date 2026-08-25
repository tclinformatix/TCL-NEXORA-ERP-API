"""
DB-backed old_pk → new_pk registry, with per-module JSON export.

Why this replaces the JSON-only mappers: the previous design kept mappings
exclusively in files under ``data_migrator/mappings``, a path relative to the
process working directory that never existed. Every mapper logged
"Warning: ... not found", loaded nothing, and re-running duplicated data. The
files were also lost between devices, so a completed migration left no record
of what it had done.

The table is authoritative. ``export_json`` writes a snapshot into the calling
module's own folder so the artifact travels with the code (user instruction 7).
"""
import json
from pathlib import Path

from ..models import MigrationMap

#: Placeholder new_pk handed out during a dry run.
#
# A dry run creates nothing, so a child row looking up its parent would find no
# mapping and report itself as "parent not migrated" — 1821 false skips out of
# 1825 accounts on the first COA dry run. Recording a sentinel lets the dry run
# validate the whole tree; ``is_pending()`` tells a migrator the id is not real.
DRY_RUN_PK_PREFIX = 'dry-run:'


def is_pending(pk) -> bool:
    """True when a mapping points at a dry-run placeholder rather than a record."""
    return bool(pk) and str(pk).startswith(DRY_RUN_PK_PREFIX)


class MappingStore:
    """
    Mappings for one module. ``entity`` namespaces the kinds of record a module
    handles, e.g. ``('requisitions', 'requisition_line_items')``.
    """

    def __init__(self, module: str, *, dry_run: bool = False):
        self.module = module
        self.dry_run = dry_run
        # entity -> {old_pk: MigrationMap}
        self._cache: dict[str, dict[str, MigrationMap]] = {}
        # Rows staged during a dry run so intra-run lookups still resolve.
        self._pending: dict[str, dict[str, dict]] = {}

    # ------------------------------------------------------------------ load

    def load(self, *entities: str) -> None:
        """Warm the cache for the given entities in one query each."""
        for entity in entities:
            rows = MigrationMap.objects.filter(module=self.module, entity=entity)
            self._cache[entity] = {r.old_pk: r for r in rows}
            self._pending.setdefault(entity, {})

    def _bucket(self, entity: str) -> dict[str, MigrationMap]:
        if entity not in self._cache:
            self.load(entity)
        return self._cache[entity]

    # ----------------------------------------------------------------- query

    def has(self, entity: str, old_pk) -> bool:
        key = str(old_pk)
        return key in self._bucket(entity) or key in self._pending.get(entity, {})

    def get(self, entity: str, old_pk):
        """New PK as a string, or None."""
        key = str(old_pk)
        row = self._bucket(entity).get(key)
        if row is not None:
            return row.new_pk or None
        pending = self._pending.get(entity, {}).get(key)
        return (pending or {}).get('new_pk') or None

    def get_hash(self, entity: str, old_pk):
        row = self._bucket(entity).get(str(old_pk))
        return row.source_hash if row else None

    def get_extra(self, entity: str, old_pk) -> dict:
        row = self._bucket(entity).get(str(old_pk))
        if row is not None:
            return row.extra or {}
        return (self._pending.get(entity, {}).get(str(old_pk)) or {}).get('extra', {})

    def as_dict(self, entity: str) -> dict:
        """``{old_pk: new_pk}`` — the shape the legacy JSON mappers expose."""
        return {k: v.new_pk for k, v in self._bucket(entity).items() if v.new_pk}

    def as_extra_dict(self, entity: str) -> dict:
        """``{old_pk: {**extra, 'new_pk': ...}}`` for entities carrying side data."""
        return {
            k: {**(v.extra or {}), 'new_pk': v.new_pk}
            for k, v in self._bucket(entity).items()
        }

    def count(self, entity: str) -> int:
        return len(self._bucket(entity))

    # ----------------------------------------------------------------- write

    def record(self, entity: str, old_pk, new_pk, *,
               source_hash: str = '', status: str = 'migrated', extra: dict | None = None):
        """Insert or update one mapping. A no-op against the DB during a dry run."""
        key = str(old_pk)
        new_pk = str(new_pk) if new_pk is not None else ''

        if self.dry_run:
            self._pending.setdefault(entity, {})[key] = {
                'new_pk': new_pk or f'{DRY_RUN_PK_PREFIX}{key}',
                'source_hash': source_hash,
                'status': status, 'extra': extra or {},
            }
            return None

        obj, _created = MigrationMap.objects.update_or_create(
            module=self.module,
            entity=entity,
            old_pk=key,
            defaults={
                'new_pk': new_pk,
                'source_hash': source_hash,
                'status': status,
                'extra': extra or {},
            },
        )
        self._bucket(entity)[key] = obj
        return obj

    def record_many(self, entity: str, rows):
        """
        Upsert many mappings in one statement.

        ``record()`` costs a SELECT plus a write per call. That is fine for a few
        hundred rows and ruinous for tens of thousands against a remote database
        — wave 8 writes 52,162 line mappings, which as individual
        ``update_or_create`` calls is 104,000 round trips and hours of latency.

        ``rows`` is an iterable of ``(old_pk, new_pk, source_hash, status, extra)``.
        """
        rows = list(rows)
        if not rows:
            return 0

        if self.dry_run:
            bucket = self._pending.setdefault(entity, {})
            for old_pk, new_pk, source_hash, status, extra in rows:
                key = str(old_pk)
                bucket[key] = {
                    'new_pk': str(new_pk) or f'{DRY_RUN_PK_PREFIX}{key}',
                    'source_hash': source_hash or '',
                    'status': status or 'migrated',
                    'extra': extra or {},
                }
            return len(rows)

        objects = [
            MigrationMap(
                module=self.module, entity=entity, old_pk=str(old_pk),
                new_pk=str(new_pk) if new_pk is not None else '',
                source_hash=source_hash or '',
                status=status or 'migrated',
                extra=extra or {},
            )
            for old_pk, new_pk, source_hash, status, extra in rows
        ]
        MigrationMap.objects.bulk_create(
            objects,
            update_conflicts=True,
            unique_fields=['module', 'entity', 'old_pk'],
            update_fields=['new_pk', 'source_hash', 'status', 'extra'],
        )
        # bulk_create with update_conflicts does not populate pks on the
        # conflicting rows, so refresh the cache from what we wrote rather than
        # from the returned objects.
        bucket = self._cache.setdefault(entity, {})
        for obj in objects:
            bucket[obj.old_pk] = obj
        return len(objects)

    def forget(self, entity: str, old_pk):
        key = str(old_pk)
        if not self.dry_run:
            MigrationMap.objects.filter(
                module=self.module, entity=entity, old_pk=key
            ).delete()
        self._bucket(entity).pop(key, None)
        self._pending.get(entity, {}).pop(key, None)

    def clear_entity(self, entity: str):
        if not self.dry_run:
            MigrationMap.objects.filter(module=self.module, entity=entity).delete()
        self._cache[entity] = {}
        self._pending[entity] = {}

    # ---------------------------------------------------------------- export

    def export_json(self, path, entities=None) -> Path:
        """
        Write ``{entity: {old_pk: {new_pk, source_hash, status, **extra}}}``.

        The artifact belongs next to the module that produced it — use
        ``DataMigratorConfiguration.module_artifact_path()`` to build ``path``.
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        qs = MigrationMap.objects.filter(module=self.module)
        if entities:
            qs = qs.filter(entity__in=list(entities))

        payload: dict[str, dict] = {}
        for row in qs.order_by('entity', 'old_pk'):
            entry = {'new_pk': row.new_pk, 'status': row.status}
            if row.source_hash:
                entry['source_hash'] = row.source_hash
            if row.extra:
                entry.update(row.extra)
            payload.setdefault(row.entity, {})[row.old_pk] = entry

        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding='utf-8')
        return path

    def import_json(self, path, *, only_missing: bool = True) -> int:
        """
        Load a previously exported artifact back into the table.

        Used to recover after the table is rebuilt, or to seed mappings that
        were proven on another database. ``only_missing`` never overwrites a
        mapping the current database already holds.
        """
        path = Path(path)
        if not path.exists():
            return 0

        data = json.loads(path.read_text(encoding='utf-8'))
        imported = 0
        for entity, rows in data.items():
            for old_pk, entry in rows.items():
                if only_missing and self.has(entity, old_pk):
                    continue
                if isinstance(entry, str):        # legacy flat {old: new_uuid}
                    entry = {'new_pk': entry}
                extra = {k: v for k, v in entry.items()
                         if k not in ('new_pk', 'status', 'source_hash')}
                self.record(
                    entity, old_pk, entry.get('new_pk', ''),
                    source_hash=entry.get('source_hash', ''),
                    status=entry.get('status', 'migrated'),
                    extra=extra,
                )
                imported += 1
        return imported
