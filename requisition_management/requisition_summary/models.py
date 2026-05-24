from django.db import models
from ..models import (RequisitionLineItem)
from system_manager.utils.model_utils import ModelSettings
from django.core.validators import MinValueValidator
from project_management.models import Project
from snapshot.models import EmployeeModelSnapshot

class RequisitionSummaryHeader(models.TextChoices):

    DISEL = "FUEL", "Fuel"
    SUB_CONTRACTOR_FOODING = "SUB_CONTRACTOR_FOODING", "Sub Contractor Fooding"
    BOQ_ITEM = "BOQ_ITEM", "BOQ Item"
    STAFF_MESS_FOODING = "STAFF_MESS_FOODING", "Staff Mess Fooding"
    OVERHEAD = "OVERHEAD", "Overhead"

class DailyRequisitionSummaryHeader(models.Model):

    date = models.DateField()
    project = models.ForeignKey(Project,on_delete=models.PROTECT)
    particulars = models.TextField(null=True,blank=True) # AI generated summary
    total_requisition_amount =  models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    alread_paid_amount =  models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    total_requisition_due_amount =  models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    remarks = models.TextField(null=True,blank=True)
    is_summarized = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["date"]),
            models.Index(fields=["project", "date"]),
        ]

    def __str__(self):
        return f"Daily Requisition Summary Header. Date: {self.date}"

class DailyRequisitionSummaryLineItem(models.Model):

    summary_header = models.ForeignKey(DailyRequisitionSummaryHeader,on_delete=models.PROTECT,related_name='summary_header')
    header_type = models.CharField(max_length=50, choices=RequisitionSummaryHeader.choices)
    requisition_line = models.ForeignKey(RequisitionLineItem,on_delete=models.PROTECT,related_name='summary_header')

    amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    paid = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    due = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    approved_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    remarks = models.TextField(null=True,blank=True)
    added_by = models.ForeignKey(EmployeeModelSnapshot,null=True,blank=True,on_delete=models.PROTECT)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["header_type"]),
        ]

    def __str__(self):
        return f"Daily Requisition Summary Line Item for header type: {self.header_type} and for requisition line: {self.requisition_line.line_no}"



