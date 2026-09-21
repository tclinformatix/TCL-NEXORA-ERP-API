"""
Issuing from a GRN — what counts as "released into AVAILABLE"
=============================================================
Regression cover for the picker and the per-line feed that drive Material Issue →
Create From GRN.

Stock reaches the AVAILABLE bucket by three routes and only ONE of them writes a QC
inspection line:

  QC_RELEASE_IN        receive-to-quarantine PO flow      (QC lines exist)
  REQUISITION_RECEIPT  general items from a requisition   (no PO, no QC, by design)
  PURCHASE_RECEIPT     receipt booked straight to AVAILABLE (migrated history)

Both the GRN picker and `issuable_grn_lines` used to derive "released" from
`qc_inspection_lines__accepted_quantity`, which sees only the first route. Every receipt
on the other two reported nothing issuable and was invisible in the picker. These tests
pin the ledger-based definition that covers all three.
"""

from decimal import Decimal
from django.db.models import Exists, OuterRef
from django.utils import timezone

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)
from inventory_management.material_issue.utils.material_issue_grn_service import (
    issuable_grn_lines,
)
from inventory_management.quality_control.models import QCLineDisposition
from inventory_management.quality_control.utils.qc_inspection_service import (
    QCInspectionService,
)
from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)
from procurement.purchase_order.models import PurchaseOrderLineItems

from tests.inventory_management_test.test_qc_workflow import QCWorkflowBase
from tests.inventory_management_test.test_grn_workflow import TODAY


def _picker_visible(grn):
    """The exact gate MaterialIssueLookupUtils.grns() applies, in isolation."""
    released = InventoryStockLedger.objects.filter(
        grn_id=OuterRef('pk'), stock_status='AVAILABLE', quantity_in__gt=0,
    )
    return (
        GoodsReceiptNote.objects
        .filter(pk=grn.pk, status='APPROVED', is_reversed=False)
        .filter(Exists(released))
        .exists()
    )


class TestDirectToAvailableReceiptIsIssuable(QCWorkflowBase):
    """
    A receipt booked straight into AVAILABLE — no QC inspection anywhere — is the shape
    of the overwhelming majority of existing data. It must be issuable.
    """

    def _direct_receipt(self, suffix, qty="40.000"):
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(
            received_quantity=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            purchase_order=self.po, warehouse=self.warehouse,
            challan_no=f"CHN-DIRECT-{suffix}", receive_date=TODAY,
            received_by=self.employee, created_by=self.employee,
            status=GoodsReceiptNoteStatus.APPROVED,
            approved_by=self.employee, approved_at=timezone.now(),
        )
        line = GoodsReceiptNoteLineItem.objects.create(
            grn=grn, line_no=1, po_line_item=self.po_line,
            received_quantity=Decimal(qty), created_by=self.employee,
        )
        StockMovementService().apply_in(
            company=self.company, item=self.item, warehouse=self.warehouse,
            movement_type=StockMovementType.PURCHASE_RECEIPT,
            stock_status=StockStatus.AVAILABLE, bin=None, batch=None,
            date=TODAY, quantity=Decimal(qty), unit_cost=Decimal("500.000"),
            source_links={'grn': grn, 'grn_line': line}, employee=self.employee,
        )
        return grn, line

    def test_no_qc_line_but_stock_is_available(self):
        grn, _line = self._direct_receipt("A1")
        self.assertFalse(
            GoodsReceiptNoteLineItem.objects
            .filter(grn=grn, qc_inspection_lines__isnull=False).exists(),
            "fixture precondition: this receipt has no QC lines at all",
        )

        rows = issuable_grn_lines(grn)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['released_quantity'], Decimal("40.000"))
        self.assertEqual(row['remaining_issuable'], Decimal("40.000"))
        self.assertIsNone(row['unavailable_reason'])

    def test_picker_lists_it(self):
        grn, _line = self._direct_receipt("A2")
        self.assertTrue(_picker_visible(grn))

    def test_reversed_receipt_nets_back_to_zero(self):
        """A withdrawal from AVAILABLE against the same line cancels the release."""
        grn, line = self._direct_receipt("A3", qty="10.000")
        StockMovementService().apply_out(
            company=self.company, item=self.item, warehouse=self.warehouse,
            movement_type=StockMovementType.REVERSAL_RECEIPT,
            stock_status=StockStatus.AVAILABLE, bin=None, batch=None,
            date=TODAY, quantity=Decimal("10.000"), unit_cost=Decimal("500.000"),
            is_reversal=True, source_links={'grn': grn, 'grn_line': line},
            employee=self.employee,
        )
        row = issuable_grn_lines(grn)[0]
        self.assertEqual(row['released_quantity'], Decimal("0.000"))
        self.assertEqual(row['remaining_issuable'], Decimal("0.000"))


class TestQuarantinedReceiptStaysBlocked(QCWorkflowBase):
    """The QC gate must still hold: unreleased quarantine stock is not issuable."""

    def test_quarantined_receipt_is_not_issuable(self):
        grn = self._approve_grn_to_quarantine("R1", "50.000")
        row = issuable_grn_lines(grn)[0]
        self.assertEqual(row['released_quantity'], Decimal("0"))
        self.assertEqual(row['remaining_issuable'], Decimal("0"))
        self.assertIn("quarantine", row['unavailable_reason'].lower())

    def test_quarantined_receipt_is_hidden_from_the_picker(self):
        grn = self._approve_grn_to_quarantine("R2", "50.000")
        self.assertFalse(_picker_visible(grn))

    def test_qc_release_makes_the_accepted_portion_issuable(self):
        grn = self._approve_grn_to_quarantine("R3", "50.000")
        svc = QCInspectionService()
        qc = svc.create_from_grn(grn, self.employee)
        qc_line = qc.line_items.first()
        qc_line.accepted_quantity = Decimal("30.000")
        qc_line.rejected_quantity = Decimal("20.000")
        qc_line.disposition = QCLineDisposition.REJECT_SCRAP
        qc_line.defect_reason = "Out of spec"
        qc_line.save()
        svc._execute_disposition_cascade(qc, self.employee)

        row = issuable_grn_lines(grn)[0]
        self.assertEqual(row['released_quantity'], Decimal("30.000"))
        self.assertEqual(row['remaining_issuable'], Decimal("30.000"))
        self.assertIsNone(row['unavailable_reason'])
        self.assertTrue(_picker_visible(grn))
