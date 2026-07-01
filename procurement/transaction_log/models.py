import uuid
from django.db import models
from snapshot.models import EmployeeModelSnapshot


class TransactionType(models.TextChoices):
    RAISED_FOR_PO           = 'RAISED_FOR_PO',         'Raised for PO'
    RFQ_RAISED_FROM_REQ     = 'RFQ_RAISED_FROM_REQ',   'RFQ Raised from Requisition'
    RFQ_RAISED_FROM_PO      = 'RFQ_RAISED_FROM_PO',    'RFQ Raised from PO'
    RFQ_PUBLISHED           = 'RFQ_PUBLISHED',         'RFQ Published'
    RFQ_CANCELLED           = 'RFQ_CANCELLED',         'RFQ Cancelled'
    QUOTATION_CREATED       = 'QUOTATION_CREATED',     'Supplier Quotation Created'
    QUOTATION_SUBMITTED     = 'QUOTATION_SUBMITTED',   'Supplier Quotation Submitted'
    QUOTATION_CANCELLED     = 'QUOTATION_CANCELLED',   'Supplier Quotation Cancelled'
    CS_CREATED              = 'CS_CREATED',            'Comparative Statement Created'
    LINE_AWARDED            = 'LINE_AWARDED',          'CS Line Awarded'
    CS_SUBMITTED            = 'CS_SUBMITTED',          'CS Submitted for Approval'
    CS_APPROVED             = 'CS_APPROVED',           'CS Approved'
    CS_REJECTED             = 'CS_REJECTED',           'CS Rejected'
    CS_CANCELLED            = 'CS_CANCELLED',          'CS Cancelled'
    PO_CREATED_DIRECT       = 'PO_CREATED_DIRECT',     'PO Created (Direct)'
    PO_CREATED_FROM_CS      = 'PO_CREATED_FROM_CS',    'PO Created from CS'
    PO_SUBMITTED            = 'PO_SUBMITTED',          'PO Submitted for Approval'
    PO_APPROVED             = 'PO_APPROVED',           'PO Approved'
    PO_REJECTED             = 'PO_REJECTED',           'PO Rejected Back to Draft'
    PO_SUPPLIER_ASSIGNED    = 'PO_SUPPLIER_ASSIGNED',  'Supplier Assigned to PO'
    PO_CANCELLED            = 'PO_CANCELLED',          'PO Cancelled'
    PO_CLOSED               = 'PO_CLOSED',             'PO Closed'
    BILL_CREATED            = 'BILL_CREATED',          'Vendor Bill Created'
    BILL_UPDATED            = 'BILL_UPDATED',          'Vendor Bill Updated'
    BILL_SUBMITTED          = 'BILL_SUBMITTED',        'Vendor Bill Submitted for Approval'
    BILL_POSTED             = 'BILL_POSTED',           'Vendor Bill Posted to AP'
    BILL_REJECTED           = 'BILL_REJECTED',         'Vendor Bill Rejected'
    BILL_REVERSED           = 'BILL_REVERSED',         'Vendor Bill Reversed'
    # ── Phase 11 — subcontractor RA bills on existing AP rails (hybrid) ──────────
    SUBCONTRACT_RA_POSTED   = 'SUBCONTRACT_RA_POSTED', 'Subcontractor RA Bill Posted to AP'
    SUBCONTRACT_RA_PAID     = 'SUBCONTRACT_RA_PAID',   'Subcontractor RA Bill Paid'
    SUBCONTRACT_RA_REVERSED = 'SUBCONTRACT_RA_REVERSED', 'Subcontractor RA Bill Reversed'


class ProcurementTransactionLog(models.Model):
    """
    Timestamped event log for the procurement chain.

    Records every significant procurement action from RequisitionRaisedForPO creation
    through RFQ → CS → PO. All chain FKs are nullable and use SET_NULL so that
    cancelled/deleted procurement objects do not orphan log rows.

    Use TransactionLogUtils.log() (static helper) to create entries — it silently
    swallows exceptions so a logging failure can never roll back a procurement transaction.
    """

    id = models.UUIDField(
        null=False, blank=False, default=uuid.uuid4,
        primary_key=True, editable=False
    )

    transaction_type = models.CharField(
        max_length=40, null=False, blank=False,
        choices=TransactionType.choices,
        help_text="Type of procurement event that occurred"
    )

    # ── Procurement chain references ─────────────────────────────────────────────
    # All use SET_NULL so the log survives deletion of any procurement object.
    # Link whichever chain objects are relevant to the event.
    raised_for_po = models.ForeignKey(
        'procurement.RequisitionRaisedForPO',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='transaction_logs'
    )
    rfq = models.ForeignKey(
        'procurement.RequestForQuotation',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='transaction_logs'
    )
    supplier_quotation = models.ForeignKey(
        'procurement.SupplierQuotation',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='transaction_logs'
    )
    comparison = models.ForeignKey(
        'procurement.SupplierQuotationComparison',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='transaction_logs'
    )
    purchase_order = models.ForeignKey(
        'procurement.PurchaseOrder',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='transaction_logs'
    )
    vendor_bill = models.ForeignKey(
        'procurement.VendorBill',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='transaction_logs'
    )

    # ── Event details ─────────────────────────────────────────────────────────────
    description = models.TextField(null=False, blank=False)
    performed_by = models.ForeignKey(
        EmployeeModelSnapshot,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='procurement_transaction_logs'
    )
    performed_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    metadata = models.JSONField(
        null=True, blank=True,
        help_text="Extra context: old/new status, supplier names, PO numbers, etc."
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        verbose_name = 'Procurement Transaction Log'
        verbose_name_plural = 'Procurement Transaction Logs'
        ordering = ['-performed_at']
        indexes = [
            models.Index(fields=['transaction_type']),
            models.Index(fields=['raised_for_po']),
            models.Index(fields=['rfq']),
            models.Index(fields=['purchase_order']),
            models.Index(fields=['comparison']),
            models.Index(fields=['performed_at']),
        ]

    def __str__(self):
        actor = self.performed_by.employee_full_name if self.performed_by_id else 'System'
        return (
            f"[{self.get_transaction_type_display()}] "
            f"by {actor} at {self.performed_at:%Y-%m-%d %H:%M}"
        )
