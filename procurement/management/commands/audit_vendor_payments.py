"""
Read-only: find vendor payments posted before two fixes, so Accounts can correct them.

  manage.py audit_vendor_payments [--company <id>]

1. CHEQUE ≠ NET   a payment's cheque is written for more (or less) than the payment's net amount
                  (amount − AIT withheld). The voucher credited the bank with the net amount, so
                  the bank will clear a different figure. Not-yet-issued (DRAFT) cheques are put
                  right automatically the next time the payment is edited, submitted or released.
2. FX RESIDUE     a posted payment settled a bill at a rate different from the bill's. Before the
                  fix AP was relieved at the payment rate with no realized FX line, so the
                  difference is still sitting in AP for that supplier. Correct it with a journal:
                  residue > 0 → Dr Realized FX loss / Cr AP; residue < 0 → Dr AP / Cr Realized FX gain.

Writes nothing. Exit code 1 when anything is found.
"""
import sys
from decimal import Decimal

from django.core.management.base import BaseCommand

_ZERO = Decimal('0')
_Q3 = Decimal('0.001')


class Command(BaseCommand):
    help = 'List vendor payments whose cheque disagrees with the net amount, or that left FX in AP.'

    def add_arguments(self, parser):
        parser.add_argument('--company', help='CompanyModelSnapShot id (default: every company).')

    def handle(self, *args, **opts):
        from accounting.payment_management.models import Payment, PaymentAllocation, PaymentStatus

        payments = Payment.objects.exclude(status__in=(PaymentStatus.CANCELLED, PaymentStatus.REVERSED))
        allocations = PaymentAllocation.objects.filter(
            payment__status=PaymentStatus.POSTED, vendor_bill__isnull=False)
        if opts.get('company'):
            payments = payments.filter(company_id=opts['company'])
            allocations = allocations.filter(payment__company_id=opts['company'])
        found = 0

        self.stdout.write('1. Cheques that disagree with the payment\'s net amount')
        for payment in payments.filter(cheque__isnull=False).select_related('cheque', 'supplier'):
            net = payment.net_amount
            if payment.cheque.amount != net:
                found += 1
                self.stdout.write(
                    f'  {payment.payment_no or payment.pk:<22} {payment.status:<10} '
                    f'cheque {payment.cheque.cheque_number} ({payment.cheque.status}) for '
                    f'{payment.cheque.amount}, net {net} (amount {payment.amount} − AIT {payment.withheld_ait})')

        self.stdout.write('2. Posted payments that left an FX difference in AP')
        residue_by_supplier = {}
        for alloc in allocations.select_related('payment__supplier', 'vendor_bill'):
            pay_rate = alloc.payment.fx_rate or Decimal('1')
            bill_rate = alloc.vendor_bill.exchange_rate or Decimal('1')
            if pay_rate == bill_rate:
                continue
            # Posted before the fix only: those vouchers carry no realized FX line.
            entry = alloc.payment.journal_entry
            if entry is not None and entry.lines.filter(description__startswith='Realized FX').exists():
                continue
            residue = ((alloc.allocated_amount * pay_rate).quantize(_Q3)
                       - (alloc.allocated_amount * bill_rate).quantize(_Q3))
            found += 1
            name = getattr(alloc.payment.supplier, 'supplier_name', '?')
            residue_by_supplier[name] = residue_by_supplier.get(name, _ZERO) + residue
            self.stdout.write(
                f'  {alloc.payment.payment_no:<22} bill {alloc.vendor_bill.bill_no:<18} '
                f'{alloc.allocated_amount} at {pay_rate} vs bill {bill_rate}: residue {residue}')
        for name, residue in sorted(residue_by_supplier.items()):
            self.stdout.write(f'  → {name}: {residue} in AP ({"loss" if residue > 0 else "gain"} to book)')

        if found:
            self.stdout.write(self.style.WARNING(f'{found} item(s) need attention.'))
            sys.exit(1)
        self.stdout.write(self.style.SUCCESS('Nothing to correct.'))
