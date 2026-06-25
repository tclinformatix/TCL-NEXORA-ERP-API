import uuid
from decimal import Decimal, ROUND_HALF_UP
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

_THREE = Decimal('0.001')   # quantize target for 3 d.p. money fields
_ZERO = Decimal('0')

from ..terms_and_conditions.models import TermsandConditions
from ..purchase_order.models import RequisitionRaisedForPO, PurchaseOrder, PurchaseOrderLineItems
from requisition_management.models import RequisitionLineItem
from supplier_management.models import Supplier
from snapshot.models import EmployeeModelSnapshot
from accounting.models import Currency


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
    item_required_delivery_date=models.DateField(null=True,blank=True)
    terms_and_conditions=models.ForeignKey(TermsandConditions,null=True,blank=True,on_delete=models.PROTECT)

    status = models.CharField(
        null=False, blank=False, max_length=20,
        choices=RFQStatus.choices, default=RFQStatus.DRAFT
    )
    
    delivery_location=models.TextField()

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


class RFQLineItem(models.Model):
    """
    The canonical list of items being quoted within an RFQ.
    Each SupplierQuotationLineItem references one RFQLineItem.

    Source: exactly one of tagged_requisition_line (Flow 1/2) or tagged_po_line (Flow 3) must be set.
    Quantity is copied from the source at creation and may be overridden.
    Line numbers are NOT resequenced after deletion — gaps preserve audit integrity.
    """

    rfq = models.ForeignKey(
        RequestForQuotation, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='rfq_line_items'
    )

    # Line ordering within the RFQ (auto-managed)
    line_no = models.PositiveIntegerField(
        null=False, blank=False, default=1,
        help_text="Line number within the RFQ (auto-managed; gaps preserved after deletion)"
    )

    # Source — exactly one must be set; enforced in clean()
    tagged_requisition_line = models.ForeignKey(
        RequisitionLineItem, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='rfq_line_items',
        help_text="Set when the RFQ source is a Raised Requisition for PO (Flow 1/2)"
    )
    tagged_po_line = models.ForeignKey(
        PurchaseOrderLineItems, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='rfq_line_items',
        help_text="Set when the RFQ source is a Purchase Order (Flow 3)"
    )

    # Quantity — mirrors source at creation; editable for overrides (e.g. partial RFQ)
    quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0
    )
    description = models.TextField(null=True, blank=True)

    class Meta:
        verbose_name = 'RFQ Line Item'
        verbose_name_plural = 'RFQ Line Items'
        ordering = ['rfq', 'line_no']
        unique_together = [['rfq', 'line_no']]
        indexes = [
            models.Index(fields=['rfq', 'line_no']),
            models.Index(fields=['tagged_requisition_line']),
            models.Index(fields=['tagged_po_line']),
        ]

    def clean(self):
        errors = {}
        has_req = bool(self.tagged_requisition_line_id)
        has_po = bool(self.tagged_po_line_id)

        if not has_req and not has_po:
            msg = 'Either a Requisition line or a PO line must be tagged — both cannot be empty.'
            errors['tagged_requisition_line'] = msg
            errors['tagged_po_line'] = msg
        elif has_req and has_po:
            msg = 'Only one source line can be tagged — set either Requisition line or PO line, not both.'
            errors['tagged_requisition_line'] = msg
            errors['tagged_po_line'] = msg

        if errors:
            raise ValidationError(errors)

        # Validate the tagged line belongs to the RFQ's source chain
        if self.rfq_id:
            rfq = self.rfq
            if has_req:
                if not rfq.raised_requisition_for_po_id:
                    errors['tagged_requisition_line'] = (
                        'A Requisition line can only be tagged when the RFQ source is a '
                        'Raised Requisition for PO.'
                    )
                elif not rfq.raised_requisition_for_po.requisition_line_items.filter(
                    pk=self.tagged_requisition_line_id
                ).exists():
                    errors['tagged_requisition_line'] = (
                        'The tagged Requisition line does not belong to the Raised Requisition '
                        'for PO linked to this RFQ.'
                    )
            if has_po:
                if not rfq.po_id:
                    errors['tagged_po_line'] = (
                        'A PO line can only be tagged when the RFQ source is a Purchase Order.'
                    )
                elif self.tagged_po_line.purchase_order_id != rfq.po_id:
                    errors['tagged_po_line'] = (
                        'The tagged PO line does not belong to the Purchase Order linked to this RFQ.'
                    )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def item(self):
        """Return the Item from whichever source line is tagged."""
        if self.tagged_requisition_line_id:
            return self.tagged_requisition_line.requisition_item
        if self.tagged_po_line_id:
            return self.tagged_po_line.item
        return None

    @property
    def source_quantity(self):
        """Return quantity from whichever source line is tagged (ignores quantity override)."""
        if self.tagged_requisition_line_id:
            return self.tagged_requisition_line.requisition_quantity
        if self.tagged_po_line_id:
            return self.tagged_po_line.ordered_quantity
        return _ZERO

    def __str__(self):
        rfq_no = self.rfq.rfq_no if self.rfq_id else 'N/A'
        item = self.item
        item_name = getattr(item, 'name', 'N/A') if item else 'N/A'
        return f"RFQ Line {self.line_no}: {rfq_no} | {item_name} — Qty: {self.quantity}"


class SupplierQuotationStatus(models.TextChoices):
    PENDING='PENDING','Pending'
    VIEWED='VIEWED','Viewed'
    SUBMITTED='SUBMITTED','Submitted'
    CANCELLED='CANCELLED','Cancelled'

class SupplierQuotation(models.Model):

    # Primary Key
    id = models.UUIDField(
        null=False, blank=False, default=uuid.uuid4,
        primary_key=True, editable=False
    )

    # Quotation Number — auto-generated on first save
    # Format: {rfq_no}-SQ-{YYMMDD}-{serial}
    quotation_no = models.CharField(null=False, blank=False, max_length=150, unique=True)

    # Source RFQ and responding supplier
    rfq = models.ForeignKey(
        RequestForQuotation, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='supplier_quotations'
    )
    supplier = models.ForeignKey(
        Supplier, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='quotations'
    )

    # Status
    quotation_status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=SupplierQuotationStatus.choices,
        default=SupplierQuotationStatus.PENDING
    )

    # Supplier-provided dates
    quotation_date = models.DateField(null=True, blank=True)   # date on supplier's quotation document
    validity_date = models.DateField(null=True, blank=True)    # date until which quote is valid

    # Currency & Exchange
    quotation_currency = models.ForeignKey(
        Currency, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='supplier_quotations'
    )
    exchange_rate = models.DecimalField(
        max_digits=18, decimal_places=6, default=1,
        null=True, blank=True,
        help_text="Exchange rate from quotation currency to base currency"
    )

    # Delivery
    proposed_delivery_date = models.DateField(null=True, blank=True)
    delivery_terms = models.CharField(
        null=True, blank=True, max_length=100,
        help_text="e.g. FOB, CIF, DDP"
    )

    # Payment
    payment_terms = models.CharField(null=True, blank=True, max_length=200)

    # Financials — cached totals from line items
    subtotal = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    value_added_tax_percentage = models.DecimalField(
        max_digits=6, decimal_places=3, default=0,
        help_text="VAT percentage (e.g. 15.000 for 15%)"
    )
    value_added_tax_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    advance_income_tax_percentage = models.DecimalField(
        max_digits=6, decimal_places=3, default=0,
        help_text="AIT percentage (e.g. 5.000 for 5%)"
    )
    advance_income_tax_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    discount_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    grand_total = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    # Terms & Notes
    terms_and_conditions = models.ForeignKey(
        TermsandConditions, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='supplier_quotations'
    )
    notes = models.TextField(null=True, blank=True)

    # Submission tracking — set when status moves to SUBMITTED
    submitted_at = models.DateTimeField(null=True, blank=True)
    submitted_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='submitted_supplier_quotations'
    )

    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_supplier_quotations'
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_supplier_quotations'
    )

    class Meta:
        verbose_name = 'Supplier Quotation'
        verbose_name_plural = 'Supplier Quotations'
        ordering = ['-created_at', '-quotation_no']
        unique_together = [['rfq', 'supplier']]
        indexes = [
            models.Index(fields=['quotation_no']),
            models.Index(fields=['rfq', 'supplier']),
            models.Index(fields=['quotation_status']),
            models.Index(fields=['validity_date']),
            models.Index(fields=['created_at']),
        ]

    def save(self, *args, **kwargs):
        if not self.quotation_no:
            self.quotation_no = self._generate_quotation_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_quotation_no(self):
        """Format: {rfq_no}-SQ-{YYMMDD}-{serial}"""
        date_str = timezone.now().strftime('%y%m%d')
        base = f'{self.rfq.rfq_no}-SQ-{date_str}'

        last = (
            SupplierQuotation.objects
            .filter(quotation_no__startswith=f'{base}-')
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.quotation_no.rsplit('-', 1)[-1]) + 1
            except ValueError:
                serial = 1
        else:
            serial = 1

        return f'{base}-{serial}'

    def _recalculate_totals(self):
        """
        Aggregate all line items into the header financial fields.
        Uses .update() to avoid re-triggering save()/full_clean() and prevent recursion.
        Called automatically from SupplierQuotationLineItems.save() and .delete().
        """
        subtotal = _ZERO
        total_vat = _ZERO
        total_ait = _ZERO
        total_discount = _ZERO

        for line in self.line_items.select_related(
            'rfq_line_item', 'tagged_requisition_line', 'tagged_po_line'
        ):
            qty = line.source_quantity or _ZERO
            base = (line.unit_price * qty).quantize(_THREE, rounding=ROUND_HALF_UP)
            subtotal += base
            total_vat += line.value_added_tax_amount
            total_ait += line.advance_income_tax_amount
            total_discount += line.discount_amount

        grand_total = subtotal + total_vat - total_ait - total_discount

        SupplierQuotation.objects.filter(pk=self.pk).update(
            subtotal=subtotal,
            value_added_tax_amount=total_vat,
            advance_income_tax_amount=total_ait,
            discount_amount=total_discount,
            grand_total=grand_total,
        )
        # Keep in-memory state consistent for callers who hold this instance
        self.subtotal = subtotal
        self.value_added_tax_amount = total_vat
        self.advance_income_tax_amount = total_ait
        self.discount_amount = total_discount
        self.grand_total = grand_total

    def __str__(self):
        return f"SQ: {self.quotation_no} | {self.supplier} | Status: {self.get_quotation_status_display()}"


class SupplierQuotationLineItems(models.Model):
    """
    One line item in a supplier's quotation, representing their price offer for a specific RFQ line.

    Primary reference is rfq_line_item (canonical RFQ item).
    tagged_requisition_line / tagged_po_line are derived from rfq_line_item and kept for
    backward-compatibility and direct traceability queries.
    """

    # Parent quotation
    supplier_quotation = models.ForeignKey(
        SupplierQuotation, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_items'
    )

    # Line ordering within a quotation (auto-managed)
    line_no = models.PositiveIntegerField(
        null=False, blank=False, default=1,
        help_text="Line number within the quotation (auto-managed)"
    )

    # Primary source reference — the canonical RFQ line this supplier is quoting against
    rfq_line_item = models.ForeignKey(
        RFQLineItem, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='supplier_quotation_lines',
        help_text="The RFQ line item this supplier is quoting against"
    )

    # Backward-compat direct source references (derived from rfq_line_item; kept for direct queries)
    tagged_requisition_line = models.ForeignKey(
        RequisitionLineItem, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='supplier_quotation_lines',
        help_text="Derived from rfq_line_item; set when the RFQ source is a Raised Requisition for PO"
    )
    tagged_po_line = models.ForeignKey(
        PurchaseOrderLineItems, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='supplier_quotation_lines',
        help_text="Derived from rfq_line_item; set when the RFQ source is a Purchase Order"
    )

    # Supplier-supplied pricing
    unit_price = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0
    )

    # Per-line taxes — supplier specifies percentages; amounts are computed
    value_added_tax_percentage = models.DecimalField(
        max_digits=6, decimal_places=3, default=0,
        help_text="VAT percentage (e.g. 15.000 for 15%)"
    )
    value_added_tax_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    advance_income_tax_percentage = models.DecimalField(
        max_digits=6, decimal_places=3, default=0,
        help_text="AIT percentage (e.g. 5.000 for 5%)"
    )
    advance_income_tax_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    discount_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    # Computed: (unit_price × quantity) + vat_amount − ait_amount − discount_amount
    line_total = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0
    )

    notes = models.TextField(null=True, blank=True)

    class Meta:
        verbose_name = 'Supplier Quotation Line Item'
        verbose_name_plural = 'Supplier Quotation Line Items'
        ordering = ['supplier_quotation', 'line_no']
        unique_together = [
            ['supplier_quotation', 'line_no'],
            ['supplier_quotation', 'rfq_line_item'],   # one line per RFQ item per quotation
        ]
        indexes = [
            models.Index(fields=['supplier_quotation', 'line_no']),
            models.Index(fields=['rfq_line_item']),
            models.Index(fields=['tagged_requisition_line']),
            models.Index(fields=['tagged_po_line']),
        ]

    def _derive_source_from_rfq_line(self):
        """
        Populate tagged_requisition_line / tagged_po_line from rfq_line_item.
        Called in save() to keep derived fields consistent.
        """
        if self.rfq_line_item_id:
            self.tagged_requisition_line_id = self.rfq_line_item.tagged_requisition_line_id
            self.tagged_po_line_id = self.rfq_line_item.tagged_po_line_id

    def clean(self):
        errors = {}

        if self.rfq_line_item_id:
            # With rfq_line_item set, validate it belongs to the same RFQ as the supplier quotation
            if self.supplier_quotation_id:
                if self.rfq_line_item.rfq_id != self.supplier_quotation.rfq_id:
                    errors['rfq_line_item'] = (
                        'The RFQ line item does not belong to the RFQ linked to this supplier quotation.'
                    )
        else:
            # Legacy path (no rfq_line_item): at least one of the direct source FKs must be set
            has_req_line = bool(self.tagged_requisition_line_id)
            has_po_line = bool(self.tagged_po_line_id)

            if not has_req_line and not has_po_line:
                msg = 'Either rfq_line_item, a Requisition line, or a PO line must be set.'
                errors['rfq_line_item'] = msg

            if has_req_line and has_po_line:
                msg = 'Only one source line can be tagged — set either Requisition line or PO line, not both.'
                errors['tagged_requisition_line'] = msg
                errors['tagged_po_line'] = msg

            if errors:
                raise ValidationError(errors)

            # Validate chain ownership for legacy path
            if self.supplier_quotation_id:
                rfq = self.supplier_quotation.rfq
                if has_req_line:
                    if not rfq.raised_requisition_for_po_id:
                        errors['tagged_requisition_line'] = (
                            'A Requisition line can only be tagged when the RFQ source is a '
                            'Raised Requisition for PO.'
                        )
                    elif not rfq.raised_requisition_for_po.requisition_line_items.filter(
                        pk=self.tagged_requisition_line_id
                    ).exists():
                        errors['tagged_requisition_line'] = (
                            'The tagged Requisition line does not belong to the Raised Requisition '
                            'for PO linked to this RFQ.'
                        )
                if has_po_line:
                    if not rfq.po_id:
                        errors['tagged_po_line'] = (
                            'A PO line can only be tagged when the RFQ source is a Purchase Order.'
                        )
                    elif self.tagged_po_line.purchase_order_id != rfq.po_id:
                        errors['tagged_po_line'] = (
                            'The tagged PO line does not belong to the Purchase Order linked to this RFQ.'
                        )

        if errors:
            raise ValidationError(errors)

    @property
    def source_quantity(self):
        """
        Return the effective quantity for this line.
        Priority: rfq_line_item.quantity (override) → original source line quantity.
        """
        if self.rfq_line_item_id:
            return self.rfq_line_item.quantity or _ZERO
        if self.tagged_requisition_line_id:
            return self.tagged_requisition_line.requisition_quantity
        if self.tagged_po_line_id:
            return self.tagged_po_line.ordered_quantity
        return _ZERO

    def _compute_line_amounts(self):
        """
        Derive VAT amount, AIT amount, and line_total from stored percentages.
        base_amount = unit_price × source_quantity
        """
        qty = self.source_quantity or _ZERO
        base = (self.unit_price * qty).quantize(_THREE, rounding=ROUND_HALF_UP)

        self.value_added_tax_amount = (
            base * self.value_added_tax_percentage / Decimal('100')
        ).quantize(_THREE, rounding=ROUND_HALF_UP)

        self.advance_income_tax_amount = (
            base * self.advance_income_tax_percentage / Decimal('100')
        ).quantize(_THREE, rounding=ROUND_HALF_UP)

        self.line_total = (
            base
            + self.value_added_tax_amount
            - self.advance_income_tax_amount
            - self.discount_amount
        ).quantize(_THREE, rounding=ROUND_HALF_UP)

    def save(self, *args, **kwargs):
        self._derive_source_from_rfq_line()
        self._compute_line_amounts()
        self.full_clean()
        super().save(*args, **kwargs)
        self.supplier_quotation._recalculate_totals()

    def delete(self, *args, **kwargs):
        sq = self.supplier_quotation
        super().delete(*args, **kwargs)
        sq._recalculate_totals()

    def __str__(self):
        sq_no = self.supplier_quotation.quotation_no if self.supplier_quotation_id else 'N/A'
        item_name = 'N/A'
        if self.rfq_line_item_id and self.rfq_line_item.item:
            item_name = getattr(self.rfq_line_item.item, 'name', 'N/A')
        elif self.tagged_requisition_line_id:
            item_name = getattr(self.tagged_requisition_line.requisition_item, 'name', 'N/A')
        elif self.tagged_po_line_id:
            item_name = getattr(self.tagged_po_line.item, 'name', 'N/A')
        return f"Line {self.line_no}: {sq_no} | {item_name} — Unit Price: {self.unit_price}"

class QuotationComparisonStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'
    CANCELLED = 'CANCELLED', 'Cancelled'

_CS_ACTIVE_STATUSES = {
    QuotationComparisonStatus.DRAFT,
    QuotationComparisonStatus.PENDING_APPROVAL,
}


class SupplierQuotationComparison(models.Model):

    # Primary Key
    id = models.UUIDField(
        null=False, blank=False, default=uuid.uuid4,
        primary_key=True, editable=False
    )

    # Comparison number — auto-generated on first save
    # Format: {rfq_no}-CS-{YYMMDD}-{serial}
    comparison_no = models.CharField(null=False, blank=False, max_length=160, unique=True)

    # The RFQ this comparison covers
    rfq = models.ForeignKey(
        RequestForQuotation, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='quotation_comparisons'
    )

    # Which submitted quotations are included in this comparison
    # (may be a subset — e.g. disqualified suppliers excluded)
    compared_quotations = models.ManyToManyField(
        SupplierQuotation, blank=True,
        related_name='included_in_comparisons'
    )

    # Free-text notes for the comparison (replaces single recommended_quotation FK;
    # per-line supplier selection is handled by ComparisonLineAward)
    recommendation_notes = models.TextField(null=True, blank=True)

    # Status
    comparison_status = models.CharField(
        max_length=30, null=False, blank=False,
        choices=QuotationComparisonStatus.choices,
        default=QuotationComparisonStatus.DRAFT
    )

    # Approval tracking
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='approved_comparisons'
    )

    # Rejection tracking
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='rejected_comparisons'
    )
    rejection_reason = models.TextField(null=True, blank=True)

    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_comparisons'
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_comparisons'
    )

    class Meta:
        verbose_name = 'Supplier Quotation Comparison'
        verbose_name_plural = 'Supplier Quotation Comparisons'
        ordering = ['-created_at', '-comparison_no']
        indexes = [
            models.Index(fields=['comparison_no']),
            models.Index(fields=['rfq']),
            models.Index(fields=['comparison_status']),
            models.Index(fields=['created_at']),
        ]

    def clean(self):
        errors = {}

        # Only one active (DRAFT or PENDING_APPROVAL) comparison per RFQ at a time.
        # Rejected / Cancelled / Approved records are allowed to coexist so history is preserved.
        if self.rfq_id and self.comparison_status in _CS_ACTIVE_STATUSES:
            conflict_qs = SupplierQuotationComparison.objects.filter(
                rfq=self.rfq_id,
                comparison_status__in=_CS_ACTIVE_STATUSES,
            )
            if self.pk:
                conflict_qs = conflict_qs.exclude(pk=self.pk)
            if conflict_qs.exists():
                errors['rfq'] = (
                    'An active comparison (Draft or Pending Approval) already exists for this RFQ. '
                    'Cancel or approve it before creating a new one.'
                )

        # Rejection reason required when rejecting
        # if self.comparison_status == QuotationComparisonStatus.REJECTED:
        #     if not self.rejection_reason:
        #         errors['rejection_reason'] = (
        #             'A rejection reason is required when rejecting the comparison.'
        #         )

        # APPROVED status requires all ComparisonLineAwards to have a non-null awarded_quotation_line.
        # This is validated at the business layer (in utils) before status is set to APPROVED;
        # the model clean() enforces it as a safety net when the instance already has a PK.
        if self.comparison_status == QuotationComparisonStatus.APPROVED and self.pk:
            unawarded = self.line_awards.filter(awarded_quotation_line__isnull=True).exists()
            if unawarded:
                errors['comparison_status'] = (
                    'All RFQ line items must have an awarded supplier quotation line before '
                    'the comparison can be approved.'
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.comparison_no:
            self.comparison_no = self._generate_comparison_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_comparison_no(self):
        """Format: {rfq_no}-CS-{YYMMDD}-{serial}"""
        date_str = timezone.now().strftime('%y%m%d')
        base = f'{self.rfq.rfq_no}-CS-{date_str}'

        last = (
            SupplierQuotationComparison.objects
            .filter(comparison_no__startswith=f'{base}-')
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.comparison_no.rsplit('-', 1)[-1]) + 1
            except ValueError:
                serial = 1
        else:
            serial = 1

        return f'{base}-{serial}'

    def __str__(self):
        rfq_no = self.rfq.rfq_no if self.rfq_id else 'N/A'
        return f"CS: {self.comparison_no} | RFQ: {rfq_no} | Status: {self.get_comparison_status_display()}"


class ComparisonLineAward(models.Model):
    """
    Per-line supplier selection within a Comparative Statement.

    When a CS is created, one ComparisonLineAward is auto-created per RFQLineItem
    (with awarded_quotation_line=None). The procurement team fills in the winner
    for each line. On CS approval, POs are generated grouped by supplier.
    """

    comparison = models.ForeignKey(
        SupplierQuotationComparison, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_awards'
    )
    rfq_line_item = models.ForeignKey(
        RFQLineItem, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='line_awards',
        help_text="Which RFQ line item is being awarded"
    )
    awarded_quotation_line = models.ForeignKey(
        SupplierQuotationLineItems, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='awarded_in_comparisons',
        help_text="The winning supplier's quotation line for this RFQ line. Null = no award yet."
    )
    award_notes = models.TextField(null=True, blank=True)

    # Audit
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_line_awards'
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_line_awards'
    )

    class Meta:
        verbose_name = 'Comparison Line Award'
        verbose_name_plural = 'Comparison Line Awards'
        unique_together = [['comparison', 'rfq_line_item']]
        ordering = ['comparison', 'rfq_line_item__line_no']
        indexes = [
            models.Index(fields=['comparison']),
            models.Index(fields=['rfq_line_item']),
            models.Index(fields=['awarded_quotation_line']),
        ]

    def clean(self):
        errors = {}
        if self.awarded_quotation_line_id and self.rfq_line_item_id:
            # The awarded line must reference the same RFQ line item
            if self.awarded_quotation_line.rfq_line_item_id != self.rfq_line_item_id:
                errors['awarded_quotation_line'] = (
                    'The awarded quotation line does not correspond to this RFQ line item.'
                )
            # The awarded quotation must be in the comparison's compared_quotations
            if self.comparison_id:
                if not self.comparison.compared_quotations.filter(
                    pk=self.awarded_quotation_line.supplier_quotation_id
                ).exists():
                    errors['awarded_quotation_line'] = (
                        'The awarded supplier quotation is not included in the compared quotations '
                        'for this Comparative Statement.'
                    )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def awarded_supplier(self):
        """Convenience: return the Supplier of the awarded quotation line."""
        if self.awarded_quotation_line_id:
            return self.awarded_quotation_line.supplier_quotation.supplier
        return None

    def __str__(self):
        cs_no = self.comparison.comparison_no if self.comparison_id else 'N/A'
        line_no = self.rfq_line_item.line_no if self.rfq_line_item_id else 'N/A'
        supplier = self.awarded_supplier
        supplier_name = supplier.supplier_name if supplier else 'Not Awarded'
        return f"Award — CS: {cs_no} | Line {line_no} → {supplier_name}"
