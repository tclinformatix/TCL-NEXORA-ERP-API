import uuid
from decimal import Decimal, ROUND_HALF_UP
from django.db import models
from django.core.exceptions import ValidationError

# Monetary/quantity fields on Requisition & RequisitionLineItem are stored at
# ModelSettings.DECIMAL_PLACES (3 dp). Quantize to match, else full_clean() rejects the value.
_QUANT = Decimal('0.001')

from inventory_management.warehouse_management.models import Warehouse
from inventory_management.models import Item,UnitOfMeasure
from cost_center.models import CostCenter
from project_management.models import Project,ProjectWorks
from snapshot.models import EmployeeModelSnapshot
from project_management.budgeting_and_estimation.models import BOQBudgetingLine
from system_manager.utils.model_utils import ModelSettings

# Create your models here.

class Requisition(models.Model):
    
    REQUISITION_STATUS=(
        ('DRAFT','Draft'),
        ('SUBMITTED','Submitted'),
        ('REJECTED','Rejected'),
        ('APPROVED','Approved'),
        ('RECIEVED','Recieved')
    )
    
    PRIORITY_CHOICES = (
        ('LOW', 'Low'),
        ('MEDIUM', 'Medium'),
        ('HIGH', 'High'),
        ('URGENT', 'Urgent')
    )
        
    # Primary Fields
    id = models.UUIDField(null=False, blank=False, default=uuid.uuid4, primary_key=True, editable=False)
    requisition_no = models.CharField(
        null=False, blank=False, max_length=100, unique=True,
        help_text="Auto-generated requisition number"
    )
    
    # Project & Cost Center
    project = models.ForeignKey(
        Project, null=False, blank=False, on_delete=models.PROTECT,
        related_name='requisitions'
    )
    cost_center = models.ForeignKey(
        CostCenter, null=True, blank=True, on_delete=models.PROTECT,
        related_name='requisitions'
    )
    
    # Warehouse Details
    # Empty when the items are bought from a vendor rather than issued from a store;
    # the purchased goods are received into, and later issued from, to_store.
    from_store = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT,
        related_name='requisitions_from',
        help_text="Source warehouse (issuing store); empty when the items are purchased from a vendor"
    )
    to_store = models.ForeignKey(
        Warehouse, null=False, blank=False, on_delete=models.PROTECT,
        related_name='requisitions_to',
        help_text="Destination warehouse (receiving store)"
    )
    
    # Requisition Details
    priority = models.CharField(
        choices=PRIORITY_CHOICES, max_length=10,
        null=False, blank=False, default='MEDIUM'
    )
    description = models.TextField(null=True, blank=True)
    remarks = models.TextField(null=True, blank=True)
    
    # Dates
    required_by_date = models.DateField(
        null=True, blank=True,
        help_text="Date by which materials are required"
    )
    expected_delivery_date = models.DateField(
        null=True, blank=True,
        help_text="Expected date of delivery"
    )
    
    # Creator & Requester
    requested_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='requested_requisitions',
        help_text="Person who needs the materials"
    )
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='created_requisitions',
        help_text="Person who created the requisition"
    )
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    
    # Updates
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='updated_requisitions'
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    
    # Status & Approval
    requisition_status = models.CharField(
        choices=REQUISITION_STATUS, max_length=20,
        null=False, blank=False, default='DRAFT'
    )
    
    submitted_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='submitted_requisitions'
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
        
    # Purchase Order Flag
    raised_for_purchase_order = models.BooleanField(
        null=False, blank=False, default=False,
        help_text="Whether this requisition has been converted to a purchase order"
    )
    # to be updated after a purchase order is issued
    purchase_order_no = models.CharField(
        max_length=100, null=True, blank=True,
        help_text="Purchase order number if created"
    )
    
    # Financial Summary (calculated fields)
    total_amount = models.DecimalField(
        null=False, blank=False, decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, default=0.0000,
        help_text="Total amount of all line items"
    )
    
    requisition_approval_date=models.DateTimeField(null=True,blank=True)
    requisition_approved_by=models.ForeignKey(EmployeeModelSnapshot,null=True,blank=True,on_delete=models.PROTECT)

    # Rejection tracking — captured on the header so a rejected requisition carries
    # who/when/why on its own record (in addition to the signatory round + audit log).
    rejected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='rejected_requisitions'
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)
    
    class Meta:
        verbose_name = 'Requisition'
        verbose_name_plural = 'Requisitions'
        ordering = ['-created_at', '-requisition_no']
        indexes = [
            models.Index(fields=['requisition_no']),
            models.Index(fields=['requisition_status']),
            models.Index(fields=['project', 'requisition_status']),
            models.Index(fields=['created_at']),
            models.Index(fields=['required_by_date']),
        ]
    
    def clean(self):
        """Validate requisition data"""
        errors = {}

        if self.project and self.cost_center:
            project_of_requisition_cost_center = self.cost_center.cost_center_project
            if self.project != project_of_requisition_cost_center:
                errors['cost_center'] = 'Cost center can not belong to another project. Please select cost center of the requsition project'

        # Only validate required_by_date on creation to avoid blocking updates of existing records
        if self._state.adding and self.required_by_date:
            from django.utils import timezone
            if self.required_by_date < timezone.now().date():
                errors['required_by_date'] = 'Required by date cannot be in the past.'

        if self.expected_delivery_date and self.required_by_date:
            if self.expected_delivery_date < self.required_by_date:
                errors['expected_delivery_date'] = 'Expected delivery date cannot be before required by date.'

        if errors:
            raise ValidationError(errors)
    
    def save(self, *args, **kwargs):
        """Auto-generate requisition_no if not provided"""
        if not self.requisition_no:
            self.requisition_no = self.generate_requisition_no()
        
        # If created_by is set but requested_by is not, set requested_by = created_by
        if self.created_by and not self.requested_by:
            self.requested_by = self.created_by
        
        self.full_clean()
        super().save(*args, **kwargs)
    
    def generate_requisition_no(self):
        """
        Generate requisition number: {project_shortname}-REQ-{YYMMDD}-{serial}
        Example: JSR.R-REQ-260111-11054
        Serial number is project-based (each project has its own sequence)
        """
        from django.utils import timezone
        now = timezone.now()
        date_str = now.strftime('%y%m%d')  # YYMMDD format
        
        # Get project short name or code
        if self.project:
            project_prefix = self.project.short_name if self.project.short_name else self.project.project_code
        else:
            project_prefix = 'UNKNOWN'
        
        # Get the last requisition for this project (project-based serial)
        last_req = Requisition.objects.filter(
            project=self.project,
            requisition_no__startswith=f'{project_prefix}-REQ-'
        ).order_by('-created_at').first()
        
        if last_req:
            try:
                # Extract serial number from last requisition
                # Format: PREFIX-REQ-DATE-SERIAL
                serial_part = last_req.requisition_no.split('-')[-1]
                last_serial = int(serial_part)
                new_serial = last_serial + 1
            except (ValueError, IndexError):
                new_serial = 1
        else:
            # First requisition for this project
            new_serial = 1
        
        return f'{project_prefix}-REQ-{date_str}-{new_serial}'
    
    def calculate_total_amount(self):
        """Calculate total amount from all line items"""
        from django.db.models import Sum, F
        raw = self.line_items.aggregate(
            total=Sum(F('requisition_quantity') * F('unit_price'))
        )['total'] or Decimal('0')
        self.total_amount = Decimal(str(raw)).quantize(_QUANT, rounding=ROUND_HALF_UP)
        # Use queryset update to avoid triggering full_clean() on the header
        Requisition.objects.filter(pk=self.pk).update(total_amount=self.total_amount)
        return self.total_amount
    
    def update_line_numbers(self):
        """Update line numbers for all line items"""
        line_items = self.line_items.all().order_by('id')
        for index, item in enumerate(line_items, start=1):
            if item.line_no != index:
                item.line_no = index
                item.save(update_fields=['line_no'])
    
    def get_line_item_count(self):
        """Get total number of line items"""
        return self.line_items.count()
    
    def get_total_quantity(self):
        """Get total quantity across all line items"""
        from django.db.models import Sum
        return self.line_items.aggregate(total=Sum('requisition_quantity'))['total'] or 0
    
    def can_approve(self):
        """Check if requisition can be approved"""
        return self.requisition_status == 'SUBMITTED' and self.line_items.exists()
    
    def can_reject(self):
        """Check if requisition can be rejected"""
        return self.requisition_status == 'SUBMITTED'
    
    def can_edit(self):
        """Check if requisition can be edited"""
        return self.requisition_status in ['DRAFT']
    
    def can_delete(self):
        """Check if requisition can be deleted"""
        return self.requisition_status == 'DRAFT'

    def can_reopen(self):
        """Check if a rejected requisition can be reopened for revision (REJECTED -> DRAFT)"""
        return self.requisition_status == 'REJECTED'
    
    def __str__(self):
        project_name = self.project.project_name if self.project else 'No Project'
        cost_center_name = self.cost_center.cost_center_name if self.cost_center else 'No Cost Center'
        return f"Requisition: {self.requisition_no} | Project: {project_name} | Status: {self.get_requisition_status_display()}"


class RequisitionLineItem(models.Model):
    """
    Requisition Line Item Model
    Individual items requested in a requisition
    """
    
    # Line-item type now encodes ONLY budget linkage, not the item's nature
    # (nature lives on the Item master: is_service / is_consumable / is_tool / sub_category).
    #   BUDGETED_BOQ_ITEMS – line is tracked against a BOQ budget line; the item
    #                        must be picked from the project's approved budget and
    #                        carries a mandatory project_work + boq_budgeting_line.
    #   GENERAL_ITEMS      – free inventory pick, never touches the budget; must NOT
    #                        carry boq_budgeting_line, but MAY optionally be tagged
    #                        with a project_work for information/tracking purposes.
    ITEM_TYPE = (
        ('BUDGETED_BOQ_ITEMS', 'Budgeted BOQ Items'),
        ('GENERAL_ITEMS', 'General Items'),
    )
    
    ITEM_ORDER_STATUS = (
        ('NOT_ORDERED', 'Not Ordered Yet'),
        ('PARTIALLY_ORDERED', 'Partially Ordered'),
        ('FULLY_ORDERED', 'Fully Ordered')
    )
    
    ITEM_RECEIVE_STATUS = (
        ('NOT_RECEIVED', 'Not Received Yet'),
        ('PARTIALLY_RECEIVED', 'Partially Received'),
        ('FULLY_RECEIVED', 'Fully Received')
    )

    # Store-issue (material-issue consumption) fulfilment axis — distinct from the
    # procurement order/receive axis above.
    ITEM_ISSUE_STATUS = (
        ('NOT_ISSUED', 'Not Issued Yet'),
        ('PARTIALLY_ISSUED', 'Partially Issued'),
        ('FULLY_ISSUED', 'Fully Issued')
    )

    # Store-transfer (inter-warehouse delivery) fulfilment axis — distinct from the
    # consumption axis above. A stock transfer from `from_store` into `to_store` DELIVERS
    # material against the demand (materials received at the store) without consuming it;
    # actual consumption + project costing still happens at Material Issue. Kept separate
    # from `issued_quantity` on purpose so the later consumption issue can still link the
    # requisition/BOQ line for budget tracking.
    ITEM_TRANSFER_STATUS = (
        ('NOT_TRANSFERRED', 'Not Transferred Yet'),
        ('PARTIALLY_TRANSFERRED', 'Partially Transferred'),
        ('FULLY_TRANSFERRED', 'Fully Transferred')
    )

    # Primary Fields
    id = models.UUIDField(null=False, blank=False, default=uuid.uuid4, primary_key=True, editable=False)
    line_no = models.IntegerField(
        null=False, blank=False, default=1,
        help_text="Line number (auto-managed)"
    )
    project_work=models.ForeignKey(ProjectWorks,null=True,blank=True,on_delete=models.PROTECT,related_name='line_project_work')
    requisition = models.ForeignKey(
        Requisition, null=False, blank=False, on_delete=models.CASCADE,
        related_name='line_items'
    )
    
    # Item Details
    boq_budgeting_line = models.ForeignKey(
        BOQBudgetingLine, null=True,blank=True,on_delete=models.PROTECT,
        related_name='boq_budgeting_line'
    )

    requisition_item = models.ForeignKey(
        Item, null=False, blank=False, on_delete=models.PROTECT,
        related_name='requisition_lines'
    )
    requisition_item_type = models.CharField(
        choices=ITEM_TYPE, max_length=20,
        null=False, blank=False, default='GENERAL_ITEMS'
    )
    
    # Quantity & Pricing
    requisition_quantity = models.DecimalField(
        null=False, blank=False, decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, default=0.0000,
        help_text="Requested quantity"
    )
    # What the requester asked for in the current approval round, kept once a signatory
    # adjusts requisition_quantity (which is then the approved figure everything downstream
    # uses). NULL = never adjusted in this round.
    requested_quantity = models.DecimalField(
        null=True, blank=True, decimal_places=ModelSettings.DECIMAL_PLACES,
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
        help_text="Quantity requested before a signatory adjusted it during approval",
    )
    unit = models.ForeignKey(
        UnitOfMeasure, null=False, blank=False, on_delete=models.PROTECT,
        help_text="Unit of measurement"
    )
    unit_price = models.DecimalField(
        null=False, blank=False, decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, default=0.0000,
        help_text="Estimated unit price"
    )
    line_total = models.DecimalField(
        null=False, blank=False, decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, default=0.0000,
        help_text="Line total (quantity × unit_price)"
    )
    
    # Budget and Inventory Tracking
    total_committed_quantity_on_requisition_date = models.DecimalField(
        null=True, blank=True, decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, default=0.0000,
        help_text="Sum of SUBMITTED + APPROVED requisition quantities for the same BOQ item at the last status transition; includes this requisition only while it is itself SUBMITTED/APPROVED (snapshot)"
    )
    remaining_quantity_on_requisition_date = models.DecimalField(
        null=True, blank=True, decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, default=0.0000,
        help_text="budget_quantity − total_committed (snapshot; refreshed on submit/reject)"
    )
    
    # Order & Receive Tracking
    ordered_quantity = models.DecimalField(
        null=False, blank=False, decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, default=0.0000,
        help_text="Quantity ordered via purchase orders"
    )
    received_quantity = models.DecimalField(
        null=False, blank=False, decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, default=0.0000,
        help_text="Quantity actually received"
    )
    
    # Quantity issued out of store stock via approved Material Issues (consumption axis)
    issued_quantity = models.DecimalField(
        null=False, blank=False, decimal_places=3, max_digits=16, default=0.000,
        help_text="Quantity issued from store stock via approved material issues"
    )

    # Quantity delivered into the receiving store via approved Stock Transfers
    # (inter-warehouse delivery axis; does NOT consume — see ITEM_TRANSFER_STATUS)
    transferred_quantity = models.DecimalField(
        null=False, blank=False, decimal_places=3, max_digits=16, default=0.000,
        help_text="Quantity delivered to the receiving store via approved stock transfers"
    )

    order_status = models.CharField(
        choices=ITEM_ORDER_STATUS, max_length=20,
        null=False, blank=False, default='NOT_ORDERED'
    )
    receive_status = models.CharField(
        choices=ITEM_RECEIVE_STATUS, max_length=20,
        null=False, blank=False, default='NOT_RECEIVED'
    )
    issue_status = models.CharField(
        choices=ITEM_ISSUE_STATUS, max_length=20,
        null=False, blank=False, default='NOT_ISSUED'
    )
    transfer_status = models.CharField(
        choices=ITEM_TRANSFER_STATUS, max_length=25,
        null=False, blank=False, default='NOT_TRANSFERRED'
    )

    # Additional Details
    requisition_remarks = models.TextField(
        null=True, blank=True,
        help_text="Specific remarks for this line item"
    )
    specification = models.TextField(
        null=True, blank=True,
        help_text="Technical specifications or requirements"
    )
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Requisition Line Item"
        verbose_name_plural = "Requisition Line Items"
        ordering = ['requisition', 'line_no']
        unique_together = [['requisition', 'line_no']]
        indexes = [
            models.Index(fields=['requisition', 'line_no']),
            models.Index(fields=['requisition_item']),
            models.Index(fields=['order_status']),
            models.Index(fields=['receive_status']),
            models.Index(fields=['issue_status']),
        ]
    
    def clean(self):
        """Validate line item data"""
        errors = {}

        # Validate quantity is positive
        if self.requisition_quantity <= 0:
            errors['requisition_quantity'] = 'Quantity must be greater than zero.'

        # Validate unit price is non-negative
        if self.unit_price < 0:
            errors['unit_price'] = 'Unit price cannot be negative.'

        # Validate ordered quantity
        if self.ordered_quantity > self.requisition_quantity:
            errors['ordered_quantity'] = 'Ordered quantity cannot exceed requisition quantity.'

        # Validate received quantity.
        # Budgeted items are received against POs, so received cannot exceed ordered.
        # General items are received directly against the requisition (no PO — see the
        # general-items requisition receipt), so their receive ceiling is the requisition
        # quantity, not the ordered quantity (which stays 0 for them).
        if self.requisition_item_type == 'GENERAL_ITEMS':
            if self.received_quantity > self.requisition_quantity:
                errors['received_quantity'] = 'Received quantity cannot exceed requisition quantity.'
        elif self.received_quantity > self.ordered_quantity:
            errors['received_quantity'] = 'Received quantity cannot exceed ordered quantity.'

        # ── Item-type / budget-linkage invariant ──────────────────────────────
        # requisition_item_type governs whether the line is budget-tracked:
        #   BUDGETED_BOQ_ITEMS → project_work + boq_budgeting_line are mandatory and
        #                        the budget line must reference this same item.
        #   GENERAL_ITEMS      → boq_budgeting_line must be empty; project_work is
        #                        optional (informational tagging only, no budget tie).
        #
        # Only enforced for NEW lines or lines on a still-editable (DRAFT) requisition.
        # Historical/committed lines are exempt so that snapshot refreshes on submit/
        # reject (which re-save every line) never trip on legacy data — see
        # RequisitionUtils.submit_requisition / post_rejection_logic.
        enforce_type_invariant = self._state.adding or (
            self.requisition_id and self.requisition.can_edit()
        )
        if enforce_type_invariant:
            if self.requisition_item_type == 'BUDGETED_BOQ_ITEMS':
                if not self.project_work_id:
                    errors['project_work'] = 'Project work is required for budgeted BOQ items.'
                if not self.boq_budgeting_line_id:
                    errors['boq_budgeting_line'] = 'A budget item must be selected for budgeted BOQ items.'
                elif self.requisition_item_id and self.boq_budgeting_line.boq_item_id != self.requisition_item_id:
                    errors['boq_budgeting_line'] = 'The budget item must match the selected requisition item.'
            elif self.requisition_item_type == 'GENERAL_ITEMS':
                if self.boq_budgeting_line_id:
                    errors['boq_budgeting_line'] = 'General items cannot be linked to a budget item.'

        if errors:
            raise ValidationError(errors)
    
    def save(self, *args, **kwargs):
        """Auto-calculate line total and update statuses"""
        # Calculate line total — quantize to 4 d.p. so full_clean() accepts it
        self.line_total = (
            self.requisition_quantity * Decimal(self.unit_price)
        ).quantize(_QUANT, rounding=ROUND_HALF_UP)
        
        
        # Update order status
        if self.ordered_quantity == 0:
            self.order_status = 'NOT_ORDERED'
        elif self.ordered_quantity >= self.requisition_quantity:
            self.order_status = 'FULLY_ORDERED'
        else:
            self.order_status = 'PARTIALLY_ORDERED'
        
        # Update receive status
        if self.received_quantity == 0:
            self.receive_status = 'NOT_RECEIVED'
        elif self.received_quantity >= self.requisition_quantity:
            self.receive_status = 'FULLY_RECEIVED'
        else:
            self.receive_status = 'PARTIALLY_RECEIVED'

        # Update store-issue status (material-issue consumption axis)
        if self.issued_quantity == 0:
            self.issue_status = 'NOT_ISSUED'
        elif self.issued_quantity >= self.requisition_quantity:
            self.issue_status = 'FULLY_ISSUED'
        else:
            self.issue_status = 'PARTIALLY_ISSUED'

        # Update store-transfer status (inter-warehouse delivery axis)
        if self.transferred_quantity == 0:
            self.transfer_status = 'NOT_TRANSFERRED'
        elif self.transferred_quantity >= self.requisition_quantity:
            self.transfer_status = 'FULLY_TRANSFERRED'
        else:
            self.transfer_status = 'PARTIALLY_TRANSFERRED'

        # Assign line number if this is a new item
        if not self.pk and not self.line_no:
            # Get the maximum line_no for this requisition
            max_line = RequisitionLineItem.objects.filter(
                requisition=self.requisition
            ).aggregate(models.Max('line_no'))['line_no__max']
            self.line_no = (max_line or 0) + 1
        
        self.full_clean()
        super().save(*args, **kwargs)
        
        # Update parent requisition total
        if self.requisition:
            self.requisition.calculate_total_amount()
    
    def get_pending_quantity(self):
        """Get quantity pending to be ordered"""
        return self.requisition_quantity - self.ordered_quantity
    
    def get_pending_receive_quantity(self):
        """Get quantity pending to be received"""
        return self.ordered_quantity - self.received_quantity

    def get_pending_issue_quantity(self):
        """Get quantity still open to be issued from store stock (requisition − issued)."""
        return (self.requisition_quantity or Decimal('0')) - (self.issued_quantity or Decimal('0'))

    def get_pending_transfer_quantity(self):
        """Quantity still open to be delivered by stock transfer (requisition − transferred)."""
        return (self.requisition_quantity or Decimal('0')) - (self.transferred_quantity or Decimal('0'))
    
    def __str__(self):
        req_no = self.requisition.requisition_no if self.requisition else 'N/A'
        item_name = self.requisition_item.name if self.requisition_item else 'N/A'
        return f"Line {self.line_no}: {req_no} | {item_name} - Qty: {self.requisition_quantity} | Price: {self.unit_price}"


class RequisitionLineQuantityAdjustment(models.Model):
    """
    One signatory change to a line's quantity while the requisition awaited approval.

    Append-only: the line's requisition_quantity carries the current figure, these rows are
    the trail of who changed it, from what, to what and why.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    requisition = models.ForeignKey(
        Requisition, on_delete=models.CASCADE, related_name='quantity_adjustments',
    )
    line_item = models.ForeignKey(
        RequisitionLineItem, on_delete=models.CASCADE, related_name='quantity_adjustments',
    )
    submission_round = models.PositiveIntegerField(default=1)
    requested_quantity = models.DecimalField(
        decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
        help_text="What the requester asked for in this round",
    )
    previous_quantity = models.DecimalField(
        decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
    )
    new_quantity = models.DecimalField(
        decimal_places=ModelSettings.DECIMAL_PLACES, max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
    )
    reason = models.TextField()
    adjusted_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='requisition_quantity_adjustments',
    )
    adjusted_by_name = models.CharField(max_length=255, blank=True, default='')
    adjusted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Requisition Line Quantity Adjustment"
        verbose_name_plural = "Requisition Line Quantity Adjustments"
        ordering = ['adjusted_at']
        indexes = [models.Index(fields=['requisition', 'adjusted_at'])]

    def __str__(self):
        return f"{self.line_item_id}: {self.previous_quantity} → {self.new_quantity}"


# # ==================== SIGNALS FOR LINE NUMBER MANAGEMENT ====================

# @receiver(post_save, sender=RequisitionLineItem)
# def update_line_numbers_on_save(sender, instance, created, **kwargs):
#     """Update line numbers after saving a line item"""
#     if created:
#         # Only update if this is a new item
#         instance.requisition.update_line_numbers()


# @receiver(post_delete, sender=RequisitionLineItem)
# def update_line_numbers_on_delete(sender, instance, **kwargs):
#     """Update line numbers after deleting a line item"""
#     try:
#         # Update line numbers for the parent requisition
#         instance.requisition.update_line_numbers()
#         # Update total amount
#         instance.requisition.calculate_total_amount()
#     except Requisition.DoesNotExist:
#         # Requisition was already deleted
#         pass