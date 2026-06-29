"""
Subcontractor Running-Account (RA) bill math — pure functions.

net_payable = gross_work_value + escalation − material_recovery − retention
              − advance_recovery − ait + vat

Mirrors the client IPC (`engine_core.construction.ipc`) on the payable side: we owe the
subcontractor for measured work less what we recover (our material issued to them, retention
held, mobilization advance recovered) and withholding tax (AIT), plus VAT. Callers source
retention/advance via `engine_core.construction.retention`. No I/O.
"""

from decimal import Decimal

_ZERO = Decimal('0')
_Q = Decimal('0.001')


def _d(v):
    return Decimal(str(v)) if v is not None else _ZERO


def compute_ra_bill(gross_work_value, *, escalation=_ZERO, material_recovery=_ZERO, retention=_ZERO,
                    advance_recovery=_ZERO, ait=_ZERO, vat=_ZERO):
    """Return the RA-bill amount breakdown with the net payable."""
    gross = _d(gross_work_value)
    escalation = _d(escalation)
    material_recovery = _d(material_recovery)
    retention = _d(retention)
    advance_recovery = _d(advance_recovery)
    ait = _d(ait)
    vat = _d(vat)
    net = (gross + escalation - material_recovery - retention - advance_recovery - ait + vat).quantize(_Q)
    return {
        'gross_work_value': gross.quantize(_Q),
        'escalation_amount': escalation.quantize(_Q),
        'material_recovery_amount': material_recovery.quantize(_Q),
        'retention_amount': retention.quantize(_Q),
        'advance_recovery_amount': advance_recovery.quantize(_Q),
        'ait_amount': ait.quantize(_Q),
        'vat_amount': vat.quantize(_Q),
        'net_payable_amount': net,
        # Cost added to WIP/subcontract this bill (Dr leg) = gross + escalation.
        'cost_value': (gross + escalation).quantize(_Q),
    }
