"""
Earned Value Management (EVM) — pure computation.

Inputs are plain numbers / line DTOs; outputs are Decimals. No I/O. The calling
service assembles BAC/PV/EV/AC from the Phase 3 budget + Phase 1 progress and
persists the resulting ``ForecastSnapshot``.

Definitions:
    SPI = EV / PV          CPI = EV / AC
    SV  = EV − PV          CV  = EV − AC
    EAC = BAC / CPI        ETC = EAC − AC        VAC = BAC − EAC
    TCPI = (BAC − EV) / (BAC − AC)
    schedule_variance_days via the **earned-schedule** method (time, not cost).
"""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional

from ..scheduling.calendar_math import ResolvedCalendar, working_days_between, working_days_in_range

_Q4 = Decimal('0.0001')
_Q2 = Decimal('0.01')


def _d(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value or 0))


def evm_indices(bac, pv, ev, ac) -> dict:
    """Core EVM indices/forecasts. Division guards keep it total-safe with sparse data."""
    bac, pv, ev, ac = _d(bac), _d(pv), _d(ev), _d(ac)
    spi = (ev / pv) if pv else None
    cpi = (ev / ac) if ac else None
    sv = ev - pv
    cv = ev - ac
    eac = (bac / cpi) if cpi else bac
    etc = eac - ac
    vac = bac - eac
    denom = bac - ac
    tcpi = ((bac - ev) / denom) if denom else None
    return {
        'bac': bac.quantize(_Q4), 'pv': pv.quantize(_Q4), 'ev': ev.quantize(_Q4), 'ac': ac.quantize(_Q4),
        'spi': spi.quantize(_Q4) if spi is not None else None,
        'cpi': cpi.quantize(_Q4) if cpi is not None else None,
        'sv': sv.quantize(_Q4), 'cv': cv.quantize(_Q4),
        'eac': eac.quantize(_Q4), 'etc': etc.quantize(_Q4), 'vac': vac.quantize(_Q4),
        'tcpi': tcpi.quantize(_Q4) if tcpi is not None else None,
    }


# --------------------------------------------------------------- PV curve (planned value)
def _accrued_fraction(start: Optional[date], end: Optional[date], as_of: date,
                      resolved: ResolvedCalendar) -> Decimal:
    """Fraction of a cost item earned by ``as_of`` — linear over its working days."""
    if not start or not end:
        # No span: treat as fully planned on/after its (single) start, else 0.
        if start and as_of >= start:
            return Decimal('1')
        return Decimal('1') if not start else Decimal('0')
    if as_of < start:
        return Decimal('0')
    if as_of >= end:
        return Decimal('1')
    total = working_days_between(start, end, resolved)
    done = working_days_between(start, as_of, resolved)
    return (Decimal(done) / Decimal(total)) if total else Decimal('1')


def planned_value(line_items: List[dict], as_of: date, resolved: ResolvedCalendar) -> Decimal:
    """
    Cumulative PV (BCWS) at ``as_of``. ``line_items`` = [{amount, start, end}],
    where ``amount`` is the line's base-currency planned cost and start/end are
    its schedule-task span (or None to count it as fully planned).
    """
    total = Decimal('0')
    for it in line_items:
        frac = _accrued_fraction(it.get('start'), it.get('end'), as_of, resolved)
        total += _d(it.get('amount')) * frac
    return total


def earned_schedule_days(line_items: List[dict], ev, as_of: date,
                         project_start: date, horizon_end: date,
                         resolved: ResolvedCalendar) -> int:
    """
    Earned-schedule SV in working days (+ve = ahead, −ve = behind).

    Walks the planned-value curve from ``project_start`` to ``horizon_end`` to
    find the date ES where cumulative PV first reaches the current EV, then
    returns the signed working-day gap between ``as_of`` and ES.
    """
    ev = _d(ev)
    if ev <= 0:
        return 0
    es_date = None
    for d in working_days_in_range(project_start, horizon_end, resolved):
        if planned_value(line_items, d, resolved) >= ev:
            es_date = d
            break
    if es_date is None:
        es_date = horizon_end
    # signed working-day difference: es_date after as_of => ahead (+)
    if es_date == as_of:
        return 0
    if es_date > as_of:
        return working_days_between(as_of, es_date, resolved) - 1
    return -(working_days_between(es_date, as_of, resolved) - 1)
