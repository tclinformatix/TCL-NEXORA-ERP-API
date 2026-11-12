"""Production setup fixtures on top of the shared sales world: two work centers, a routing, stock to cost from."""
from datetime import timedelta

from inventory_management.models import Item
from production.bom.models import BillOfMaterial, BOMComponent, BOMOutput, BOMStatus
from production.production_setup.models import (
    RateBasis, Routing, RoutingOperation, WorkCenter, WorkCenterKind, WorkCenterRate,
)

from tests.sales_management.base import D, TODAY, SalesTestBase, stock_in


def add_production_setup(w):
    w.plant_wc = WorkCenter.objects.create(
        company=w.company, name='RMC Plant 1', kind=WorkCenterKind.PLANT, warehouse=w.plant,
        cost_center=w.plant_cost_center)
    w.mixer = WorkCenter.objects.create(
        company=w.company, name='Mixer 1', kind=WorkCenterKind.MACHINE, parent=w.plant_wc,
        cost_center=w.plant_cost_center)
    WorkCenterRate.objects.create(work_center=w.plant_wc, valid_from=TODAY - timedelta(days=60),
                                  labour_rate=D('80'), machine_rate=D('40'), overhead_rate=D('20'))
    WorkCenterRate.objects.create(work_center=w.plant_wc, valid_from=TODAY - timedelta(days=10),
                                  labour_rate=D('100'), machine_rate=D('50'), overhead_rate=D('30'))
    WorkCenterRate.objects.create(work_center=w.mixer, valid_from=TODAY - timedelta(days=60),
                                  rate_basis=RateBasis.PER_UNIT, overhead_rate=D('2'))
    w.routing = Routing.objects.create(company=w.company, name='Concrete batching', item=w.concrete)
    RoutingOperation.objects.create(routing=w.routing, sequence=10, name='Batching', work_center=w.plant_wc,
                                    setup_hours=D('0.5'), run_hours_per_unit=D('0.05'))
    RoutingOperation.objects.create(routing=w.routing, sequence=20, name='Mixing', work_center=w.mixer)
    fg_sub = w.concrete.sub_category
    w.mortar = Item.objects.create(
        company=w.company, sku=f'{w.company.reference_id}-MRT', sub_category=fg_sub, name='Mortar',
        base_uom=w.m3, purchase_uom=w.m3, sale_uom=w.m3, is_stock_item=True, is_producible=True)
    w.slurry = Item.objects.create(
        company=w.company, sku=f'{w.company.reference_id}-SLR', sub_category=fg_sub, name='Slurry',
        base_uom=w.m3, purchase_uom=w.m3, sale_uom=w.m3, is_stock_item=True)
    w.fines = Item.objects.create(
        company=w.company, sku=f'{w.company.reference_id}-FIN', sub_category=fg_sub, name='Fines',
        base_uom=w.m3, purchase_uom=w.m3, sale_uom=w.m3, is_stock_item=True)
    stock_in(w, w.cement, 100, '12')
    stock_in(w, w.sand, 50, '20')
    return w


def make_bom(w, item, components, outputs=(), status=BOMStatus.APPROVED, output_quantity='10', **fields):
    """``components``: (item, qty[, scrap %]); ``outputs``: (item, type, qty, share %, recovery)."""
    fields.setdefault('name', f'{item.name} mix')
    fields.setdefault('valid_from', TODAY - timedelta(days=30))
    bom = BillOfMaterial.objects.create(
        company=w.company, item=item, output_quantity=D(output_quantity), output_uom=item.base_uom,
        status=status, **fields)
    for position, (component, quantity, *rest) in enumerate(components):
        BOMComponent.objects.create(bom=bom, item=component, quantity=D(str(quantity)), uom=component.base_uom,
                                    scrap_percent=D(str(rest[0])) if rest else D('0'), position=position)
    for position, (out, kind, quantity, share, recovery) in enumerate(outputs):
        BOMOutput.objects.create(bom=bom, item=out, output_type=kind, quantity=D(str(quantity)), uom=out.base_uom,
                                 cost_share_percent=D(str(share)), recovery_unit_value=D(str(recovery)),
                                 position=position)
    return bom


class ProductionTestBase(SalesTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        add_production_setup(cls.w)


ORDER_SUBMIT = 'production.production_order.utils.production_order_service.submit_for_signatory'
ORDER_APPROVER = 'production.production_order.utils.production_order_service.final_approver'
RECEIPT_SUBMIT = 'production.execution.utils.receipt_service.submit_for_signatory'
RECEIPT_APPROVER = 'production.execution.utils.receipt_service.final_approver'


class ExecutionTestBase(ProductionTestBase):
    """
    The reference order. BOM: 10 m3 concrete = cement 30 pcs + 2% scrap (manual, at op 10) and sand 5 m3
    (backflush), slurry 1 m3 by-product @ 15, routing batching (0.5 h + 0.05 h/m3 @ 100/50/30) → mixing
    (2/m3 overhead). Standard for 10 m3: material 30.6 × 12 + 5 × 20 = 467.20; conversion 1.0 h × 180 + 10 × 2
    = 200 (labour 100, machine 50, overhead 50); recovery 15; batch 652.20 → 65.22 per m3.
    """

    @classmethod
    def setUpTestData(cls):
        from production.bom.models import IssueMethod, OutputType
        super().setUpTestData()
        w = cls.w
        w.concrete_bom = make_bom(w, w.concrete, [(w.cement, 30, 2), (w.sand, 5)],
                                  [(w.slurry, OutputType.BY_PRODUCT, 1, 0, 15)], routing=w.routing, is_default=True)
        w.concrete_bom.components.filter(item=w.sand).update(issue_method=IssueMethod.BACKFLUSH)
        w.concrete_bom.components.filter(item=w.cement).update(operation_sequence=10)
        stock_in(w, w.cement, 100, '12', w.plant)
        stock_in(w, w.sand, 50, '20', w.plant)

    def new_order(self, quantity='10', **data):
        from production.production_order.utils import production_order_service as orders
        return orders.save_order(self.w.company, self.w.employee, {'item': self.w.concrete, 'quantity': D(quantity),
                                                                    **data})

    def approved_order(self, quantity='10', **data):
        from unittest.mock import patch
        from production.production_order.models import ProductionOrder
        from production.production_order.utils import production_order_service as orders
        order = self.new_order(quantity, **data)
        with patch(ORDER_SUBMIT):
            orders.submit_order(order, self.w.employee)
        with patch(ORDER_APPROVER, return_value=self.w.approver):
            orders.OrderApprovalHandler.post_approval_logic(order.pk)
        return ProductionOrder.objects.get(pk=order.pk)

    def released_order(self, quantity='10', **data):
        from production.production_order.utils import production_order_service as orders
        order, _ = orders.release(self.approved_order(quantity, **data), self.w.employee)
        return order

    def receive(self, order, lines, **data):
        """Save, submit and approve a receipt; ``lines`` = [(output item, quantity)] or raw dicts."""
        from unittest.mock import patch
        from production.execution.models import ProductionReceipt
        from production.execution.utils import receipt_service
        rows = [line if isinstance(line, dict) else
                {'output': order.outputs.get(item=line[0]).pk, 'quantity': D(str(line[1]))} for line in lines]
        receipt = receipt_service.save_receipt(order, self.w.employee, {'lines': rows, **data})
        with patch(RECEIPT_SUBMIT):
            receipt_service.submit_receipt(receipt, self.w.employee)
        with patch(RECEIPT_APPROVER, return_value=self.w.approver):
            receipt_service.ReceiptApprovalHandler.post_approval_logic(receipt.pk)
        return ProductionReceipt.objects.get(pk=receipt.pk)
