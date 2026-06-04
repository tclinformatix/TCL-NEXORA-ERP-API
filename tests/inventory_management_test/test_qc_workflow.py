"""
QC Inspection + Debit Note Workflow Tests
=========================================
Validates the receive-to-quarantine → QC disposition → debit note flow at the
service level (journal posting mocked, same strategy as test_grn_workflow):

  GRN approval        → goods into QUARANTINE stock + payable (received qty)
  QC accept           → QUARANTINE → AVAILABLE
  QC reject → return  → DRAFT Debit Note; on posting withdraws quarantine +
                        reduces payable
  QC reject → scrap   → SCRAP Debit Note; on posting withdraws quarantine,
                        payable unchanged
"""

from decimal import Decimal
from unittest.mock import patch

from accounting.models import JournalEntry
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)
from inventory_management.manage_material_recieve.utils.grn_approval_service import (
    GRNApprovalService,
)
from inventory_management.stock_management.models import (
    WarehouseStockBalance, StockStatus,
)
from inventory_management.quality_control.models import (
    QCInspection, QCInspectionStatus, QCLineDisposition,
)
from inventory_management.quality_control.utils.qc_inspection_service import (
    QCInspectionService,
)
from procurement.purchase_order.models import PurchaseOrderLineItems
from procurement.purchase_payable.models import PurchasePayableRecord
from procurement.purchase_debit_note.models import (
    ProcurementDebitNote, DebitNoteStatus, DebitNoteReasonType,
)
from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService

from tests.inventory_management_test.test_grn_workflow import GRNWorkflowBase, TODAY


class QCWorkflowBase(GRNWorkflowBase):

    def _fake_je(self, tag):
        return JournalEntry.objects.create(
            company=self.company, journal=self.grn_journal, date=TODAY,
            period=self.fiscal_period, currency=self.currency, status="POSTED",
            external_id=f"qc-{tag}-{JournalEntry.objects.count()}",
        )

    def _approve_grn_to_quarantine(self, suffix, qty="50.000"):
        """Approve a GRN (cascade) so `qty` lands in QUARANTINE + a payable exists."""
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(
            received_quantity=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            purchase_order=self.po, warehouse=self.warehouse,
            challan_no=f"CHN-QC-{suffix}", receive_date=TODAY,
            received_by=self.employee, created_by=self.employee,
            status=GoodsReceiptNoteStatus.DRAFT,
        )
        GoodsReceiptNoteLineItem.objects.create(
            grn=grn, line_no=1, po_line_item=self.po_line,
            received_quantity=Decimal(qty), created_by=self.employee,
        )
        svc = GRNApprovalService()
        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(self._fake_je(suffix), Decimal("25000"))):
            svc._execute_approval_cascade(grn, self.employee)
        grn.refresh_from_db()
        return grn

    def _quarantine_qty(self):
        b = WarehouseStockBalance.objects.filter(
            item=self.item, warehouse=self.warehouse, stock_status=StockStatus.QUARANTINE,
        ).first()
        return b.quantity if b else Decimal("0")

    def _available_qty(self):
        b = WarehouseStockBalance.objects.filter(
            item=self.item, warehouse=self.warehouse, stock_status=StockStatus.AVAILABLE,
        ).first()
        return b.quantity if b else Decimal("0")


class TestReceiveToQuarantine(QCWorkflowBase):

    def test_grn_receipt_lands_in_quarantine(self):
        self._approve_grn_to_quarantine("Q1", "50.000")
        self.assertEqual(self._quarantine_qty(), Decimal("50.000"))
        self.assertEqual(self._available_qty(), Decimal("0.000"))


class TestQCCreate(QCWorkflowBase):

    def test_create_from_grn_seeds_lines(self):
        grn = self._approve_grn_to_quarantine("C1", "50.000")
        qc = QCInspectionService().create_from_grn(grn, self.employee)
        self.assertEqual(qc.status, QCInspectionStatus.DRAFT)
        self.assertEqual(qc.line_items.count(), 1)
        line = qc.line_items.first()
        self.assertEqual(line.received_quantity, Decimal("50.000"))
        self.assertEqual(line.accepted_quantity, Decimal("50.000"))

    def test_duplicate_open_qc_blocked(self):
        from django.core.exceptions import ValidationError
        grn = self._approve_grn_to_quarantine("C2", "50.000")
        svc = QCInspectionService()
        svc.create_from_grn(grn, self.employee)
        with self.assertRaises(ValidationError):
            svc.create_from_grn(grn, self.employee)


class TestQCAccept(QCWorkflowBase):

    def test_accept_releases_to_available(self):
        grn = self._approve_grn_to_quarantine("A1", "50.000")
        qc = QCInspectionService().create_from_grn(grn, self.employee)

        QCInspectionService()._execute_disposition_cascade(qc, self.employee)

        self.assertEqual(self._quarantine_qty(), Decimal("0.000"))
        self.assertEqual(self._available_qty(), Decimal("50.000"))
        qc.refresh_from_db()
        self.assertEqual(qc.status, QCInspectionStatus.APPROVED)


class TestQCRejectReturn(QCWorkflowBase):

    def test_reject_return_creates_debit_note_and_posting_reduces_payable(self):
        grn = self._approve_grn_to_quarantine("R1", "50.000")
        qc = QCInspectionService().create_from_grn(grn, self.employee)

        line = qc.line_items.first()
        line.accepted_quantity = Decimal("45.000")
        line.rejected_quantity = Decimal("5.000")
        line.disposition = QCLineDisposition.REJECT_RETURN
        line.defect_reason = "Damaged on arrival"
        line.save()

        QCInspectionService()._execute_disposition_cascade(qc, self.employee)

        # Accepted released; rejected still held in quarantine until DN posts
        self.assertEqual(self._available_qty(), Decimal("45.000"))
        self.assertEqual(self._quarantine_qty(), Decimal("5.000"))

        dn = ProcurementDebitNote.objects.get(qc_inspection=qc)
        self.assertEqual(dn.reason_type, DebitNoteReasonType.RETURN)
        self.assertEqual(dn.status, DebitNoteStatus.DRAFT)

        payable = PurchasePayableRecord.objects.get(grn=grn)
        total_before = payable.total_amount

        # Post the debit note (journal mocked) — rejected 5 × unit cost 500 = 2500
        svc = DebitNoteService()
        with patch.object(svc._journal_service, "post_debit_note_journal",
                          return_value=(self._fake_je("R1DN"), Decimal("2500.000"))):
            svc._execute_posting_cascade(dn, self.employee)

        dn.refresh_from_db()
        self.assertEqual(dn.status, DebitNoteStatus.POSTED)
        self.assertEqual(self._quarantine_qty(), Decimal("0.000"))  # rejected withdrawn

        payable.refresh_from_db()
        self.assertEqual(payable.total_amount, total_before - Decimal("2500.000"))


class TestQCRejectScrap(QCWorkflowBase):

    def test_scrap_posts_without_reducing_payable(self):
        grn = self._approve_grn_to_quarantine("S1", "50.000")
        qc = QCInspectionService().create_from_grn(grn, self.employee)

        line = qc.line_items.first()
        line.accepted_quantity = Decimal("48.000")
        line.rejected_quantity = Decimal("2.000")
        line.disposition = QCLineDisposition.REJECT_SCRAP
        line.defect_reason = "Broken beyond use"
        line.save()

        QCInspectionService()._execute_disposition_cascade(qc, self.employee)

        dn = ProcurementDebitNote.objects.get(qc_inspection=qc)
        self.assertEqual(dn.reason_type, DebitNoteReasonType.SCRAP)

        payable = PurchasePayableRecord.objects.get(grn=grn)
        total_before = payable.total_amount

        svc = DebitNoteService()
        with patch.object(svc._journal_service, "post_debit_note_journal",
                          return_value=(self._fake_je("S1DN"), Decimal("1000.000"))):
            svc._execute_posting_cascade(dn, self.employee)

        dn.refresh_from_db()
        self.assertEqual(dn.status, DebitNoteStatus.POSTED)
        self.assertEqual(self._quarantine_qty(), Decimal("0.000"))  # scrapped withdrawn

        # Scrap is an internal loss — AP/payable is unchanged
        payable.refresh_from_db()
        self.assertEqual(payable.total_amount, total_before)


class TestGRNReversalBlockedAfterQC(QCWorkflowBase):

    def test_reversal_blocked_once_qc_dispositioned(self):
        from django.core.exceptions import ValidationError
        grn = self._approve_grn_to_quarantine("REVQC", "50.000")
        qc = QCInspectionService().create_from_grn(grn, self.employee)
        QCInspectionService()._execute_disposition_cascade(qc, self.employee)

        svc = GRNApprovalService()
        with self.assertRaises(ValidationError):
            with patch("accounting.journal.posting_engine.PostingEngine.reverse_entry"):
                svc.reverse(grn, self.employee, reason="too late")
