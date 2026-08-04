"""
Masters — Warehouses.

An overview of every warehouse configured for a company: its type, the
project/cost centre it belongs to, and how many bins it has.
"""

from django.db.models import Count, Q

from ..base import (
    FMT_INT,
    BaseInventoryReport, breakdown_section, card, cards_section, column,
    countif, fmt_int, info_section, table_section,
)


class WarehouseReport(BaseInventoryReport):

    REPORT_NAME = 'Warehouses'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Warehouses'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        search = (params.get('search_name') or '').strip()

        warehouses = (
            self.ctx.company_warehouses(company.id)
            .select_related('project', 'cost_center')
            .annotate(bin_count=Count('bins', distinct=True))
        )
        if search:
            warehouses = warehouses.filter(Q(name__icontains=search) | Q(code__icontains=search))
        warehouses = warehouses.order_by('name')

        warehouse_list = list(warehouses)
        rows = [{
            'code': w.code,
            'name': w.name,
            'warehouse_type': w.get_warehouse_type_display(),
            'project': w.project.project_name if w.project else '—',
            'cost_center': w.cost_center.cost_center_name if w.cost_center else '—',
            'address': w.address or '—',
            'bin_count': w.bin_count,
            'status': 'Active' if w.is_active else 'Inactive',
        } for w in warehouse_list]

        active_count = sum(1 for w in warehouse_list if w.is_active)
        total_bins = sum(row['bin_count'] for row in rows)

        type_buckets = {}
        for row in rows:
            bucket = type_buckets.setdefault(row['warehouse_type'], {
                'warehouse_type': row['warehouse_type'], 'warehouses': 0, 'bins': 0})
            bucket['warehouses'] += 1
            bucket['bins'] += row['bin_count']

        info = {
            'company': company.company_name,
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Warehouses', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Active Warehouses', fmt_int(active_count), color='success', fmt=FMT_INT),
                card('Total Bins', fmt_int(total_bins), color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='Warehouses by Type',
                rows=sorted(type_buckets.values(), key=lambda b: b['warehouses'], reverse=True),
                columns=[
                    column('warehouse_type', 'Type', width=1.6, excel_width=24),
                    column('warehouses', 'Warehouses', FMT_INT, width=1.0,
                           excel_agg=countif('warehouse_type', 'warehouse_type')),
                    column('bins', 'Bins', FMT_INT, width=0.9),
                ],
                totals={'warehouses': 'sum', 'bins': 'sum'},
            ),
            table_section(
                header='Warehouses',
                columns=[
                    column('code', 'Code', width=0.9, excel_width=12),
                    column('name', 'Name', width=1.5, excel_width=24),
                    column('warehouse_type', 'Type', width=1.2, excel_width=20),
                    column('project', 'Project', width=1.3, excel_width=22),
                    column('cost_center', 'Cost Center', width=1.2, excel_width=20),
                    column('address', 'Address', width=1.8, excel_width=30),
                    column('bin_count', 'Bins', FMT_INT, width=0.7),
                    column('status', 'Status', width=0.8, align='center'),
                ],
                rows=rows,
                empty_text='No warehouse configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
