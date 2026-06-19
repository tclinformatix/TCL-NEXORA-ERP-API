"""
Rolling forecast (pure): estimate-to-complete (ETC) and estimate-at-completion
(EAC) from a baseline budget (BAC), actuals to date, and a cost performance
index (CPI = EV/AC, supplied by EVM / Phase 4).
"""

from decimal import Decimal, ROUND_HALF_UP

Q3 = Decimal('0.001')


def _q(value):
    return Decimal(value or 0).quantize(Q3, rounding=ROUND_HALF_UP)


def rolling_forecast(bac, actual, cpi=Decimal('1'), method='evm_cpi', etc_manual=None):
    """
    Return {'eac_base', 'etc_base', 'cpi', 'method'}.

    - evm_cpi (default): EAC = BAC / CPI; ETC = EAC − actual.
    - trend:             EAC = actual + (BAC − actual) / CPI; ETC = EAC − actual.
    - manual:            ETC = etc_manual; EAC = actual + ETC.
    """
    bac = Decimal(bac or 0)
    actual = Decimal(actual or 0)
    cpi = Decimal(cpi or 0)

    if method == 'manual':
        etc = Decimal(etc_manual or 0)
        eac = actual + etc
    elif method == 'trend':
        remaining = bac - actual
        eac = actual + (remaining / cpi if cpi else remaining)
        etc = eac - actual
    else:  # evm_cpi
        eac = (bac / cpi) if cpi else bac
        etc = eac - actual

    return {
        'eac_base': _q(eac),
        'etc_base': _q(max(etc, Decimal('0'))),
        'cpi': cpi.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP),
        'method': method,
    }
