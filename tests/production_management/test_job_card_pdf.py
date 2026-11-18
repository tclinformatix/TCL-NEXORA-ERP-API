"""X-07: the production order / job card PDF."""
from unittest.mock import patch

from production.production_order.models import ProductionOrder
from sales.common.reports import documents as docs

from tests.production_management.base import ExecutionTestBase
from tests.sales_management.base import APIMixin

LOGO = 'requisition_management.reports.requisition.pdf_export_utils.RequisitionPDFExportUtil._fetch_company_logo_bytes'


class JobCardPDFTests(APIMixin, ExecutionTestBase):

    def setUp(self):
        super().setUp()
        for target, value in ((LOGO, None), ('sales.common.reports.documents.signature_boxes', [])):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_released_order_prints_materials_operations_and_outputs(self):
        order = self.released_order('10', remarks='Pour <slab> & cure')
        r = self.client.get(f'/api/production/production-orders/{order.pk}/pdf/')
        self.assertEqual(r.status_code, 200, getattr(r, 'data', None))
        self.assertTrue(r.content.startswith(b'%PDF'))
        self.assertEqual(r['Content-Disposition'], f'inline; filename="Job-Card-{order.order_no}.pdf"')
        ctx = docs.production_order(None, order)
        self.assertIsNone(ctx['banner'])
        materials, operations, outputs = ctx['tables']
        self.assertEqual([row[1] for row in materials['rows']], [c.item.name for c in order.components.all()])
        self.assertEqual([row[0] for row in operations['rows']], [o.sequence for o in order.operations.all()])
        self.assertEqual({row[0] for row in outputs['rows']}, {'Main product', 'By-product'})
        self.assertEqual(ctx['info']['Remarks'], 'Pour <slab> & cure')
        self.assertTrue(ctx['info']['BOM'].startswith(order.bom.code))
        self.assertEqual(ctx['info']['Cost Center'], order.cost_center.cost_center_name)

    def test_draft_banner_gate_and_scope(self):
        order = self.new_order('5')
        self.assertEqual(docs.production_order(None, order)['banner'], 'DRAFT — not a final document')
        ProductionOrder.objects.filter(pk=order.pk).update(status='CANCELLED')
        self.assertEqual(docs.production_order(None, ProductionOrder.objects.get(pk=order.pk))['banner'],
                         'CANCELLED')
        url = f'/api/production/production-orders/{order.pk}/pdf/'
        self.check_permission.return_value = False
        self.assertEqual(self.client.get(url).status_code, 403)
        self.check_permission.return_value = True
        self.assertEqual(self.client.get('/api/production/production-orders/'
                                         '00000000-0000-0000-0000-000000000000/pdf/').status_code, 404)
