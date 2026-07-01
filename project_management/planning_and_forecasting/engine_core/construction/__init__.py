"""
engine_core.construction — pure-function construction billing & progress math.

Stateless helpers consumed by the Phase 11 services (no I/O beyond reads; callers
persist the results). Populated chunk-by-chunk:
  physical_evm.py  — BOQ-quantity physical % and earned value (D1)
  ipc.py           — compute_ipc (gross/escalation/retention/recovery/tax → net) (E2)
  ra_bill.py       — compute_ra_bill (gross − recovery − retention − advance − ait + vat) (I2)
  escalation.py    — formula-based price escalation per period (E1)
  retention.py     — retention held/released balances (E1)
"""
