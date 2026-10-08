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


class GoodsReceiptNoteSource(models.TextChoices):
    # Standard procurement receipt: goods received against an approved Purchase Order,
    # into QUARANTINE (QC releases to AVAILABLE), Cr GR-IR clearing → Vendor Bill.
    PURCHASE_ORDER = 'PURCHASE_ORDER', 'Purchase Order'
    # Direct receipt of a requisition's GENERAL (non-budget) items into stock with no PO /
    # supplier / payable — lands straight in AVAILABLE, Cr inventory adjustment (suspense).
    REQUISITION_GENERAL = 'REQUISITION_GENERAL', 'General Items from Requisition'


class GoodsReceiptNote(models.Model):

    # Primary Key
    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False,
        null=False, blank=False
    )

    # GRN Number — auto-generated on first save: {company}-GRN-{YYMMDD}-{serial}
    grn_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    # What this receipt is sourced from — drives the whole approval cascade (stock target,
    # voucher shape, PO/payable/requisition wiring). Defaults to PURCHASE_ORDER so every
    # existing GRN keeps its behaviour byte-for-byte.
    source_type = models.CharField(
        max_length=30, null=False, blank=False,
        choices=GoodsReceiptNoteSource.choices,
        default=GoodsReceiptNoteSource.PURCHASE_ORDER,
    )

    # Linked PO — one PO can have multiple GRNs (partial deliveries).
    # NULL for REQUISITION_GENERAL receipts (no PO).
    purchase_order = models.ForeignKey(
        PurchaseOrder, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='goods_receipt_notes',
    )

    # Linked requisition — set only for REQUISITION_GENERAL receipts (the demand being
    # fulfilled straight into stock). NULL for PURCHASE_ORDER receipts.
    requisition = models.ForeignKey(
        'requisition_management.Requisition', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='goods_receipt_notes',
    )

    # Supplier delivery document — only meaningful for PO receipts; NULL for
    # REQUISITION_GENERAL (no supplier challan) and for an employee-settled purchase,
    # where each line carries its own shop's challan instead of one header number.
    #
    # Uniqueness is NOT a database constraint: two unrelated suppliers legitimately
    # number their challans "001". `GRNCreationService` enforces it per supplier.
    challan_no = models.CharField(null=True, blank=True, max_length=50)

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
        indexes = [
            models.Index(fields=['grn_no']),
            models.Index(fields=['status']),
            models.Index(fields=['source_type']),
            models.Index(fields=['purchase_order']),
            models.Index(fields=['requisition']),
            models.Index(fields=['receive_date']),
            models.Index(fields=['created_at']),
        ]

    def clean(self):
        errors = {}

        # Source invariant — exactly one origin, and its FK must be set.
        if self.source_type == GoodsReceiptNoteSource.PURCHASE_ORDER:
            if not self.purchase_order_id:
                errors['purchase_order'] = 'A purchase order is required for a PO receipt.'
            if self.requisition_id:
                errors['requisition'] = 'A PO receipt cannot also reference a requisition.'
        elif self.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            if not self.requisition_id:
                errors['requisition'] = 'A requisition is required for a general-items receipt.'
            if self.purchase_order_id:
                errors['purchase_order'] = (
                    'A general-items requisition receipt cannot reference a purchase order.'
                )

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

    def get_po_requisition_detail(self):
        """
        Requisition this GRN's purchase order was itself raised from/for, resolved
        through whichever creation path the PO took. Mirrors
        PODetailSerializer.get_requisition_detail. None for REQUISITION_GENERAL
        receipts (those already carry a direct `requisition` FK) or POs with no
        requisition lineage (direct/manual POs).
        """
        po = self.purchase_order
        if po is None:
            return None

        if po.po_creation_mode == 'from_raised_po':
            if not po.requisition_id or not po.requisition.requisition_no:
                return None
            req = po.requisition.requisition_no
        elif po.po_creation_mode == 'from_requisition':
            first = po.line_items.filter(tagged_requisition_line__isnull=False).first()
            if not first:
                return None
            req = first.tagged_requisition_line.requisition
        else:
            return None

        return {
            'requisition_id': str(req.id),
            'requisition_no': req.requisition_no,
            'requisition_date': req.created_at,
        }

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

    # Back-reference to the exact PO line being received — enables accurate fulfillment tracking.
    # NULL for REQUISITION_GENERAL lines (they carry requisition_line instead).
    po_line_item = models.ForeignKey(
        'procurement.PurchaseOrderLineItems', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='grn_line_items',
        help_text="The PO line item this GRN line is receiving against",
    )

    # Back-reference to the requisition line being received — set only for
    # REQUISITION_GENERAL receipts (the general/non-budget demand line).
    requisition_line = models.ForeignKey(
        'requisition_management.RequisitionLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='grn_line_items',
        help_text="The requisition line this general-items GRN line is receiving against",
    )

    # Item — denormalised on REQUISITION_GENERAL lines (no PO line to reach it through).
    # NULL for PO lines, which resolve the item via po_line_item.item.
    item = models.ForeignKey(
        'inventory_management.Item', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='grn_line_items',
        help_text="Item received (set for requisition-general lines; PO lines use po_line_item.item)",
    )

    # Quantity physically received in this delivery
    received_quantity = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=False, blank=False, default=0
    )

    # What the supplier's delivery challan says was sent (optional). Compared with
    # received_quantity it shows short / excess deliveries on the delivery-wise bill statement.
    challan_quantity = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES,
        null=True, blank=True,
        help_text="Quantity on the supplier's delivery challan (blank = not recorded)",
    )

    # Valuation cost per unit (base currency) for REQUISITION_GENERAL receipts — there is no
    # PO price to derive it from. NULL for PO lines (which value at PO price + landed cost).
    received_unit_cost = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES,
        null=True, blank=True,
        help_text="Unit cost (base currency) for a no-PO requisition-general receipt",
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

    # ── Cost snapshot, written once when the GRN is approved (see po_costing) ──────────────
    # NULL cost_basis = approved before snapshots existed; readers fall back to the legacy
    # PO-price formula for those. Amounts in PO currency unless the name says _base.
    cost_basis = models.CharField(
        max_length=20, null=True, blank=True,
        help_text="Costing rule used at approval (NULL = legacy receipt without a snapshot)",
    )
    po_goods_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="received qty × PO unit price")
    po_discount_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="This receipt's share of the PO line discount")
    item_cost_adjustment_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="Signed share of PO adjustments that are part of item cost")
    other_adjustment_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="Signed share of PO adjustments not in item cost (booked on the vendor bill)")
    adjustment_breakdown = models.JSONField(null=True, blank=True,
        help_text="Per-adjustment shares: [{id, name, direction, in_item_cost, amount}]")
    cost_exchange_rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True,
        help_text="PO exchange rate used to convert to base currency")
    landed_cost_base = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="Third-party transport + handling capitalised on this line (base currency)")
    stock_unit_cost = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="Unit cost booked into stock (base currency)")
    stock_value_base = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="Stock value booked: received qty × stock_unit_cost (base currency)")
    clearing_amount_base = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="GR-IR clearing credited for the supplier's goods (base currency)")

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
            models.Index(fields=['requisition_line']),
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

        # Source-line invariant — mirrors the header source_type.
        grn = self.grn if self.grn_id else None
        source_type = getattr(grn, 'source_type', GoodsReceiptNoteSource.PURCHASE_ORDER)
        if source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            if not self.requisition_line_id:
                errors['requisition_line'] = (
                    'A requisition line is required for a general-items receipt line.'
                )
            elif grn is not None and self.requisition_line.requisition_id != grn.requisition_id:
                errors['requisition_line'] = (
                    'The requisition line must belong to this receipt\'s requisition.'
                )
            elif getattr(self.requisition_line, 'requisition_item_type', None) != 'GENERAL_ITEMS':
                errors['requisition_line'] = (
                    'Only GENERAL_ITEMS requisition lines can be received this way.'
                )
            if not self.item_id:
                errors['item'] = 'An item is required for a general-items receipt line.'
            if (self.received_unit_cost or _ZERO) <= _ZERO:
                errors['received_unit_cost'] = (
                    'A positive unit cost is required for a general-items receipt line.'
                )
            if self.po_line_item_id:
                errors['po_line_item'] = (
                    'A general-items receipt line cannot reference a PO line.'
                )
        else:  # PURCHASE_ORDER
            if not self.po_line_item_id:
                errors['po_line_item'] = 'A PO line item is required for a PO receipt line.'

        if errors:
            raise ValidationError(errors)

    @property
    def resolved_item(self):
        """The Item this line receives, whichever source populated it."""
        if self.po_line_item_id:
            return self.po_line_item.item
        return self.item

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
        item = self.po_line_item.item if self.po_line_item_id else (
            self.item if self.item_id else None
        )
        item_name = getattr(item, 'name', 'N/A')
        return f"Line {self.line_no}: {grn_no} | {item_name} — Received: {self.received_quantity}"
