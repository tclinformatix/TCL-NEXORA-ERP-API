"""
Wave 6 — dbo.Voucher / dbo.VoucherDetail → JournalEntry / JournalLine.

This is the general ledger. See ``09_WAVE6_JOURNAL.md`` for the reasoning behind
each rule; the short version:

* **Wave 6 owns the GL.** All 7,560 vouchers migrate, including the 3,525 KGeCom
  auto-generated from GRNs, cheques and issues. Wave 11 replays those documents
  for the *stock* ledger with journal posting suppressed, so nothing posts twice.
* **All active lines, virtual or not.** ``IsVirtual = 1`` marks the second
  entry pair KGeCom writes on every Material Receive Voucher. It was excluded
  until 2026-09-14, but KGeCom's own trial balance and ledger never filter on
  it, and a bulk correction KGeCom ran after 2 Aug 2026 flipped it
  inconsistently — 487 MRVs stopped balancing on non-virtual lines alone. With
  every active line, all 3,154 MRVs balance and the ledger mirrors KGeCom's
  books. Wave 11 still posts no journals, so nothing is counted twice.
* **Every entry balances.** An imbalance is plugged with one Suspense line;
  anything over 10,000 Tk is posted DRAFT so a human sees it.
* **Vendor lines carry the subsidiary tag**, per the architecture decision
  recorded in ``08_WAVE5_BANK_TREASURY.md``.

The upsert unit is the *entry*: lines are rebuilt wholesale whenever the
voucher's hash moves, because a line has no stable identity of its own worth
mapping and nothing outside the entry references a line.
"""
from datetime import datetime, time
from decimal import Decimal

from ...base.quantities import QUANTUM, ZERO as _ZERO, dec as _dec, money
from ...base.mapping_store import MappingStore, is_pending
from ...base.upsert_migrator import SkipRow, UpsertMigrator, as_aware
from .payroll_overlap.decisions import load_decisions, superseded_note

ACCOUNTS_MODULE = 'accounting_foundation'
PROJECT_MODULE = 'project_cost_center'
SUPPLIER_MODULE = 'supplier'

#: Old AccCode of the Suspense Account that absorbs an imbalance.
SUSPENSE_ACC_CODE = '2501001001002'

#: Pseudo-field ``diff`` reports when only the lines moved (see ``diff``).
LINES_CHANGED = '_lines_changed'

#: Above this, an imbalance is a real error rather than rounding, so the entry is
#: posted DRAFT to force a human look instead of entering the trial balance.
MATERIAL_IMBALANCE = Decimal('10000')

#: JournalLine stores 3 decimal places (``ModelSettings.DECIMAL_PLACES``).
#: Amounts are quantised to exactly that BEFORE they are summed, so the
#: imbalance we compute is the one the database will actually hold.

#: Anything at or above one storable unit is plugged. It must be smaller than
#: QUANTUM or sub-unit residue survives into the ledger: KGeCom stores
#: amounts as `float`, and goods-issue vouchers with fractional quantities land
#: a 0.001 drift that an earlier 0.005 tolerance silently let through, leaving 4
#: entries that did not literally balance.
ROUNDING_TOLERANCE = Decimal('0.0005')



class VoucherUpsertMigrator(UpsertMigrator):
    module = 'journal'
    entity = 'journal_entries'
    update_exclude = ('created_at', 'company', 'external_id')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreateDate', 'CreatedBy')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from accounting.models import JournalEntry
        self.model = JournalEntry
        self.resolver = resolver
        self._company = None
        self._accounts = None
        self._centres = None
        self._head_to_entity = None
        self._suspense = None
        self._currency = None
        self._periods = None
        self._integrated_from = None
        #: {VoucherId: KGeCom creation timestamp}, filled by fetch_source and
        #: written in post_migrate — see UpsertMigrator.backdate.
        self._created_dates = {}
        #: VoucherIds that still have a postable line in KGeCom — anything mapped
        #: and not in here was deleted at the source, or is superseded by Nexora's
        #: own payroll (see archive_source_deleted).
        self._postable_ids = set()
        #: The approved payroll-overlap decisions (payroll_overlap/decisions.py),
        #: loaded by fetch_source.
        self.decisions = None
        #: ReconciledLine pks wave 12 migrated (see _refuse_if_reconciled_in_nexora).
        self._migrated_ticks = None
        #: running tallies for the wave report
        self.plugged = []
        self.drafted = []

    # ------------------------------------------------------------------ setup

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    @property
    def accounts(self):
        if self._accounts is None:
            self._accounts = MappingStore(ACCOUNTS_MODULE)
            self._accounts.load('accounts', 'journals')
        return self._accounts

    @property
    def cost_centers(self):
        if self._centres is None:
            self._centres = MappingStore(PROJECT_MODULE)
            self._centres.load('cost_centers')
        return self._centres

    @property
    def head_to_subsidiary(self):
        """
        Old ``HeadGL.Id`` -> the vendor's ``SubsidiaryEntity``.

        The same join wave 5 uses: wave 4 recorded each vendor's
        ``old_head_gl_id`` alongside the ``subsidiary_entity_uuid`` its post-save
        signal produced.
        """
        if self._head_to_entity is None:
            from accounting.subsidiary_ledger_management.models import SubsidiaryEntity

            vendors = MappingStore(SUPPLIER_MODULE)
            vendors.load('vendors')
            by_head = {}
            for extra in vendors.as_extra_dict('vendors').values():
                head_id = extra.get('old_head_gl_id')
                entity_id = extra.get('subsidiary_entity_uuid')
                if head_id and entity_id:
                    by_head[int(head_id)] = entity_id
            entities = {
                str(e.pk): e
                for e in SubsidiaryEntity.objects.filter(pk__in=set(by_head.values()))
            }
            self._head_to_entity = {
                head: entities[eid] for head, eid in by_head.items() if eid in entities
            }
        return self._head_to_entity

    @property
    def suspense_account(self):
        if self._suspense is None:
            from accounting.models import Account
            self._suspense = Account.objects.filter(
                company=self.company,
                description__contains=f"KGeCom {SUSPENSE_ACC_CODE}",
            ).first()
        return self._suspense

    @property
    def currency(self):
        if self._currency is None:
            from accounting.models import Currency
            self._currency = (
                Currency.objects.filter(company=self.company, code='BDT').first()
                or Currency.objects.filter(company=self.company).first()
            )
        return self._currency

    @property
    def periods(self):
        """Loaded once — 7,560 entries must not run 7,560 period queries."""
        if self._periods is None:
            from accounting.models import FiscalPeriod
            self._periods = sorted(
                FiscalPeriod.objects.filter(fiscal_year__company=self.company),
                key=lambda p: p.start_date,
            )
        return self._periods

    def period_for(self, date):
        for period in self.periods:
            if period.start_date <= date <= period.end_date:
                return period
        return None

    @property
    def integrated_from(self):
        """Old VoucherId -> the document type KGeCom generated the voucher from."""
        if self._integrated_from is None:
            self.cursor.execute(
                "SELECT VoucherId, IntegratedFrom FROM dbo.VoucherMap "
                "WHERE CompanyId = ? AND IntegratedFrom IS NOT NULL",
                (self.config.COMPANY_ID_OLD,),
            )
            self._integrated_from = {
                int(vid): (src or '').strip() for vid, src in self.cursor.fetchall()
            }
        return self._integrated_from

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        """
        Headers with their lines attached.

        Lines are pulled in **one** query and grouped in memory — 27k rows is
        nothing, while a per-voucher query would be 7,560 round trips. The line
        list rides on the row dict so ``hash_row`` covers it: a changed amount on
        any line has to make the whole voucher look changed.
        """
        self.cursor.execute(
            "SELECT VoucherId, VoucherNo, VoucherTypeId, VoucherDate, Narration, "
            "IsActive, IsSubmit, IsApproved, IsIntegrated, TotalAmount, VoucherStatus, "
            "CreatedBy, CreateDate, ModifiedBy, ModifiedDate "
            "FROM dbo.Voucher WHERE CompanyId = ? ORDER BY VoucherId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        vouchers = [dict(zip(columns, row)) for row in self.cursor.fetchall()]

        # Active, non-zero lines — virtual or not. Every exclusion here is a
        # recorded decision, not a convenience — see the plan file. IsVirtual is
        # deliberately NOT filtered: KGeCom's own trial balance and ledger ignore
        # it, and its Aug-2026 bulk correction flipped it inconsistently on MRVs
        # (09_WAVE6_JOURNAL.md, "Amendment 2026-09-14").
        self.cursor.execute(
            "SELECT d.VoucherDetailId, d.VoucherId, d.Accounting_CostCenterFk, "
            "d.AccountHeadId, d.DebitAmount, d.CreditAmount, d.Particular "
            "FROM dbo.VoucherDetail d "
            "JOIN dbo.Voucher v ON v.VoucherId = d.VoucherId AND v.CompanyId = ? "
            "WHERE d.IsActive = 1 "
            "  AND (ISNULL(d.DebitAmount,0) <> 0 OR ISNULL(d.CreditAmount,0) <> 0) "
            "ORDER BY d.VoucherId, d.VoucherDetailId",
            (self.config.COMPANY_ID_OLD,),
        )
        line_columns = [c[0] for c in self.cursor.description]
        by_voucher = {}
        for raw in self.cursor.fetchall():
            line = dict(zip(line_columns, raw))
            by_voucher.setdefault(int(line['VoucherId']), []).append(line)

        # Payroll Nexora already recorded comes out of the source here, before
        # hashing, so an edited voucher looks changed and is rebuilt through
        # LINES_CHANGED, and a superseded one is skipped and archived. Wave 12's
        # line bridge applies the same decisions, so line positions agree.
        self.decisions = load_decisions(live=not self.dry_run, log=self.log)

        for voucher in vouchers:
            old_id = int(voucher['VoucherId'])
            voucher['_lines'] = self.decisions.apply(old_id, by_voucher.get(old_id, []))
            superseded = self.decisions.superseded(old_id)
            if superseded:
                voucher['_superseded'] = superseded_note(superseded)
            self._created_dates[old_id] = self._creation_stamp(voucher)
            if voucher['_lines']:
                self._postable_ids.add(str(old_id))
        return vouchers

    @staticmethod
    def _creation_stamp(row):
        """
        When the voucher was raised in KGeCom, as an aware datetime.

        ``CreateDate`` is null on some rows; the voucher date at midnight is the
        closest honest answer there, and is still vastly better than the day the
        migration happened to run.
        """
        stamp = row.get('CreateDate')
        if stamp is None:
            stamp = row.get('VoucherDate')
        if stamp is None:
            return None
        if not isinstance(stamp, datetime):
            stamp = datetime.combine(stamp, time.min)
        return as_aware(stamp)

    def source_pk(self, row):
        return int(row['VoucherId'])

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        from accounting.models import Journal

        old_id = int(row['VoucherId'])
        lines = row.get('_lines') or []
        if row.get('_superseded'):
            raise SkipRow(
                'superseded by Nexora payroll — the same accrual, payment, advance '
                'or loan is already a Nexora voucher (22_PAYROLL_OVERLAP_2026_12.md)',
                voucher_id=old_id, voucher_no=row.get('VoucherNo'),
                nexora=row['_superseded'],
            )
        if not lines:
            raise SkipRow(
                'voucher has no postable lines after removing '
                'deactivated and zero-amount rows',
                voucher_id=old_id, voucher_no=row.get('VoucherNo'),
            )

        date = row.get('VoucherDate')
        if date is None:
            raise SkipRow('voucher has no date', voucher_id=old_id)
        date = date.date() if hasattr(date, 'date') else date

        period = self.period_for(date)
        if period is None:
            raise SkipRow('no fiscal period covers the voucher date',
                          voucher_id=old_id, date=str(date))

        journal_pk = self.accounts.get('journals', int(row.get('VoucherTypeId') or 0))
        journal = None
        if journal_pk and not is_pending(journal_pk):
            journal = Journal.objects.filter(pk=journal_pk).first()
        if journal is None:
            raise SkipRow('voucher type did not resolve to a migrated journal',
                          voucher_id=old_id, voucher_type_id=row.get('VoucherTypeId'))

        if self.currency is None:
            raise SkipRow('no currency configured', voucher_id=old_id)

        # Resolved here so build_payload owns all the validation and
        # create/apply_update only write.
        resolved, imbalance = self.resolve_lines(row, lines)

        submitted = bool(row.get('IsSubmit'))
        material = abs(imbalance) > MATERIAL_IMBALANCE
        status = 'POSTED' if (submitted and not material) else 'DRAFT'

        # Tallied here rather than in balancing_line() so a DRY RUN reports the
        # plugs too — create() never runs in a dry run, and the imbalance count
        # is the single most important thing a pre-flight should surface.
        if abs(imbalance) > ROUNDING_TOLERANCE:
            record = (row.get('VoucherNo'), str(imbalance))
            (self.drafted if material else self.plugged).append(record)
            self.warn(
                row,
                'material imbalance plugged to Suspense and posted DRAFT' if material
                else 'imbalance plugged to Suspense',
                voucher_id=old_id, voucher_no=row.get('VoucherNo'),
                imbalance=str(imbalance),
            )

        source = self.integrated_from.get(old_id, '')
        return {
            'company': self.company,
            'journal': journal,
            'date': date,
            'period': period,
            'doc_no': (row.get('VoucherNo') or '')[:30] or None,
            'status': status,
            'reference': f"KGeCom voucher {old_id}"[:255],
            'narration': (row.get('Narration') or '').strip() or None,
            'currency': self.currency,
            'external_id': self.external_id(old_id),
            'external_object_display': (
                f"KGeCom {row.get('VoucherNo') or old_id}"
                + (f" (from {source})" if source else '')
            ),
            'is_system_generated': bool(source),
            'system_source': (source[:30] if source else None),
            '_lines': resolved,
            '_imbalance': imbalance,
        }

    @staticmethod
    def external_id(old_id):
        """``JournalEntry.external_id`` is unique — an ideal provenance key."""
        return f"kgecom:voucher:{old_id}"

    # ------------------------------------------------------------------ lines

    def resolve_lines(self, row, lines):
        """
        ``(resolved_lines, imbalance)``.

        Every line must resolve an account and a cost centre — both NOT NULL on
        ``JournalLine``. A line that cannot resolve is fatal to the whole voucher
        rather than being dropped, because a missing line unbalances the entry
        and quietly corrupts the account it was meant to hit.
        """
        from accounting.models import Account
        from cost_center.models import CostCenter

        old_id = int(row['VoucherId'])
        resolved = []
        debit_total = credit_total = _ZERO

        # Fallback for the 4 lines carrying no cost centre: the most common one
        # on the same voucher.
        centre_counts = {}
        for line in lines:
            key = line.get('Accounting_CostCenterFk')
            if key:
                centre_counts[int(key)] = centre_counts.get(int(key), 0) + 1
        fallback_centre_id = (
            max(centre_counts, key=centre_counts.get) if centre_counts else None
        )

        for line in lines:
            head_id = line.get('AccountHeadId')
            account_pk = self.accounts.get('accounts', int(head_id)) if head_id else None
            if not account_pk or is_pending(account_pk):
                raise SkipRow('line account not migrated',
                              voucher_id=old_id, head_id=head_id)
            account = Account.objects.filter(pk=account_pk).first()
            if account is None:
                raise SkipRow('line account missing from target',
                              voucher_id=old_id, account_pk=account_pk)

            centre_id = line.get('Accounting_CostCenterFk') or fallback_centre_id
            if not centre_id:
                raise SkipRow('line has no cost centre and none to inherit',
                              voucher_id=old_id)
            if not line.get('Accounting_CostCenterFk'):
                self.warn(row, 'line inherited its cost centre from the voucher',
                          voucher_id=old_id, detail_id=line.get('VoucherDetailId'))
            centre_pk = self.cost_centers.get('cost_centers', int(centre_id))
            if not centre_pk or is_pending(centre_pk):
                raise SkipRow('line cost centre not migrated',
                              voucher_id=old_id, cost_center_id=centre_id)
            cost_center = CostCenter.objects.filter(pk=centre_pk).first()
            if cost_center is None:
                raise SkipRow('line cost centre missing from target',
                              voucher_id=old_id, centre_pk=centre_pk)

            debit = _dec(line.get('DebitAmount'))
            credit = _dec(line.get('CreditAmount'))
            if debit > _ZERO and credit > _ZERO:
                # JournalLine.clean() forbids both sides; net to the larger one.
                self.warn(row, 'line had both debit and credit — netted',
                          voucher_id=old_id, detail_id=line.get('VoucherDetailId'),
                          debit=str(debit), credit=str(credit))
                if debit >= credit:
                    debit, credit = debit - credit, _ZERO
                else:
                    debit, credit = _ZERO, credit - debit

            debit_total += debit
            credit_total += credit
            entity = self.head_to_subsidiary.get(int(head_id)) if head_id else None
            resolved.append({
                'account': account,
                'cost_center': cost_center,
                'subsidiary_entity': entity,
                'debit': debit,
                'credit': credit,
                'description': (line.get('Particular') or '').strip() or None,
            })

        return resolved, (debit_total - credit_total)

    def balancing_line(self, voucher_id, voucher_no, resolved, imbalance, row=None):
        """
        One Suspense line so the entry is valid double-entry.

        KGeCom's float amount columns and its genuinely one-sided vouchers both
        land here; the two are told apart by size, and recorded either way.
        """
        if abs(imbalance) <= ROUNDING_TOLERANCE:
            return None
        if self.suspense_account is None:
            raise SkipRow('voucher does not balance and no Suspense Account exists',
                          voucher_id=voucher_id, imbalance=str(imbalance))

        # The warning and the tally are raised in build_payload, which runs on
        # dry runs too; this method only builds the row.

        # A debit-heavy entry needs a credit to close it, and vice versa.
        return {
            'account': self.suspense_account,
            'cost_center': resolved[0]['cost_center'],
            'subsidiary_entity': None,
            'debit': _ZERO if imbalance > _ZERO else -imbalance,
            'credit': imbalance if imbalance > _ZERO else _ZERO,
            'description': (
                f"Migration balancing entry for KGeCom voucher "
                f"{voucher_no or voucher_id} (source out of balance by {imbalance})"
            ),
        }

    def write_lines(self, entry, payload, *, voucher_id, voucher_no, row=None):
        from accounting.models import JournalLine

        resolved = list(payload['_lines'])
        plug = self.balancing_line(
            voucher_id, voucher_no, resolved, payload['_imbalance'], row=row,
        )
        if plug is not None:
            resolved.append(plug)

        JournalLine.objects.bulk_create([
            JournalLine(
                entry=entry,
                line_no=index,
                account=line['account'],
                cost_center=line['cost_center'],
                subsidiary_entity=line['subsidiary_entity'],
                # The model keeps a history snapshot so a later rename or
                # deactivation of the entity never rewrites the past.
                subsidiary_entity_type=(
                    line['subsidiary_entity'].entity_type
                    if line['subsidiary_entity'] else ''
                ),
                subsidiary_code=(
                    line['subsidiary_entity'].code
                    if line['subsidiary_entity'] else ''
                ),
                subsidiary_name=(
                    line['subsidiary_entity'].display_name
                    if line['subsidiary_entity'] else ''
                ),
                debit=line['debit'],
                credit=line['credit'],
                description=line['description'],
            )
            for index, line in enumerate(resolved, start=1)
        ], batch_size=500)
        return len(resolved)

    # ------------------------------------------------------- create / update

    @staticmethod
    def _model_payload(payload):
        """Strip the private keys the model does not have."""
        return {k: v for k, v in payload.items() if not k.startswith('_')}

    def locate(self, row, payload):
        return self.model.objects.filter(
            external_id=self.external_id(int(row['VoucherId']))
        ).first()

    def create(self, row, payload):
        entry = self.model.objects.create(**self._model_payload(payload))
        self.write_lines(
            entry, payload,
            voucher_id=int(row['VoucherId']), voucher_no=row.get('VoucherNo'), row=row,
        )
        return entry

    def diff(self, obj, payload):
        """
        Header fields that moved, plus a sentinel when only the *lines* did.

        The hash covers ``_lines``, so a line-only edit re-opens the voucher —
        but every header field then compares equal, and without the sentinel
        ``_migrate_one`` recorded it unchanged *with the new hash*, so the lines
        were never rebuilt and no later run looked again. That left 10 entries
        disagreeing with KGeCom (CON-2607-0077: 10,000,000 against 19,000,000).
        Waves 8, 10 and 11 had already been fixed for the same bug.
        """
        changed = super().diff(obj, self._model_payload(payload))
        if self._lines_moved(obj, payload):
            self._refuse_if_reconciled_in_nexora(obj)
            changed.append(LINES_CHANGED)
        return changed

    def _refuse_if_reconciled_in_nexora(self, obj):
        """
        Refuse to rebuild the lines of an entry someone reconciled in Nexora.

        ``apply_update`` deletes and rewrites every line, and a bank tick
        (``ReconciledLine.journal_line``) is deleted with its line — CASCADE —
        while a statement match is silently unlinked (SET_NULL). Ticks wave 12
        migrated from KGeCom are recreated by wave 12 later in the same run; a
        tick or match made by a person in Nexora is not, and would vanish
        without a trace. So such an entry is skipped as an error, in a dry run
        too, for a human to look at.
        """
        from accounting.bank_reconciliation.models import ReconciledLine

        if self._migrated_ticks is None:
            store = MappingStore('bank_reconciliation')
            store.load('reconciled_lines')
            self._migrated_ticks = {str(v) for v in store.as_dict('reconciled_lines').values() if v}
        ticks = {str(pk) for pk in ReconciledLine.objects.filter(
            journal_line__entry=obj).values_list('pk', flat=True)}
        own = ticks - self._migrated_ticks
        matched = obj.lines.filter(recon_matches__isnull=False).exists() or \
            obj.lines.filter(recon_statement_lines__isnull=False).exists()
        if own or matched:
            raise SkipRow(
                'KGeCom changed the lines of an entry that was reconciled in Nexora; '
                'rebuilding would delete that reconciliation — left as it is for review',
                doc_no=obj.doc_no, nexora_ticks=len(own), statement_matches=matched,
            )

    def _expected_lines(self, payload):
        """The rows ``write_lines`` would store, plug included."""
        resolved = list(payload['_lines'])
        plug = self.balancing_line(None, None, resolved, payload['_imbalance'])
        if plug is not None:
            resolved.append(plug)
        return resolved

    @staticmethod
    def _signature(account_id, cost_center_id, entity_id, debit, credit):
        return (str(account_id), str(cost_center_id), str(entity_id or ''),
                money(debit or _ZERO), money(credit or _ZERO))

    def _lines_moved(self, obj, payload):
        """True when the stored lines are not exactly the ones the source implies."""
        stored = sorted(
            self._signature(*row) for row in obj.lines.values_list(
                'account_id', 'cost_center_id', 'subsidiary_entity_id', 'debit', 'credit')
        )
        expected = sorted(
            self._signature(
                line['account'].pk, line['cost_center'].pk,
                line['subsidiary_entity'].pk if line['subsidiary_entity'] else None,
                line['debit'], line['credit'])
            for line in self._expected_lines(payload)
        )
        return stored != expected

    def apply_update(self, obj, payload, changed):
        fields = [f for f in changed if not f.startswith('_')]
        obj = super().apply_update(obj, self._model_payload(payload), fields)
        # Lines have no identity worth mapping and nothing references them, so
        # rebuilding the set from source is both cheapest and most correct.
        obj.lines.all().delete()
        self.write_lines(
            obj, payload,
            voucher_id=(obj.external_id or '').rsplit(':', 1)[-1],
            voucher_no=obj.doc_no,
        )
        return obj

    def extra_for(self, row, obj, payload):
        return {
            'entry_id': str(obj.pk),
            'doc_no': obj.doc_no,
            'status': obj.status,
            'line_count': obj.lines.count(),
            'imbalance': str(payload.get('_imbalance', _ZERO)),
            'integrated_from': self.integrated_from.get(int(row['VoucherId']), ''),
        }

    def archive_source_deleted(self):
        """
        ARCHIVE every migrated entry whose KGeCom voucher no longer has a postable line.

        KGeCom deletes a voucher by deactivating it and its lines. A skip only stops
        it being *created*, so a voucher migrated before it was deleted stayed
        POSTED and kept counting in every balance — 10 of them after the
        2026-10-01 merge, 1,722,016.71 on each side. ARCHIVED is outside
        ``BALANCE_STATUSES``, so the entry leaves the ledger the way it left
        KGeCom while the record and its history stay. (Nexora's own UI reverses a
        posted voucher instead; KGeCom did not reverse these, it removed them.)

        If KGeCom ever re-activates one, its hash moves, the payload says POSTED
        and the ordinary update restores it. Skipped on a ``--limit`` run, which
        does not see every voucher.
        """
        if self.limit or not self._postable_ids:
            return 0
        from accounting.models import JournalEntry

        withdrawn = [
            (old_pk, new_pk) for old_pk, new_pk in self.store.as_dict(self.entity).items()
            if new_pk and not is_pending(new_pk) and str(old_pk) not in self._postable_ids
        ]
        archived = superseded = 0
        for old_pk, new_pk in withdrawn:
            entry = JournalEntry.objects.filter(pk=new_pk).first()
            if entry is None or entry.status == 'ARCHIVED':
                continue
            decision = self.decisions.superseded(old_pk) if self.decisions else None
            if decision:
                reason = 'superseded by Nexora payroll after it was migrated — archived'
                note = (f"KGeCom voucher {old_pk} records what Nexora payroll already "
                        f"recorded as {superseded_note(decision)}.")
            else:
                reason = 'voucher deleted in KGeCom after it was migrated — archived'
                note = f"KGeCom voucher {old_pk} was deleted at the source."
            self.warn({'VoucherId': old_pk}, reason,
                      voucher_id=old_pk, doc_no=entry.doc_no, previous_status=entry.status)
            superseded += bool(decision)
            if self.dry_run:
                archived += 1
                continue
            entry.status = 'ARCHIVED'
            entry.narration = f"{entry.narration or ''}\n[Archived by migration] {note}".strip()
            entry.save(update_fields=['status', 'narration'])
            archived += 1
        if archived:
            self.log(f"[{self.module}.{self.entity}] archived {archived} entr(y/ies): "
                     f"{superseded} superseded by Nexora payroll, "
                     f"{archived - superseded} deleted in KGeCom")
        self.stats['superseded_archived'] = superseded
        return archived

    def post_migrate(self):
        # created_at is auto_now_add, so it holds the migration date until this
        # runs. The voucher list shows it as 'Created Date', which is only
        # meaningful once it is KGeCom's.
        self.backdate(self._created_dates)
        self.stats['source_deleted_archived'] = self.archive_source_deleted()

        if self.plugged:
            self.log(
                f"[{self.module}.{self.entity}]   {len(self.plugged)} entries plugged to Suspense"
            )
        if self.drafted:
            self.log(
                f"[{self.module}.{self.entity}]   {len(self.drafted)} MATERIAL imbalances "
                f"posted DRAFT for review:"
            )
            for doc_no, amount in self.drafted[:15]:
                self.log(f"[{self.module}.{self.entity}]       {doc_no}: {amount}")
            if len(self.drafted) > 15:
                self.log(
                    f"[{self.module}.{self.entity}]       ... and {len(self.drafted) - 15} more"
                )
        self.stats['plugged_to_suspense'] = len(self.plugged)
        self.stats['material_imbalances_drafted'] = len(self.drafted)
