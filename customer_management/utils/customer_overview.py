"""
Customer 360: one call that gathers everything about a customer. Each part is a registered
*section* so later modules (orders, deliveries, invoices) add theirs without touching this file:

    register_customer_section('orders', 'Sales orders', lambda customer: {...})
"""
from collections import OrderedDict

from customer_management.utils.credit_service import customer_exposure

_SECTIONS = OrderedDict()


def register_customer_section(key, label, func):
    _SECTIONS[key] = (label, func)


def _receipts(customer):
    from customer_management.utils.customer_ledger import customer_entity
    from accounting.receipt_management.models import Receipt
    entity = customer_entity(customer, create=False)
    if entity is None:
        return []
    rows = Receipt.objects.filter(payer_subsidiary_entity=entity).order_by('-receipt_date')[:10]
    return [{'id': str(r.pk), 'receipt_no': r.receipt_no, 'date': r.receipt_date, 'type': r.receipt_type,
             'amount': r.amount, 'unapplied': r.unapplied_amount, 'status': r.status} for r in rows]


def _contracts(customer):
    from project_management.planning_and_forecasting.models import Contract
    rows = Contract.objects.filter(customer=customer).select_related('project').order_by('-created_at')[:10]
    return [{'id': str(c.pk), 'contract_no': c.contract_no, 'title': c.title,
             'project': getattr(c.project, 'project_name', ''), 'value': c.contract_value, 'status': c.status}
            for c in rows]


def _projects(customer):
    from project_management.models import Project
    rows = Project.objects.filter(customer=customer).order_by('project_name')[:20]
    return [{'id': p.pk, 'code': p.project_code, 'name': p.project_name} for p in rows]


register_customer_section('receipts', 'Recent receipts', _receipts)
register_customer_section('contracts', 'Construction contracts', _contracts)
register_customer_section('projects', 'Projects', _projects)


def customer_overview(customer):
    data = {'credit': customer_exposure(customer)}
    data['sections'] = [{'key': key, 'label': label, 'rows': func(customer)}
                        for key, (label, func) in _SECTIONS.items()]
    return data
