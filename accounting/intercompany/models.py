"""
Inter-company trade between two companies in the same group.

``IntercompanyRelation`` says how the seller sells to the buyer: which seller customer is the
buyer, which buyer vendor is the seller, the due-from / due-to accounts that replace trade
receivable / payable, and who in the buyer company owns the documents mirrored into it.

The link tables are the audit trail of the mirrored flow, one row per seller document:

    sales order  →  buyer purchase order  (IntercompanyOrderLink, line by line in IntercompanyLineLink)
    delivery     →  buyer draft GRN       (IntercompanyDeliveryLink)
    invoice      →  buyer vendor bill     (IntercompanyInvoiceLink: AWAITING_GRN until the GRN is approved)

and one row per buyer debit note going the other way:

    debit note   →  seller sales return / credit note  (IntercompanyReturnLink: CREDITED once the credit note posts)
"""
import uuid

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class IntercompanyRelation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='intercompany_sales_relations',
        help_text='The selling company.')
    buyer_company = models.ForeignKey(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='intercompany_purchase_relations')

    # Seller side
    seller_customer = models.OneToOneField(
        'customer_management.Customer', on_delete=models.PROTECT, related_name='intercompany_relation',
        help_text="The seller's inter-company customer record for the buyer.")
    due_from_account = models.ForeignKey(
        'accounting.Account', on_delete=models.PROTECT, related_name='+',
        help_text='Seller asset debited instead of trade receivable.')
    ic_revenue_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='Optional: inter-company revenue instead of the item revenue account.')
    price_list = models.ForeignKey(
        'pricing.PriceList', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='Default inter-company price list.')

    # Buyer side
    buyer_vendor = models.ForeignKey(
        'supplier_management.Vendor', on_delete=models.PROTECT, related_name='intercompany_relations',
        help_text="The buyer's vendor record for the seller.")
    due_to_account = models.ForeignKey(
        'accounting.Account', on_delete=models.PROTECT, related_name='+',
        help_text='Buyer liability credited instead of accounts payable.')
    receiving_warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', on_delete=models.PROTECT, related_name='+',
        help_text='Where mirrored goods receipts land in the buyer company.')
    buyer_agent = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.PROTECT, related_name='+',
        help_text='Buyer employee who owns the mirrored purchase orders, receipts and bills.')

    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')

    class Meta:
        verbose_name = 'Inter-company Relation'
        ordering = ['company__company_name', 'buyer_company__company_name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'buyer_company'], name='uniq_intercompany_pair'),
        ]

    def __str__(self):
        return f'{self.company.company_name} → {self.buyer_company.company_name}'


class IntercompanyItemMap(models.Model):
    """Explicit seller item → buyer item; without one the buyer item with the same SKU is used."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    relation = models.ForeignKey(IntercompanyRelation, on_delete=models.CASCADE, related_name='item_maps')
    seller_item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    buyer_item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    buyer_uom = models.ForeignKey(
        'inventory_management.UnitOfMeasure', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text="The buyer's unit for the seller's order unit; blank = the buyer item's purchase unit.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['relation', 'seller_item'], name='uniq_intercompany_item_map'),
        ]


class LinkStatus(models.TextChoices):
    MIRRORED = 'MIRRORED', 'Mirrored'
    AWAITING_GRN = 'AWAITING_GRN', 'Awaiting buyer receipt'
    BILLED = 'BILLED', 'Billed'
    CREDITED = 'CREDITED', 'Credited'
    CANCELLED = 'CANCELLED', 'Cancelled'
    EXCEPTION = 'EXCEPTION', 'Needs attention'


class IntercompanyOrderLink(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    relation = models.ForeignKey(IntercompanyRelation, on_delete=models.PROTECT, related_name='order_links')
    sales_order = models.OneToOneField(
        'sales_order.SalesOrder', on_delete=models.PROTECT, related_name='intercompany_link')
    purchase_order = models.OneToOneField(
        'procurement.PurchaseOrder', on_delete=models.PROTECT, related_name='intercompany_link')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class IntercompanyLineLink(models.Model):
    order_link = models.ForeignKey(IntercompanyOrderLink, on_delete=models.CASCADE, related_name='lines')
    sales_order_line = models.OneToOneField(
        'sales_order.SalesOrderLine', on_delete=models.CASCADE, related_name='intercompany_line')
    po_line = models.OneToOneField(
        'procurement.PurchaseOrderLineItems', on_delete=models.CASCADE, related_name='intercompany_line')


class IntercompanyDeliveryLink(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order_link = models.ForeignKey(IntercompanyOrderLink, on_delete=models.CASCADE, related_name='deliveries')
    delivery = models.OneToOneField('delivery.Delivery', on_delete=models.PROTECT, related_name='intercompany_link')
    grn = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNote', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='intercompany_links')
    grn_no = models.CharField(max_length=60, blank=True, default='', help_text='Kept if the GRN is later deleted.')
    status = models.CharField(max_length=15, choices=LinkStatus.choices, default=LinkStatus.MIRRORED)
    message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']


class IntercompanyInvoiceLink(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order_link = models.ForeignKey(IntercompanyOrderLink, on_delete=models.CASCADE, related_name='invoices')
    invoice = models.OneToOneField(
        'sales_invoice.SalesInvoice', on_delete=models.PROTECT, related_name='intercompany_link')
    vendor_bill = models.ForeignKey(
        'procurement.VendorBill', null=True, blank=True, on_delete=models.SET_NULL, related_name='intercompany_links')
    bill_no = models.CharField(max_length=60, blank=True, default='')
    status = models.CharField(max_length=15, choices=LinkStatus.choices, default=LinkStatus.AWAITING_GRN)
    message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']


class IntercompanyReturnLink(models.Model):
    """A posted buyer debit note (return or price adjustment) and what it raised in the seller company.

    Return: a DRAFT sales return the seller receives, which raises the credit note when the goods were
    invoiced. Price adjustment: a DRAFT credit note straight away. MIRRORED until the credit note posts
    (CREDITED); a return of unbilled goods has no credit note and is CREDITED once received.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order_link = models.ForeignKey(IntercompanyOrderLink, on_delete=models.CASCADE, related_name='returns')
    debit_note = models.OneToOneField(
        'procurement.ProcurementDebitNote', on_delete=models.PROTECT, related_name='intercompany_link')
    sales_return = models.ForeignKey(
        'sales_return.SalesReturn', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='intercompany_links')
    return_no = models.CharField(max_length=60, blank=True, default='')
    credit_note = models.ForeignKey(
        'sales_return.CreditNote', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='intercompany_links')
    note_no = models.CharField(max_length=60, blank=True, default='')
    status = models.CharField(max_length=15, choices=LinkStatus.choices, default=LinkStatus.MIRRORED)
    message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
