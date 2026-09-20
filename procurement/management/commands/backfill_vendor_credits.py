"""
Bring existing supplier credits into the Vendor Credit register — dry run by default.

  manage.py backfill_vendor_credits [--company <id>] [--commit]
  manage.py backfill_vendor_credits --opening-csv advances.csv --contra-account 3999 --company <id> [--commit]

What it finds (no GL is written for these — the ledger already holds the amounts):

  1. PAYMENT_REMAINDER  a POSTED vendor payment whose bill allocations fall short of its amount.
                        Before advances existed, the whole amount debited supplier AP, so the
                        shortfall is a debit balance in AP → an AP_CREDIT on the payment's cost center.
  2. DEBIT_NOTE_EXCESS  a POSTED bill whose payments + debit notes went past what it owed →
                        an AP_CREDIT equal to the excess (VendorAdvanceService.sync_bill_excess_credit).

Opening advances (optional, --opening-csv): advances paid before go-live, not in any ledger yet.
Each row posts  Dr Supplier Advance [supplier] / Cr <contra account>  and opens an ADVANCE credit.
CSV columns: key, supplier (vendor id or vendor_code), advance_date (YYYY-MM-DD), amount,
             [ait_withheld], [po_no], [project_code], [remarks]

Idempotent: every credit carries a source_key; a second run skips what exists. Without --commit
everything runs inside a transaction that is rolled back, so the report shows exactly what a
commit would do.
"""
import csv
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Sum

_ZERO = Decimal('0')


class _DryRun(Exception):
    pass


class Command(BaseCommand):
    help = 'Register legacy payment remainders, debit-note excesses and opening advances as vendor credits.'

    def add_arguments(self, parser):
        parser.add_argument('--company', help='CompanyModelSnapShot id (default: every company).')
        parser.add_argument('--commit', action='store_true', help='Write the changes (default: dry run).')
        parser.add_argument('--opening-csv', help='CSV of opening advances to post.')
        parser.add_argument('--contra-account', help='Account code credited for opening advances.')

    def handle(self, *args, **opts):
        self.commit = opts['commit']
        self.stdout.write(self.style.WARNING('DRY RUN — nothing will be saved.') if not self.commit
                          else self.style.SUCCESS('COMMIT — changes will be saved.'))
        try:
            with transaction.atomic():
                self._remainders(opts.get('company'))
                self._excesses(opts.get('company'))
                if opts.get('opening_csv'):
                    self._openings(opts)
                if not self.commit:
                    raise _DryRun()
        except _DryRun:
            self.stdout.write(self.style.WARNING('Dry run rolled back. Re-run with --commit to save.'))

    # ── 1. unallocated payment remainders ──────────────────────────────────
    def _remainders(self, company_id):
        from accounting.payment_management.models import Payment, PaymentStatus, PaymentType
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        from procurement.vendor_advance.models import (
            VendorAdvance, VendorCreditKind, VendorCreditSource,
        )
        qs = Payment.objects.filter(payment_type=PaymentType.VENDOR, status=PaymentStatus.POSTED)
        if company_id:
            qs = qs.filter(company_id=company_id)
        found = 0
        for payment in qs.select_related('company', 'supplier', 'currency', 'cost_center', 'ap_account'):
            allocated = payment.allocations.aggregate(s=Sum('allocated_amount'))['s'] or _ZERO
            remainder = (payment.amount or _ZERO) - allocated - (payment.advance_amount or _ZERO)
            if remainder <= _ZERO:
                continue
            key = f'PAY-REMAINDER:{payment.pk}'
            exists = VendorAdvance.objects.filter(source_key=key).exists()
            self.stdout.write(f'  remainder  {payment.payment_no:<24} {payment.supplier.supplier_name[:30]:<30} '
                              f'{remainder:>16}  {"(already registered)" if exists else ""}')
            if exists:
                continue
            config = ProcurementAccountingConfig.objects.filter(company=payment.company).first()
            VendorAdvance.objects.create(
                company=payment.company, supplier=payment.supplier,
                kind=VendorCreditKind.AP_CREDIT, source=VendorCreditSource.PAYMENT_REMAINDER,
                source_payment=payment, source_key=key,
                cost_center=payment.cost_center, currency=payment.currency, fx_rate=payment.fx_rate or 1,
                advance_date=payment.payment_date, amount=remainder,
                ledger_account=payment.ap_account or (config.grni_ap_account if config else None),
                remarks=f'Unallocated part of {payment.payment_no} (registered by backfill).',
            )
            found += 1
        self.stdout.write(self.style.SUCCESS(f'Payment remainders registered: {found}'))

    # ── 2. debit-note excess on bills ──────────────────────────────────────
    def _excesses(self, company_id):
        from procurement.vendor_bill.models import VendorBill, BillStatus
        from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
        qs = VendorBill.objects.filter(status=BillStatus.POSTED)
        if company_id:
            qs = qs.filter(company_id=company_id)
        found = 0
        for bill in qs:
            if bill.excess_amount <= _ZERO:
                continue
            self.stdout.write(f'  excess     {bill.bill_no:<24} {bill.excess_amount:>16}')
            VendorAdvanceService.sync_bill_excess_credit(bill)
            found += 1
        self.stdout.write(self.style.SUCCESS(f'Bills with excess credit synced: {found}'))

    # ── 3. opening advances from CSV ───────────────────────────────────────
    def _openings(self, opts):
        from django.contrib.contenttypes.models import ContentType
        from accounting.models import Account, JournalEntry, JournalLine, FiscalPeriod
        from accounting.journal.posting_engine import PostingEngine
        from accounting.bank_management.utils.config_resolver import get_treasury_config, get_default_cost_center
        from accounting.bank_management.utils.posting_common import finalize_posted
        from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType
        from procurement.purchase_order.models import PurchaseOrder
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        from procurement.vendor_advance.models import VendorAdvance, VendorCreditKind, VendorCreditSource
        from procurement.vendor_advance.utils.vendor_advance_service import project_cost_center, _base_currency
        from project_management.models import Project
        from snapshot.models import CompanyModelSnapShot
        from supplier_management.models import Vendor
        from django.db.models import Q

        if not opts.get('company') or not opts.get('contra_account'):
            raise CommandError('--opening-csv needs --company and --contra-account.')
        company = CompanyModelSnapShot.objects.get(pk=opts['company'])
        config = ProcurementAccountingConfig.objects.filter(company=company).first()
        if config is None or config.supplier_advance_account is None or config.vendor_bill_journal is None:
            raise CommandError('Set supplier_advance_account and vendor_bill_journal in Procurement Accounting Config.')
        contra = Account.objects.filter(company=company, code=opts['contra_account']).first()
        if contra is None:
            raise CommandError(f'No account with code {opts["contra_account"]} in this company.')
        treasury = get_treasury_config(company)
        default_cc = get_default_cost_center(company, treasury)
        engine, resolver = PostingEngine(), ResolversAndValidators()
        currency = _base_currency(company)

        created = 0
        with open(opts['opening_csv'], newline='', encoding='utf-8-sig') as fh:
            for row in csv.DictReader(fh):
                key = f"OPENING:{row['key'].strip()}"
                if VendorAdvance.objects.filter(source_key=key).exists():
                    self.stdout.write(f'  opening    {row["key"]:<24} already registered')
                    continue
                ref = row['supplier'].strip()
                supplier = Vendor.objects.filter(company=company).filter(
                    Q(vendor_code=ref) | Q(pk=ref) if _is_uuid(ref) else Q(vendor_code=ref)).first()
                if supplier is None:
                    raise CommandError(f'Row {row["key"]}: supplier {ref} not found.')
                amount = Decimal(row['amount'])
                po = PurchaseOrder.objects.filter(company=company, po_no=row.get('po_no', '').strip()).first() \
                    if row.get('po_no', '').strip() else None
                project = Project.objects.filter(pk=row.get('project_code', '').strip()).first() \
                    if row.get('project_code', '').strip() else None
                cc = project_cost_center(project) or default_cc
                on_date = row['advance_date'].strip()
                period = FiscalPeriod.find_for_date(company=company, on_date=_date(on_date), require_open=True)
                entity = resolver.resolve_subsidiary_entity(
                    company=company, entity_type=SubsidiaryEntityType.SUPPLIER, obj=supplier)
                entry = JournalEntry.objects.create(
                    company=company, journal=config.vendor_bill_journal, date=_date(on_date), period=period,
                    currency=currency, narration=f'Opening supplier advance — {supplier.supplier_name} ({row["key"]})',
                    reference=row['key'], status='SUBMITTED',
                    external_model_content_type=ContentType.objects.get_for_model(VendorAdvance),
                    external_id=key,
                )
                dr = JournalLine(entry=entry, line_no=1, account=config.supplier_advance_account, cost_center=cc,
                                 description=f'Opening advance {row["key"]}', debit=amount, credit=_ZERO,
                                 subsidiary_entity=entity, subsidiary_entity_type=entity.entity_type,
                                 subsidiary_code=entity.code or '', subsidiary_name=entity.display_name or '')
                cr = JournalLine(entry=entry, line_no=2, account=contra, cost_center=cc,
                                 description=f'Opening advance contra {row["key"]}', debit=_ZERO, credit=amount)
                JournalLine.objects.bulk_create([dr, cr])
                engine.post_entry(entry, create=True)
                finalize_posted(entry)
                VendorAdvance.objects.create(
                    company=company, supplier=supplier, kind=VendorCreditKind.ADVANCE,
                    source=VendorCreditSource.OPENING, source_key=key, purchase_order=po, project=project,
                    cost_center=cc, currency=currency, advance_date=_date(on_date), amount=amount,
                    ait_withheld=Decimal(row.get('ait_withheld') or '0'),
                    ledger_account=config.supplier_advance_account, journal_entry=entry,
                    remarks=row.get('remarks', '') or 'Opening balance',
                )
                created += 1
                self.stdout.write(f'  opening    {row["key"]:<24} {supplier.supplier_name[:30]:<30} {amount:>16}')
        self.stdout.write(self.style.SUCCESS(f'Opening advances posted: {created}'))


def _is_uuid(value):
    import uuid
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


def _date(value):
    from datetime import datetime
    return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
