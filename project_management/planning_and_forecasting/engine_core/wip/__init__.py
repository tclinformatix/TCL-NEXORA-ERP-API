"""
engine_core.wip — pure-function WIP estimate & report math.

Stateless helpers consumed by the Phase 11 WIP services (no I/O; callers persist).
Populated chunk-by-chunk:
  methods.py  — revised-estimate methods: percentage-complete, units-complete,
                cost-to-finish (G1).
  report.py   — WIP report assembly: contract value, revenue received, original &
                revised estimate, billed-to-date, % complete, costs-to-date, and
                over/under-billing (G2).
"""
