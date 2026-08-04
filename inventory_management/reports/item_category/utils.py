"""
Masters — Item Categories.

An overview of every item category configured for a company: its place in
the parent/child hierarchy, its valuation method and GL account wiring, and
how many sub-categories and items sit under it.
"""

from django.db.models import Count, Q

from inventory_management.models import ItemCategory

from ..base import (
    FMT_INT,
    BaseInventoryReport, card, cards_section, column, countif,
    breakdown_section, fmt_int, info_section, table_section,
)


class ItemCategoryReport(BaseInventoryReport):

    REPORT_NAME = 'Item Categories'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Item Categories'

    @staticmethod
    def _account_name(account):
        return account.name if account else '—'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        search = (params.get('search_name') or '').strip()

        categories = (
            ItemCategory.objects.filter(company=company)
            .select_related('parent', 'inventory_account', 'cogs_account',
                            'adjustment_account', 'wip_account', 'direct_cost_account')
            .annotate(subcategory_count=Count('subcategories', distinct=True),
                      item_count=Count('subcategories__items', distinct=True))
        )
        if search:
            categories = categories.filter(Q(name__icontains=search) | Q(code__icontains=search))
        categories = categories.order_by('-category_priority', 'name')

        category_list = list(categories)
        rows = [{
            'code': c.code,
            'name': c.name,
            'parent': c.parent.name if c.parent else '— Top Level —',
            'valuation_method': c.get_valuation_method_display(),
            'inventory_account': self._account_name(c.inventory_account),
            'cogs_account': self._account_name(c.cogs_account),
            'adjustment_account': self._account_name(c.adjustment_account),
            'wip_account': self._account_name(c.wip_account),
            'direct_cost_account': self._account_name(c.direct_cost_account),
            'priority': c.category_priority,
            'subcategory_count': c.subcategory_count,
            'item_count': c.item_count,
            'status': 'Active' if c.is_active else 'Inactive',
        } for c in category_list]

        active_count = sum(1 for c in category_list if c.is_active)
        total_items = sum(c.item_count for c in category_list)

        valuation_buckets = {}
        for row in rows:
            bucket = valuation_buckets.setdefault(row['valuation_method'], {
                'valuation_method': row['valuation_method'], 'categories': 0, 'items': 0})
            bucket['categories'] += 1
            bucket['items'] += row['item_count']

        info = {
            'company': company.company_name,
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Categories', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Active Categories', fmt_int(active_count), color='success', fmt=FMT_INT),
                card('Items Classified', fmt_int(total_items), color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='Categories by Valuation Method',
                rows=sorted(valuation_buckets.values(), key=lambda b: b['categories'], reverse=True),
                columns=[
                    column('valuation_method', 'Valuation Method', width=1.6, excel_width=24),
                    column('categories', 'Categories', FMT_INT, width=1.0,
                           excel_agg=countif('valuation_method', 'valuation_method')),
                    column('items', 'Items', FMT_INT, width=1.0),
                ],
                totals={'categories': 'sum', 'items': 'sum'},
            ),
            table_section(
                header='Item Categories',
                columns=[
                    column('code', 'Code', width=0.9, excel_width=12),
                    column('name', 'Name', width=1.4, excel_width=22),
                    column('parent', 'Parent Category', width=1.4, excel_width=22),
                    column('valuation_method', 'Valuation Method', width=1.2, excel_width=18),
                    column('inventory_account', 'Inventory Account', width=1.3, excel_width=22),
                    column('cogs_account', 'COGS Account', width=1.3, excel_width=22),
                    column('adjustment_account', 'Adjustment Account', width=1.3, excel_width=22),
                    column('wip_account', 'WIP Account', width=1.2, excel_width=22),
                    column('direct_cost_account', 'Direct Cost Account', width=1.3, excel_width=22),
                    column('priority', 'Priority', FMT_INT, width=0.7),
                    column('subcategory_count', 'Sub-Categories', FMT_INT, width=0.9),
                    column('item_count', 'Items', FMT_INT, width=0.8),
                    column('status', 'Status', width=0.8, align='center'),
                ],
                rows=rows,
                empty_text='No item category configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
