from uuid import uuid4
from django.db import models

from project_management.models import Project
from cost_center.models import CostCenter


class Warehouse(models.Model):
    WAREHOUSE_TYPES = [
        ("CENTRAL", "Central Warehouse"),
        ("SITE", "Project Site Store"),
        ("PLANT", "Production Plant (RMC/Asphalt)"),
        ("YARD", "Yard / Depot"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    code = models.CharField(max_length=50, unique=True, blank=True)
    name = models.CharField(max_length=255)
    warehouse_type = models.CharField(max_length=20, choices=WAREHOUSE_TYPES, default="CENTRAL")

    project = models.ForeignKey(
        Project, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="warehouses"
    )
    cost_center = models.ForeignKey(
        CostCenter, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="warehouses"
    )

    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Warehouse"
        verbose_name_plural = "Warehouses"
        ordering = ["name"]

    def generate_code(self):
        prefix = "WH-"
        existing_nums = []
        for wh in Warehouse.objects.exclude(pk=self.pk):
            if wh.code.startswith(prefix):
                suffix = wh.code[len(prefix):]
                if suffix.isdigit():
                    existing_nums.append(int(suffix))
        next_num = max(existing_nums) + 1 if existing_nums else 1
        candidate = f"{prefix}{next_num:03d}"
        while Warehouse.objects.filter(code=candidate).exclude(pk=self.pk).exists():
            next_num += 1
            candidate = f"{prefix}{next_num:03d}"
        return candidate

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self.generate_code()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Warehouse: {self.code} - {self.name} | Project: {self.project.project_name if self.project else '-'} | Cost Center: {self.cost_center.cost_center_name if self.cost_center else '-'}"


class BinLocation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.CASCADE, related_name="bins")
    code = models.CharField(max_length=50, blank=True)
    name = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ("warehouse", "code")
        verbose_name = "Bin Location"
        verbose_name_plural = "Bin Locations"
        ordering = ["warehouse", "code"]

    def generate_code(self):
        prefix = f"{self.warehouse.code}-BIN-"
        existing_nums = []
        for bl in BinLocation.objects.filter(warehouse=self.warehouse).exclude(pk=self.pk):
            if bl.code.startswith(prefix):
                suffix = bl.code[len(prefix):]
                if suffix.isdigit():
                    existing_nums.append(int(suffix))
        next_num = max(existing_nums) + 1 if existing_nums else 1
        candidate = f"{prefix}{next_num:03d}"
        while BinLocation.objects.filter(warehouse=self.warehouse, code=candidate).exclude(pk=self.pk).exists():
            next_num += 1
            candidate = f"{prefix}{next_num:03d}"
        return candidate

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self.generate_code()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Bin Location: {self.warehouse.code}/{self.code} | Name: {self.name}"

