"""
Build a system voucher from a document and send it to Finance — the steps every
``*JournalPostingService`` in procurement and inventory repeats, in one place.

    lines = [
        {'account': ar, 'debit': total, 'subsidiary_entity': customer_entity, 'description': ...},
        {'account': revenue, 'credit': net},
        {'account': output_vat, 'credit': vat, 'cost_center': plant_cc},   # per-line override
    ]
    entry = build_system_voucher(company=..., journal=..., date=..., source='SALES_INVOICE',
                                 document=invoice, lines=lines, cost_center=default_cc, ...)

Lines with the same account, side, cost center, sub-ledger party and description are merged and
zero lines dropped, so callers can emit one line per document line without bloating the voucher.
The entry is created SUBMITTED and handed to ``submit_system_voucher`` (validation + routing).
"""
from collections import OrderedDict
from decimal import Decimal, ROUND_HALF_UP

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction

from accounting.journal.util_funcs.system_voucher_workflow import submit_system_voucher

ZERO = Decimal('0')
CENT = Decimal('0.001')


def money(value):
    """Quantize to the ledger's three decimals."""
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def open_period(company, on_date):
    from accounting.models import FiscalPeriod
    period = FiscalPeriod.objects.filter(
        fiscal_year__company=company, start_date__lte=on_date, end_date__gte=on_date, status='OPEN',
    ).first()
    if not period:
        raise ValidationError(
            f'No OPEN fiscal period found for {on_date}. Open the fiscal period before posting.')
    return period


def base_currency(company):
    from accounting.models import CompanyAccountingConfig
    config = CompanyAccountingConfig.objects.select_related('currency').filter(company=company).first()
    if not config:
        config = CompanyAccountingConfig.objects.select_related('currency').filter(
            company__reference_id=company.reference_id).first()
    if not config or not config.currency_id:
        raise ValidationError('Could not determine the base currency from the accounting configuration.')
    return config.currency


def fallback_cost_center(company):
    """Any cost center of the company — the last resort for a NOT NULL line dimension."""
    from django.db.models import Q
    from cost_center.models import CostCenter
    return CostCenter.objects.filter(
        Q(cost_center_type__company=company) | Q(company=company)).order_by('id').first()


def _merge(lines):
    merged = OrderedDict()
    for line in lines:
        # A negative debit is a credit and vice versa; only the net side matters.
        net = money(line.get('debit')) - money(line.get('credit'))
        if net == ZERO:
            continue
        party = line.get('subsidiary_entity')
        key = (line['account'].pk, net > ZERO, getattr(line.get('cost_center'), 'pk', None),
               getattr(party, 'pk', None), line.get('description', ''))
        if key in merged:
            merged[key]['net'] += net
        else:
            merged[key] = {**line, 'net': net}
    return list(merged.values())


@transaction.atomic
def build_system_voucher(*, company, journal, date, source, document, lines, cost_center=None,
                         narration='', reference='', currency=None, employee=None):
    """Create, validate and route the voucher for ``document``. Returns the JournalEntry."""
    from accounting.models import JournalEntry, JournalLine

    if journal is None:
        raise ValidationError(f'No journal is configured for {source.replace("_", " ").lower()} vouchers.')
    for line in lines:
        if line.get('account') is None:
            raise ValidationError(
                f'An account is missing for "{line.get("description") or source}". '
                f'Complete the accounting configuration before posting.')
    merged = _merge(lines)
    if not merged:
        raise ValidationError('Nothing to post: every voucher line is zero.')

    default_cc = cost_center or fallback_cost_center(company)
    entry = JournalEntry.objects.create(
        company=company, journal=journal, date=date, period=open_period(company, date),
        currency=currency or base_currency(company), narration=narration, reference=reference,
        status='SUBMITTED', is_system_generated=True, system_source=source,
        external_model_content_type=ContentType.objects.get_for_model(document),
        external_id=str(document.pk),
    )
    objs = []
    for i, line in enumerate(merged, start=1):
        cc = line.get('cost_center') or default_cc
        if cc is None:
            raise ValidationError('No cost center is available for the voucher. Configure one for the company.')
        net = line['net']
        obj = JournalLine(
            entry=entry, line_no=i, account=line['account'], cost_center=cc,
            description=line.get('description', ''),
            debit=net if net > ZERO else ZERO, credit=-net if net < ZERO else ZERO,
        )
        party = line.get('subsidiary_entity')
        if party is not None:
            obj.subsidiary_entity = party
            obj.subsidiary_entity_type = getattr(party, 'entity_type', '')
            obj.subsidiary_code = getattr(party, 'code', '')
            obj.subsidiary_name = getattr(party, 'display_name', '')
        objs.append(obj)
    JournalLine.objects.bulk_create(objs)
    submit_system_voucher(entry, document=document, employee=employee)
    return entry
