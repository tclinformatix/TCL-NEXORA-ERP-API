"""
Link construction contracts to customers and tag already-certified IPC vouchers with them.

New IPCs tag their receivable, retention and advance lines with the contract's customer. IPCs
certified before contracts had a customer link carry untagged lines, so those receivables do not
show per customer. This command:

  1. links each contract that has no customer to the one customer of its company whose name
     (or trade name) equals the contract's client_name — never when the match is ambiguous;
  2. tags the untagged AR / retention / advance lines of those contracts' IPC vouchers.

Amounts are never touched. Dry run unless --apply:

    manage.py backfill_ipc_customer_tags [--company <company uuid>] [--apply]
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q


class Command(BaseCommand):
    help = 'Link contracts to customers by client name and tag certified IPC receivable lines (dry run by default).'

    def add_arguments(self, parser):
        parser.add_argument('--company', help='Limit to one company (CompanyModelSnapShot id).')
        parser.add_argument('--apply', action='store_true', help='Write the changes. Without it nothing is saved.')

    def handle(self, *args, **options):
        from customer_management.models import Customer
        from customer_management.utils.customer_ledger import customer_entity
        from project_management.planning_and_forecasting.models import (
            ConstructionAccountingConfig, Contract, InterimPaymentCertificate,
        )

        apply = options['apply']
        contracts = Contract.objects.select_related('company', 'customer')
        if options.get('company'):
            contracts = contracts.filter(company_id=options['company'])

        linked, ambiguous, unmatched, tagged = {}, [], [], 0
        with transaction.atomic():
            for contract in contracts.filter(customer__isnull=True).exclude(client_name__isnull=True).exclude(client_name=''):
                name = contract.client_name.strip()
                matches = list(Customer.objects.filter(company=contract.company).filter(
                    Q(customer_name__iexact=name) | Q(trade_name__iexact=name))[:2])
                if len(matches) == 1:
                    linked[contract.pk] = matches[0]
                    self.stdout.write(f'link  {contract.contract_no} → {matches[0].customer_code} {matches[0].customer_name}')
                    contract.customer = matches[0]
                    if apply:
                        contract.save(update_fields=['customer'])
                elif matches:
                    ambiguous.append(contract.contract_no)
                else:
                    unmatched.append(contract.contract_no)

            for contract in contracts:
                customer = (contract.customer or linked.get(contract.pk)
                            or getattr(contract.project, 'customer', None))
                if customer is None:
                    continue
                config = ConstructionAccountingConfig.objects.filter(company=contract.company).first()
                accounts = [a for a in (getattr(config, 'ar_account_id', None),
                                        getattr(config, 'retention_receivable_account_id', None),
                                        getattr(config, 'advance_received_account_id', None)) if a]
                if not accounts:
                    continue
                entity = customer_entity(customer, create=apply)
                for ipc in InterimPaymentCertificate.objects.filter(contract=contract, journal_entry__isnull=False):
                    lines = ipc.journal_entry.lines.filter(account_id__in=accounts, subsidiary_entity__isnull=True)
                    count = lines.count()
                    if not count:
                        continue
                    tagged += count
                    self.stdout.write(f'tag   {ipc.ipc_no}: {count} line(s) → {customer.customer_name}')
                    if apply and entity is not None:
                        lines.update(subsidiary_entity=entity, subsidiary_entity_type=entity.entity_type,
                                     subsidiary_code=entity.code, subsidiary_name=entity.display_name)
            if not apply:
                transaction.set_rollback(True)

        mode = 'Applied' if apply else 'Dry run (nothing saved; re-run with --apply)'
        self.stdout.write(self.style.SUCCESS(
            f'{mode}: {len(linked)} contract(s) linked, {tagged} IPC line(s) tagged.'))
        if ambiguous:
            self.stdout.write(self.style.WARNING(f'Several customers match, link by hand: {", ".join(ambiguous)}'))
        if unmatched:
            self.stdout.write(self.style.WARNING(f'No customer matches: {", ".join(unmatched)}'))
