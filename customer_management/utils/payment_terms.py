"""When an invoice falls due under a payment term."""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

THOUSANDTH = Decimal('0.001')


def due_schedule(term, invoice_date, amount):
    """
    [(due_date, amount)] for ``amount`` invoiced on ``invoice_date``. Instalments split the amount
    by percent (the last one takes the rounding remainder); a plain term is one line due
    ``due_days`` later; no term means due on the invoice date.
    """
    amount = Decimal(str(amount or 0))
    if term is None:
        return [(invoice_date, amount)]
    installments = list(term.installments.all())
    if not installments:
        return [(invoice_date + timedelta(days=term.due_days), amount)]
    schedule, allocated = [], Decimal('0')
    for i, installment in enumerate(installments):
        if i == len(installments) - 1:
            share = amount - allocated
        else:
            share = (amount * installment.percent / Decimal('100')).quantize(THOUSANDTH, rounding=ROUND_HALF_UP)
        allocated += share
        schedule.append((invoice_date + timedelta(days=installment.due_days), share))
    return schedule


def final_due_date(term, invoice_date):
    """The date the last part of an invoice falls due."""
    return due_schedule(term, invoice_date, 1)[-1][0]


def validate_installments(installments):
    """Instalment percents must add up to exactly 100."""
    from django.core.exceptions import ValidationError
    if not installments:
        return
    total = sum((Decimal(str(i['percent'])) for i in installments), Decimal('0'))
    if total != Decimal('100'):
        raise ValidationError(f'Instalment percentages must add up to 100 (they add up to {total}).')
