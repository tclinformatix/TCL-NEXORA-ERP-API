from __future__ import annotations

from typing import Optional,Any
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction

from ..models import *

from accounting.models import JournalEntry

class ResolversAndValidators:
    
    def __init__(self):
        pass
    
    def resolve_subsidiary_entity(self,*,company,entity_type: str,obj: Any,code: str = "",display_name: str = "") -> SubsidiaryEntity:
        """
        Returns a SubsidiaryEntity row for a domain object (Supplier/Customer/Employee/Project/Equipment).
        Creates if missing. Keeps cached code/display_name updated.
        """
        ct = ContentType.objects.get_for_model(obj.__class__)
        object_id = str(obj.pk)
        
        defaults = {
            "code": code or getattr(obj, "code", "") or getattr(obj, "supplier_code", "") or "",
            "display_name": display_name or getattr(obj, "name", "") or getattr(obj, "full_name", "") or str(obj),
            "is_active": True,
        }
        
        entity, created = SubsidiaryEntity.objects.update_or_create(
            company=company,
            entity_type=entity_type,
            content_type=ct,
            object_id=object_id,
            defaults=defaults
        )
        return entity
    
    def resolve_warehouse_subsidiary(self, company, warehouse) -> Optional[SubsidiaryEntity]:
        """
        Return the WAREHOUSE SubsidiaryEntity for a warehouse (create-or-get), so inventory
        vouchers can break the inventory control account down per warehouse. Best-effort:
        returns None on any failure so it NEVER blocks posting. `company` comes from the
        document (Warehouse has no company FK).
        """
        if not company or not warehouse:
            return None
        try:
            return self.resolve_subsidiary_entity(
                company=company,
                entity_type=SubsidiaryEntityType.WAREHOUSE,
                obj=warehouse,
                code=getattr(warehouse, "code", "") or "",
                display_name=getattr(warehouse, "name", "") or str(warehouse),
            )
        except Exception:
            return None

    def resolve_project_subsidiary(self, company, project) -> Optional[SubsidiaryEntity]:
        """
        Return the PROJECT SubsidiaryEntity for a project (create-or-get), so cost vouchers can
        break an expense/asset account down per project. Best-effort: returns None on any failure
        so it NEVER blocks posting. `company` comes from the document.
        """
        if not company or not project:
            return None
        try:
            return self.resolve_subsidiary_entity(
                company=company,
                entity_type=SubsidiaryEntityType.PROJECT,
                obj=project,
                code=getattr(project, "project_code", "") or "",
                display_name=getattr(project, "project_name", "") or str(project),
            )
        except Exception:
            return None

    def resolve_employee_subsidiary(self, company, employee) -> Optional[SubsidiaryEntity]:
        """
        Return the EMPLOYEE SubsidiaryEntity for an employee snapshot (create-or-get), so payroll,
        loan and advance vouchers can break the salary-payable / loan-receivable / advance control
        accounts down per employee. Best-effort: returns None on any failure, matching the project
        and warehouse resolvers above.

        NOTE for payroll callers: the employee control accounts carry a REQUIRED sub-ledger policy,
        so a None here becomes an untagged line that fails opaquely inside PostingEngine. Payroll
        posting goes through payroll_accounting.utils.employee_subsidiary_resolver, which turns a
        None into a ValidationError naming the employee. `company` comes from the document.
        """
        if not company or not employee:
            return None
        try:
            return self.resolve_subsidiary_entity(
                company=company,
                entity_type=SubsidiaryEntityType.EMPLOYEE,
                obj=employee,
                code=getattr(employee, "employee_id", "") or "",
                display_name=getattr(employee, "employee_full_name", "") or str(employee),
            )
        except Exception:
            return None

    def get_account_subledger_policy(self,company, account) -> Optional[AccountSubLedgerPolicy]:
        return AccountSubLedgerPolicy.objects.filter(
            company=company,
            account=account,
            is_active=True
        ).first()
    
    def validate_journal_entry_subledger(self, entry: JournalEntry) -> None:
        """
        Run this right before POSTING.
        Ensures that REQUIRED policies are satisfied for every line.
        """
        if entry.status not in ["DRAFT", "SUBMITTED", "RESUBMITTED"]:
            # You can decide which statuses are allowed to validate from
            pass
        
        lines = entry.lines.select_related("account", "subsidiary_entity").all()
        
        for line in lines:
            policy = self.get_account_subledger_policy(entry.company, line.account)
            if not policy:
                continue

            # `subsidiary_entity` is nullable — reading `.id` off it raised
            # AttributeError instead of the ValidationError this is meant to
            # produce. Use the FK id column, which is None when untagged.
            if policy.strictness == SubLedgerStrictness.REQUIRED and not line.subsidiary_entity_id:
                raise ValidationError(
                    f"Line {line.line_no}: account {line.account.id} requires a subsidiary entity."
                )

            if line.subsidiary_entity_id:
                policy.validate_entity(line.subsidiary_entity)
                if not line.subsidiary_entity.is_active:
                    raise ValidationError(f"Line {line.line_no}: subsidiary entity is inactive.")

