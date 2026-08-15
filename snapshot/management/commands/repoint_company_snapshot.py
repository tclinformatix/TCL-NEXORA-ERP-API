"""
Move every row that references one CompanyModelSnapShot onto another, then retire the source.

Why this exists
---------------
``sync_consumer.services.SyncService.upsert_company`` keys on
``(reference_id, reference_source)``. When HRM's company primary key changes (a company
deleted and recreated, an environment reseeded), the next sync does not update the existing
ERP snapshot — it creates a **second** one, and every account, journal entry, purchase order
and signatory engine stays attached to the old row while all newly-synced children
(``EmployeeModelSnapshot.company_reference_id``, ``LocationModelSnapshot.company_reference_id``)
point at the new reference. This command reunites them.

How it finds what to move
-------------------------
It walks ``CompanyModelSnapShot._meta.get_fields()`` rather than a hand-written model list, so
a model added later cannot be silently missed. Forward FKs, one-to-ones and many-to-manys are
all covered.

Safety
------
* Dry-run by default; ``--apply`` writes, inside a single transaction that rolls back whole.
* Refuses to run when moving a one-to-one would collide with a row the target already has
  (e.g. both companies holding a ``CompanyAccountingConfig``) — that needs a human decision
  about which config survives, not a silent overwrite.
* Never deletes the source. It is left ``health='inactive'`` unless ``--delete-source`` is
  passed, and that only proceeds when zero references remain.
* ``--manifest`` records every moved row's pk and original company id before the write. Because
  this operation only rewrites FK columns, that manifest is a complete and exact undo — more
  precise than a database dump, and the only reversal available when the installed pg_dump is
  older than the server. Re-running with --from/--to swapped is NOT a safe undo whenever the
  target already owned rows of its own; use the manifest.

    python manage.py repoint_company_snapshot --from 1 --to 2
    python manage.py repoint_company_snapshot --from 1 --to 2 --apply --manifest undo.json
    python manage.py repoint_company_snapshot --from 1 --to 2 --apply --delete-source
"""

import json
from datetime import datetime, timezone

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from snapshot.models import CompanyModelSnapShot


class Command(BaseCommand):
    help = (
        'Re-point every reference from one CompanyModelSnapShot to another and retire the '
        'source. Dry-run by default; pass --apply to write.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--from', dest='source', required=True,
            help='Source company reference_id (the stale one whose rows are moved away).',
        )
        parser.add_argument(
            '--to', dest='target', required=True,
            help='Target company reference_id (the one HRM currently reports).',
        )
        parser.add_argument(
            '--reference-source', dest='reference_source', default='hrm',
            help="reference_source both companies carry (default: 'hrm').",
        )
        parser.add_argument(
            '--apply', action='store_true',
            help='Actually move the rows. Without this the command only reports.',
        )
        parser.add_argument(
            '--delete-source', action='store_true',
            help='Delete the source company after moving, instead of deactivating it. '
                 'Only proceeds if nothing references it any more.',
        )
        parser.add_argument(
            '--manifest', dest='manifest', default=None,
            help='Write a JSON undo manifest (every moved row pk + its original company) '
                 'to this path before applying. Strongly recommended.',
        )

    # ------------------------------------------------------------------ helpers

    def _get_company(self, reference_id, reference_source, label):
        qs = CompanyModelSnapShot.objects.filter(
            reference_id=str(reference_id), reference_source=reference_source
        )
        count = qs.count()
        if count == 0:
            raise CommandError(
                f"No {label} company with reference_id={reference_id!r} and "
                f"reference_source={reference_source!r}. "
                "Run the company sync first so the target row exists."
            )
        if count > 1:
            raise CommandError(
                f"{count} companies share reference_id={reference_id!r} — refusing to guess."
            )
        return qs.first()

    def _relations(self):
        """Reverse relations pointing at CompanyModelSnapShot, as (model, field_name, kind)."""
        out = []
        for f in CompanyModelSnapShot._meta.get_fields():
            if not (f.one_to_many or f.one_to_one or f.many_to_many):
                continue
            if not f.auto_created or f.concrete:
                continue
            kind = (
                'o2o' if f.one_to_one else
                'm2m' if f.many_to_many else
                'fk'
            )
            out.append((f.related_model, f.field.name, kind))
        return out

    # ------------------------------------------------------------------ handle

    def handle(self, *args, **options):
        source_ref = options['source']
        target_ref = options['target']
        reference_source = options['reference_source']
        apply_changes = options['apply']
        delete_source = options['delete_source']

        if str(source_ref) == str(target_ref):
            raise CommandError('--from and --to are the same company.')

        source = self._get_company(source_ref, reference_source, 'source')
        target = self._get_company(target_ref, reference_source, 'target')

        self.stdout.write(self.style.MIGRATE_HEADING('Companies'))
        self.stdout.write(f"  source  {source.id}  ref={source.reference_id!r}  {source.company_name}")
        self.stdout.write(f"  target  {target.id}  ref={target.reference_id!r}  {target.company_name}")
        self.stdout.write('')

        plan = []
        conflicts = []

        for model, field_name, kind in self._relations():
            try:
                n = model.objects.filter(**{field_name: source}).count()
            except Exception as e:  # a model whose table is absent / unmanaged
                self.stdout.write(self.style.WARNING(
                    f"  ! skipped {model._meta.label}.{field_name}: {e}"
                ))
                continue
            if not n:
                continue

            if kind == 'o2o':
                # Moving a one-to-one onto a target that already has one would violate the
                # constraint. Which config survives is a business decision, not ours.
                existing = model.objects.filter(**{field_name: target}).count()
                if existing:
                    conflicts.append((model._meta.label, field_name, n, existing))
                    continue

            plan.append((model, field_name, kind, n))

        plan.sort(key=lambda r: -r[3])

        self.stdout.write(self.style.MIGRATE_HEADING('Rows to move'))
        header = f"  {'model':52} {'field':18} {'kind':5} {'rows':>6}"
        self.stdout.write(header)
        for model, field_name, kind, n in plan:
            self.stdout.write(f"  {model._meta.label:52} {field_name:18} {kind:5} {n:6}")
        total = sum(r[3] for r in plan)
        self.stdout.write(f"\n  {total} row(s) across {len(plan)} model(s).")

        if conflicts:
            self.stdout.write('')
            self.stdout.write(self.style.ERROR('One-to-one conflicts — target already has a row:'))
            for label, field_name, src_n, tgt_n in conflicts:
                self.stdout.write(
                    f"  {label}.{field_name}: source has {src_n}, target already has {tgt_n}"
                )
            raise CommandError(
                'Refusing to proceed. Decide which of the conflicting one-to-one rows survives, '
                'delete the other, then re-run.'
            )

        if not apply_changes:
            self.stdout.write('')
            self.stdout.write(self.style.WARNING(
                'DRY RUN — nothing written. Re-run with --apply.'
            ))
            return

        manifest_path = options['manifest']
        if manifest_path:
            # Captured before any write, so it reflects the true pre-change state.
            manifest = {
                'created_at': datetime.now(timezone.utc).isoformat(),
                'database_note': 'Undo by restoring each row\'s company FK to source_company_id.',
                'source_company_id': str(source.id),
                'source_reference_id': source.reference_id,
                'target_company_id': str(target.id),
                'target_reference_id': target.reference_id,
                'moves': [
                    {
                        'model': model._meta.label,
                        'field': field_name,
                        'kind': kind,
                        'pks': [
                            str(pk) for pk in model.objects
                            .filter(**{field_name: source})
                            .values_list('pk', flat=True)
                        ],
                    }
                    for model, field_name, kind, n in plan
                ],
            }
            with open(manifest_path, 'w', encoding='utf-8') as fh:
                json.dump(manifest, fh, indent=2)
            self.stdout.write(self.style.SUCCESS(f"Undo manifest written to {manifest_path}"))
            self.stdout.write('')

        moved = 0
        with transaction.atomic():
            for model, field_name, kind, n in plan:
                if kind == 'm2m':
                    # `.update()` is not available on m2m; re-point per row.
                    for obj in model.objects.filter(**{field_name: source}):
                        getattr(obj, field_name).remove(source)
                        getattr(obj, field_name).add(target)
                    updated = n
                else:
                    updated = model.objects.filter(**{field_name: source}).update(
                        **{field_name: target}
                    )
                moved += updated
                self.stdout.write(f"  moved {updated:6} {model._meta.label}.{field_name}")

            remaining = 0
            for model, field_name, kind in self._relations():
                try:
                    remaining += model.objects.filter(**{field_name: source}).count()
                except Exception:
                    continue

            if delete_source:
                if remaining:
                    raise CommandError(
                        f"{remaining} reference(s) still point at the source; not deleting it."
                    )
                source.delete()
                outcome = 'deleted'
            else:
                source.health = 'inactive'
                source.save(update_fields=['health'])
                outcome = "deactivated (health='inactive')"

        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS(
            f"Moved {moved} row(s) onto {target.reference_id!r}. Source company {outcome}."
        ))
        self.stdout.write(
            'Next: python manage.py backfill_employee_subsidiaries --apply'
        )
