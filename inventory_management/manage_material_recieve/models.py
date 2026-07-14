import uuid
from decimal import Decimal, ROUND_HALF_UP
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

from snapshot.models import EmployeeModelSnapshot
from accounting.models import Currency
from procurement.purchase_order.models import PurchaseOrder
from system_manager.utils.model_utils import ModelSettings

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class GoodsReceiptNoteStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    # legacy — no longer reachable (inline inspection replaced by receive-to-quarantine + QC).
    # Retained for historical rows / migration safety.
    PENDING_INSPECTION = 'PENDING_INSPECTION', 'Pending Inspection'
    INSPECTED = 'INSPECTED', 'Inspected'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'
    REVERSED = 'REVERSED', 'Reversed'


class LandedCostAllocationMethod(models.TextChoices):
    EXPLICIT = 'EXPLICIT', 'Explicit per line (each line bears its own entered cost)'
    BY_VALUE = 'BY_VALUE', 'By goods value (spread header total by line value)'
    BY_QUANTITY = 'BY_QUANTITY', 'By quantity (spread header total by received qty)'


class GoodsReceiptNote(models.Model):

    # Primary Key
    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False,
        null=False, blank=False
    )

    # GRN Number — auto-generated on first save: {company}-GRN-{YYMMDD}-{serial}
    grn_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    # Linked PO — one PO can have multiple GRNs (partial deliveries)
    purchase_order = models.ForeignKey(
        PurchaseOrder, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='goods_receipt_notes',
    )

    # Supplier delivery document
    challan_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    # Receipt details
    receive_date = models.DateField(null=False, blank=False)
    received_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='received_grns'
    )

    # Destination warehouse
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='goods_receipt_notes',
    )

    # Status
    status = models.CharField(
        max_length=30, null=False, blank=False,
        choices=GoodsReceiptNoteStatus.choices,
        default=GoodsReceiptNoteStatus.DRAFT
    )

    # Transport & landing cost currency — applies to all line-level cost entries on this GRN
    transport_cost_currency = models.ForeignKey(
        Currency, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='grn_transport_currency'
    )
    transport_cost_exchange_rate = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=1,
        help_text="Exchange rate from transport cost currency to base currency"
    )

    # How transport/handling costs are capitalized across lines. EXPLICIT (default) makes
    # landed cost dynamic per item — a line with zero transport_cost bears no freight.
    landed_cost_allocation_method = models.CharField(
        max_length=20, null=False, blank=False,
        choices=LandedCostAllocationMethod.choices,
        default=LandedCostAllocationMethod.EXPLICIT,
    )

    # Header totals — rolled up automatically from line items
    total_transport_cost = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="Sum of transport_cost across all lines (in transport_cost_currency)"
    )
    total_transport_cost_base = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="total_transport_cost × exchange rate (in base currency)"
    )
    total_load_unload_cost = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="Sum of load_unload_cost across all lines (in transport_cost_currency)"
    )
    total_load_unload_cost_base = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="total_load_unload_cost × exchange rate (in base currency)"
    )

    # Inspection
    inspection_remarks = models.TextField(null=True, blank=True)
    inspected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='inspected_grns'
    )
    inspected_at = models.DateTimeField(null=True, blank=True)

    # Approval
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='approved_grns'
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    # Rejection
    rejected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='rejected_grns'
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)

    # Accounting integration — linked after GRN approval
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='grn_approvals',
        help_text='Auto-posted journal entry created on GRN approval (Dr Inventory / Cr AP)',
    )

    # Purchase payable tracking — linked after GRN approval (string ref avoids circular import)
    purchase_payable = models.OneToOneField(
        'procurement.PurchasePayableRecord', null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='grn_document',
        help_text='System-created payable record linking this GRN to supplier AP',
    )

    # Total inventory value posted to GL at time of approval (base currency, landed cost basis)
    grn_value_base = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text='Total inventory value posted to GL in base currency (IAS 2 landed cost)',
    )

    # Reversal tracking — original GRN stays APPROVED; is_reversed=True marks it as reversed
    is_reversed = models.BooleanField(
        default=False,
        help_text='True if this GRN has been reversed. Original record is preserved.',
    )
    reversal_of = models.ForeignKey(
        'self', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='reversals',
        help_text='Set on a reversal GRN to point to the original approved GRN',
    )

    # General remarks
    remarks = models.TextField(null=True, blank=True)

    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_grns'
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_grns'
    )

    class Meta:
        verbose_name = 'Goods Receipt Note'
        verbose_name_plural = 'Goods Receipt Notes'
        ordering = ['-created_at', '-grn_no']
        indexes = [
            models.Index(fields=['grn_no']),
            models.Index(fields=['status']),
            models.Index(fields=['purchase_order']),
            models.Index(fields=['receive_date']),
            models.Index(fields=['created_at']),
        ]

    def clean(self):
        errors = {}

        # QC inspection is now a separate document performed AFTER GRN approval
        # (receive-to-quarantine), so inspected_by is only meaningful for the
        # legacy inline INSPECTED status — not required for approval.
        if self.status == GoodsReceiptNoteStatus.INSPECTED and not self.inspected_by_id:
            errors['inspected_by'] = (
                'Inspected by must be set once the GRN has been inspected.'
            )

        if self.status == GoodsReceiptNoteStatus.APPROVED and not self.approved_by_id:
            errors['approved_by'] = 'Approved by must be set when approving a GRN.'

        if self.status == GoodsReceiptNoteStatus.REJECTED:
            if not self.rejection_reason:
                errors['rejection_reason'] = 'A rejection reason is required when rejecting a GRN.'
            if not self.rejected_by_id:
                errors['rejected_by'] = 'Rejected by must be set when rejecting a GRN.'

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.grn_no:
            self.grn_no = self._generate_grn_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_grn_no(self):
        """
        Generate GRN number: {company_short_name}-GRN-{YYMMDD}-{serial}

        Serial is company-scoped and continuously incrementing across all dates.
        Example: TCL-GRN-260519-1, TCL-GRN-260519-2
        """
        from snapshot.models import CompanyModelSnapShot

        date_str = timezone.now().strftime('%y%m%d')

        company_short_name = 'TCL'
        company_ref_id = getattr(self.received_by, 'company_reference_id', None)
        if company_ref_id:
            snapshot = (
                CompanyModelSnapShot.objects
                .filter(reference_id=company_ref_id)
                .values('company_short_name', 'company_name')
                .first()
            )
            if snapshot:
                company_short_name = (
                    snapshot['company_short_name']
                    or snapshot['company_name']
                    or 'TCL'
                )

        grn_prefix = f'{company_short_name}-GRN-'

        last = (
            GoodsReceiptNote.objects
            .filter(grn_no__startswith=grn_prefix)
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.grn_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        else:
            serial = 1

        return f'{grn_prefix}{date_str}-{serial}'

    def _recalculate_totals(self):
        """
        Roll up line-level transport and load/unload costs to the GRN header.
        Uses .update() to avoid re-triggering save()/full_clean().
        Called automatically from GoodsReceiptNoteLineItem.save() and .delete().
        """
        total_transport = _ZERO
        total_load_unload = _ZERO

        for line in self.line_items.all():
            total_transport += line.transport_cost or _ZERO
            total_load_unload += line.load_unload_cost or _ZERO

        rate = self.transport_cost_exchange_rate or Decimal('1')
        total_transport_base = (total_transport * rate).quantize(_THREE, rounding=ROUND_HALF_UP)
        total_load_unload_base = (total_load_unload * rate).quantize(_THREE, rounding=ROUND_HALF_UP)

        GoodsReceiptNote.objects.filter(pk=self.pk).update(
            total_transport_cost=total_transport,
            total_transport_cost_base=total_transport_base,
            total_load_unload_cost=total_load_unload,
            total_load_unload_cost_base=total_load_unload_base,
        )
        self.total_transport_cost = total_transport
        self.total_transport_cost_base = total_transport_base
        self.total_load_unload_cost = total_load_unload
        self.total_load_unload_cost_base = total_load_unload_base

    def __str__(self):
        po_no = self.purchase_order.po_no if self.purchase_order_id else 'N/A'
        return f"GRN: {self.grn_no} | PO: {po_no} | Status: {self.get_status_display()}"


class GoodsReceiptNoteLineItem(models.Model):

    # Parent GRN
    grn = models.ForeignKey(
        GoodsReceiptNote, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_items'
    )

    # Line ordering within a GRN
    line_no = models.PositiveIntegerField(
        null=False, blank=False, default=1,
        help_text="Line number within the GRN (auto-managed)"
    )

    # Back-reference to the exact PO line being received — enables accurate fulfillment tracking
    po_line_item = models.ForeignKey(
        'procurement.PurchaseOrderLineItems', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='grn_line_items',
        help_text="The PO line item this GRN line is receiving against",
    )

    # Quantity physically received in this delivery
    received_quantity = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=False, blank=False, default=0
    )

    # Optional put-away bin within the GRN's warehouse (NULL = warehouse-level default).
    # The received stock — and its later QC disposition — are keyed to this bin.
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT, related_name='grn_line_items',
    )
    # Batch/lot received (batch-tracked items); registered at receipt and carried through
    # QC disposition. NULL for non-batch-tracked items.
    batch = models.ForeignKey(
        'inventory_management.Batch', null=True, blank=True,
        on_delete=models.PROTECT, related_name='grn_line_items',
    )

    # Inspection outcome — populated when GRN moves to INSPECTED
    accepted_quantity = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="Quantity accepted after inspection (accepted + rejected ≤ received)"
    )
    rejected_quantity = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="Quantity rejected after inspection"
    )
    rejection_reason = models.TextField(
        null=True, blank=True,
        help_text="Reason for rejection on this line (e.g. damage, wrong spec)"
    )

    # Landed costs for this line — denominated in GRN header's transport_cost_currency
    transport_cost = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="Freight / transport cost allocated to this line"
    )
    load_unload_cost = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="Loading / unloading cost allocated to this line"
    )

    remarks = models.TextField(null=True, blank=True)

    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_grn_line_items'
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_grn_line_items'
    )

    class Meta:
        verbose_name = 'Goods Receipt Note Line Item'
        verbose_name_plural = 'Goods Receipt Note Line Items'
        ordering = ['grn', 'line_no']
        unique_together = [['grn', 'line_no']]
        indexes = [
            models.Index(fields=['grn', 'line_no']),
            models.Index(fields=['po_line_item']),
        ]

    def clean(self):
        errors = {}

        if (self.received_quantity or _ZERO) < _ZERO:
            errors['received_quantity'] = 'Received quantity cannot be negative.'

        accepted = self.accepted_quantity or _ZERO
        rejected = self.rejected_quantity or _ZERO
        received = self.received_quantity or _ZERO

        if accepted + rejected > received:
            errors['accepted_quantity'] = (
                'Sum of accepted and rejected quantities cannot exceed received quantity.'
            )

        if rejected > _ZERO and not self.rejection_reason:
            errors['rejection_reason'] = (
                'A rejection reason is required when rejected quantity is greater than zero.'
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
        self.grn._recalculate_totals()

    def delete(self, *args, **kwargs):
        grn = self.grn
        super().delete(*args, **kwargs)
        grn._recalculate_totals()

    def __str__(self):
        grn_no = self.grn.grn_no if self.grn_id else 'N/A'
        item_name = (
            getattr(self.po_line_item.item, 'name', 'N/A')
            if self.po_line_item_id else 'N/A'
        )
        return f"Line {self.line_no}: {grn_no} | {item_name} — Received: {self.received_quantity}"
