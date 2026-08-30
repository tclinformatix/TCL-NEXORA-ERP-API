"""
Wave 4c — dbo.POTremsAndCondition → procurement.TermsandConditions.

13 rows for CompanyId = 2 (12 active). Each is a ``Key``/``Value`` pair where
``Key`` is a short title and ``Value`` is the clause text, mostly HTML from the
old rich-text editor and carried across verbatim.

**10 of the 13 keys are literally vendor names** — 'GPH Ispat Ltd',
'Crown Cement PLC', 'KSRM STEEL PLANT LIMITED' … — because the old system had
nowhere to attach terms to a supplier. Nexora has
``TermsandConditions.for_supplier`` for exactly that, so a key that matches a
migrated vendor name exactly (case- and whitespace-insensitively) is linked to
it. Anything that does not match stays global, and both outcomes are reported.

``created_by`` is a required FK, so every row goes through ``EmployeeResolver``;
'BS0003' among the authors is a non-TCL code that wave 0 should have back-filled.
"""
import re

from ..base.upsert_migrator import SkipRow, UpsertMigrator, as_aware


class TermsUpsertMigrator(UpsertMigrator):
    module = 'supplier'
    entity = 'po_terms'
    update_exclude = ('created_at', 'created_by', 'company')
    hash_exclude = ('ModifiedDate', 'ModifiedBy')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from procurement.terms_and_conditions.models import TermsandConditions
        self.model = TermsandConditions
        self.resolver = resolver
        self._company = None
        self._vendors_by_name = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    @property
    def vendors_by_name(self):
        """Two indexes of vendor name → Vendor, for the ``for_supplier`` link.

        ``exact`` keys on case and whitespace only. ``loose`` additionally
        strips punctuation, which is what lets ``GPH Ispat Ltd`` reach
        ``GPH Ispat Ltd.`` and ``Maisha Construction (Pvt.) Ltd.`` reach
        ``Maisha Construction (PVT) Ltd``.

        Punctuation is the *only* thing loosened. Dropping a trailing company
        suffix would also catch ``Global Brand`` → ``Global brand PLC`` and
        ``AKS`` → ``AKS (Abul Khair Steel Melting Limited)``, but that is the
        fuzzy matching that was deliberately declined: those two stay global.

        A key that is not unique is dropped from its index rather than guessed
        at — the source has 8 duplicated vendor names, and stripping
        punctuation can merge two names that were distinct. Attaching one
        supplier's terms to another is worse than leaving the T&C global.
        """
        if self._vendors_by_name is None:
            from supplier_management.models import Vendor
            vendors = list(Vendor.objects.filter(company=self.company))
            self._vendors_by_name = {
                'exact': self._index(vendors, self._normalise),
                'loose': self._index(vendors, self._depunctuate),
            }
        return self._vendors_by_name

    @staticmethod
    def _index(vendors, key_fn):
        index: dict[str, object] = {}
        ambiguous: set[str] = set()
        for vendor in vendors:
            key = key_fn(vendor.supplier_name)
            if not key:
                continue
            if key in index:
                ambiguous.add(key)
            index[key] = vendor
        for key in ambiguous:
            index.pop(key, None)
        return index

    def match_vendor(self, raw):
        """``(vendor, how)`` — 'exact', 'punctuation' or None."""
        exact = self.vendors_by_name['exact'].get(self._normalise(raw))
        if exact is not None:
            return exact, 'exact'
        loose = self.vendors_by_name['loose'].get(self._depunctuate(raw))
        if loose is not None:
            return loose, 'punctuation'
        return None, None

    @staticmethod
    def _normalise(value):
        return ' '.join((value or '').split()).lower()

    @classmethod
    def _depunctuate(cls, value):
        """Case-folded, punctuation-free, whitespace-collapsed. Keeps letters
        and digits only, so ``Crown Cement Plc.`` and ``Crown Cement PLC``
        converge without either losing a word."""
        cleaned = re.sub(r'[^0-9a-z]+', ' ', cls._normalise(value))
        return ' '.join(cleaned.split())

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['po_terms']
        self.cursor.execute(
            f"SELECT ID, [Key], Value, IsActive, "
            f"CreatedBy, CreatedDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY ID",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['ID'])

    # ---------------------------------------------------------------- payload

    def _title_for(self, row):
        return (row.get('Key') or '').strip()[:200]

    def build_payload(self, row):
        title = self._title_for(row)
        if not title:
            raise SkipRow('terms row has no key', terms_id=row['ID'])

        body = (row.get('Value') or '').strip()
        if not body:
            raise SkipRow('terms row has no text', terms_id=row['ID'], title=title)

        created_by = None
        updated_by = None
        if self.resolver is not None:
            # required=True: the FK is NOT NULL, so an unresolvable author falls
            # back to the migration system employee rather than dropping the row.
            created_by = self.resolver.resolve(row.get('CreatedBy'), required=True)
            # A null updated_by is more honest than a wrong attribution.
            updated_by = self.resolver.resolve(row.get('ModifiedBy'), fallback=False)

        return {
            'company': self.company,
            'title': title,
            'terms_and_conditions': body,
            'is_active': bool(row.get('IsActive', True)),
            'created_by': created_by,
            'updated_by': updated_by,
            # pyodbc returns naive datetimes; hand Django an aware one.
            'updated_at': as_aware(row.get('ModifiedDate')),
        }

    def locate(self, row, payload):
        """The 13 titles are distinct within company 2. There is no code field
        on this model to key off, and the mapping table is the primary key
        anyway — this only has to survive a lost mapping."""
        return self.model.objects.filter(
            company=self.company, title=self._title_for(row)
        ).first()

    def create(self, row, payload):
        if payload.get('created_by') is None:
            raise SkipRow('no author could be resolved and created_by is required',
                          terms_id=row['ID'], created_by=row.get('CreatedBy'))
        obj = self.model.objects.create(**payload)
        # created_at is auto_now_add, so it has to be corrected after the fact.
        # 13 rows, and the model orders by -created_at, so keeping the real
        # authoring date keeps the list in its original order.
        created = as_aware(row.get('CreatedDate'))
        if created:
            self.model.objects.filter(pk=obj.pk).update(created_at=created)
            obj.refresh_from_db(fields=['created_at'])
        return obj

    # ------------------------------------------------------- related-row sync

    def extra_for(self, row, obj, payload):
        """Runs on the create, unchanged and update paths — the same hook the
        vendor migrator uses to keep M2M rows in step, since ``diff()`` only
        sees scalar payload fields."""
        if self.dry_run:
            return {'title': self._title_for(row)}

        vendor, how = self.match_vendor(row.get('Key'))
        if vendor is None:
            self.warn(row, 'terms left global — key does not name a vendor',
                      terms_id=row['ID'], title=self._title_for(row))
            obj.for_supplier.clear()
        else:
            obj.for_supplier.set([vendor])
            if how == 'punctuation':
                # Surfaced rather than silent: the key and the vendor name are
                # not character-identical, only punctuation-identical.
                self.warn(row, 'terms linked on a punctuation-insensitive match',
                          terms_id=row['ID'], title=self._title_for(row),
                          vendor=vendor.supplier_name)

        return {
            'terms_id': str(obj.pk),
            'title': obj.title,
            'for_vendor_uuid': str(vendor.pk) if vendor else None,
            'for_vendor_name': vendor.supplier_name if vendor else None,
            'matched_how': how,
        }
