"""
Wave 2b — Accounting_CostCenter → Project **and** CostCenter.

The old system's "Project / Cost Center" screen is one table doing both jobs.
Nexora separates them and links them with ``CostCenter.cost_center_project``, so
each of the 63 old rows becomes one Project plus one CostCenter.

Two passes over the same source rather than one pass writing two models, so both
get real field-level diffing.

``project_code`` is derived deterministically as ``{3 letters of name}{old id:04d}``
— e.g. cost centre 138 "Ajmotpur Kapasia" → ``AJM0138``. Embedding the old id
makes the code its own provenance marker, which is what lets a re-run re-attach
after a lost mapping table without needing a description field to hide a marker in.

Fixed here: the migrator this replaces resolved managers as
``f"TCL{ManagerId}"``. ``ManagerId`` is ``dbo.Employee.Id`` (842, 863, 871 …),
never a code suffix, so ``TCL842`` matched nothing and **every** cost centre
lost its manager. Resolution now goes through ``EmployeeResolver``.
"""
from ...base.mapping_store import is_pending
from ...base.upsert_migrator import SkipRow, UpsertMigrator


class _CenterMigratorBase(UpsertMigrator):
    module = 'project_cost_center'
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy')

    def __init__(self, *args, **kwargs):
        self.resolver = kwargs.pop('resolver', None)
        super().__init__(*args, **kwargs)
        self._company = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['cost_center']
        self.cursor.execute(
            f"SELECT CostCenterId, CostCenterTypeId, Name, ShortName, ManagerId, "
            f"IsActive, Status, CreatedBy, CreatedDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY CostCenterId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['CostCenterId'])

    # ------------------------------------------------------------------ utils

    @staticmethod
    def project_code_for(name, old_id):
        """
        Deterministic and collision-free: the old id is part of the code, so the
        two cost centres both named 'Dummy Project' get distinct codes rather
        than being merged the way a name-based key would merge them.
        """
        prefix = ''.join(ch for ch in (name or '') if ch.isalpha())[:3].upper()
        return f"{prefix or 'PRJ'}{int(old_id):04d}"

    def resolve_manager(self, row):
        manager_id = row.get('ManagerId')
        if not manager_id or self.resolver is None:
            return None
        # Never substitute the migration system employee for a manager — an
        # unknown manager should read as "none recorded", not as a fake person.
        return self.resolver.resolve(manager_id, fallback=False)

    def require_name(self, row):
        name = (row.get('Name') or '').strip()
        if not name:
            raise SkipRow('cost centre has no name',
                          cost_center_id=row['CostCenterId'])
        return name


class ProjectUpsertMigrator(_CenterMigratorBase):
    entity = 'projects'
    # project_code is the primary key; changing it would orphan every child.
    #
    # project_location is excluded from updates on purpose. It is not source
    # data — KGeCom has no location — so the migrator supplies a default on
    # create and must never overwrite a location a human later chose in the UI.
    # Existing rows left null by an earlier run are filled by
    # ``backfill_project_locations`` below, which touches only nulls.
    update_exclude = ('created_at', 'created_by', 'project_code', 'project_location')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from project_management.models import Project
        self.model = Project
        self._location_warned = False

    @property
    def default_location(self):
        """
        The location tagged onto every migrated project.

        Nexora scopes every list by ``project_location__in=<user's locations>``,
        and SQL ``IN`` never matches NULL, so a project without one is invisible
        to everybody. KGeCom has nothing to map from, so the company default
        stands in. See ``DataMigratorConfiguration.DEFAULT_LOCATION``.
        """
        location = self.config.DEFAULT_LOCATION
        if location is None and not self._location_warned:
            self._location_warned = True
            self.log(
                "  WARNING: no default location for this company. Migrated "
                "projects will be invisible in every list until one is set - "
                "sync locations from HRM, or set MIGRATION_DEFAULT_LOCATION_REF."
            )
        return location

    def build_payload(self, row):
        from project_management.models import ProjectType

        name = self.require_name(row)
        short_name = (row.get('ShortName') or '').strip() or None

        project_type = None
        old_type_id = row.get('CostCenterTypeId')
        if old_type_id:
            type_pk = self.store.get('project_types', old_type_id)
            if type_pk and not is_pending(type_pk):
                project_type = ProjectType.objects.filter(pk=type_pk).first()
            if project_type is None and not is_pending(type_pk or ''):
                self.warn(row, 'project type not mapped', old_type_id=old_type_id)

        return {
            'project_type': project_type,
            'project_name': name,
            'short_name': short_name[:50] if short_name else None,
            'manager': self.resolve_manager(row),
            'project_value': None,
            'project_location': self.default_location,
        }

    def locate(self, row, payload):
        code = self.project_code_for(payload['project_name'], row['CostCenterId'])
        return self.model.objects.filter(pk=code).first()

    def create(self, row, payload):
        code = self.project_code_for(payload['project_name'], row['CostCenterId'])
        project = self.model(project_code=code, **payload)
        project.save()
        return project

    def new_pk(self, obj):
        return obj.project_code

    def extra_for(self, row, obj, payload):
        return {
            'project_code': obj.project_code,
            'old_name': payload['project_name'],
            'is_active_in_old': bool(row.get('IsActive')),
        }


class CostCenterUpsertMigrator(_CenterMigratorBase):
    entity = 'cost_centers'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from cost_center.models import CostCenter
        self.model = CostCenter

    def build_payload(self, row):
        from cost_center.models import CostCenterType
        from project_management.models import Project

        name = self.require_name(row)
        short_name = (row.get('ShortName') or '').strip() or None
        old_id = int(row['CostCenterId'])

        project = None
        project_pk = self.store.get('projects', old_id)
        if not project_pk:
            raise SkipRow('project not migrated for this cost centre',
                          cost_center_id=old_id)
        if not is_pending(project_pk):
            project = Project.objects.filter(pk=project_pk).first()
            if project is None:
                raise SkipRow('project missing from target', project_code=project_pk)

        cc_type = None
        old_type_id = row.get('CostCenterTypeId')
        if old_type_id:
            type_pk = self.store.get('cost_center_types', old_type_id)
            if type_pk and not is_pending(type_pk):
                cc_type = CostCenterType.objects.filter(pk=type_pk).first()

        return {
            'company': self.company,
            'cost_center_type': cc_type,
            'cost_center_project': project,
            'cost_center_name': name[:100],
            'short_name': short_name[:50] if short_name else None,
            'manager': self.resolve_manager(row),
            # Every old cost centre is a cost centre; the old schema has no
            # profit-centre concept to carry over.
            'center_kind': 'cost',
            'is_active': bool(row.get('IsActive', True)),
        }

    def locate(self, row, payload):
        """
        Re-attach through the project, which is 1:1 with the cost centre and
        whose code embeds the old id.

        Deliberately NOT by name: two old cost centres are called
        'Dummy Project' and two 'TEST Project', so a name key would merge them
        — the same failure the COA migrator hit with same-named accounts.
        """
        if payload.get('cost_center_project') is None:
            return None
        return self.model.objects.filter(
            cost_center_project=payload['cost_center_project']
        ).first()

    def create(self, row, payload):
        return self.model.objects.create(**payload)

    def extra_for(self, row, obj, payload):
        project = payload.get('cost_center_project')
        return {
            'cost_center_uuid': str(obj.pk),
            'project_code': project.project_code if project else None,
        }


def backfill_project_locations(config, *, dry_run=False, stdout=None):
    """
    Give every migrated Project a location if it has none.

    Why this exists as a separate pass rather than living in ``build_payload``:
    the upsert engine skips a row whose ``source_hash`` is unchanged, and
    ``project_location`` is not derived from the source, so its hash never
    moves. Projects created before the migrator learned to set a location would
    therefore stay null forever on re-runs.

    Only nulls are touched. A project a human has re-tagged in the UI keeps that
    tag, on this pass and on every future one.
    """
    from project_management.models import Project

    from ...models import MigrationMap

    write = stdout.write if stdout is not None else (lambda _m: None)

    location = config.DEFAULT_LOCATION
    if location is None:
        write("  location backfill skipped: no default location for this company")
        return {'locations_backfilled': 0}

    codes = list(
        MigrationMap.objects
        .filter(module='project_cost_center', entity='projects')
        .values_list('new_pk', flat=True)
    )
    pending = Project.objects.filter(pk__in=codes, project_location__isnull=True)
    count = pending.count()
    if not count:
        return {'locations_backfilled': 0}

    if dry_run:
        write(f"  would tag {count} project(s) with location '{location.location_name}'")
        return {'locations_backfilled': 0}

    pending.update(project_location=location)
    write(f"  tagged {count} project(s) with location '{location.location_name}' "
          f"- without one they are invisible in every list")
    return {'locations_backfilled': count}
