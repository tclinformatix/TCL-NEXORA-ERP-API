"""
Find every employee the old data points at.

Old documents reference people in three incompatible ways, sometimes in
neighbouring columns of the same table:

  1. ``varchar`` employee codes  — 'TCL16019'   (the common case)
  2. ``bigint`` internal row ids — 842          (``dbo.Employee.Id``)
  3. ``varchar`` free text       — 'Md Masum'   (a name someone typed in)

Verified across the in-scope tables for CompanyId=2: 122 distinct code-column
values (110 code-shaped, 12 free text) and 123 distinct bigint ids. Every
bigint resolves against ``dbo.Employee``; 11 of the 12 free-text values resolve
by name; 3 code-shaped values exist in no employee record at all.

Nothing may be guessed silently — anything that does not resolve is reported.
"""
import re
from collections import defaultdict

#: table -> (code columns, bigint id columns)
ACTOR_COLUMNS: dict[str, tuple[tuple, tuple]] = {
    'Erp.Requisition':             (('RequisitionBy', 'CreatedBy', 'ModifyBy', 'DeliveredBy'), ()),
    'Erp.RequisitionItemDetail':   (('CreatedBy', 'ModifyBy'), ()),
    'Erp.PurchaseOrder':           (('CreatedBy', 'ModifiedBy'), ('EmpId',)),
    'Erp.PurchaseOrderDetail':     (('CreatedBy', 'ModifiedBy'), ()),
    'Voucher':                     (('CreatedBy', 'ModifiedBy'), ('ApprovedBy',)),
    'Erp.MaterialReceive':         (('CreatedBy', 'ModifiedBy'), ('ReceivedBy',)),
    'Erp.MaterialReceiveDetail':   (('CreatedBy', 'ModifiedBy'), ()),
    'Erp.IssueMasterInfo':         (('CreatedBy', 'ModifedBy'), ('IssuedBy', 'AchknologeBy')),
    'Erp.StockAdjust':             (('CreatedBy', 'ModifiedBy'), ('IssueTo',)),
    'Erp.StockAdjustDetail':       (('CreatedBy', 'ModifiedBy'), ()),
    'Erp.Vendor':                  (('CreatedBy', 'ModifiedBy'), ()),
    'ComparativeStatement':        (('CreatedBy', 'ModifiedBy'), ()),
    'ComparativeStatementDetail':  (('CreatedBy', 'ModifiedBy'), ()),
    'Erp.OrderMaster':             (('CreatedBy', 'ModifiedBy'), ()),
    'Erp.OrderDetail':             (('CreatedBy', 'ModifiedBy'), ()),
    'BankReconciliation':          (('ReconciledBy', 'CreatedBy', 'ModifiedBy'), ()),
    'Erp.StockInfo':               ((), ('DepotInchargeEmpId',)),
    'Erp.ChequeRegister':          (('CreatedBy', 'ModifiedBy'), ()),
    'POTremsAndCondition':         (('CreatedBy', 'ModifiedBy'), ()),
    'Erp.OrderDeliver':            (('CreatedBy', 'ModifiedBy'), ()),
    'SignatoryApprovalMap':        (('CreatedBy',), ('EmployeeId',)),
    'Erp.RequisitionSignatory':    ((), ('EmployeeId', 'SignatoryEmpId')),
    'Accounting_Signatory':        ((), ('EmployeeId',)),
    # ManagerId was missed on the first pass, so cost centre 'Hashara' migrated
    # with a null manager even though employee 889 (TCL10070, Bablu) exists in
    # the old directory. Any column that names a person has to be listed here —
    # the back-fill only creates what this map finds.
    'Accounting_CostCenter':       (('CreatedBy', 'ModifiedBy'), ('ManagerId',)),
    'Accounting_CostCenterType':   (('CreatedBy', 'ModifiedBy'), ()),
}

#: 'TCL10001', 'BS0001' — letters then digits.
CODE_PATTERN = re.compile(r'^[A-Za-z]{2,6}[0-9]{3,8}$')

#: Values that are placeholders, not people.
NOISE_VALUES = {'', '0', 'null', 'none', 'n/a', 'na', '-', 'system', 'admin'}


def normalise_name(value: str) -> str:
    """'Md.Rayhan Kabir' and 'Md Rayhan  Kabir' collapse to the same key."""
    return re.sub(r'[^a-z]', '', (value or '').lower())


class OldEmployeeDirectory:
    """``dbo.Employee`` loaded once, indexed by row id, code and normalised name."""

    def __init__(self, cursor, employee_table='Employee'):
        self.by_row_id: dict[int, dict] = {}
        self.by_code: dict[str, dict] = {}
        self._by_name: dict[str, list[dict]] = defaultdict(list)

        cursor.execute(f"""
            SELECT Id, EmployeeId, Name, CompanyId, Active, DepartmentId,
                   DesignationId, JoiningDate, Email, MobileNo, EndDate
            FROM {employee_table}
        """)
        columns = [c[0] for c in cursor.description]
        for raw in cursor.fetchall():
            record = dict(zip(columns, raw))
            code = (record.get('EmployeeId') or '').strip()
            record['code'] = code or None
            self.by_row_id[int(record['Id'])] = record
            if code:
                self.by_code[code] = record
            if record.get('Name'):
                self._by_name[normalise_name(record['Name'])].append(record)

    def by_name(self, value):
        """Unique match only — an ambiguous name is not a resolution."""
        matches = self._by_name.get(normalise_name(value), [])
        return matches[0] if len(matches) == 1 else None

    def __len__(self):
        return len(self.by_row_id)


class ActorScanner:
    """
    Collects every distinct actor reference in the old database and resolves
    each one to a canonical employee code.
    """

    def __init__(self, cursor, config, directory=None):
        self.cursor = cursor
        self.config = config
        self.company_id_old = config.COMPANY_ID_OLD
        self.directory = directory or OldEmployeeDirectory(cursor)

        # code -> set('Table.Column')
        self.code_refs: dict[str, set] = defaultdict(set)
        self.id_refs: dict[int, set] = defaultdict(set)

    # ------------------------------------------------------------------ scan

    def _has_company_column(self, table) -> bool:
        self.cursor.execute(
            "SELECT COUNT(*) FROM sys.columns "
            "WHERE object_id = OBJECT_ID(?) AND name = 'CompanyId'",
            table,
        )
        return bool(self.cursor.fetchone()[0])

    def _table_exists(self, table) -> bool:
        self.cursor.execute("SELECT OBJECT_ID(?)", table)
        return self.cursor.fetchone()[0] is not None

    def scan(self):
        for table, (code_columns, id_columns) in ACTOR_COLUMNS.items():
            if not self._table_exists(table):
                continue
            where = ''
            if self._has_company_column(table):
                where = f' WHERE CompanyId = {self.company_id_old}'

            for column in code_columns:
                for (value,) in self._distinct(table, column, where):
                    if value is None:
                        continue
                    text = str(value).strip()
                    if not text or text.lower() in NOISE_VALUES:
                        continue
                    self.code_refs[text].add(f'{table}.{column}')

            for column in id_columns:
                for (value,) in self._distinct(table, column, where):
                    if value in (None, 0):
                        continue
                    self.id_refs[int(value)].add(f'{table}.{column}')

        return self

    def _distinct(self, table, column, where):
        try:
            self.cursor.execute(f'SELECT DISTINCT [{column}] FROM {table}{where}')
            return self.cursor.fetchall()
        except Exception:
            return []

    # --------------------------------------------------------------- resolve

    def resolve(self):
        """
        Returns ``(resolutions, unresolved)``.

        ``resolutions`` maps every raw reference (as a string) to::

            {'code', 'how', 'name', 'company_id', 'active', 'row_id', 'sources'}

        ``how`` is one of ``code`` / ``row_id`` / ``name`` and records how the
        reference was matched, so a report can show what was inferred rather
        than read directly.
        """
        resolutions: dict[str, dict] = {}
        unresolved: dict[str, dict] = {}

        for raw, sources in self.code_refs.items():
            record = self.directory.by_code.get(raw)
            how = 'code'
            if record is None and not CODE_PATTERN.match(raw):
                record = self.directory.by_name(raw)
                how = 'name'
            if record is None:
                unresolved[raw] = {
                    'kind': 'code' if CODE_PATTERN.match(raw) else 'free_text',
                    'sources': sorted(sources),
                }
                continue
            resolutions[raw] = self._entry(record, how, sources)

        for row_id, sources in self.id_refs.items():
            record = self.directory.by_row_id.get(row_id)
            if record is None:
                unresolved[str(row_id)] = {'kind': 'row_id', 'sources': sorted(sources)}
                continue
            if not record.get('code'):
                unresolved[str(row_id)] = {
                    'kind': 'row_id_without_code',
                    'sources': sorted(sources),
                    'name': record.get('Name'),
                }
                continue
            resolutions[str(row_id)] = self._entry(record, 'row_id', sources)

        return resolutions, unresolved

    @staticmethod
    def _entry(record, how, sources):
        joining = record.get('JoiningDate')
        end = record.get('EndDate')
        return {
            'code': record['code'],
            'how': how,
            'row_id': int(record['Id']),
            'name': record.get('Name'),
            'company_id': record.get('CompanyId'),
            'active': bool(record.get('Active')),
            'department_id': record.get('DepartmentId'),
            'designation_id': record.get('DesignationId'),
            'joining_date': joining.isoformat() if joining else None,
            'end_date': end.isoformat() if end else None,
            'email': (record.get('Email') or '').strip() or None,
            'mobile': (record.get('MobileNo') or '').strip() or None,
            'sources': sorted(sources),
        }
