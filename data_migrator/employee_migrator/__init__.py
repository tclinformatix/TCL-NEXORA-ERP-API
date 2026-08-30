"""
Employee back-fill and resolution.

Runs before every other module: each old document carries a ``created_by`` (and
usually a requester, an approver and a modifier), and Nexora will not accept a
document whose author it cannot name.

- ``actor_scanner``    — find every employee reference in the old database
- ``employee_resolver``— the single lookup every other migrator uses
- ``hrm_backfill``     — create the missing people in HRM, then sync them back
"""
from .actor_scanner import ActorScanner, OldEmployeeDirectory
from .employee_resolver import EmployeeResolver
from .hrm_backfill import HRMBackfill

__all__ = [
    'ActorScanner',
    'OldEmployeeDirectory',
    'EmployeeResolver',
    'HRMBackfill',
]
