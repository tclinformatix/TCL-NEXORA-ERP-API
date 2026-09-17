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

class SummaryStatus(models.TextChoices):

    PENDING = "PENDING", "Pending"
    SUCCESS = "SUCCESS", "Success"
    FALLBACK = "FALLBACK", "Fallback"   # LLM output failed the figure check; a template line was saved
    FAILED = "FAILED", "Failed"         # nothing could be generated; previous particulars are kept
    MANUAL = "MANUAL", "Edited manually"  # a person rewrote the particulars; only a per-row run replaces them

class DailyRequisitionSummaryHeaderQuerySet(models.QuerySet):

    def with_line_items(self):
        """
        A header only belongs on the top sheet while it holds at least one line item.
        One left behind after its last line was deleted must not show as a blank row.
        """
        return self.filter(models.Exists(
            DailyRequisitionSummaryLineItem.objects.filter(summary_header=models.OuterRef('pk'))
        ))

    def without_line_items(self):
        return self.exclude(models.Exists(
            DailyRequisitionSummaryLineItem.objects.filter(summary_header=models.OuterRef('pk'))
        ))


class DailyRequisitionSummaryHeader(models.Model):

    objects = DailyRequisitionSummaryHeaderQuerySet.as_manager()

    date = models.DateField()
    project = models.ForeignKey(Project,on_delete=models.PROTECT)
    particulars = models.TextField(null=True,blank=True) # AI generated summary
    total_requisition_amount =  models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    alread_paid_amount =  models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    total_requisition_due_amount =  models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),])
    remarks = models.TextField(null=True,blank=True)
    is_summarized = models.BooleanField(default=False)
    summary_status = models.CharField(max_length=10, choices=SummaryStatus.choices, default=SummaryStatus.PENDING)
    # sha256 of the facts + prompt version + model the particulars were generated from;
    # a re-run skips the header when nothing it was built from has changed.
    summary_fingerprint = models.CharField(max_length=64, null=True, blank=True)
    summarized_at = models.DateTimeField(null=True, blank=True)
    # Bumped whenever a line item is added, changed or removed, so the UI can tell
    # which summaries are out of date without rebuilding the facts.
    lines_updated_at = models.DateTimeField(null=True, blank=True)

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

    # Quantity put on today's sheet; may be less than the requisition line asked for.
    # amount follows it: staged_quantity × unit_price.
    staged_quantity = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,null=True,blank=True,validators=[MinValueValidator(0),])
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
            models.Index(fields=["summary_header", "header_type"]),
        ]

    def __str__(self):
        return f"Daily Requisition Summary Line Item for header type: {self.header_type} and for requisition line: {self.requisition_line.line_no}"



