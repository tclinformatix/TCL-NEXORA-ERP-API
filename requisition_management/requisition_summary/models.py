from django.db import models
from ..models import (RequisitionLineItem)
from system_manager.utils.model_utils import ModelSettings
from django.core.validators import MinValueValidator
from project_management.models import Project

class RequisitionSummaryHeader(models.TextChoices):

    DISEL = "DISEL", "Disel"
    SUB_CONTRACTOR_FOODING = "SUB_CONTRACTOR_FOODING", "Sub Contractor Fooding"
    BOQ_ITEM = "BOQ_ITEM", "BOQ Item"
    STAFF_MESS_FOODING = "STAFF_MESS_FOODING", "Staff Mess Fooding"
    OVERHEAD = "OVERHEAD", "Overhead"

class DailyRequisitionSummary(models.Model):

    header_type = models.CharField(max_length=50, choices=RequisitionSummaryHeader.choices)
    requisition_line = models.ForeignKey(RequisitionLineItem,on_delete=models.PROTECT)

    date = models.DateField()
    amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    paid = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    due = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    approved_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    remarks = models.TextField(null=True,blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["date"]),
            models.Index(fields=["header_type"]),
            models.Index(fields=["date", "header_type"]),
        ]

    def __str__(self):
        return f"Daily Requisition Summary for header {self.header_type} for requisition line: {self.requisition_line.line_no}"


class DailyRequisitionSummaryTopSheet(models.Model):

    date = models.DateField()
    project = models.ForeignKey(Project,on_delete=models.PROTECT)
    particulars = models.TextField() # AI generated summary
    total_requisition_amount =  models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    paid_amount =  models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    due_amount =  models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    remarks = models.TextField()

    class Meta:
        indexes = [
            models.Index(fields=["date"]),
            models.Index(fields=["project", "date"]),
        ]

    def __str__(self):
        return f"Daily Requisition Summary Top Sheet. Date: {self.date.strftime("%d %m %y")}"
