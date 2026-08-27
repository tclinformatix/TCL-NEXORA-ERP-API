"""
Back-fill employees the old ERP references but the new system does not know.

Three steps, deliberately separate because the middle one runs in a different
Django project:

  1. **Scan + resolve** (here) — walk every actor column in the old database,
     resolve each reference to an employee code, and work out which codes the
     ERP snapshot is missing. Writes ``employee_backfill_payload.json``.
  2. **Create in HRM** — ``(HRM Backend) python manage.py
     backfill_employees_from_erp --payload <file> --apply``. HRM owns employee
     records; ERP only holds a synced snapshot, so writing them here would be
     overwritten by the next sync.
  3. **Sync back** (here) — ``SyncService.sync_employees(full=True)`` pulls the
     new records into ``EmployeeModelSnapshot`` so migrators can tag them.

Step 3 needs the HRM API reachable (``HRM_API_BASE_URL``). If it is not, this
reports what is outstanding rather than failing the whole migration.
"""
import json
from pathlib import Path

from ..config import DataMigratorConfiguration
from .actor_scanner import ActorScanner


class HRMBackfill:
    module = 'employee_backfill'
    entity = 'employees'

    def __init__(self, cursor, config=None, *, run=None, dry_run=False, stdout=None):
        self.cursor = cursor
        self.config = config or DataMigratorConfiguration
        self.run = run
        self.dry_run = dry_run
        self._stdout = stdout
        self.stats = {
            'source_rows': 0, 'created': 0, 'updated': 0,
            'unchanged': 0, 'skipped': 0, 'failed': 0,
        }
        self.scanner = None
        self.resolutions = {}
        self.unresolved = {}

    # ------------------------------------------------------------------ utils

    def log(self, message):
        if self._stdout is not None:
            self._stdout.write(message)
        else:
            print(message)

    @property
    def payload_path(self) -> Path:
        return self.config.module_artifact_path(
            'employee_migrator', 'employee_backfill_payload.json'
        )

    @property
    def report_path(self) -> Path:
        return self.config.module_artifact_path(
            'employee_migrator', 'employee_backfill_report.json'
        )

    # ------------------------------------------------------------------- scan

    def scan(self):
        self.log("  scanning old actor columns ...")
        self.scanner = ActorScanner(self.cursor, self.config).scan()
        self.resolutions, self.unresolved = self.scanner.resolve()
        self.log(
            f"  {len(self.scanner.code_refs)} distinct code values, "
            f"{len(self.scanner.id_refs)} distinct row ids "
            f"-> {len(self.resolutions)} resolved, {len(self.unresolved)} unresolved"
        )
        return self

    def snapshot_codes(self):
        from snapshot.models import EmployeeModelSnapshot
        return set(
            e.strip() for e in
            EmployeeModelSnapshot.objects.values_list('employee_id', flat=True)
        )

    def missing_employees(self):
        """
        Codes referenced by old documents that the ERP snapshot does not hold,
        de-duplicated by code and enriched from the old employee directory.

        Includes **directory-less codes** — see ``_orphan_codes``.
        """
        known = self.snapshot_codes()
        missing: dict[str, dict] = {}
        for raw, entry in self.resolutions.items():
            code = entry['code']
            if not code or code in known:
                continue
            record = missing.setdefault(code, {
                'employee_id': code,
                'full_name': entry['name'],
                'old_row_id': entry['row_id'],
                'old_company_id': entry['company_id'],
                'active_in_old_system': entry['active'],
                'joining_date': entry['joining_date'],
                'end_date': entry['end_date'],
                'email': entry['email'],
                'mobile': entry['mobile'],
                'directory_record': True,
                'referenced_by': [],
                'referenced_as': [],
            })
            record['referenced_by'] = sorted(
                set(record['referenced_by']) | set(entry['sources'])
            )
            if raw not in record['referenced_as']:
                record['referenced_as'].append(raw)

        for code, record in self._orphan_codes(known).items():
            missing.setdefault(code, record)

        return [missing[k] for k in sorted(missing)]

    def _orphan_codes(self, known):
        """
        Actor codes that look like employee codes but exist in **no** employee
        table at all — not ``dbo.Employee``, not ``dbo.[User]``.

        These are decommissioned accounts: every trace of the person was deleted
        from the old system, but their code still sits in the ``CreatedBy`` of
        records that outlived them. ``TCL0001`` alone signs cost centres,
        vendors, order masters, the cheque register and ``SignatoryApprovalMap``.

        Without this, ``resolve()`` filed them under ``unresolved`` and the
        back-fill never saw them, so every document they signed would be
        re-attributed to the migration system employee — losing the one fact the
        old data still holds about who did the work. The standing instruction is
        to load any un-findable id into HRM as Inactive, so that is what happens:
        the code becomes the employee, with no name to go with it because there
        is genuinely none left to extract.
        """
        orphans: dict[str, dict] = {}
        for raw, info in self.unresolved.items():
            if info.get('kind') != 'code' or raw in known:
                continue
            orphans[raw] = {
                'employee_id': raw,
                # HRM's creator falls back to the code when this is empty.
                'full_name': None,
                'old_row_id': None,
                'old_company_id': None,
                'active_in_old_system': False,
                'joining_date': None,
                'end_date': None,
                'email': None,
                'mobile': None,
                # Flags the record as recovered from a reference, not read from
                # an employee row — so nobody later mistakes it for HR data.
                'directory_record': False,
                'referenced_by': sorted(info.get('sources') or []),
                'referenced_as': [raw],
            }
        return orphans

    # ---------------------------------------------------------------- payload

    def write_payload(self):
        missing = self.missing_employees()
        company = self.config.COMPANY

        # The ERP snapshot stores the HRM company primary key in reference_id.
        hrm_company_id = None
        reference = getattr(company, 'reference_id', None)
        if reference and str(reference).isdigit():
            hrm_company_id = int(reference)

        payload = {
            'generated_for': {
                'erp_company_id': str(company.pk),
                'erp_company_name': company.company_name,
                'hrm_company_id': hrm_company_id,
                'old_company_id': self.config.COMPANY_ID_OLD,
            },
            'hrm_company_id': hrm_company_id,
            'status_to_create': self.config.BACKFILL_EMPLOYEE_STATUS,
            'employees': missing,
        }
        path = self.payload_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=False), encoding='utf-8')
        return path, missing

    def write_report(self):
        report = {
            'resolved': {
                raw: {'code': e['code'], 'how': e['how'], 'name': e['name']}
                for raw, e in sorted(self.resolutions.items())
            },
            'resolved_by_name': {
                raw: e['code'] for raw, e in sorted(self.resolutions.items())
                if e['how'] == 'name'
            },
            'unresolved': self.unresolved,
        }
        path = self.report_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding='utf-8')
        return path

    # ------------------------------------------------------------------- sync

    def sync_from_hrm(self):
        """Pull HRM employees into EmployeeModelSnapshot. Returns stats or None."""
        from sync_consumer.services import SyncService
        try:
            return SyncService().sync_employees(
                triggered_by='data_migrator.employee_backfill', full=True
            )
        except Exception as exc:
            self.log(f"  HRM sync failed: {exc}")
            return None

    # -------------------------------------------------------------------- run

    def migrate(self):
        self.scan()
        self.stats['source_rows'] = len(self.resolutions) + len(self.unresolved)

        payload_path, missing = self.write_payload()
        report_path = self.write_report()

        self.log(f"  payload -> {payload_path}")
        self.log(f"  report  -> {report_path}")

        by_name = [r for r, e in self.resolutions.items() if e['how'] == 'name']
        if by_name:
            self.log(
                f"  {len(by_name)} reference(s) matched by NAME rather than code "
                f"(free text in CreatedBy): {', '.join(sorted(by_name)[:6])}"
                + (' ...' if len(by_name) > 6 else '')
            )

        if self.unresolved:
            # Codes are recoverable as directory-less back-fills; free text and
            # dangling row ids are not, and those are the only real skips.
            recovered = {m['employee_id'] for m in missing if not m['directory_record']}
            unrecoverable = {
                raw: info for raw, info in self.unresolved.items()
                if raw not in recovered
            }
            if recovered:
                self.log(
                    f"  {len(recovered)} code(s) exist in no employee table and will be "
                    f"back-filled from their references alone: {', '.join(sorted(recovered))}"
                )
            if unrecoverable:
                self.log(f"  {len(unrecoverable)} reference(s) could not be resolved:")
                for raw, info in sorted(unrecoverable.items()):
                    self.log(f"      {raw!r} ({info['kind']}) <- {', '.join(info['sources'][:3])}")
            self.stats['skipped'] = len(unrecoverable)

        if not missing:
            self.log("  every referenced employee already exists in the ERP snapshot.")
            self.stats['unchanged'] = len(self.resolutions)
            return self.stats

        self.log(f"  {len(missing)} employee(s) missing from the ERP snapshot:")
        for record in missing[:40]:
            name = record['full_name'] or '(no name survives in the old system)'
            self.log(f"      {record['employee_id']:<14} {name}")
        if len(missing) > 40:
            self.log(f"      ... and {len(missing) - 40} more")

        # source_rows counts resolutions + unresolved, so `unchanged` must only
        # discount the missing entries that CAME from resolutions. The
        # directory-less orphans were counted in `unresolved`, and subtracting
        # them here as well is what made the run report 7 unaccounted rows.
        missing_from_directory = sum(1 for m in missing if m['directory_record'])

        if self.dry_run:
            self.stats['created'] = len(missing)
            self.stats['unchanged'] = len(self.resolutions) - missing_from_directory
            self._print_next_steps(payload_path)
            return self.stats

        # Live: the records must exist in HRM first — HRM owns them, and a
        # sync would otherwise overwrite anything written directly here.
        before = self.snapshot_codes()
        sync_stats = self.sync_from_hrm()
        after = self.snapshot_codes()
        gained = after - before

        if sync_stats:
            self.log(f"  HRM sync: {sync_stats}")
        self.log(f"  snapshot gained {len(gained)} employee(s)")

        still_missing = [m for m in missing if m['employee_id'] not in after]
        self.stats['created'] = len(gained)
        self.stats['unchanged'] = len(self.resolutions) - missing_from_directory
        # Orphan codes that DID land are no longer skips — they are created.
        recovered = {m['employee_id'] for m in missing if not m['directory_record']}
        self.stats['skipped'] = len([
            raw for raw in self.unresolved
            if raw not in recovered or raw not in after
        ])

        if still_missing:
            self.log(self._still_missing_message(still_missing, payload_path))
        else:
            self.log("  all referenced employees are now resolvable.")
        return self.stats

    # ------------------------------------------------------------------ hints

    def _print_next_steps(self, payload_path):
        self.log(
            "\n  Next: create these in HRM, then re-run this module live.\n"
            f"    cd \"HRM Backend\" && .venv/Scripts/python.exe manage.py "
            f"backfill_employees_from_erp --payload \"{payload_path}\" --apply\n"
            "    cd \"ERP Backend\" && .venv/Scripts/python.exe manage.py "
            "migrate_kgecom --module employee_backfill"
        )

    def _still_missing_message(self, still_missing, payload_path):
        codes = ', '.join(m['employee_id'] for m in still_missing[:15])
        return (
            f"\n  {len(still_missing)} employee(s) are still absent after the sync: {codes}"
            f"{' ...' if len(still_missing) > 15 else ''}\n"
            "  They have not been created in HRM yet. Run:\n"
            f"    cd \"HRM Backend\" && .venv/Scripts/python.exe manage.py "
            f"backfill_employees_from_erp --payload \"{payload_path}\" --apply\n"
            "  then re-run this module."
        )
