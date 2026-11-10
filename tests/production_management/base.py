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
