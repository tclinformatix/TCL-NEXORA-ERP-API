import uuid

from snapshot.models import CompanyModelSnapShot

from django.db import models, transaction
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey

class SubsidiaryEntityType(models.TextChoices):
    SUPPLIER    = "SUPPLIER",    "Supplier"
    CUSTOMER    = "CUSTOMER",    "Customer"
    EMPLOYEE    = "EMPLOYEE",    "Employee"
    PROJECT     = "PROJECT",     "Project"
    EQUIPMENT   = "EQUIPMENT",   "Equipment"
    FIXED_ASSET = "FIXED_ASSET", "Fixed Asset"
    # Warehouse is a location (not a party) sub-ledger dimension — used to break the
    # inventory control account down per warehouse for inventory-movement vouchers.
    WAREHOUSE   = "WAREHOUSE",   "Warehouse"

class SubsidiaryEntity(models.Model):
    """
    One unified entity registry row for ANY subledger target:
    Supplier, Customer, Employee, Project, Equipment.
    Accounting will always reference this model, not the source models directly.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # company scoped
    company = models.ForeignKey(
        CompanyModelSnapShot,
        on_delete=models.PROTECT,
        related_name="subsidiary_entities"
    )
    
    entity_type = models.CharField(max_length=20, choices=SubsidiaryEntityType.choices)

    # Generic link to operational object (Supplier/Employee/Project/etc.)
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT)
    object_id = models.CharField(max_length=64)  # supports UUID/int as string
    entity_object = GenericForeignKey("content_type", "object_id")
    
    code = models.CharField(max_length=50, blank=True, default="")
    display_name = models.CharField(max_length=255, blank=True, default="")
    
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["company", "entity_type"]),
            models.Index(fields=["company", "code"]),
            models.Index(fields=["company", "display_name"]),
            models.Index(fields=["content_type", "object_id"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "entity_type", "content_type", "object_id"],
                name="uq_subentity_company_type_object"
            )
        ]
        verbose_name="Subsidiary Entity"
        verbose_name_plural="Subsidiary Entities"

    def __str__(self) -> str:
        label = self.display_name or self.code or str(self.id)
        return f"Subsidiary Entity: {self.entity_type}: {label} | Company: {self.company.company_name}"

    _CODE_PREFIXES = {
        SubsidiaryEntityType.SUPPLIER: "SUP",
        SubsidiaryEntityType.CUSTOMER: "CUST",
        SubsidiaryEntityType.EMPLOYEE: "EMP",
        SubsidiaryEntityType.PROJECT: "PRJ",
        SubsidiaryEntityType.EQUIPMENT: "EQP",
        SubsidiaryEntityType.FIXED_ASSET: "FAS",
        SubsidiaryEntityType.WAREHOUSE: "WH",
    }

    def save(self, *args, **kwargs):
        if self._state.adding and not self.code:
            self.code = self.generate_code(self.company, self.entity_type)
        super().save(*args, **kwargs)

    @classmethod
    def generate_code(cls, company, entity_type: str) -> str:
        """
        Returns the next unique code, e.g. "SUP-0001", scoped per company + entity_type.
        Thread-safe: select_for_update prevents duplicates on concurrent creates.
        """
        with transaction.atomic():
            prefix = cls._CODE_PREFIXES.get(entity_type, entity_type[:3])
            full_prefix = f"{prefix}-"

            last = (
                cls.objects.select_for_update()
                .filter(company=company, entity_type=entity_type, code__startswith=full_prefix)
                .order_by("-code")
                .first()
            )
            if last:
                try:
                    seq = int(last.code.rsplit("-", 1)[-1]) + 1
                except (ValueError, IndexError):
                    seq = 1
            else:
                seq = 1

            return f"{full_prefix}{seq:04d}"

class SubLedgerStrictness(models.TextChoices):
    OPTIONAL = "OPTIONAL", "Optional"
    REQUIRED = "REQUIRED", "Required"
    
class AccountSubLedgerPolicy(models.Model):
    """
    Defines if an Account requires/permits subsidiary ledger tagging and what type(s).
    You can configure policies per company because you support multiple COA contexts.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(
        CompanyModelSnapShot,
        on_delete=models.PROTECT,
        related_name="account_subledger_policies"
    )
    account = models.ForeignKey(
        "accounting.Account",
        on_delete=models.PROTECT,
        related_name="subledger_policies"
    )
    strictness = models.CharField(
        max_length=10,
        choices=SubLedgerStrictness.choices,
        default=SubLedgerStrictness.OPTIONAL,
    )
    
    # If empty => allow ANY entity type (not recommended for AP/AR)
    allow_supplier    = models.BooleanField(default=False)
    allow_customer    = models.BooleanField(default=False)
    allow_employee    = models.BooleanField(default=False)
    allow_project     = models.BooleanField(default=False)
    allow_equipment   = models.BooleanField(default=False)
    allow_fixed_asset = models.BooleanField(default=False)
    allow_warehouse   = models.BooleanField(default=False)

    is_active = models.BooleanField(default=True)
    
    class Meta:
        indexes = [
            models.Index(fields=["company", "account"]),
            models.Index(fields=["company", "is_active"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "account"],
                name="uq_policy_company_account"
            )
        ]
        verbose_name="Account Sub-Ledger Policy"
        verbose_name_plural="Account Sub-Ledger Policies"

    
    def allowed_types(self) -> set[str]:
        allowed = set()
        if self.allow_supplier:
            allowed.add(SubsidiaryEntityType.SUPPLIER)
        if self.allow_customer:
            allowed.add(SubsidiaryEntityType.CUSTOMER)
        if self.allow_employee:
            allowed.add(SubsidiaryEntityType.EMPLOYEE)
        if self.allow_project:
            allowed.add(SubsidiaryEntityType.PROJECT)
        if self.allow_equipment:
            allowed.add(SubsidiaryEntityType.EQUIPMENT)
        if self.allow_fixed_asset:
            allowed.add(SubsidiaryEntityType.FIXED_ASSET)
        if self.allow_warehouse:
            allowed.add(SubsidiaryEntityType.WAREHOUSE)
        return allowed

    def validate_entity(self, entity: "SubsidiaryEntity") -> None:
        if not self.is_active:
            return

        if entity.company.id != self.company.id:
            raise ValidationError("Subsidiary entity company must match the journal entry company.")

        allowed = self.allowed_types()
        if allowed and entity.entity_type not in allowed:
            raise ValidationError(
                f"Subsidiary entity type {entity.entity_type} is not allowed for this account policy."
            )