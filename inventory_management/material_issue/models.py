import uuid
from decimal import Decimal
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot

_ZERO = Decimal('0')


class MaterialIssueStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'
    REVERSED = 'REVERSED', 'Reversed'


class SourceLinkBasis(models.TextChoices):
    """
    How a line's link back to the receipt (GRN line) that supplied the stock was
    established. Recording the basis keeps the link auditable rather than implied —
    an EXPLICIT link is what the user asserted, the other two are what the costing
    engine actually consumed, and UNTRACEABLE is an honest "cannot be known".
    """

    EXPLICIT = 'EXPLICIT', 'Explicit (issued from GRN)'
    FIFO_LAYER = 'FIFO_LAYER', 'Derived from FIFO cost layer'
    BATCH = 'BATCH', 'Derived from batch'
    # Weighted-average, non-batch stock is physically commingled in the bucket: once
    # two receipts are averaged together there is no fact of the matter about which
    # one a withdrawal came from. Never guess here.
    UNTRACEABLE = 'UNTRACEABLE', 'Untraceable (commingled stock)'


class MaterialIssue(models.Model):
    """
    Outbound consumption document: issues AVAILABLE stock out of a warehouse to a
    project / cost center. Mirrors the GoodsReceiptNote lifecycle (signatory-driven)
    in reverse — on approval it withdraws stock from AVAILABLE at weighted-average cost
    and posts Dr COGS/expense (by cost center) / Cr Inventory.

    Can be created free-form or seeded from an APPROVED requisition.
    """

    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False,
        null=False, blank=False,
    )

    # Auto-generated on first save: {company_short_name}-MI-{YYMMDD}-{serial}
    issue_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='material_issues',
    )

    # Source warehouse — stock is withdrawn from this warehouse's AVAILABLE bucket
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='material_issues',
    )

    # Cost dimension. cost_center is required to post the GL (every JournalLine needs one);
    # project is carried for reporting and, when set with a cost center, must own that cost center.
    project = models.ForeignKey(
        'project_management.Project', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='material_issues',
    )
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='material_issues',
        help_text='Cost center charged for the consumption (required before approval).',
    )

    # Optional fulfilment link — when set, lines are seeded from the requisition.
    requisition = models.ForeignKey(
        'requisition_management.Requisition', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='material_issues',
    )

    # Receipt-side source. Set only when the issue was raised against a specific GRN
    # ("create from GRN"); free-form and from-requisition issues leave it null and get
    # their provenance derived per line at approval instead.
    source_grn = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNote', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='material_issues',
        help_text='GRN this issue was raised against (create-from-GRN mode only).',
    )

    # Denormalised procurement tag, for filtering the list view without joining through
    # every line. Derived from source_grn, else the requisition's PO, else the dominant
    # line source. A single issue CAN draw on several POs — MaterialIssueLineSource is
    # the authoritative record; this field is a hint and is labelled as such in the UI.
    purchase_order = models.ForeignKey(
        'procurement.PurchaseOrder', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='material_issues',
        help_text='Dominant purchase order behind this issue (denormalised for filtering).',
    )

    status = models.CharField(
        max_length=30, null=False, blank=False,
        choices=MaterialIssueStatus.choices,
        default=MaterialIssueStatus.DRAFT,
    )

    issue_date = models.DateField(null=False, blank=False)
    issued_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='issued_material_issues',
        help_text='Person who physically issued / requested the materials.',
    )
    purpose = models.TextField(
        null=True, blank=True,
        help_text='Why the materials are being consumed (work, activity, reason).',
    )

    # Approval
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='approved_material_issues',
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    # Rejection
    rejected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='rejected_material_issues',
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)

    # Accounting integration — linked after approval (Dr COGS / Cr Inventory)
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='material_issue_approvals',
    )

    # Total inventory value consumed and posted to GL (base currency)
    issue_value_base = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Total value consumed and posted to GL in base currency.',
    )

    # Reversal tracking — original stays APPROVED; is_reversed marks it.
    is_reversed = models.BooleanField(default=False)
    reversal_of = models.ForeignKey(
        'self', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='reversals',
    )

    remarks = models.TextField(null=True, blank=True)

    # Audit
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_material_issues',
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_material_issues',
    )

    class Meta:
        app_label = 'material_issue'
        verbose_name = 'Material Issue'
        verbose_name_plural = 'Material Issues'
        ordering = ['-created_at', '-issue_no']
        indexes = [
            models.Index(fields=['issue_no']),
            models.Index(fields=['status']),
            models.Index(fields=['company', 'status']),
            models.Index(fields=['warehouse']),
            models.Index(fields=['project']),
            models.Index(fields=['issue_date']),
            models.Index(fields=['created_at']),
            models.Index(fields=['purchase_order']),
            models.Index(fields=['source_grn']),
        ]

    def clean(self):
        errors = {}

        if self.issue_date and self.issue_date > timezone.now().date():
            errors['issue_date'] = 'Issue date cannot be in the future.'

        # A cost center, when set together with a project, must belong to that project
        # (mirrors Requisition.clean()).
        if self.project_id and self.cost_center_id:
            cc_project = getattr(self.cost_center, 'cost_center_project', None)
            if cc_project and cc_project != self.project:
                errors['cost_center'] = (
                    'Cost center must belong to the selected project.'
                )

        if self.status == MaterialIssueStatus.APPROVED and not self.approved_by_id:
            errors['approved_by'] = 'Approved by must be set when approving a material issue.'

        if self.status == MaterialIssueStatus.REJECTED:
            if not self.rejection_reason:
                errors['rejection_reason'] = 'A rejection reason is required when rejecting.'
            if not self.rejected_by_id:
                errors['rejected_by'] = 'Rejected by must be set when rejecting.'

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.issue_no:
            self.issue_no = self._generate_issue_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_issue_no(self):
        """Generate issue number: {company_short_name}-MI-{YYMMDD}-{serial} (company-scoped)."""
        date_str = timezone.now().strftime('%y%m%d')

        company_short_name = 'TCL'
        if self.company_id:
            company_short_name = (
                self.company.company_short_name
                or self.company.company_name
                or 'TCL'
            )

        prefix = f'{company_short_name}-MI-'
        last = (
            MaterialIssue.objects
            .filter(issue_no__startswith=prefix)
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.issue_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        else:
            serial = 1

        return f'{prefix}{date_str}-{serial}'

    def __str__(self):
        return f"Material Issue: {self.issue_no} | Status: {self.get_status_display()}"


class MaterialIssueLineItem(models.Model):

    material_issue = models.ForeignKey(
        MaterialIssue, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_items',
    )

    line_no = models.PositiveIntegerField(
        null=False, blank=False, default=1,
        help_text='Line number within the material issue (auto-managed).',
    )

    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='material_issue_lines',
    )

    # Optional fulfilment link to the requisition line being consumed
    requisition_line = models.ForeignKey(
        'requisition_management.RequisitionLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='material_issue_lines',
    )

    # ── Receipt provenance ────────────────────────────────────────────────────
    # Which GRN line supplied the stock this line consumed. Set explicitly in
    # create-from-GRN mode, otherwise derived at approval from what the costing engine
    # actually consumed (see material_issue_source_service). When the line draws on
    # several receipts this holds the DOMINANT one — `sources` holds the full split.
    grn_line = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNoteLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='material_issue_lines',
    )
    # Denormalised from grn_line.po_line_item so the list view can filter by PO line
    # without a two-hop join.
    purchase_order_line = models.ForeignKey(
        'procurement.PurchaseOrderLineItems', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='material_issue_lines',
    )
    source_link_basis = models.CharField(
        max_length=20, null=False, blank=False,
        choices=SourceLinkBasis.choices,
        default=SourceLinkBasis.UNTRACEABLE,
        help_text='How the grn_line link was established (audit of the provenance itself).',
    )

    quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0,
        help_text='Quantity issued out of AVAILABLE stock, in the item base UoM (ledger unit).',
    )

    # UoM-of-entry: when the line is captured in a non-base unit (e.g. cartons), the
    # entered value + unit are kept for the audit trail; `quantity` above is the
    # base-UoM result of the conversion.
    entered_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
        help_text='Quantity as entered in entered_uom (null when entered directly in base UoM).',
    )
    entered_uom = models.ForeignKey(
        'inventory_management.UnitOfMeasure', null=True, blank=True,
        on_delete=models.PROTECT, related_name='material_issue_lines',
    )

    # Optional bin/location to pick from (within the issue's warehouse). NULL = default bucket.
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT, related_name='material_issue_lines',
    )
    # Batch/lot consumed (batch-tracked items): explicit selection, else FEFO-filled at
    # approval. NULL for non-batch-tracked items.
    batch = models.ForeignKey(
        'inventory_management.Batch', null=True, blank=True,
        on_delete=models.PROTECT, related_name='material_issue_lines',
    )
    # Serial numbers consumed (serial-tracked items); count must equal quantity. Flipped
    # to ISSUED on approval and linked to the ledger row via StockLedgerSerial.
    serial_numbers = models.JSONField(default=list, blank=True)

    # Valuation snapshot — set at approval from the warehouse weighted-average cost
    unit_cost = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Weighted-average unit cost applied at approval.',
    )
    total_cost = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='quantity × unit_cost in base currency.',
    )

    remarks = models.TextField(null=True, blank=True)

    # Audit
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_material_issue_lines',
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_material_issue_lines',
    )

    class Meta:
        app_label = 'material_issue'
        verbose_name = 'Material Issue Line Item'
        verbose_name_plural = 'Material Issue Line Items'
        ordering = ['material_issue', 'line_no']
        unique_together = [['material_issue', 'line_no']]
        indexes = [
            models.Index(fields=['material_issue', 'line_no']),
            models.Index(fields=['item']),
            models.Index(fields=['grn_line']),
            models.Index(fields=['purchase_order_line']),
        ]

    def clean(self):
        errors = {}
        if (self.quantity or _ZERO) <= _ZERO:
            errors['quantity'] = 'Issue quantity must be greater than zero.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        issue_no = self.material_issue.issue_no if self.material_issue_id else 'N/A'
        item_name = getattr(self.item, 'name', 'N/A') if self.item_id else 'N/A'
        return f"Line {self.line_no}: {issue_no} | {item_name} — Qty: {self.quantity}"


class MaterialIssueLineSource(models.Model):
    """
    The receipt-level split of a single issue line.

    One issue line can draw on several receipts at once — a FIFO withdrawal of 100 units
    may take 60 from one GRN's cost layer and 40 from the next. `MaterialIssueLineItem`
    carries only the dominant GRN line so the list view stays cheap to filter; this table
    carries the exact breakdown, and is the authoritative answer to "how much of PO/GRN X
    has actually been consumed?".

    Written once at approval by `material_issue_source_service.stamp_sources` and never
    amended — a reversal leaves these rows intact as the record of what was consumed.
    Rows exist only where provenance is knowable; commingled weighted-average stock
    produces none (the line is marked UNTRACEABLE instead).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    line = models.ForeignKey(
        MaterialIssueLineItem, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='sources',
    )
    grn_line = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNoteLineItem', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='material_issue_line_sources',
    )

    quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0,
        help_text='Quantity drawn from this receipt, in the item base UoM.',
    )
    unit_cost = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Unit cost of the layer/receipt this portion came from.',
    )
    basis = models.CharField(
        max_length=20, null=False, blank=False,
        choices=SourceLinkBasis.choices,
        default=SourceLinkBasis.UNTRACEABLE,
    )

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)

    class Meta:
        app_label = 'material_issue'
        verbose_name = 'Material Issue Line Source'
        verbose_name_plural = 'Material Issue Line Sources'
        ordering = ['line', '-quantity']
        indexes = [
            models.Index(fields=['line']),
            models.Index(fields=['grn_line']),
        ]

    def __str__(self):
        return f"{self.quantity} from GRN line {self.grn_line_id}"
