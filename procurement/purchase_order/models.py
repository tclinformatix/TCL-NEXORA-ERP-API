import uuid
from django.db import models
from django.core.exceptions import ValidationError
from ..terms_and_conditions.models import TermsandConditions
from accounting.models import Currency
from inventory_management.models import UnitOfMeasure,Item
from requisition_management.models import Requisition, RequisitionLineItem
from supplier_management.models import Supplier
from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
from system_manager.utils.model_utils import ModelSettings

# Create your models here.

class RequisitionRaisedForPO(models.Model):

    RAISED_FOR_PO_STATUS = (
        ('PENDING', 'Pending'),
        ('RFQ', 'On RFQ'),
        ('PO_CREATED', 'PO Created'),
        ('PO_APPROVED', 'PO Approved'),
        ('CANCELLED', 'Cancelled'),
    )

    # Linked Requisition (one per PO record)
    requisition_no = models.ForeignKey(
        Requisition, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_orders',
        help_text="Requisition this PO was raised from"
    )

    # Selected line items from the requisition (multiple)
    requisition_line_items = models.ManyToManyField(
        RequisitionLineItem, blank=True,
        related_name='purchase_orders',
        help_text="Line items from the requisition included in this PO"
    )

    # Status
    status = models.CharField(
        choices=RAISED_FOR_PO_STATUS, max_length=20,
        null=False, blank=False, default='PENDING'
    )

    # Auto-generated raise number — format: {project_prefix}-RAISE-{YYMMDD}-{serial}
    raise_no = models.CharField(max_length=60, unique=True)

    # Optional remarks
    remarks = models.TextField(null=True, blank=True)

    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_purchase_orders'
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_purchase_orders'
    )

    class Meta:
        verbose_name = 'Requisition Raised For PO'
        verbose_name_plural = 'Requisitions Raised For PO'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status']),
            models.Index(fields=['created_at']),
        ]
        constraints = []

    def save(self, *args, **kwargs):
        if self._state.adding and not self.raise_no:
            self.raise_no = self._generate_raise_no()
        super().save(*args, **kwargs)

    def _generate_raise_no(self):
        from django.utils import timezone
        date_str = timezone.now().strftime('%y%m%d')
        req_no_str = self.requisition_no.requisition_no
        project_prefix = req_no_str.split('-REQ-')[0] if '-REQ-' in req_no_str else req_no_str
        base = f'{project_prefix}-RAISE-{date_str}'
        last = (
            RequisitionRaisedForPO.objects
            .filter(raise_no__startswith=f'{base}-')
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.raise_no.rsplit('-', 1)[-1]) + 1
            except ValueError:
                serial = 1
        else:
            serial = 1
        return f'{base}-{serial}'

    def __str__(self):
        req_no = self.requisition_no.requisition_no if self.requisition_no else 'N/A'
        raise_no = self.raise_no or 'N/A'
        return f"{raise_no} | Requisition: {req_no} | Status: {self.get_status_display()}"

class PurchaseOrderStatusChoices(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    REJECTED = 'REJECTED', 'Rejected'
    APPROVED = 'APPROVED', 'Approved'
    SENT_TO_VENDOR = 'SENT_TO_VENDOR', 'Sent To Vendor'
    PARTIALLY_RECEIVED = 'PARTIALLY_RECEIVED', 'Partially Received'
    FULLY_RECEIVED = 'FULLY_RECEIVED', 'Fully Received'
    PARTIALLY_BILLED = 'PARTIALLY_BILLED', 'Partially Billed'
    FULLY_BILLED = 'FULLY_BILLED', 'Fully Billed'
    CANCELLED = 'CANCELLED', 'Cancelled'
    CLOSED = 'CLOSED', 'Closed'


class PurchaseOrderSettlementMode(models.TextChoices):
    """Who the company settles this purchase with.

    SUPPLIER is every PO that existed before: one listed supplier, bought on
    credit, settled through a vendor bill. EMPLOYEE is a Direct Purchase an
    employee paid cash for at one or more local shops — the shops carry no
    payable at all, and the single accounting party is the employee.
    """
    SUPPLIER = 'SUPPLIER', 'Supplier (on credit)'
    EMPLOYEE = 'EMPLOYEE', 'Employee paid cash'


class PurchaseOrder(models.Model):

    # Primary Key
    id = models.UUIDField(
        null=False, blank=False, default=uuid.uuid4,
        primary_key=True, editable=False
    )

    # PO No generation — structure: {company_short_name}-PO-{YYMMDD}-{serial}
    po_no = models.CharField(
        null=False, blank=False, max_length=50, unique=True
    )

    # Owning Company
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_orders'
    )

    # Linked Requisition
    requisition = models.ForeignKey(
        RequisitionRaisedForPO, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='purchase_orders'
    )

    # Source RFQ — set when this PO was generated from a CS (Flow 2) or linked to an RFQ (Flow 3)
    # String ref used to avoid circular import (quotation.models imports from this module)
    source_rfq = models.ForeignKey(
        'procurement.RequestForQuotation', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='generated_purchase_orders',
        help_text="RFQ this PO was generated from (via CS approval)"
    )

    # Supplier & Terms
    # null=True: supplier may be assigned after RFQ/CS process (Flow 3); enforced before approval
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='purchase_orders'
    )

    # Settlement — see PurchaseOrderSettlementMode. EMPLOYEE purchases leave
    # `supplier` NULL and name the buyer in `settlement_employee`; the shops are
    # kept as document detail on `PurchaseOrderChallan`.
    settlement_mode = models.CharField(
        max_length=20, null=False, blank=False,
        choices=PurchaseOrderSettlementMode.choices,
        default=PurchaseOrderSettlementMode.SUPPLIER,
        db_default=PurchaseOrderSettlementMode.SUPPLIER,
        help_text="SUPPLIER: bought on credit from one listed supplier. EMPLOYEE: an employee paid cash at local shops.",
    )
    settlement_employee = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='employee_settled_purchase_orders',
        help_text="The employee who paid for this purchase and is settled with (EMPLOYEE mode only).",
    )

    terms_and_conditions = models.ForeignKey(
        TermsandConditions, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='purchase_orders'
    )
    terms_and_conditions_text = models.TextField(null=True,blank=True)

    # Purchaser
    purchaser = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchased_orders'
    )

    # Currency & Exchange
    purchase_currency = models.ForeignKey(
        Currency, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_currency_pos'
    )
    exchange_rate = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=1,
        help_text="Exchange rate from purchase currency to base currency" #In terms of auto fetching, it will be fetched from CompanyAccountingConfig, company's base currency.
    )
    exchange_currency = models.ForeignKey(
        Currency, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='exchange_currency_pos',
        help_text="Base/local currency after exchange"
    )

    # Financials
    subtotal = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0) # line item total

    # The header rates are DEFAULTS that pre-fill new line items — nothing more. Totals are
    # always computed from each line's own rate (see recalculate_po_totals), so these are
    # never applied to subtotal or grand_total. The db_column keeps the original column
    # name: the rename is code-only and needs no schema change.
    default_value_added_tax_percentage = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        db_column='value_added_tax_percentage',
        help_text="Default VAT % pre-filled on new line items (e.g. 15.000). Not applied to totals.",
    )
    value_added_tax_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    default_advance_income_tax_percentage = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        db_column='advance_income_tax_percentage',
        help_text="Default AIT % pre-filled on new line items (e.g. 5.000). Not applied to totals.",
    )
    advance_income_tax_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    discount_amount = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="Sum of line item discounts. PO-level deductions are PurchaseOrderAdjustment rows."
    )

    # PO-level charges and deductions (freight, rebates, an extra discount...) are
    # PurchaseOrderAdjustment rows — see `adjustments`. They replaced the single
    # additional_discount_amount / others_additional_particulars(_amount) fields; those
    # columns are left in the table, unused and nullable, until a follow-up drops them.

    # Mobilization-style recovery: when set, each posted bill on this PO suggests adjusting this %
    # of the bill from the supplier's open advances (otherwise as much as is available).
    advance_recovery_percent = models.DecimalField(
        max_digits=6, decimal_places=3, null=True, blank=True,
        help_text='% of each bill recovered from open advances (blank = recover as much as available).',
    )
    grand_total = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="Lines total (gross + VAT − AIT − line discounts) + added adjustments − deducted adjustments",
    )

    # Status
    status = models.CharField(
        max_length=30, null=False, blank=False,
        choices=PurchaseOrderStatusChoices.choices,
        default=PurchaseOrderStatusChoices.DRAFT
    )

    # Delivery
    expected_delivery_date = models.DateField(null=False, blank=False)
    delivery_address = models.TextField(null=False, blank=False)
    delivery_contact_person = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='po_delivery_contact'
    )
    delivery_contact_person_contact_no = models.CharField(null=True, blank=True, max_length=20)

    # Remarks
    remarks = models.TextField(null=True, blank=True)

    po_creation_mode = models.CharField(max_length=100,null=True,blank=True)
    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_pos'
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_pos'
    )

    # Approval
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='approved_pos'
    )

    class Meta:
        verbose_name = 'Purchase Order'
        verbose_name_plural = 'Purchase Orders'
        ordering = ['-created_at', '-po_no']
        indexes = [
            models.Index(fields=['po_no']),
            models.Index(fields=['status']),
            models.Index(fields=['supplier']),
            models.Index(fields=['created_at']),
            models.Index(fields=['expected_delivery_date']),
        ]

    @property
    def is_employee_settled(self):
        return self.settlement_mode == PurchaseOrderSettlementMode.EMPLOYEE

    def clean(self):
        """
        Business-layer validations:
        - Supplier is required once the PO reaches PENDING_APPROVAL (before approval).
        - Direct POs (no source_rfq) must always have a supplier.
        - EMPLOYEE-settled POs carry no supplier at all; the buyer is the party.
        """
        errors = {}

        if self.is_employee_settled:
            # The supplier rules above are deliberately skipped: there is no one
            # supplier, and the shops are never an accounting party.
            if self.po_creation_mode != 'direct':
                errors['settlement_mode'] = (
                    'Only a Direct Purchase can be settled with an employee.'
                )
            if not self.settlement_employee_id:
                errors['settlement_employee'] = (
                    'The employee who paid for the purchase is required.'
                )
            if self.supplier_id:
                errors['supplier'] = (
                    'An employee-settled purchase must not carry a supplier; '
                    'record each shop as a shop bill instead.'
                )
            if self.advance_recovery_percent:
                errors['advance_recovery_percent'] = (
                    'Advance recovery applies to supplier purchases only.'
                )
            if errors:
                raise ValidationError(errors)
            return

        if self.status == PurchaseOrderStatusChoices.PENDING_APPROVAL:
            if not self.supplier_id:
                errors['supplier'] = (
                    'A supplier must be assigned before submitting the Purchase Order for approval.'
                )

        # Direct POs (not coming from an RFQ/CS) must always specify a supplier
        if not self.source_rfq_id and not self.supplier_id:
            errors['supplier'] = (
                'Supplier is required for a Purchase Order that is not generated from an RFQ/CS.'
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.po_no:
            self.po_no = self._generate_po_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_po_no(self):
        """
        Generate PO number: {company_short_name}-PO-{YYMMDD}-{serial}

        Serial is company-scoped and continuously incrementing across all dates,
        so PO numbers for a company always go up regardless of the day they were created.
        Example: TCL-PO-260517-1, TCL-PO-260518-2, TCL-PO-260518-3
        """
        from django.utils import timezone
        from snapshot.models import CompanyModelSnapShot

        date_str = timezone.now().strftime('%y%m%d')

        # Resolve company short name via purchaser's linked company snapshot
        company_short_name = 'TCL'  # safe fallback if snapshot is missing
        company_ref_id = getattr(self.purchaser, 'company_reference_id', None)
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

        po_prefix = f'{company_short_name}-PO-'

        # Find the most recently created PO for this company to get the last serial.
        # Serial is extracted from the tail of the po_no (format: {prefix}{YYMMDD}-{serial}).
        last = (
            PurchaseOrder.objects
            .filter(po_no__startswith=po_prefix)
            .order_by('-created_at')
            .first()
        )

        if last:
            try:
                serial = int(last.po_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        else:
            serial = 1

        return f'{po_prefix}{date_str}-{serial}'

    def __str__(self):
        supplier_name = self.supplier.supplier_name if self.supplier_id else 'No Supplier Assigned'
        return f"PO: {self.po_no} | Supplier: {supplier_name} | Status: {self.get_status_display()}"


class PurchaseOrderChallan(models.Model):
    """One shop's bill inside a purchase — the "shop bill".

    An employee who buys cash items for the company comes back with several
    challans or cash memos, one per shop. Each becomes a row here and the PO
    lines point at the row they were bought under. This is document detail
    only: the shop never carries a payable, and no voucher line is tagged to it.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    purchase_order = models.ForeignKey(
        PurchaseOrder, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='shop_bills',
    )
    supplier = models.ForeignKey(
        Supplier, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_order_challans',
        help_text="The shop the items were bought from (often a quick-added local shop).",
    )

    challan_no = models.CharField(max_length=100, null=True, blank=True)
    invoice_no = models.CharField(max_length=100, null=True, blank=True)
    challan_date = models.DateField(null=True, blank=True)
    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='created_po_challans',
    )

    class Meta:
        verbose_name = 'Purchase Order Shop Bill'
        verbose_name_plural = 'Purchase Order Shop Bills'
        ordering = ['purchase_order', 'created_at', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['purchase_order', 'supplier', 'challan_no', 'invoice_no'],
                name='uniq_po_shop_bill_document',
            ),
        ]
        indexes = [
            models.Index(fields=['purchase_order']),
            models.Index(fields=['supplier']),
        ]

    @property
    def document_no(self):
        """The number a human reads off the paper — challan first, else invoice."""
        return self.challan_no or self.invoice_no or ''

    def clean(self):
        if not (self.challan_no or '').strip() and not (self.invoice_no or '').strip():
            raise ValidationError({
                'challan_no': 'A challan number or an invoice number is required for each shop bill.',
            })

    def save(self, *args, **kwargs):
        # Empty strings and NULL must not both be storable, or the uniqueness
        # constraint stops catching the same bill entered twice.
        self.challan_no = (self.challan_no or '').strip() or None
        self.invoice_no = (self.invoice_no or '').strip() or None
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.supplier.supplier_name} — {self.document_no}"


class PurchaseOrderLineItems(models.Model):

    # Parent PO
    purchase_order = models.ForeignKey(
        PurchaseOrder, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_items'
    )

    # Line ordering within a PO
    line_no = models.PositiveIntegerField(
        null=False, blank=False, default=1,
        help_text="Line number within the PO (auto-managed)"
    )

    # Optional back-reference to the originating requisition line
    tagged_requisition_line = models.ForeignKey(
        RequisitionLineItem, null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='purchase_order_line_items',
        help_text="Requisition line item this PO line was raised from"
    )

    # Traceability: which CS line award generated this PO line (set for CS-path POs)
    source_comparison_award = models.ForeignKey(
        'procurement.ComparisonLineAward', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='generated_po_lines',
        help_text="ComparisonLineAward that originated this PO line (CS-generated POs only)"
    )

    # Which shop bill this line was bought under (EMPLOYEE-settled purchases).
    challan = models.ForeignKey(
        PurchaseOrderChallan, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='line_items',
        help_text="Shop bill this line belongs to; required on an employee-settled purchase.",
    )

    # Item
    item = models.ForeignKey(
        Item, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_order_lines'
    )
    description = models.TextField(null=True, blank=True)

    # Quantity & Unit
    ordered_quantity = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES,
        null=False, blank=False, default=0
    )
    order_unit = models.ForeignKey(
        UnitOfMeasure, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_order_lines'
    )

    # Pricing
    unit_price = models.DecimalField(
        null=False, blank=False,
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0
    )

    # Taxes & Discounts
    # Tax codes are the master source of rate + GL routing; the percentage below is a
    # snapshot of the code's rate at the time (manual override allowed when no code set).
    vat_tax_code = models.ForeignKey(
        'tax_management.TaxCode', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='po_lines_vat',
        help_text="Input-VAT tax code; its rate snapshots into value_added_tax_percentage.",
    )
    value_added_tax_percentage = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="VAT percentage (e.g. 15.000 for 15%)"
    )
    value_added_tax_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    ait_tax_code = models.ForeignKey(
        'tax_management.TaxCode', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='po_lines_ait',
        help_text="Withholding (AIT) tax code; its rate snapshots into advance_income_tax_percentage.",
    )
    advance_income_tax_percentage = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        help_text="AIT percentage (e.g. 5.000 for 5%)"
    )
    advance_income_tax_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    discount_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    # Totals
    line_total = models.DecimalField(
        null=False, blank=False,
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0
    )

    # Fulfillment tracking — consistent decimal_places=3 with the rest of the model
    received_quantity = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    billed_quantity = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_po_line_items'
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_po_line_items'
    )

    class Meta:
        verbose_name = 'Purchase Order Line Item'
        verbose_name_plural = 'Purchase Order Line Items'
        ordering = ['purchase_order', 'line_no']
        unique_together = [['purchase_order', 'line_no']]
        indexes = [
            models.Index(fields=['purchase_order', 'line_no']),
            models.Index(fields=['item']),
        ]

    def __str__(self):
        po_no = self.purchase_order.po_no if self.purchase_order else 'N/A'
        item_name = self.item.name if self.item else 'N/A'
        return f"Line {self.line_no}: {po_no} | {item_name} — Qty: {self.ordered_quantity}"


class PurchaseOrderAdjustmentDirection(models.TextChoices):
    ADD = 'ADD', 'Add'
    DEDUCT = 'DEDUCT', 'Deduct'


class PurchaseOrderAdjustment(models.Model):
    """
    A named PO-level charge or deduction — "Freight" added, "Early payment rebate" deducted.

    Applied once, after tax, to the grand total: they never change a line's VAT, AIT or
    line total. A PO can carry any number of them.

    ``in_item_cost`` decides where the money lands once goods arrive (see po_costing):
    spread over the lines into stock value, or booked to the "PO charges not in item cost"
    account when the supplier's bill posts.
    """

    purchase_order = models.ForeignKey(
        PurchaseOrder, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='adjustments',
    )
    sequence = models.PositiveIntegerField(
        default=1, help_text="Display order within the PO (auto-managed)",
    )
    name = models.CharField(max_length=200)
    direction = models.CharField(
        max_length=10, choices=PurchaseOrderAdjustmentDirection.choices,
        help_text="ADD increases the grand total; DEDUCT reduces it.",
    )
    amount = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES,
        help_text="Always positive — the direction carries the sign.",
    )
    in_item_cost = models.BooleanField(
        default=True, db_default=True,
        help_text=(
            "True: spread over the PO lines into received stock value (freight, insurance, a "
            "trade discount). False: booked to the 'PO charges not in item cost' account on the "
            "vendor bill."
        ),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='created_po_adjustments',
    )

    class Meta:
        verbose_name = 'Purchase Order Adjustment'
        verbose_name_plural = 'Purchase Order Adjustments'
        ordering = ['purchase_order', 'sequence', 'id']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='po_adjustment_amount_positive',
            ),
        ]

    @property
    def signed_amount(self):
        return self.amount if self.direction == PurchaseOrderAdjustmentDirection.ADD else -self.amount

    def __str__(self):
        sign = '+' if self.direction == PurchaseOrderAdjustmentDirection.ADD else '−'
        return f"{sign} {self.name}: {self.amount}"
