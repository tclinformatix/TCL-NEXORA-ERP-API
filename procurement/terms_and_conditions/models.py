from django.db import models
from supplier_management.models import Supplier
from snapshot.models import EmployeeModelSnapshot,CompanyModelSnapShot

class TermsandConditions(models.Model):
    company = models.ForeignKey(CompanyModelSnapShot,on_delete=models.PROTECT)
    title = models.CharField(max_length=200,null=False,blank=False)
    terms_and_conditions = models.TextField(null=False, blank=False)
    for_supplier = models.ManyToManyField(
        Supplier, blank=True,
        related_name='terms_and_conditions',
        help_text="Suppliers this T&C applies to. Leave empty for a global T&C."
    )
    is_active = models.BooleanField(null=False, blank=False, default=True)

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_terms'
    )

    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_terms'
    )

    class Meta:
        verbose_name = "Terms and Conditions"
        verbose_name_plural = "Terms and Conditions"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['created_at']),
            models.Index(fields=['is_active']),
        ]

    def __str__(self):
        if self.pk and self.for_supplier.exists():
            supplier_names = ', '.join(
                self.for_supplier.values_list('supplier_name', flat=True)
            )
            return f"Terms and Condition {self.pk} | Suppliers: {supplier_names}"
        return f"Terms and Condition {self.pk} | Global"