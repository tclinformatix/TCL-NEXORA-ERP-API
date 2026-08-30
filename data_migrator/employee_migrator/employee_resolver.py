"""
EmployeeResolver — the one way every migrator turns an old actor value into an
``EmployeeModelSnapshot``.

Old actor columns hold codes ('TCL16019'), internal row ids (842) or typed-in
names ('Md Masum'), so each call site was reinventing the lookup. The old
requisition migrator, for example, tried ``EmployeeModelSnapshot.objects.get()``
and then retried with an ``f"TCL{id}"`` prefix — dead code, because those
columns already contain the full code — and accumulated misses into a tuple it
rebuilt as a list-then-set on every failure.

Resolution order for a raw value:

  1. exact employee code in the snapshot
  2. old ``dbo.Employee.Id`` (numeric) → its code → snapshot
  3. exact code in ``dbo.Employee`` → snapshot
  4. unique name match in ``dbo.Employee`` → its code → snapshot
  5. unresolved — recorded, and optionally replaced by the migration system
     employee so a document is never silently dropped for want of an author
"""
from .actor_scanner import CODE_PATTERN, NOISE_VALUES, OldEmployeeDirectory


class EmployeeResolver:
    def __init__(self, cursor, config, *, fallback_to_system=True):
        self.cursor = cursor
        self.config = config
        self.fallback_to_system = fallback_to_system
        self.directory = OldEmployeeDirectory(cursor)

        self._snapshot: dict[str, object] = {}
        self._cache: dict[str, object] = {}
        self._system_employee = None

        #: raw value -> count of failed lookups, for the run report
        self.unresolved: dict[str, int] = {}
        #: raw value -> code, for values matched by name rather than read directly
        self.inferred: dict[str, str] = {}

        self._load_snapshot()

    # ------------------------------------------------------------------ setup

    def _load_snapshot(self):
        from snapshot.models import EmployeeModelSnapshot
        self._snapshot = {
            e.employee_id.strip(): e
            for e in EmployeeModelSnapshot.objects.all()
        }

    def refresh(self):
        """Re-read the snapshot — call after the HRM back-fill sync."""
        self._cache.clear()
        self._load_snapshot()

    @property
    def snapshot(self):
        """``{employee_code: EmployeeModelSnapshot}`` — read-only view.

        Exposed for callers that resolve an employee by something other than an
        actor string, e.g. wave 13's bridge from ``dbo.Employee.Id``.
        """
        return self._snapshot

    @property
    def system_employee(self):
        if self._system_employee is None:
            from ..context import system_employee
            self._system_employee = system_employee()
        return self._system_employee

    # ---------------------------------------------------------------- resolve

    def code_for(self, value):
        """Canonical employee code for a raw actor value, or None."""
        if value is None:
            return None
        raw = str(value).strip()
        if not raw or raw.lower() in NOISE_VALUES:
            return None

        if raw in self._snapshot:
            return raw

        # A bare number is an old dbo.Employee.Id, not a code.
        if raw.isdigit():
            record = self.directory.by_row_id.get(int(raw))
            return record['code'] if record and record.get('code') else None

        record = self.directory.by_code.get(raw)
        if record and record.get('code'):
            return record['code']

        if not CODE_PATTERN.match(raw):
            record = self.directory.by_name(raw)
            if record and record.get('code'):
                self.inferred[raw] = record['code']
                return record['code']

        return None

    def resolve(self, value, *, required=False, fallback=None):
        """
        ``EmployeeModelSnapshot`` for a raw actor value.

        ``fallback`` overrides the instance default for this call: pass False to
        get None rather than the system employee (used where a null FK is more
        honest than a wrong attribution — e.g. ``last_updated_by``).
        """
        if value is None:
            return self._fallback(None, fallback) if required else None

        raw = str(value).strip()
        if not raw or raw.lower() in NOISE_VALUES:
            return self._fallback(raw, fallback) if required else None

        # The cache holds the *lookup* result only, never a fallback. Caching
        # the fallback would make the answer depend on which call came first:
        # a probing resolve(x) that returned None would poison the entry, and a
        # later resolve(x, required=True) would hand back that None instead of
        # the system employee — which is how four wave 7 budget headers hit a
        # NOT NULL violation on created_by.
        if raw in self._cache:
            employee = self._cache[raw]
        else:
            code = self.code_for(raw)
            employee = self._snapshot.get(code) if code else None
            if employee is None:
                self.unresolved[raw] = self.unresolved.get(raw, 0) + 1
            self._cache[raw] = employee

        if employee is None and required:
            return self._fallback(raw, fallback)
        return employee

    def _fallback(self, raw, override):
        use = self.fallback_to_system if override is None else override
        return self.system_employee if use else None

    # --------------------------------------------------------------- reporting

    def missing_codes(self):
        """
        Codes that exist in the old employee directory but not in the snapshot.

        This is the back-fill worklist: real people the old documents point at
        whom the new system cannot yet name.
        """
        return sorted(
            code for code, record in self.directory.by_code.items()
            if code and code not in self._snapshot
        )

    def report(self):
        return {
            'snapshot_employees': len(self._snapshot),
            'old_directory_employees': len(self.directory),
            'resolved_by_name': dict(sorted(self.inferred.items())),
            'unresolved_values': dict(
                sorted(self.unresolved.items(), key=lambda kv: -kv[1])
            ),
            'unresolved_distinct': len(self.unresolved),
        }
