"""
Which engine a document is routed through: the active, company-wide one of its own company.

A paused engine must not pick up new documents, but approvals already running on it must finish.
"""
import pathlib
import re
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from accounting.payment_management.models import Payment
from accounting.payment_management.utils.payment_service import PaymentService
from accounting.receipt_management.models import Receipt
from accounting.receipt_management.utils.receipt_service import ReceiptService
from snapshot.models import LocationModelSnapshot
from system_manager.signatory_layer.document_workflow import submit_for_signatory
from system_manager.signatory_layer.models import ERPSignatoryApproval, ERPSignatoryEngine, ERPSignatoryLayer
from tests.intercompany.test_reports import ICReportBase
from tests.sales_management.base import SalesTestBase


def make_engine(company, model, signatory=None, **kw):
    engine = ERPSignatoryEngine.objects.create(
        company=company, task_content_type=ContentType.objects.get_for_model(model), **kw)
    if signatory:
        ERPSignatoryLayer.objects.create(engine=engine, layer_number=1, name='1').signatories.add(signatory)
    return engine


class DocumentWorkflowEngineTests(SalesTestBase):

    def setUp(self):
        self.document = self.w.sales_config
        self.location = LocationModelSnapshot.objects.create(
            reference_id='L-ENG', company_reference_id=self.w.company.reference_id,
            company_name='x', location_name='Site')

    def routed_through(self):
        with patch.object(ERPSignatoryApproval, 'create_approvals_for_task') as create:
            submit_for_signatory(self.document, self.w.employee, 'T', 'D')
        return create.call_args.args[1]

    def test_paused_and_location_engines_are_not_picked_up(self):
        make_engine(self.w.company, type(self.document), is_active=False)
        make_engine(self.w.company, type(self.document), location=self.location)
        with self.assertRaisesMessage(ValidationError, 'No approval chain is configured'):
            self.routed_through()

    def test_the_company_wide_engine_wins(self):
        make_engine(self.w.company, type(self.document), location=self.location)
        company_wide = make_engine(self.w.company, type(self.document))
        self.assertEqual(self.routed_through(), company_wide)


class RowWithoutLayerTests(ICReportBase):
    """Line manager, department head and project rows carry no layer, so the engine is looked up."""

    def row(self, layer=None):
        self.receipt = getattr(self, 'receipt', None) or self.seller_receipt('10')
        return ERPSignatoryApproval.objects.create(
            task_content_type=ContentType.objects.get_for_model(Receipt),
            task_object_id=str(self.receipt.pk), layer=layer)

    def test_never_another_companys_engine(self):
        make_engine(self.b.company, Receipt)
        self.assertIsNone(self.row()._get_engine())

    def test_own_company_engine_even_when_paused(self):
        make_engine(self.b.company, Receipt)
        own = make_engine(self.s.company, Receipt, is_active=False)
        self.assertEqual(self.row()._get_engine(), own)

    def test_the_engine_the_task_is_already_running_on(self):
        location = LocationModelSnapshot.objects.create(
            reference_id='L-RUN', company_reference_id='x', company_name='x', location_name='Site')
        make_engine(self.s.company, Receipt)
        running = make_engine(self.s.company, Receipt, self.s.approver, location=location)
        self.row(layer=running.layers.get())
        self.assertEqual(self.row()._get_engine(), running)


class PausedEngineTests(ICReportBase):

    def test_new_payment_falls_back_to_maker_checker(self):
        make_engine(self.s.company, Payment, self.s.approver, is_active=False)
        payment = Payment(company=self.s.company)
        with patch('system_manager.signatory_layer.erp_signatory_approval.utils.'
                   'ERPSignatoryApprovalUtils.create_approvals_for_task') as create:
            PaymentService()._initialize_signatory_chain(payment, MagicMock())
        create.assert_not_called()

    def test_a_document_already_under_a_chain_restarts_it(self):
        """Otherwise the old rows block maker-checker and no new round exists: nobody can act."""
        receipt = self.seller_receipt('10')
        engine = make_engine(self.s.company, Receipt, self.s.approver)
        old = ERPSignatoryApproval.objects.create(
            task_content_type=ContentType.objects.get_for_model(Receipt), task_object_id=str(receipt.pk),
            layer=engine.layers.get(), role_type='signatory', sequence=1, status='Rejected')
        old.role_approvers.add(self.s.approver)
        ERPSignatoryEngine.objects.filter(pk=engine.pk).update(is_active=False)
        with patch.object(ERPSignatoryApproval, 'notify_current_layer'):
            ReceiptService()._initialize_signatory_chain(receipt, MagicMock())
        self.assertEqual(ERPSignatoryApproval.objects.get(task_object_id=str(receipt.pk)).status, 'Pending')


class EngineLookupConventionTests(SimpleTestCase):

    def test_every_document_lookup_asks_for_the_active_company_wide_engine(self):
        """The rule lives in each module's own submit method; this catches a new one that forgets it."""
        root = pathlib.Path(settings.BASE_DIR).parent
        apps = ('accounting', 'asset_management', 'inventory_management', 'procurement', 'production',
                'project_management', 'requisition_management', 'sales')
        files = [p for app in apps for p in (root / app).rglob('*.py')]
        files.append(root / 'system_manager/signatory_layer/document_workflow.py')
        found, wrong = 0, []
        for path in files:
            source = path.read_text(encoding='utf-8')
            for match in re.finditer(r'ERPSignatoryEngine\.objects\b', source):
                found += 1
                call = source[match.start():match.start() + 420]
                if 'is_active=True' not in call or 'location__isnull=True' not in call:
                    wrong.append(f'{path.relative_to(root)}:{source.count(chr(10), 0, match.start()) + 1}')
        self.assertGreater(found, 25)
        self.assertEqual(wrong, [])
