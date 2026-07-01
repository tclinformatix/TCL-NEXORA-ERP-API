"""
Interim Payment Certificate math — pure functions.

net_certified = gross_work_value + escalation − retention − advance_recovery + vat − tax

(`tax` = client-withheld tax at source — deducted from what the client pays and posted as an
AIT/TDS receivable asset by `IPCPostingService`; `vat` is added to what the client pays).
Callers source retention/advance via `engine_core.construction.retention` and escalation via
`engine_core.construction.escalation`, then persist the IPC. No I/O.
"""

from decimal import Decimal

_ZERO = Decimal('0')
_Q = Decimal('0.001')


def _d(v):
    return Decimal(str(v)) if v is not None else _ZERO


def compute_ipc(gross_work_value, *, escalation=_ZERO, retention=_ZERO,
                advance_recovery=_ZERO, vat=_ZERO, tax=_ZERO):
    """Return the IPC amount breakdown with the net certified amount."""
    gross = _d(gross_work_value)
    escalation = _d(escalation)
    retention = _d(retention)
    advance_recovery = _d(advance_recovery)
    vat = _d(vat)
    tax = _d(tax)
    net = (gross + escalation - retention - advance_recovery + vat - tax).quantize(_Q)
    return {
        'gross_work_value': gross.quantize(_Q),
        'escalation_amount': escalation.quantize(_Q),
        'retention_amount': retention.quantize(_Q),
        'advance_recovery_amount': advance_recovery.quantize(_Q),
        'vat_amount': vat.quantize(_Q),
        'tax_amount': tax.quantize(_Q),
        'net_certified_amount': net,
        'revenue_value': (gross + escalation).quantize(_Q),  # Cr Revenue leg
    }
