"""
Masters — Bin Locations.

An overview of every bin location configured for a company, grouped by the
warehouse that holds it.
"""

from django.db.models import Q

from inventory_management.warehouse_management.models import BinLocation

from ..base import (
    FMT_INT,
    BaseInventoryReport, breakdown_section, card, cards_section, column,
    countif, fmt_int, info_section, table_section,
)


class BinReport(BaseInventoryReport):

    REPORT_NAME = 'Bin Locations'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Bins'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        warehouse = self.ctx.resolve_warehouse(params, company)
        search = (params.get('search_name') or '').strip()

        bins = (
            BinLocation.objects.filter(warehouse__in=self.ctx.company_warehouses(company.id))
            .select_related('warehouse')
        )
        if warehouse:
            bins = bins.filter(warehouse=warehouse)
        if search:
            bins = bins.filter(Q(name__icontains=search) | Q(code__icontains=search))
        bins = bins.order_by('warehouse__name', 'code')

        bin_list = list(bins)
        rows = [{
            'code': b.code,
            'name': b.name,
            'warehouse': b.warehouse.name,
            'warehouse_code': b.warehouse.code,
            'warehouse_type': b.warehouse.get_warehouse_type_display(),
            'status': 'Active' if b.is_active else 'Inactive',
        } for b in bin_list]

        active_count = sum(1 for b in bin_list if b.is_active)

        warehouse_buckets = {}
        for row in rows:
            bucket = warehouse_buckets.setdefault(row['warehouse'], {
                'warehouse': row['warehouse'], 'bins': 0})
            bucket['bins'] += 1

        info = {
            'company': company.company_name,
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Bins', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Active Bins', fmt_int(active_count), color='success', fmt=FMT_INT),
                card('Warehouses Covered', fmt_int(len(warehouse_buckets)), color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='Bins by Warehouse',
                rows=sorted(warehouse_buckets.values(), key=lambda b: b['bins'], reverse=True),
                columns=[
                    column('warehouse', 'Warehouse', width=1.8, excel_width=26),
                    column('bins', 'Bins', FMT_INT, width=1.0,
                           excel_agg=countif('warehouse', 'warehouse')),
                ],
                totals={'bins': 'sum'},
            ),
            table_section(
                header='Bin Locations',
                columns=[
                    column('code', 'Code', width=1.2, excel_width=18),
                    column('name', 'Name', width=1.4, excel_width=22),
                    column('warehouse', 'Warehouse', width=1.4, excel_width=22),
                    column('warehouse_code', 'Warehouse Code', width=1.0, excel_width=16),
                    column('warehouse_type', 'Warehouse Type', width=1.2, excel_width=20),
                    column('status', 'Status', width=0.8, align='center'),
                ],
                rows=rows,
                empty_text='No bin location configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
