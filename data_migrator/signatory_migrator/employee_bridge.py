"""
``dbo.Employee.Id`` → ``EmployeeModelSnapshot`` — foundation-plan gap 7.

Every other actor column in KGeCom holds the employee **code** (``TCL16019``),
which ``EmployeeResolver`` already handles. ``SignatoryApprovalMap.EmployeeId``
is the odd one out: it holds ``dbo.Employee.Id``, a bigint row id. Nothing else
in the migration keys employees that way, so the hop through ``dbo.Employee``
lives here rather than in the resolver.

Both halves already exist and are reused rather than rebuilt:
``OldEmployeeDirectory.by_row_id`` is ``dbo.Employee`` indexed by row id, and
``EmployeeResolver`` holds the ERP snapshot keyed by code.

All 102 approvers referenced across both document types resolve on both hops.
"""


class SignatoryEmployeeBridge:
    """Row id → the ERP's employee snapshot, with every failure counted."""

    def __init__(self, resolver):
        self.resolver = resolver
        #: row id -> EmployeeModelSnapshot, filled lazily
        self._cache: dict[int, object] = {}
        #: reason -> count, for the run report
        self.unresolved: dict[str, int] = {}
        #: row ids that produced no employee, so the report can name them
        self.unresolved_ids: set = set()

    def code_for(self, row_id):
        """The ``TCL…`` code for a ``dbo.Employee.Id``, or None."""
        record = self.resolver.directory.by_row_id.get(int(row_id))
        return (record or {}).get('code')

    def resolve(self, row_id):
        """
        The snapshot employee, or None with the reason recorded.

        Returning None rather than falling back to the migration system user is
        deliberate: a signatory is a named person, and recording the wrong name
        against an approval is worse than recording no name at all.
        """
        if row_id in (None, '', 0):
            self._miss('signatory row carries no EmployeeId', row_id)
            return None

        row_id = int(row_id)
        if row_id in self._cache:
            return self._cache[row_id]

        code = self.code_for(row_id)
        if not code:
            self._miss('EmployeeId is not a row in dbo.Employee', row_id)
            self._cache[row_id] = None
            return None

        employee = self.resolver.snapshot.get(code)
        if employee is None:
            self._miss('employee code is not in the ERP snapshot', row_id)
            self._cache[row_id] = None
            return None

        self._cache[row_id] = employee
        return employee

    def _miss(self, reason, row_id):
        self.unresolved[reason] = self.unresolved.get(reason, 0) + 1
        if row_id not in (None, ''):
            self.unresolved_ids.add(int(row_id) if str(row_id).isdigit() else row_id)

    def report(self):
        return {
            'unresolved_rows': sum(self.unresolved.values()),
            'unresolved_ids': len(self.unresolved_ids),
            'reasons': dict(self.unresolved),
        }
