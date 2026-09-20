"""
Read-only: does each supplier's ledger agree with their documents?

  manage.py reconcile_vendor_subledger [--company <id>] [--supplier <id>] [--all]

Per supplier (base currency, POSTED vouchers only):

  AP (grni_ap_account, supplier sub-ledger)  credit − debit
      should equal   Σ open amount of POSTED bills (× bill rate)  −  Σ open AP_CREDIT balances (× rate)
  Supplier Advance (supplier_advance_account) debit − credit
      should equal   Σ open ADVANCE balances (× rate)

Known reasons a difference is expected, each counted and listed so it can be read, not guessed:
  * a posted bill whose voucher is still waiting in Finance's approval queue (not POSTED yet);
  * legacy payments that settled a goods receipt (purchase_payable) instead of a bill.

Writes nothing. Exit code 1 when any unexplained difference is found (usable in CI / runbooks).
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db.models import Sum, Q

_ZERO = Decimal('0')
_TOLERANCE = Decimal('0.01')
_Q3 = Decimal('0.001')


def q3(value):
    return (value or _ZERO).quantize(_Q3)


class Command(BaseCommand):
    help = "Compare each supplier's AP and Supplier Advance sub-ledger with their open bills and credits."

    def add_arguments(self, parser):
        parser.add_argument('--company')
        parser.add_argument('--supplier')
        parser.add_argument('--all', action='store_true', help='Print agreeing suppliers too.')

    def handle(self, *args, **opts):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        configs = ProcurementAccountingConfig.objects.select_related('company', 'grni_ap_account',
                                                                     'supplier_advance_account')
        if opts.get('company'):
            configs = configs.filter(company_id=opts['company'])
        problems = 0
        for config in configs:
            problems += self._company(config, opts)
        if problems:
            self.stdout.write(self.style.ERROR(f'{problems} supplier(s) with an unexplained difference.'))
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS('Every supplier agrees.'))

    def _company(self, config, opts):
        from accounting.models import JournalLine
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntity, SubsidiaryEntityType
        from django.contrib.contenttypes.models import ContentType
        from supplier_management.models import Vendor
        from procurement.vendor_bill.models import VendorBill, BillStatus
        from procurement.vendor_advance.models import VendorAdvance, VendorCreditKind
        from accounting.payment_management.models import PaymentAllocation, PaymentStatus

        company = config.company
        self.stdout.write(self.style.MIGRATE_HEADING(f'\n{company.company_name}'))
        if config.grni_ap_account_id is None:
            self.stdout.write('  grni_ap_account not set — nothing to reconcile.')
            return 0
        vendor_ct = ContentType.objects.get_for_model(Vendor)
        suppliers = Vendor.objects.filter(company=company)
        if opts.get('supplier'):
            suppliers = suppliers.filter(pk=opts['supplier'])

        problems = 0
        for supplier in suppliers.order_by('supplier_name'):
            entity = SubsidiaryEntity.objects.filter(
                company=company, content_type=vendor_ct, object_id=str(supplier.pk),
                entity_type=SubsidiaryEntityType.SUPPLIER).first()

            def gl(account_id, debit_normal):
                if entity is None or account_id is None:
                    return _ZERO
                agg = JournalLine.objects.filter(
                    entry__company=company, entry__status='POSTED', account_id=account_id,
                    subsidiary_entity=entity,
                ).aggregate(d=Sum('debit'), c=Sum('credit'))
                d, c = agg['d'] or _ZERO, agg['c'] or _ZERO
                return d - c if debit_normal else c - d

            bills = VendorBill.objects.filter(company=company, supplier=supplier, status=BillStatus.POSTED)
            open_bills = sum((b.open_amount * (b.exchange_rate or 1) for b in bills), _ZERO)
            unposted_vouchers = [b for b in bills.select_related('journal_entry')
                                 if b.journal_entry_id and b.journal_entry.status != 'POSTED']
            waiting = sum(((b.total_payable or _ZERO) * (b.exchange_rate or 1) for b in unposted_vouchers), _ZERO)
            credits = VendorAdvance.objects.filter(company=company, supplier=supplier, status__in=('OPEN', 'PARTIAL'))
            ap_credits = sum((c.balance * (c.fx_rate or 1) for c in credits if c.kind == VendorCreditKind.AP_CREDIT), _ZERO)
            advances = sum((c.balance * (c.fx_rate or 1) for c in credits if c.kind == VendorCreditKind.ADVANCE), _ZERO)
            legacy = PaymentAllocation.objects.filter(
                payment__supplier=supplier, payment__status=PaymentStatus.POSTED,
                purchase_payable__isnull=False, vendor_bill__isnull=True,
            ).aggregate(s=Sum('allocated_amount'))['s'] or _ZERO

            ap_gl = q3(gl(config.grni_ap_account_id, debit_normal=False))
            adv_gl = q3(gl(config.supplier_advance_account_id, debit_normal=True))
            ap_docs = q3(open_bills - ap_credits)
            advances, waiting, legacy = q3(advances), q3(waiting), q3(legacy)
            ap_diff = ap_gl - ap_docs
            adv_diff = adv_gl - advances
            explained = waiting + legacy
            unexplained = (abs(ap_diff) > _TOLERANCE and abs(abs(ap_diff) - explained) > _TOLERANCE) \
                or abs(adv_diff) > _TOLERANCE
            if unexplained:
                problems += 1
            if unexplained or opts.get('all') or ap_diff or adv_diff:
                style = self.style.ERROR if unexplained else (self.style.WARNING if (ap_diff or adv_diff) else str)
                self.stdout.write(style(
                    f'  {supplier.supplier_name[:34]:<34} AP gl {ap_gl:>15} docs {ap_docs:>15} diff {ap_diff:>13} | '
                    f'ADV gl {adv_gl:>13} docs {advances:>13} diff {adv_diff:>11}'
                    + (f' | explained: {waiting} bills awaiting Finance, {legacy} legacy receipt payments'
                       if explained else '')))
        return problems
