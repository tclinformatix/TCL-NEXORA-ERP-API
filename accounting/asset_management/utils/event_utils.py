"""
Asset Event Services
====================
One service class per major asset lifecycle event.  Each service posts the
corresponding GL journal entry through the existing PostingEngine and then
creates/updates the relevant event model.

Services
--------
AssetAcquisitionService   – Initial purchase; Dr Asset / Cr Payable/Cash
AssetDisposalService      – Sale, write-off, scrap; full GL build-out
AssetRevaluationService   – IAS 16 upward/downward revaluation
AssetImpairmentService    – IAS 36 impairment loss
AssetTransferService      – Physical transfer (no mandatory GL)
AssetDepreciationRevisionService – IAS 8 prospective change-in-estimate
"""

from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError

from accounting.models import Account, JournalEntry, JournalLine, FiscalPeriod, Journal
from accounting.journal.posting_engine import PostingEngine


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

def _get_account(account_id, company) -> Account:
    try:
        return Account.objects.get(id=account_id, company=company)
    except Account.DoesNotExist:
        raise ValidationError(f"Account {account_id} not found for this company.")


def _gl_config_for(asset):
    """Return AssetCategoryGLConfig for the asset's category, or raise ValidationError."""
    from accounting.asset_management.models import AssetCategoryGLConfig
    try:
        return asset.category.gl_config
    except AssetCategoryGLConfig.DoesNotExist:
        raise ValidationError(
            f"No GL config found for category '{asset.category}'. "
            "Set up GL accounts via /accounting/gl-config/ before posting events."
        )


def _primary_book(asset):
    """Return the primary AssetDepreciationBook for the asset, or None."""
    from accounting.asset_management.models import AssetDepreciationBook
    return (
        AssetDepreciationBook.objects
        .filter(asset=asset, is_primary=True, is_active=True)
        .select_related('asset__category')
        .first()
    )


def _build_and_post_entry(
    journal: Journal,
    company,
    date,
    period: FiscalPeriod,
    currency,
    narration: str,
    reference: str,
    lines_data: list,   # list of dicts: {account, description, debit, credit}
) -> JournalEntry:
    entry = JournalEntry.objects.create(
        company   = company,
        journal   = journal,
        date      = date,
        period    = period,
        currency  = currency,
        narration = narration,
        reference = reference,
        status    = 'SUBMITTED',
    )
    line_objs = [
        JournalLine(
            entry       = entry,
            line_no     = i + 1,
            account     = ld['account'],
            description = ld.get('description', ''),
            debit       = ld.get('debit', Decimal('0.00')),
            credit      = ld.get('credit', Decimal('0.00')),
        )
        for i, ld in enumerate(lines_data)
    ]
    JournalLine.objects.bulk_create(line_objs)
    PostingEngine().post_entry(entry, create=True)
    return entry


# ─────────────────────────────────────────────────────────────────────────────
# AssetAcquisitionService
# ─────────────────────────────────────────────────────────────────────────────

class AssetAcquisitionService:
    """
    Record the initial acquisition of an asset and optionally post a GL entry.

    Required payload keys
    ---------------------
    acquisition_date : str (YYYY-MM-DD)
    purchase_price   : Decimal-compatible

    Optional payload keys
    ---------------------
    freight_cost, installation_cost, other_cost
    credit_account_id   – If supplied, posts GL: Dr Asset / Cr <account>
    invoice_number, invoice_date, notes
    vendor_subsidiary_entity_id
    """

    def __init__(self, journal: Journal):
        self.journal = journal

    @transaction.atomic
    def record(self, asset, payload: dict, period: FiscalPeriod):
        from accounting.asset_management.models import AssetAcquisition

        if hasattr(asset, 'accounting_acquisition'):
            raise ValidationError(
                f"Asset {asset.asset_code} already has an acquisition record."
            )

        acq = AssetAcquisition.objects.create(
            asset             = asset,
            acquisition_date  = payload['acquisition_date'],
            purchase_price    = Decimal(str(payload['purchase_price'])),
            freight_cost      = Decimal(str(payload.get('freight_cost', '0'))),
            installation_cost = Decimal(str(payload.get('installation_cost', '0'))),
            other_cost        = Decimal(str(payload.get('other_cost', '0'))),
            invoice_number    = payload.get('invoice_number', ''),
            invoice_date      = payload.get('invoice_date'),
            notes             = payload.get('notes', ''),
        )

        # Optional vendor link
        vendor_id = payload.get('vendor_subsidiary_entity_id')
        if vendor_id:
            from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
            try:
                acq.vendor_subsidiary_entity = SubsidiaryEntity.objects.get(
                    id=vendor_id, company=asset.company
                )
                acq.vendor_name = acq.vendor_subsidiary_entity.display_name
                acq.save(update_fields=['vendor_subsidiary_entity', 'vendor_name'])
            except SubsidiaryEntity.DoesNotExist:
                pass

        credit_account_id = payload.get('credit_account_id')
        if credit_account_id:
            gl_config      = _gl_config_for(asset)
            asset_account  = gl_config.asset_account
            credit_account = _get_account(credit_account_id, asset.company)
            currency_obj   = getattr(getattr(asset.company, 'accounting_config', None), 'currency', None)

            entry = _build_and_post_entry(
                journal   = self.journal,
                company   = asset.company,
                date      = acq.acquisition_date,
                period    = period,
                currency  = currency_obj,
                narration = f"Asset Acquisition: {asset.asset_code} – {asset.name}",
                reference = f"ACQ/{asset.asset_code}",
                lines_data=[
                    {
                        'account':     asset_account,
                        'description': f"Acquisition: {asset.name}",
                        'debit':       acq.total_cost,
                    },
                    {
                        'account':     credit_account,
                        'description': f"Payable/Payment for: {asset.name}",
                        'credit':      acq.total_cost,
                    },
                ],
            )
            acq.journal_entry = entry
            acq.save(update_fields=['journal_entry'])

        # Sync purchase_date if not already set
        if not asset.purchase_date:
            asset.purchase_date = acq.acquisition_date
            asset.save(update_fields=['purchase_date'])

        return acq


# ─────────────────────────────────────────────────────────────────────────────
# AssetDisposalService
# ─────────────────────────────────────────────────────────────────────────────

class AssetDisposalService:
    """
    Record asset disposal and post the full disposal GL entry.

    Required payload keys
    ---------------------
    disposal_date  : str (YYYY-MM-DD)
    disposal_type  : 'SALE' | 'WRITE_OFF' | 'SCRAP' | 'DONATE' | 'EXCHANGE'

    Optional payload keys
    ---------------------
    proceeds             : Decimal (default 0)
    proceeds_account_id  : FK to Account (required if proceeds > 0)
    notes
    buyer_subsidiary_entity_id
    """

    def __init__(self, journal: Journal):
        self.journal = journal

    @transaction.atomic
    def record(self, asset, payload: dict, period: FiscalPeriod):
        from accounting.asset_management.models import AssetDisposal

        if hasattr(asset, 'accounting_disposal'):
            raise ValidationError(f"Asset {asset.asset_code} is already disposed.")

        primary_book = _primary_book(asset)
        if not primary_book:
            raise ValidationError(
                f"No primary accounting book found for asset {asset.asset_code}."
            )

        proceeds  = Decimal(str(payload.get('proceeds', '0')))
        book_val  = primary_book.current_book_value
        accum_dep = primary_book.accumulated_depreciation
        currency  = primary_book.currency

        disposal = AssetDisposal.objects.create(
            asset                               = asset,
            disposal_date                       = payload['disposal_date'],
            disposal_type                       = payload['disposal_type'],
            gross_cost_at_disposal              = primary_book.cost_basis,
            accumulated_depreciation_at_disposal= accum_dep,
            book_value_at_disposal              = book_val,
            proceeds                            = proceeds,
            notes                               = payload.get('notes', ''),
        )

        # ── Build GL lines ────────────────────────────────────────────────────
        accum_dep_acct = primary_book.effective_accum_dep_account()
        asset_acct     = primary_book.effective_asset_account()
        gain_acct      = primary_book.effective_gain_account()
        loss_acct      = primary_book.effective_loss_account()

        lines_data = []
        if accum_dep_acct:
            lines_data.append({
                'account':     accum_dep_acct,
                'description': f"Clear accum. dep: {asset.name}",
                'debit':       accum_dep,
            })
        if asset_acct:
            lines_data.append({
                'account':     asset_acct,
                'description': f"Asset disposed: {asset.name}",
                'credit':      primary_book.cost_basis,
            })

        if proceeds > Decimal('0.00'):
            proceeds_acct = _get_account(payload['proceeds_account_id'], asset.company)
            lines_data.append({
                'account':     proceeds_acct,
                'description': f"Proceeds from disposal: {asset.name}",
                'debit':       proceeds,
            })

        gain_loss = disposal.gain_loss
        if gain_loss > Decimal('0.00') and gain_acct:
            lines_data.append({
                'account':     gain_acct,
                'description': f"Gain on disposal: {asset.name}",
                'credit':      gain_loss,
            })
        elif gain_loss < Decimal('0.00') and loss_acct:
            lines_data.append({
                'account':     loss_acct,
                'description': f"Loss on disposal: {asset.name}",
                'debit':       abs(gain_loss),
            })

        if lines_data:
            entry = _build_and_post_entry(
                journal   = self.journal,
                company   = asset.company,
                date      = disposal.disposal_date,
                period    = period,
                currency  = currency,
                narration = f"Asset Disposal [{disposal.disposal_type}]: {asset.asset_code} – {asset.name}",
                reference = f"DIS/{asset.asset_code}",
                lines_data= lines_data,
            )
            disposal.journal_entry = entry
            disposal.save(update_fields=['journal_entry'])

        # ── Optional buyer link ───────────────────────────────────────────────
        buyer_id = payload.get('buyer_subsidiary_entity_id')
        if buyer_id:
            from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
            try:
                buyer = SubsidiaryEntity.objects.get(id=buyer_id, company=asset.company)
                disposal.buyer_subsidiary_entity = buyer
                disposal.buyer_name = buyer.display_name
                disposal.save(update_fields=['buyer_subsidiary_entity', 'buyer_name'])
            except SubsidiaryEntity.DoesNotExist:
                pass

        # ── Update asset & book state ─────────────────────────────────────────
        asset.status = 'DISPOSED'
        asset.save(update_fields=['status'])

        primary_book.is_closed = True
        primary_book.save(update_fields=['is_closed'])

        # Cancel remaining unposted schedule lines
        from accounting.asset_management.models import AssetDepreciationSchedule
        AssetDepreciationSchedule.objects.filter(
            book=primary_book, is_posted=False
        ).delete()

        return disposal


# ─────────────────────────────────────────────────────────────────────────────
# AssetRevaluationService
# ─────────────────────────────────────────────────────────────────────────────

class AssetRevaluationService:
    """
    IAS 16 revaluation: adjust gross cost and accumulated depreciation to fair value.

    Required payload keys
    ---------------------
    revaluation_date : str (YYYY-MM-DD)
    new_gross_value  : Decimal
    reason           : str
    """

    def __init__(self, journal: Journal):
        self.journal = journal

    @transaction.atomic
    def record(self, asset, book, payload: dict, period: FiscalPeriod):
        from accounting.asset_management.models import AssetRevaluation

        new_gross      = Decimal(str(payload['new_gross_value']))
        prev_gross     = book.cost_basis
        adj_gross      = new_gross - prev_gross

        # Proportional adjustment to accumulated depreciation
        if prev_gross > Decimal('0.00'):
            factor         = new_gross / prev_gross
            new_accum_dep  = (book.accumulated_depreciation * factor).quantize(Decimal('0.01'))
        else:
            new_accum_dep  = Decimal('0.00')

        adj_accum_dep  = new_accum_dep - book.accumulated_depreciation
        new_book_val   = new_gross - new_accum_dep
        reval_type     = 'UPWARD' if adj_gross >= Decimal('0.00') else 'DOWNWARD'

        revaluation = AssetRevaluation.objects.create(
            asset                           = asset,
            book                            = book,
            revaluation_date                = payload['revaluation_date'],
            revaluation_type                = reval_type,
            previous_gross_value            = prev_gross,
            new_gross_value                 = new_gross,
            adjustment_to_gross             = adj_gross,
            previous_accumulated_depreciation = book.accumulated_depreciation,
            new_accumulated_depreciation    = new_accum_dep,
            adjustment_to_accum_dep         = adj_accum_dep,
            new_book_value                  = new_book_val,
            reason                          = payload.get('reason', ''),
        )

        asset_acct        = book.effective_asset_account()
        accum_dep_acct    = book.effective_accum_dep_account()
        reval_surplus_acct = book.effective_revaluation_surplus_account()
        impairment_acct   = book.effective_impairment_account()
        lines_data = []

        if reval_type == 'UPWARD':
            # Dr Asset / Cr Revaluation Surplus
            if adj_gross > Decimal('0.00') and asset_acct:
                lines_data.append({
                    'account':     asset_acct,
                    'description': f"Revaluation uplift: {asset.name}",
                    'debit':       adj_gross,
                })
            if reval_surplus_acct:
                lines_data.append({
                    'account':     reval_surplus_acct,
                    'description': f"Revaluation surplus: {asset.name}",
                    'credit':      adj_gross,
                })
            if adj_accum_dep > Decimal('0.00') and accum_dep_acct:
                lines_data.append({
                    'account':     accum_dep_acct,
                    'description': f"Revaluation adj. accum. dep: {asset.name}",
                    'credit':      adj_accum_dep,
                })
        else:
            # Downward: Dr Revaluation Surplus (or Impairment) / Cr Asset
            debit_acct = reval_surplus_acct or impairment_acct
            if debit_acct and adj_gross < Decimal('0.00'):
                lines_data.append({
                    'account':     debit_acct,
                    'description': f"Revaluation decrease: {asset.name}",
                    'debit':       abs(adj_gross),
                })
            if asset_acct and adj_gross < Decimal('0.00'):
                lines_data.append({
                    'account':     asset_acct,
                    'description': f"Revaluation adj. asset: {asset.name}",
                    'credit':      abs(adj_gross),
                })

        entry = None
        if lines_data:
            entry = _build_and_post_entry(
                journal   = self.journal,
                company   = asset.company,
                date      = revaluation.revaluation_date,
                period    = period,
                currency  = book.currency,
                narration = f"Asset Revaluation [{reval_type}]: {asset.asset_code} – {asset.name}",
                reference = f"REVAL/{asset.asset_code}",
                lines_data= lines_data,
            )
            revaluation.journal_entry = entry
            revaluation.save(update_fields=['journal_entry'])

        # ── Update book state ─────────────────────────────────────────────────
        book.cost_basis               = new_gross
        book.accumulated_depreciation = new_accum_dep
        book.current_book_value       = new_book_val
        book.save(update_fields=['cost_basis', 'accumulated_depreciation', 'current_book_value'])

        return revaluation


# ─────────────────────────────────────────────────────────────────────────────
# AssetImpairmentService
# ─────────────────────────────────────────────────────────────────────────────

class AssetImpairmentService:
    """
    IAS 36 impairment: reduce carrying amount to recoverable amount.

    Required payload keys
    ---------------------
    impairment_date    : str (YYYY-MM-DD)
    recoverable_amount : Decimal
    reason             : str
    """

    def __init__(self, journal: Journal):
        self.journal = journal

    @transaction.atomic
    def record(self, asset, book, payload: dict, period: FiscalPeriod):
        from accounting.asset_management.models import AssetImpairment

        carrying        = book.current_book_value
        recoverable     = Decimal(str(payload['recoverable_amount']))

        impairment = AssetImpairment.objects.create(
            asset                  = asset,
            book                   = book,
            impairment_date        = payload['impairment_date'],
            carrying_amount_before = carrying,
            recoverable_amount     = recoverable,
            reason                 = payload.get('reason', ''),
        )

        loss           = impairment.impairment_loss
        impairment_acct = book.effective_impairment_account()
        accum_dep_acct  = book.effective_accum_dep_account()

        if loss > Decimal('0.00') and impairment_acct and accum_dep_acct:
            entry = _build_and_post_entry(
                journal   = self.journal,
                company   = asset.company,
                date      = impairment.impairment_date,
                period    = period,
                currency  = book.currency,
                narration = f"Impairment Loss: {asset.asset_code} – {asset.name}",
                reference = f"IMP/{asset.asset_code}",
                lines_data=[
                    {
                        'account':     impairment_acct,
                        'description': f"Impairment loss: {asset.name}",
                        'debit':       loss,
                    },
                    {
                        'account':     accum_dep_acct,
                        'description': f"Accum. impairment: {asset.name}",
                        'credit':      loss,
                    },
                ],
            )
            impairment.journal_entry = entry
            impairment.save(update_fields=['journal_entry'])

        # ── Update book carrying amount ────────────────────────────────────────
        book.current_book_value       -= loss
        book.accumulated_depreciation += loss
        book.save(update_fields=['current_book_value', 'accumulated_depreciation'])

        return impairment


# ─────────────────────────────────────────────────────────────────────────────
# AssetTransferService
# ─────────────────────────────────────────────────────────────────────────────

class AssetTransferService:
    """
    Record the physical transfer of an asset.
    Creates an accounting transfer record; does NOT mutate asset_management.Asset
    directly — location/custodian changes live in that app's service layer.

    Required payload keys
    ---------------------
    transfer_date : str (YYYY-MM-DD)

    Optional payload keys
    ---------------------
    from_location, to_location
    from_department, to_department
    from_custodian_name, to_custodian_name
    notes
    """

    @transaction.atomic
    def record(self, asset, payload: dict):
        from accounting.asset_management.models import AssetTransfer

        transfer = AssetTransfer.objects.create(
            asset               = asset,
            transfer_date       = payload['transfer_date'],
            from_location       = payload.get('from_location', ''),
            to_location         = payload.get('to_location', ''),
            from_department     = payload.get('from_department', ''),
            to_department       = payload.get('to_department', ''),
            from_custodian_name = payload.get('from_custodian_name', ''),
            to_custodian_name   = payload.get('to_custodian_name', ''),
            notes               = payload.get('notes', ''),
        )

        return transfer


# ─────────────────────────────────────────────────────────────────────────────
# AssetDepreciationRevisionService
# ─────────────────────────────────────────────────────────────────────────────

class AssetDepreciationRevisionService:
    """
    IAS 8 prospective change-in-estimate.
    Supported revision types: USEFUL_LIFE_CHANGE, SALVAGE_VALUE_CHANGE,
                              METHOD_CHANGE, COST_ADJUSTMENT.

    After applying the change to the book, it calls
    DepreciationScheduleGenerator.regenerate_from_period() to rebuild
    all unposted schedule rows from the effective period onward.

    Required payload keys
    ---------------------
    revision_date          : str (YYYY-MM-DD)
    revision_type          : str
    new_value              : str  (the new parameter value)
    effective_from_period  : FiscalPeriod id
    reason                 : str

    Optional
    --------
    notes : str
    """

    @transaction.atomic
    def record(self, book, payload: dict):
        from accounting.asset_management.models import AssetDepreciationRevision
        from accounting.asset_management.utils.schedule_generator import DepreciationScheduleGenerator

        period = FiscalPeriod.objects.get(id=payload['effective_from_period_id'])
        rev_type   = payload['revision_type']
        new_value  = payload['new_value']

        # Snapshot previous value
        prev_map = {
            'USEFUL_LIFE_CHANGE':   str(book.useful_life_months),
            'SALVAGE_VALUE_CHANGE': str(book.salvage_value),
            'METHOD_CHANGE':        book.depreciation_method,
            'COST_ADJUSTMENT':      str(book.cost_basis),
        }
        prev_value = prev_map.get(rev_type, '')

        revision = AssetDepreciationRevision.objects.create(
            book                  = book,
            revision_date         = payload['revision_date'],
            revision_type         = rev_type,
            effective_from_period = period,
            previous_value        = prev_value,
            new_value             = new_value,
            reason                = payload.get('reason', ''),
            notes                 = payload.get('notes', ''),
        )

        # ── Apply change to book ──────────────────────────────────────────────
        if rev_type == 'USEFUL_LIFE_CHANGE':
            book.useful_life_months = int(new_value)
        elif rev_type == 'SALVAGE_VALUE_CHANGE':
            book.salvage_value = Decimal(new_value)
        elif rev_type == 'METHOD_CHANGE':
            book.depreciation_method = new_value
        elif rev_type == 'COST_ADJUSTMENT':
            adjustment = Decimal(new_value) - book.cost_basis
            book.cost_basis         += adjustment
            book.current_book_value += adjustment

        book.save()

        # ── Find effective sequence number ────────────────────────────────────
        from accounting.asset_management.models import AssetDepreciationSchedule
        first_unposted = (
            AssetDepreciationSchedule.objects
            .filter(
                book=book,
                is_posted=False,
                period_start_date__gte=period.start_date,
            )
            .order_by('sequence_no')
            .first()
        )
        if not first_unposted:
            first_unposted = (
                AssetDepreciationSchedule.objects
                .filter(book=book, is_posted=False)
                .order_by('sequence_no')
                .first()
            )

        if first_unposted:
            generator = DepreciationScheduleGenerator(book)
            generator.regenerate_from_period(first_unposted.sequence_no)

        return revision
