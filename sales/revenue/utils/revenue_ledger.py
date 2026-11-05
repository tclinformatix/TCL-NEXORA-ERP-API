"""
The revenue ledger (R-01, R-04): every line on a revenue account, whatever raised it.

Read straight off the general ledger (INCOME / REVENUE accounts), so it always agrees with the P&L:
sales invoices, credit and debit notes, deferred releases and accruals, construction IPCs and
revenue recognition, and manual journals. Statuses follow the reports hub (POSTED and REVERSED,
whose pairs cancel; ``include_unposted`` adds vouchers still with Finance). Amount is credit − debit,
so revenue is positive and a credit note or reversal negative.

The customer comes from the voucher's customer-tagged line (the AR side); the project from the
line's cost center.

    query(company, date_from, date_to, **filters) -> [row]
    summarise(rows, group_by) -> [{key, label, amount, lines}]
"""
from collections import OrderedDict
from decimal import Decimal

from django.db.models import Q

ZERO = Decimal('0')
GROUPS = ('source', 'account', 'customer', 'month', 'cost_center', 'project')
SOURCE_LABELS = {
    'SALES_INVOICE': 'Sales invoice', 'SALES_CREDIT_NOTE': 'Credit note', 'SALES_DEBIT_NOTE': 'Debit note',
    'DEFERRED_REVENUE': 'Deferred release', 'REVENUE_ACCRUAL': 'Accrual', 'IPC': 'Construction IPC',
    'RA_BILL': 'RA bill', 'REVENUE_RECOGNITION': 'Revenue recognition', 'MANUAL': 'Manual journal',
}


def source_label(source):
    return SOURCE_LABELS.get(source, source.replace('_', ' ').title())


def _customers_by_entry(entry_ids):
    from accounting.models import JournalLine
    found = {}
    for row in (JournalLine.objects.filter(entry_id__in=entry_ids, subsidiary_entity_type='CUSTOMER')
                .values('entry_id', 'subsidiary_entity__object_id', 'subsidiary_name')):
        found.setdefault(row['entry_id'], (row['subsidiary_entity__object_id'], row['subsidiary_name']))
    return found


def query(company, date_from, date_to, source=None, customer=None, account=None, cost_center=None,
          include_unposted=False, search=None):
    from accounting.models import JournalLine
    from accounting.reports.base.domain import REVENUE_TYPES, balance_statuses
    qs = JournalLine.objects.filter(
        entry__company=company, entry__status__in=balance_statuses(include_unposted),
        account__account_type__in=REVENUE_TYPES, entry__date__gte=date_from, entry__date__lte=date_to)
    if source == 'MANUAL':
        qs = qs.filter(Q(entry__system_source__isnull=True) | Q(entry__system_source=''))
    elif source:
        qs = qs.filter(entry__system_source__in=source.split(','))
    if account:
        qs = qs.filter(account_id=account)
    if cost_center:
        qs = qs.filter(cost_center_id=cost_center)
    if customer is not None:
        from customer_management.utils.customer_ledger import customer_entity
        entity = customer_entity(customer, create=False)
        if entity is None:
            return []
        qs = qs.filter(entry__lines__subsidiary_entity=entity).distinct()
    if search:
        qs = qs.filter(Q(entry__doc_no__icontains=search) | Q(entry__reference__icontains=search)
                       | Q(description__icontains=search))
    lines = list(qs.values(
        'id', 'entry_id', 'entry__date', 'entry__doc_no', 'entry__system_source', 'entry__reference',
        'entry__status', 'account_id', 'account__code', 'account__name', 'cost_center_id',
        'cost_center__cost_center_name', 'cost_center__cost_center_project_id',
        'cost_center__cost_center_project__project_name', 'description', 'debit', 'credit',
    ).order_by('entry__date', 'entry__doc_no', 'id'))
    customers = _customers_by_entry({l['entry_id'] for l in lines})
    rows = []
    for l in lines:
        src = l['entry__system_source'] or 'MANUAL'
        cust_id, cust_name = customers.get(l['entry_id'], (None, ''))
        rows.append({
            'id': str(l['id']), 'entry_id': str(l['entry_id']), 'date': l['entry__date'],
            'voucher_no': l['entry__doc_no'], 'status': l['entry__status'], 'source': src,
            'source_display': source_label(src), 'reference': l['entry__reference'] or '',
            'account_id': str(l['account_id']), 'account': f'{l["account__code"]} {l["account__name"]}',
            'customer_id': cust_id, 'customer_name': cust_name or '',
            'cost_center_id': str(l['cost_center_id']), 'cost_center': l['cost_center__cost_center_name'] or '',
            'project_id': str(l['cost_center__cost_center_project_id'] or '') or None,
            'project': l['cost_center__cost_center_project__project_name'] or '',
            'description': l['description'] or '', 'amount': (l['credit'] or ZERO) - (l['debit'] or ZERO)})
    return rows


def _key(row, group_by):
    if group_by == 'source':
        return row['source'], row['source_display']
    if group_by == 'account':
        return row['account_id'], row['account']
    if group_by == 'customer':
        return row['customer_id'] or '', row['customer_name'] or 'No customer'
    if group_by == 'month':
        return row['date'].strftime('%Y-%m'), row['date'].strftime('%b %Y')
    if group_by == 'cost_center':
        return row['cost_center_id'], row['cost_center']
    return row['project_id'] or '', row['project'] or 'No project'


def summarise(rows, group_by):
    groups = OrderedDict()
    for row in rows:
        key, label = _key(row, group_by)
        group = groups.setdefault(key, {'key': key, 'label': label, 'amount': ZERO, 'lines': 0})
        group['amount'] += row['amount']
        group['lines'] += 1
    ordered = list(groups.values())
    if group_by != 'month':
        ordered.sort(key=lambda g: -g['amount'])
    return ordered
