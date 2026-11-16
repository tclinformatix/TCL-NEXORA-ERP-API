"""
The revenue, discount and output-VAT lines of a priced sales document's voucher — one builder for
the invoice, the debit note (same direction) and the credit note (the mirror image), so the three
can never disagree about which account a line hits.

    line_entries(document, accounts, number, reverse=False) -> (entries, total)

``total`` is the base-currency amount the customer's AR line takes (debit for an invoice or debit
note, credit for a credit note). A credit note debits the sales-returns account and nets its
discounts; an invoice keeps a separate discount-allowed line when that account is configured.
An invoice line with a service period (``is_deferred``) credits Deferred revenue at its net value;
``sales.revenue`` moves it to revenue month by month.
"""
from decimal import Decimal

ZERO = Decimal('0')


def line_entries(document, accounts, number, reverse=False):
    from accounting.journal.util_funcs.system_voucher_builder import money
    rate = document.exchange_rate or Decimal('1')
    side, other = ('debit', 'credit') if reverse else ('credit', 'debit')
    entries, total = [], ZERO
    relation = accounts.intercompany(getattr(document, 'customer', None))
    ic_revenue = getattr(relation, 'ic_revenue_account', None)
    for line in document.lines.select_related('item', 'tax_code'):
        text = f'{line.item.name} — {number}'
        discount = line.line_discount + line.header_discount
        deferred = not reverse and getattr(line, 'is_deferred', False)
        discount_account = accounts.discount(line.item) if discount and not (reverse or deferred) else None
        if deferred:
            account, what = accounts.for_field('deferred_revenue_account', 'deferred revenue'), 'Deferred revenue'
        elif reverse:
            account, what = accounts.returns(line.item), 'Sales return'
        elif ic_revenue is not None:
            account, what = ic_revenue, 'Inter-company revenue'
        else:
            account, what = accounts.revenue(line.item), 'Revenue'
        amount = money((line.gross_amount if discount_account else line.net_amount) * rate)
        entries.append({'account': account, side: amount, 'description': f'{what} {text}'})
        total += amount
        if discount_account is not None:
            value = money(discount * rate)
            entries.append({'account': discount_account, other: value, 'description': f'Discount {text}'})
            total -= value
        if line.tax_amount and line.tax_code_id:
            vat = money(line.tax_amount * rate)
            entries.append({'account': accounts.tax(line.tax_code), side: vat,
                            'description': f'Output VAT {line.tax_code.code} — {number}'})
            total += vat
    return entries, total
