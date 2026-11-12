"""The production vouchers: one place that knows the journal, the WIP account and the store tag."""
from decimal import Decimal

from production.production_setup.utils.production_accounts import ProductionAccounts

ZERO = Decimal('0')


def store_entity(company, warehouse):
    from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
    return ResolversAndValidators().resolve_warehouse_subsidiary(company, warehouse)


def stock_lines(order, warehouse, values, *, into_wip, text):
    """WIP ↔ inventory lines for ``values`` = [(item, value)]; ``into_wip`` means stock went to WIP."""
    accounts = ProductionAccounts(order.company)
    store = store_entity(order.company, warehouse)
    lines, total = [], ZERO
    for item, value in values:
        if not value:
            continue
        total += value
        lines.append({'account': accounts.inventory(item), 'subsidiary_entity': store,
                      ('credit' if into_wip else 'debit'): value, 'description': f'{item.name} — {text}'})
    if total:
        lines.append({'account': accounts.wip(), ('debit' if into_wip else 'credit'): total,
                      'description': f'Production WIP — {order.order_no}'})
    return lines


def post(order, *, source, document, date, lines, narration, reference, employee):
    """Build and route the voucher (None when every line is zero)."""
    from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
    if not any(line.get('debit') or line.get('credit') for line in lines):
        return None
    accounts = ProductionAccounts(order.company)
    return build_system_voucher(
        company=order.company, journal=accounts.journal(), date=date, source=source, document=document,
        lines=lines, cost_center=order.cost_center, narration=narration, reference=reference, employee=employee)


def reverse(entry, reason, employee):
    from django.utils import timezone
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    if entry is not None:
        reverse_or_void_voucher(entry, timezone.localdate(), reason, employee=employee)
