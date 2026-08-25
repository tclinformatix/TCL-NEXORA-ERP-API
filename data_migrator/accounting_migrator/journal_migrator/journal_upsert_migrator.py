"""
Wave 1c — VoucherType → Journal.

13 voucher types for CompanyId = 2, carrying 7321 active vouchers between them::

    MRV 2505   CPV 1919   JV 1000   BPV 947   CON 655
    ADJV 104   CRV 101    BRV 42    GIV 41    SIV 7
    DRV/CNV/OEM  0

The old ``IsBankOrCash`` flag is unreliable — Debit Note and Credit Note are
both flagged true while Cash Payment is not — so the category is derived from
the voucher type's own code, which is consistent.

``Journal.code`` is unique **globally**, not per company. All 13 old codes are
distinct and ≤ 10 characters, so they carry over unchanged, which keeps voucher
numbers recognisable to the accounts team.
"""
from ...base.upsert_migrator import SkipRow, UpsertMigrator

#: Old voucher-type code → Nexora Journal.category
CATEGORY_BY_CODE = {
    'JV': 'GENERAL',      # Journal Voucher
    'DRV': 'PURCHASE',    # Debit Note
    'CNV': 'SALES',       # Credit Note
    'MRV': 'PURCHASE',    # Material Receive
    'SIV': 'SALES',       # Sales Invoice
    'BPV': 'BANK',        # Bank Payment
    'CPV': 'CASH',        # Cash Payment
    'GIV': 'GENERAL',     # Goods Issued
    'ADJV': 'GENERAL',    # Adjustment
    'OEM': 'GENERAL',     # Office Equipment
    'CON': 'BANK',        # Contra
    'CRV': 'CASH',        # Cash Receipt
    'BRV': 'BANK',        # Bank Receipt
}


class JournalUpsertMigrator(UpsertMigrator):
    module = 'accounting_foundation'
    entity = 'journals'

    # Renumbering a journal would orphan every voucher number already issued
    # under its prefix.
    update_exclude = ('created_at', 'code', 'sequence_prefix')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from accounting.models import Journal
        self.model = Journal
        self._company = None
        self._currency = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    @property
    def currency(self):
        if self._currency is None:
            from accounting.models import Currency
            self._currency = (
                Currency.objects.filter(company=self.company, code='BDT').first()
                or Currency.objects.filter(company=self.company).first()
            )
            if self._currency is None:
                if self.dry_run:
                    # A dry run created no currency, which is not a data problem.
                    return None
                raise RuntimeError(
                    "No Currency for the target company. "
                    "The accounting foundation step must run before journals."
                )
        return self._currency

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['voucher_type']
        self.cursor.execute(
            f"SELECT VoucherTypeId, Name, Code, IsActive, IsBankOrCash, "
            f"CreatedBy, CreatedDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY VoucherTypeId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['VoucherTypeId'])

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        code = (row.get('Code') or '').strip().upper()
        name = (row.get('Name') or '').strip()
        if not name:
            raise SkipRow('voucher type has no name',
                          voucher_type_id=row['VoucherTypeId'])

        return {
            'company': self.company,
            'name': name[:100],
            'category': CATEGORY_BY_CODE.get(code, 'GENERAL'),
            'allow_manual': True,
            'default_currency': self.currency,
        }

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        code = (row.get('Code') or '').strip().upper()
        if code:
            found = self.model.objects.filter(code=code).first()
            if found is not None:
                if found.company_id != self.company.pk:
                    # Journal.code is globally unique, so another company already
                    # holds it. Better to report than to hijack the row.
                    raise SkipRow(
                        'journal code already used by another company',
                        code=code, owner=str(found.company_id),
                    )
                return found
        return self.model.objects.filter(
            company=self.company, name=payload['name']
        ).first()

    # ----------------------------------------------------------------- create

    def create(self, row, payload):
        code = (row.get('Code') or '').strip().upper()[:10]
        journal = self.model(
            **payload,
            code=code or None,          # blank lets Journal._suggest_code() run
            sequence_prefix=(code or payload['name'])[:3].upper(),
        )
        journal.save()                  # also creates the JournalSequence row
        return journal

    def extra_for(self, row, obj, payload):
        return {
            'old_code': (row.get('Code') or '').strip(),
            'new_code': obj.code,
            'category': obj.category,
            'is_active_in_old': bool(row.get('IsActive')),
        }
