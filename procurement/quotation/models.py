import uuid
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

from ..purchase_order.models import RequisitionRaisedForPO, PurchaseOrder
from supplier_management.models import Supplier
from snapshot.models import EmployeeModelSnapshot


class RFQStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PUBLISHED = 'PUBLISHED', 'Published'
    CANCELLED = 'CANCELLED', 'Cancelled'


class RequestForQuotation(models.Model):

    # Primary Key
    id = models.UUIDField(
        null=False, blank=False, default=uuid.uuid4,
        primary_key=True, editable=False
    )

    # RFQ Number — auto-generated on first save()
    # Format when raised_requisition_for_po: {project_prefix}-RFQ-{YYMMDD}-{serial}
    # Format when po:                        {po_no}-RFQ-{YYMMDD}-{serial}
    rfq_no = models.CharField(null=False, blank=False, max_length=120, unique=True)

    # Source — exactly one must be set; enforced in clean()
    raised_requisition_for_po = models.ForeignKey(
        RequisitionRaisedForPO, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='rfqs'
    )
    po = models.ForeignKey(
        PurchaseOrder, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='rfqs'
    )

    # Invited suppliers
    selected_suppliers = models.ManyToManyField(
        Supplier, blank=True,
        related_name='request_for_quotations'
    )

    deadline = models.DateField(null=False, blank=False)
    notes = models.TextField(null=True, blank=True)

    status = models.CharField(
        null=False, blank=False, max_length=20,
        choices=RFQStatus.choices, default=RFQStatus.DRAFT
    )

    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_rfqs'
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_rfqs'
    )

    class Meta:
        verbose_name = 'Request For Quotation'
        verbose_name_plural = 'Requests For Quotation'
        ordering = ['-created_at', '-rfq_no']
        indexes = [
            models.Index(fields=['rfq_no']),
            models.Index(fields=['status']),
            models.Index(fields=['deadline']),
            models.Index(fields=['created_at']),
        ]

    def clean(self):
        errors = {}

        # Exactly one source must be linked
        has_req = bool(self.raised_requisition_for_po_id)
        has_po = bool(self.po_id)

        if not has_req and not has_po:
            msg = 'Either a Raised Requisition for PO or a Purchase Order must be linked — both cannot be empty.'
            errors['raised_requisition_for_po'] = msg
            errors['po'] = msg

        if has_req and has_po:
            msg = 'Only one source can be linked — set either Raised Requisition for PO or Purchase Order, not both.'
            errors['raised_requisition_for_po'] = msg
            errors['po'] = msg

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.rfq_no:
            self.rfq_no = self._generate_rfq_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_rfq_no(self):
        """
        Generate RFQ number with a daily serial.

        Requisition source : {project_prefix}-RFQ-{YYMMDD}-{serial}
          project_prefix is extracted from the requisition_no string
          (format: {PREFIX}-REQ-{DATE}-{SERIAL})

        PO source          : {po_no}-RFQ-{YYMMDD}-{serial}
        """
        date_str = timezone.now().strftime('%y%m%d')

        if self.raised_requisition_for_po_id:
            req_no_str = self.raised_requisition_for_po.requisition_no.requisition_no
            # Extract the project prefix that sits before '-REQ-'
            project_prefix = req_no_str.split('-REQ-')[0] if '-REQ-' in req_no_str else req_no_str
            base = f'{project_prefix}-RFQ-{date_str}'
        else:
            base = f'{self.po.po_no}-RFQ-{date_str}'

        # Append an incrementing serial to guarantee uniqueness within the same day
        last = (
            RequestForQuotation.objects
            .filter(rfq_no__startswith=f'{base}-')
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.rfq_no.rsplit('-', 1)[-1]) + 1
            except ValueError:
                serial = 1
        else:
            serial = 1

        return f'{base}-{serial}'

    def __str__(self):
        return f"RFQ: {self.rfq_no} | Status: {self.get_status_display()}"

class SupplierQuotationStatus(models.TextChoices):
    PENDING='PENDING','Pending'
    VIEWED='VIEWED','Viewed'
    SUBMITTED='SUBMITTED','Submitted'
    CANCELLED='CANCELLED','Cancelled'

class SupplierQuotation(models.Model):
    rfq=models.ForeignKey(RequestForQuotation,null=False,blank=False,on_delete=models.PROTECT)
    supplier=models.ForeignKey(Supplier,null=False,blank=False,on_delete=models.PROTECT)
    
    quotation_status=models.CharField(max_length=20,null=False,blank=False,choices=SupplierQuotationStatus.choices,default=SupplierQuotationStatus.PENDING)
    
    # Supplier end data
    quotation_date=models.DateField(null=False,blank=False,auto_now_add=True)
    validity_date=models.DateField(null=False,blank=False)
    
    
    