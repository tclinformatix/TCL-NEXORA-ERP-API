"""
Material Issue — cross-module integration cascade tests
=======================================================
Exercises the side-effects wired into MaterialIssueService._execute_issue_cascade /
.reverse beyond stock + GL (which test_material_issue_workflow.py already covers):

  A1  requisition fulfilment  — issued_quantity / issue_status roll-up + reversal
  A2  budget consumption      — BOQBudgetingLine.consumption (qty) + planning
                                BudgetActualLink (value) + reversal
  B1  WIP capitalization      — project-tagged issue posts Dr WIP / Cr Inventory
                                (real GL) and records WIPEntry / WIPBalance + reversal

Reuses the MaterialIssueBase fixtures (company, accounts, fiscal period, item, warehouse).
The requisition/budget tests mock the journal (their effects are GL-independent); the
WIP test runs the REAL journal to assert the WIP debit branch end-to-end.
"""

from decimal import Decimal
from unittest.mock import patch

from accounting.models import Account, JournalEntry, JournalLine
from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem, MaterialIssueStatus,
)
from inventory_management.material_issue.utils.material_issue_service import MaterialIssueService
from project_management.planning_and_forecasting.models.wip import WIPEntry, WIPBalance, WIPEntryStatus

from project_management.models import Project
from project_management.budgeting_and_estimation.models import (
    BOQBudgetingHeader, BOQBudgetVersion, BOQBudgetingLine,
)
from project_management.planning_and_forecasting.models.budget import (
    ProjectBudget, BudgetVersion, BudgetLine, BudgetActualLink,
)
from requisition_management.models import Requisition, RequisitionLineItem

from .test_material_issue_workflow import MaterialIssueBase, TODAY


class MaterialIssueIntegrationBase(MaterialIssueBase):
    """Adds project / requisition / BOQ fixtures on top of the stock+GL base."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.project = Project.objects.create(
            project_code="PRJ-MI-01", project_name="MI Integration Project",
        )

    # ── builders ──────────────────────────────────────────────────────────────

    def _make_requisition(self, qty="30.000"):
        requisition = Requisition.objects.create(
            requisition_no="REQ-MI-0001", project=self.project,
            from_store=self.warehouse, to_store=self.warehouse,
            requested_by=self.employee, created_by=self.employee,
            requisition_status='APPROVED',
        )
        req_line = RequisitionLineItem(
            requisition=requisition, line_no=1, requisition_item=self.item,
            requisition_quantity=Decimal(qty), unit=self.uom, unit_price=Decimal("500.000"),
        )
        req_line.save()
        return requisition, req_line

    def _make_boq_line(self, planned="100.000", rate="500.000"):
        header = BOQBudgetingHeader.objects.create(title="MI BOQ", created_by=self.employee)
        version = BOQBudgetVersion.objects.create(budget_header=header, created_by=self.employee)
        return BOQBudgetingLine.objects.create(
            boq_budgeting_header=header, version_id=version, boq_item=self.item,
            boq_item_type='raw_material', planned_quantity=Decimal(planned), unit=self.uom,
            planned_rate=Decimal(rate), planned_cost=Decimal(planned) * Decimal(rate),
            consumption=Decimal("0.000"),
        )

    def _make_issue(self, qty="30.000", *, requisition=None, requisition_line=None, project=None):
        issue = MaterialIssue(
            company=self.company, warehouse=self.warehouse, status=MaterialIssueStatus.PENDING_APPROVAL,
            issue_date=TODAY, issued_by=self.employee, created_by=self.employee,
            last_updated_by=self.employee, requisition=requisition, project=project,
            cost_center=None,
        )
        issue.save()
        MaterialIssueLineItem(
            material_issue=issue, line_no=1, item=self.item, quantity=Decimal(qty),
            requisition_line=requisition_line, created_by=self.employee, last_updated_by=self.employee,
        ).save()
        return issue

    def _run_cascade_mocked_journal(self, issue):
        svc = MaterialIssueService()
        with patch.object(svc._journal_service, "post_issue_journal",
                          return_value=(self._fake_je(), Decimal("15000.000"))):
            svc._execute_issue_cascade(issue, self.employee)
        return svc


class TestRequisitionFulfilment(MaterialIssueIntegrationBase):

    def test_issue_updates_requisition_issued_quantity_and_status(self):
        self._seed_available("100.000", "500.000")
        requisition, req_line = self._make_requisition("30.000")
        issue = self._make_issue("30.000", requisition=requisition, requisition_line=req_line)

        self._run_cascade_mocked_journal(issue)

        req_line.refresh_from_db()
        requisition.refresh_from_db()
        self.assertEqual(req_line.issued_quantity, Decimal("30.0000"))
        self.assertEqual(req_line.issue_status, 'FULLY_ISSUED')
        self.assertEqual(requisition.requisition_status, 'RECIEVED')

    def test_partial_issue_marks_partially_issued(self):
        self._seed_available("100.000", "500.000")
        requisition, req_line = self._make_requisition("50.000")
        issue = self._make_issue("30.000", requisition=requisition, requisition_line=req_line)

        self._run_cascade_mocked_journal(issue)

        req_line.refresh_from_db()
        requisition.refresh_from_db()
        self.assertEqual(req_line.issued_quantity, Decimal("30.0000"))
        self.assertEqual(req_line.issue_status, 'PARTIALLY_ISSUED')
        self.assertEqual(requisition.requisition_status, 'APPROVED')  # not fully issued

    def test_reversal_restores_requisition(self):
        self._seed_available("100.000", "500.000")
        requisition, req_line = self._make_requisition("30.000")
        issue = self._make_issue("30.000", requisition=requisition, requisition_line=req_line)
        svc = self._run_cascade_mocked_journal(issue)

        issue.refresh_from_db()
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal", return_value=None):
            svc.reverse(issue, reversed_by=self.employee, reason="undo")

        req_line.refresh_from_db()
        requisition.refresh_from_db()
        self.assertEqual(req_line.issued_quantity, Decimal("0.0000"))
        self.assertEqual(req_line.issue_status, 'NOT_ISSUED')
        self.assertEqual(requisition.requisition_status, 'APPROVED')

    def test_two_issues_accumulate_without_double_counting(self):
        """
        Two issues against the same line sum to the total issued.

        The axis is recomputed from the source documents rather than accumulated as deltas,
        so this also proves the second cascade does not lose or double the first one's
        quantity.
        """
        self._seed_available("100.000", "500.000")
        requisition, req_line = self._make_requisition("50.000")

        first = self._make_issue("20.000", requisition=requisition, requisition_line=req_line)
        self._run_cascade_mocked_journal(first)
        second = self._make_issue("30.000", requisition=requisition, requisition_line=req_line)
        self._run_cascade_mocked_journal(second)

        req_line.refresh_from_db()
        requisition.refresh_from_db()
        self.assertEqual(req_line.issued_quantity, Decimal("50.000"))
        self.assertEqual(req_line.issue_status, 'FULLY_ISSUED')
        self.assertEqual(requisition.requisition_status, 'RECIEVED')

    def test_recompute_is_idempotent(self):
        """
        Re-running the fulfilment sync leaves the figures untouched.

        This is the property the old delta-based implementation could not offer, and the one
        `manage.py repair_requisition_fulfilment` depends on to be safe to re-run.
        """
        from requisition_management.utils.fulfilment_sync import (
            recompute_for_lines, recompute_requisition_header_status,
        )
        self._seed_available("100.000", "500.000")
        requisition, req_line = self._make_requisition("50.000")
        issue = self._make_issue("30.000", requisition=requisition, requisition_line=req_line)
        self._run_cascade_mocked_journal(issue)

        req_line.refresh_from_db()
        before = (req_line.issued_quantity, req_line.issue_status)

        for _ in range(3):
            recompute_for_lines([req_line.pk])
            recompute_requisition_header_status(requisition.pk)

        req_line.refresh_from_db()
        self.assertEqual((req_line.issued_quantity, req_line.issue_status), before)

    def test_resolve_requisition_line_falls_back_to_po_provenance(self):
        """
        A document line with no `requisition_line` stamp resolves through its PO provenance.

        This is the shape of every GRN-sourced issue written before the stamping fix landed:
        `purchase_order_line` set, `requisition_line` NULL. The fallback is what lets those
        rows count towards the requisition without waiting on a data backfill — and the
        guarded hops must return None rather than raise when any link is missing.
        """
        from types import SimpleNamespace
        from requisition_management.utils.fulfilment_sync import resolve_requisition_line_for

        _, req_line = self._make_requisition("50.000")

        stamped = SimpleNamespace(requisition_line=req_line, purchase_order_line=None)
        self.assertEqual(resolve_requisition_line_for(stamped), req_line)

        via_po = SimpleNamespace(
            requisition_line=None,
            purchase_order_line=SimpleNamespace(tagged_requisition_line=req_line),
        )
        self.assertEqual(resolve_requisition_line_for(via_po), req_line)

        # Direct (non-requisitioned) purchase — no demand to fulfil, and no exception.
        direct = SimpleNamespace(
            requisition_line=None,
            purchase_order_line=SimpleNamespace(tagged_requisition_line=None),
        )
        self.assertIsNone(resolve_requisition_line_for(direct))

        free_form = SimpleNamespace(requisition_line=None, purchase_order_line=None)
        self.assertIsNone(resolve_requisition_line_for(free_form))


class TestBudgetConsumption(MaterialIssueIntegrationBase):

    def test_issue_increments_boq_consumption(self):
        self._seed_available("100.000", "500.000")
        boq_line = self._make_boq_line("100.000", "500.000")
        requisition, req_line = self._make_requisition("30.000")
        req_line.boq_budgeting_line = boq_line
        req_line.save()
        issue = self._make_issue("30.000", requisition=requisition, requisition_line=req_line,
                                 project=self.project)

        svc = self._run_cascade_mocked_journal(issue)

        boq_line.refresh_from_db()
        self.assertEqual(boq_line.consumption, Decimal("30.000"))

        # Reversal restores consumption.
        issue.refresh_from_db()
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal", return_value=None):
            svc.reverse(issue, reversed_by=self.employee, reason="undo")
        boq_line.refresh_from_db()
        self.assertEqual(boq_line.consumption, Decimal("0.000"))

    def test_issue_writes_planning_actual_link(self):
        self._seed_available("100.000", "500.000")
        boq_line = self._make_boq_line("100.000", "500.000")
        budget = ProjectBudget.objects.create(
            project=self.project, company=self.company, title="MI Planning Budget",
            base_currency=self.currency,
        )
        version = BudgetVersion.objects.create(budget=budget, is_baseline=True, is_current=True)
        budget_line = BudgetLine.objects.create(
            version=version, cost_type='procurement', boq_budget_line=boq_line,
            description="proc", quantity=Decimal("100"), unit_rate=Decimal("500"),
        )
        requisition, req_line = self._make_requisition("30.000")
        req_line.boq_budgeting_line = boq_line
        req_line.save()
        issue = self._make_issue("30.000", requisition=requisition, requisition_line=req_line,
                                 project=self.project)

        svc = self._run_cascade_mocked_journal(issue)

        link = BudgetActualLink.objects.filter(
            budget_line=budget_line, actual_source='material_issue').first()
        self.assertIsNotNone(link)
        self.assertEqual(link.actual_amount_base, Decimal("15000.000"))

        # Reversal removes the link.
        issue.refresh_from_db()
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal", return_value=None):
            svc.reverse(issue, reversed_by=self.employee, reason="undo")
        self.assertFalse(BudgetActualLink.objects.filter(
            budget_line=budget_line, actual_source='material_issue').exists())


class TestWIPCapitalization(MaterialIssueIntegrationBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.wip_account = Account.objects.create(
            company=cls.company, code="1180", name="WIP - Projects", account_type="ASSET",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        cls.category.wip_account = cls.wip_account
        cls.category.save(update_fields=['wip_account'])
        cls.cost_center = cls._make_cost_center(cls)

    def _make_cost_center(self):
        from cost_center.models import CostCenter, CostCenterType
        cc_type = CostCenterType.objects.create(company=self.company, type_name="MI CC Type")
        return CostCenter.objects.create(
            cost_center_type=cc_type, cost_center_name="MI CC", cost_center_project=self.project,
        )

    def _make_project_issue(self, qty="30.000"):
        issue = MaterialIssue(
            company=self.company, warehouse=self.warehouse, status=MaterialIssueStatus.PENDING_APPROVAL,
            issue_date=TODAY, issued_by=self.employee, created_by=self.employee,
            last_updated_by=self.employee, project=self.project, cost_center=self.cost_center,
        )
        issue.save()
        MaterialIssueLineItem(
            material_issue=issue, line_no=1, item=self.item, quantity=Decimal(qty),
            created_by=self.employee, last_updated_by=self.employee,
        ).save()
        return issue

    def test_project_issue_posts_wip_and_records_subledger(self):
        self._seed_available("100.000", "500.000")
        issue = self._make_project_issue("30.000")

        svc = MaterialIssueService()
        # REAL journal posting — verifies the WIP debit branch end-to-end.
        svc._execute_issue_cascade(issue, self.employee)

        # GL: a debit leg hit the WIP account (not COGS).
        entry = JournalEntry.objects.filter(external_id=str(issue.pk)).order_by('-id').first()
        self.assertIsNotNone(entry)
        wip_debit = JournalLine.objects.filter(entry=entry, account=self.wip_account, debit__gt=0).first()
        self.assertIsNotNone(wip_debit)
        self.assertEqual(wip_debit.debit, Decimal("15000.000"))
        self.assertFalse(JournalLine.objects.filter(
            entry=entry, account=self.cogs_account, debit__gt=0).exists())

        # Subledger: a CAPITALIZED WIPEntry + balance outstanding == value.
        wip_entry = WIPEntry.objects.get(source_object_id=str(issue.pk))
        self.assertEqual(wip_entry.status, WIPEntryStatus.CAPITALIZED)
        self.assertEqual(wip_entry.amount_base, Decimal("15000.000"))
        balance = WIPBalance.objects.get(project=self.project, item_category=self.category,
                                         cost_center=self.cost_center)
        self.assertEqual(balance.outstanding_base, Decimal("15000.000"))

    def test_reversal_unwinds_wip(self):
        self._seed_available("100.000", "500.000")
        issue = self._make_project_issue("30.000")
        svc = MaterialIssueService()
        svc._execute_issue_cascade(issue, self.employee)

        issue.refresh_from_db()
        # GL reversal is shared infra (covered elsewhere); this test asserts the WIP
        # subledger unwind, so the reversing entry is mocked.
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal", return_value=None):
            svc.reverse(issue, reversed_by=self.employee, reason="undo")

        wip_entry = WIPEntry.objects.get(source_object_id=str(issue.pk))
        self.assertEqual(wip_entry.status, WIPEntryStatus.REVERSED)
        balance = WIPBalance.objects.get(project=self.project, item_category=self.category,
                                         cost_center=self.cost_center)
        self.assertEqual(balance.outstanding_base, Decimal("0.000"))
