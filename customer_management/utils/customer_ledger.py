"""
A customer's position in the general ledger, read from the lines tagged with its CUSTOMER
sub-ledger party: receivables (debit), advances and receipts (credit), whatever document raised them
— sales invoices, construction IPCs, receipts, write-offs.

A withholding certificate tags the customer on the VDS/AIT receivable it debits, but that money is
owed by the tax authority, not the customer, so those accounts are left out
(``withholding_accounts``) — otherwise a certified deduction would still count as owed (F-5).
"""
from decimal import Decimal

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce

ZERO = Decimal('0')
# Vouchers that are not withdrawn. Submitted vouchers count: an approved invoice is owed even
# before Finance posts its voucher.
LIVE_STATUSES = ('SUBMITTED', 'RESUBMITTED', 'POSTED', 'REVERSED')


def customer_entity(customer, create=True):
    """The customer's CUSTOMER SubsidiaryEntity (created on demand)."""
    from django.contrib.contenttypes.models import ContentType
    from accounting.subsidiary_ledger_management.models import SubsidiaryEntity, SubsidiaryEntityType
    entity = SubsidiaryEntity.objects.filter(
        company=customer.company, entity_type=SubsidiaryEntityType.CUSTOMER,
        content_type=ContentType.objects.get_for_model(customer), object_id=str(customer.pk),
    ).first()
    if entity is None and create:
        from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
        entity = ResolversAndValidators().resolve_subsidiary_entity(
            company=customer.company, entity_type=SubsidiaryEntityType.CUSTOMER, obj=customer,
            code=customer.customer_code, display_name=customer.customer_name)
    return entity


def withholding_accounts(company):
    """VDS / AIT receivable accounts: tagged with the customer, owed by the tax authority."""
    from accounting.tax_management.models import TaxCode
    from sales.sales_setup.models import SalesAccountingConfig
    ids = set(TaxCode.objects.filter(company=company, tax_type__in=('VDS_RECEIVABLE', 'AIT_RECEIVABLE'),
                                     gl_account__isnull=False).values_list('gl_account_id', flat=True))
    config = SalesAccountingConfig.objects.filter(company=company).first()
    if config is not None:
        ids |= {pk for pk in (config.vds_receivable_account_id, config.ait_receivable_account_id) if pk}
    return ids


def ledger_lines(customer, as_of=None, posted_only=False):
    from accounting.models import JournalLine
    entity = customer_entity(customer, create=False)
    if entity is None:
        return JournalLine.objects.none()
    qs = (JournalLine.objects.filter(subsidiary_entity=entity, entry__company=customer.company)
          .exclude(account_id__in=withholding_accounts(customer.company)))
    qs = qs.filter(entry__status='POSTED') if posted_only else qs.filter(entry__status__in=LIVE_STATUSES)
    if as_of:
        qs = qs.filter(entry__date__lte=as_of)
    return qs


def ledger_balance(customer, as_of=None, posted_only=False):
    """Net amount the customer owes us (negative = we hold their money)."""
    totals = ledger_lines(customer, as_of, posted_only).aggregate(
        debit=Coalesce(Sum('debit'), ZERO), credit=Coalesce(Sum('credit'), ZERO))
    return totals['debit'] - totals['credit']


def balances_by_customer(company, customers=None, as_of=None):
    """{customer pk: net balance} for many customers in one query."""
    from django.contrib.contenttypes.models import ContentType
    from accounting.models import JournalLine
    from customer_management.models import Customer
    qs = JournalLine.objects.filter(
        entry__company=company, entry__status__in=LIVE_STATUSES,
        subsidiary_entity__content_type=ContentType.objects.get_for_model(Customer)
    ).exclude(account_id__in=withholding_accounts(company))
    if customers is not None:
        qs = qs.filter(subsidiary_entity__object_id__in=[str(c.pk) for c in customers])
    if as_of:
        qs = qs.filter(entry__date__lte=as_of)
    rows = qs.values('subsidiary_entity__object_id').annotate(
        debit=Coalesce(Sum('debit'), ZERO), credit=Coalesce(Sum('credit'), ZERO))
    return {row['subsidiary_entity__object_id']: row['debit'] - row['credit'] for row in rows}
