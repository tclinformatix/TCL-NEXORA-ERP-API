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
    code = models.CharField(max_length=50, unique=True)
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

    def __str__(self):
        return f"Warehouse:{self.code} - {self.name} | Project: {self.project.project_name if self.project else ''} | Cost Center: {self.cost_center.cost_center_name if self.cost_center else ''}"

class BinLocation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.CASCADE, related_name="bins")
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ("warehouse", "code")

    def __str__(self):
        return f"Bin Location: {self.warehouse.code}/{self.code} (Warehouse code/Bin Code) | Name: {self.name}"

