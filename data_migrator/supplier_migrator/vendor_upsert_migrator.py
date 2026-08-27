"""
Wave 4b — Erp.Vendor → supplier_management.Vendor.

333 vendors for CompanyId = 2 (314 active), of which 330 are VendorTypeId 1
"Supplier" and 3 are VendorTypeId 2 "Customer".

**Every vendor owns a GL leaf account.** ``Erp.Vendor.Code`` is literally the
``HeadGL.AccCode`` of that account — ``2401001001xxx`` for the 330 payables,
``1304004001xxx`` for the 3 receivables — and all 333 were migrated in wave 1.
So ``vendor_code`` carries the old GL code rather than Nexora's generated
``TCL-VEN-nnn``: it is unique across all 333, it is the identifier the
accountants already use, and ``Vendor.save()`` only generates a code when the
field is empty. The link to the migrated ``Account`` is recorded in the mapping
extra, which is what wave 6 reads when a voucher line posts to a vendor.

Nexora's post-save signal turns each vendor into a ``SubsidiaryEntity`` whose
``code`` is the ``vendor_code`` — so the subledger ends up keyed by the same GL
code. The signal swallows its own exceptions, so ``extra_for`` verifies the row
landed and creates it if it did not.

Missing values are written as empty strings. ``office_address`` and the five
bank fields are ``NOT NULL`` but the source is sparse (branch name 109/333,
routing number 105/333). ``blank=False`` binds the DRF/admin form, not the ORM,
so ``''`` is valid and no placeholder is invented.
"""
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from ..base.mapping_store import MappingStore, is_pending
from ..base.upsert_migrator import SkipRow, UpsertMigrator

ACCOUNTS_MODULE = 'accounting_foundation'
ACCOUNTS_ENTITY = 'accounts'

#: ``CountryId = 1`` is "Afghanistan", the first alphabetical entry in the old
#: country dropdown. All 72 rows carrying it are domestic (``IsForeign = 0``),
#: were created from Feb 2025 on, share the placeholder phone ``00000000000``
#: and are named after Jashore/Jessore runway projects. It is an untouched
#: default, not a country, so it resolves to nothing rather than to a lie.
UNSET_COUNTRY_ID = 1


class VendorUpsertMigrator(UpsertMigrator):
    module = 'supplier'
    entity = 'vendors'
    # vendor_code is the re-attach key and feeds SubsidiaryEntity.code.
    update_exclude = ('created_at', 'vendor_code', 'company')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from supplier_management.models import Vendor
        self.model = Vendor
        self._company = None
        self._accounts = None
        self._countries = None
        #: old vendor id -> unique display name (8 source names are duplicated)
        self._names: dict[int, str] = {}

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    # ------------------------------------------------------- cross-module maps

    @property
    def accounts(self):
        """Wave 1's map: old ``HeadGL.Id`` → migrated ``Account`` uuid."""
        if self._accounts is None:
            self._accounts = MappingStore(ACCOUNTS_MODULE)
            self._accounts.load(ACCOUNTS_ENTITY)
        return self._accounts

    def resolve_account(self, head_id):
        if not head_id or int(head_id) == 0:
            return None
        pk = self.accounts.get(ACCOUNTS_ENTITY, int(head_id))
        if not pk or is_pending(pk):
            return None
        from accounting.models import Account
        return Account.objects.filter(pk=pk).first()

    @property
    def countries(self):
        """``dbo.Country`` is a plain global lookup — read it once."""
        if self._countries is None:
            self.cursor.execute("SELECT CountryId, CountryName FROM dbo.Country")
            self._countries = {
                int(cid): (name or '').strip()
                for cid, name in self.cursor.fetchall()
            }
        return self._countries

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['vendor']
        self.cursor.execute(
            f"SELECT VendorId, VendorTypeId, Code, Name, ContactName, Phone, Email, "
            f"Address, BusinessAddress, CountryId, IsForeign, "
            f"BankName, BranchName, ACName, ACNo, RoutingNo, "
            f"TIN, BIN, HeadGLId, IsActive, "
            f"CreatedBy, CreatedDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY VendorId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        rows = [dict(zip(columns, row)) for row in self.cursor.fetchall()]
        # Names are de-duplicated over the WHOLE source set, up front. Doing it
        # lazily inside build_payload would break on a partial re-run: rows that
        # take the unchanged-hash fast path never call build_payload, so the
        # counter would be empty and the second 'M/S Maznu Enterprise' would
        # drop its '(2)' suffix and collide with the first.
        self._build_name_map(rows)
        return rows

    def source_pk(self, row):
        return int(row['VendorId'])

    def _build_name_map(self, rows):
        """Unique display name per vendor. 8 names appear twice in the source
        and Nexora's create serializer rejects a duplicate name per company."""
        self._names = {}
        seen: dict[str, int] = {}
        for row in rows:
            name = (row.get('Name') or '').strip()
            if not name:
                continue
            key = name.lower()
            count = seen.get(key, 0) + 1
            seen[key] = count
            self._names[int(row['VendorId'])] = (
                name if count == 1 else f"{name} ({count})"
            )[:200]

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        vendor_id = int(row['VendorId'])
        name = self._names.get(vendor_id)
        if not name:
            raise SkipRow('vendor has no name', vendor_id=vendor_id)
        if name != (row.get('Name') or '').strip():
            self.warn(row, 'duplicate vendor name suffixed',
                      vendor_id=vendor_id, name=name)

        return {
            'company': self.company,
            'supplier_name': name,
            'contact_no': self._text(row.get('Phone'), 30),
            'email': self._email(row),
            'representative': self._representative(row),
            'country': self._country(row),
            # Address is filled on 133/333; BusinessAddress on none. Empty is
            # what the old system recorded, so empty is what is written.
            'office_address': (row.get('Address') or row.get('BusinessAddress') or '').strip(),
            'is_a_foreign_supplier': bool(row.get('IsForeign')),
            'bank_name': self._text(row.get('BankName'), 200) or '',
            'branch_name': self._text(row.get('BranchName'), 200) or '',
            'account_name': self._text(row.get('ACName'), 150) or '',
            'account_no': self._text(row.get('ACNo'), 100) or '',
            'bank_routing_no': self._text(row.get('RoutingNo'), 50) or '',
            'tin_no': self._text(row.get('TIN'), 100),
            'bin_no': self._text(row.get('BIN'), 100),
            'is_active': bool(row.get('IsActive', True)),
        }

    @staticmethod
    def _text(value, limit):
        text = (str(value).strip() if value is not None else '')
        return text[:limit] or None

    def _representative(self, row):
        raw = (row.get('ContactName') or '').strip()
        if not raw:
            return None
        if len(raw) > 50:
            self.warn(row, 'representative truncated to 50 chars',
                      vendor_id=row['VendorId'], length=len(raw))
        return raw[:50]

    def _email(self, row):
        """Django's ``EmailField`` will not hold a malformed address, and one
        row carries ``dummyemail@gmail.comPayment type not required``."""
        raw = (row.get('Email') or '').strip()
        if not raw:
            return None
        try:
            validate_email(raw)
        except ValidationError:
            self.warn(row, 'invalid email dropped',
                      vendor_id=row['VendorId'], email=raw[:120])
            return None
        return raw[:254]

    def _country(self, row):
        country_id = row.get('CountryId')
        if country_id in (None, ''):
            return None
        country_id = int(country_id)
        if country_id == UNSET_COUNTRY_ID:
            self.warn(row, 'country left blank — source held the dropdown default',
                      vendor_id=row['VendorId'], country_id=country_id)
            return None
        name = self.countries.get(country_id)
        if not name:
            self.warn(row, 'unknown CountryId',
                      vendor_id=row['VendorId'], country_id=country_id)
            return None
        return name[:50]

    # ----------------------------------------------------------------- locate

    def _code_for(self, row):
        """The old GL account code — unique across all 333 vendors."""
        return (row.get('Code') or '').strip()[:50]

    def locate(self, row, payload):
        code = self._code_for(row)
        if not code:
            return None
        return self.model.objects.filter(
            company=self.company, vendor_code=code
        ).first()

    def create(self, row, payload):
        code = self._code_for(row)
        if not code:
            # Without a code Vendor.save() would generate TCL-VEN-nnn, which
            # would make the row unfindable on a re-run. Every source row has
            # one, so this is a guard rather than an expected path.
            raise SkipRow('vendor has no code', vendor_id=row['VendorId'])
        return self.model.objects.create(vendor_code=code, **payload)

    # ------------------------------------------------------- related-row sync

    def extra_for(self, row, obj, payload):
        """
        Also the per-row hook that keeps the vendor's *related* rows in step.

        The type assignment and the subsidiary entity are separate rows, not
        payload fields, so ``diff()`` cannot see them. ``extra_for`` is the one
        hook that fires on the create, unchanged and update paths alike, which
        is exactly the set of rows we want re-checked — the unchanged-hash fast
        path deliberately never reaches here.
        """
        if self.dry_run:
            return {'vendor_code': self._code_for(row)}

        account = self.resolve_account(row.get('HeadGLId'))
        if row.get('HeadGLId') and int(row['HeadGLId']) > 0 and account is None:
            self.warn(row, 'vendor GL account did not resolve',
                      vendor_id=row['VendorId'], head_gl_id=row['HeadGLId'])

        return {
            'vendor_uuid': str(obj.pk),
            'vendor_code': obj.vendor_code,
            'old_vendor_type_id': int(row.get('VendorTypeId') or 0) or None,
            'old_head_gl_id': int(row.get('HeadGLId') or 0) or None,
            # Wave 6 posts voucher lines onto this account.
            'account_uuid': str(account.pk) if account else None,
            'account_code': account.code if account else None,
            'vendor_type_assignment': self._sync_type_assignment(row, obj),
            'subsidiary_entity_uuid': self._ensure_subsidiary_entity(obj),
            'raw_country_id': int(row.get('CountryId') or 0) or None,
        }

    def _sync_type_assignment(self, row, obj):
        """Attach the migrated ``VendorType``. ``values`` stays empty — the old
        types carry no attributes, and Nexora validates values against the
        type's attribute schema, which is empty for all three."""
        from supplier_management.models import VendorType, VendorTypeAssignment

        old_type_id = row.get('VendorTypeId')
        type_pk = self.store.get('vendor_types', old_type_id) if old_type_id else None
        if not type_pk or is_pending(type_pk):
            self.warn(row, 'vendor type not migrated',
                      vendor_id=row['VendorId'], vendor_type_id=old_type_id)
            return None

        vendor_type = VendorType.objects.filter(pk=type_pk).first()
        if vendor_type is None:
            self.warn(row, 'vendor type missing from target', vendor_type_pk=type_pk)
            return None

        assignment, _ = VendorTypeAssignment.objects.update_or_create(
            vendor=obj, vendor_type=vendor_type,
            defaults={'company': self.company},
        )
        return vendor_type.code

    def _ensure_subsidiary_entity(self, obj):
        """
        Verify the post-save signal actually produced the subledger row.

        ``subsidiary_entity_post_save_handler`` logs and swallows its own
        exceptions, so a failure is invisible — that is precisely how the
        EMPLOYEE entities went missing and needed
        ``accounting/management/commands/backfill_employee_subsidiaries.py``.
        Cheaper to check 333 times than to discover it in wave 6.
        """
        from django.contrib.contenttypes.models import ContentType

        from accounting.subsidiary_ledger_management.models import (
            SubsidiaryEntity, SubsidiaryEntityType,
        )

        content_type = ContentType.objects.get_for_model(self.model)
        entity = SubsidiaryEntity.objects.filter(
            content_type=content_type, object_id=str(obj.pk),
        ).first()
        if entity is None:
            entity = SubsidiaryEntity.objects.create(
                company=self.company,
                entity_type=SubsidiaryEntityType.SUPPLIER,
                content_type=content_type,
                object_id=str(obj.pk),
                code=obj.vendor_code or '',
                display_name=obj.supplier_name,
                is_active=obj.is_active,
            )
        return str(entity.pk)
