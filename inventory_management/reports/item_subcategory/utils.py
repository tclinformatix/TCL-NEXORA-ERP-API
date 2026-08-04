"""
Masters — Item Sub-Categories.

An overview of every item sub-category configured for a company, the parent
category it belongs to, and how many items are catalogued under it.
"""

from django.db.models import Count, Q

from inventory_management.models import ItemSubCategory

from ..base import (
    FMT_INT,
    BaseInventoryReport, breakdown_section, card, cards_section, column,
    countif, fmt_int, info_section, table_section,
)


class ItemSubCategoryReport(BaseInventoryReport):

    REPORT_NAME = 'Item Sub-Categories'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Item Sub-Categories'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        category = self.ctx.resolve_category(params, company)
        search = (params.get('search_name') or '').strip()

        subcategories = (
            ItemSubCategory.objects.filter(category__company=company)
            .select_related('category')
            .annotate(item_count=Count('items', distinct=True))
        )
        if category:
            subcategories = subcategories.filter(category=category)
        if search:
            subcategories = subcategories.filter(Q(name__icontains=search) | Q(code__icontains=search))
        subcategories = subcategories.order_by('category__name', 'name')

        subcategory_list = list(subcategories)
        rows = [{
            'code': s.code,
            'category_name': s.category.name,
            'category_code': s.category.code,
            'name': s.name,
            'item_count': s.item_count,
        } for s in subcategory_list]

        category_buckets = {}
        for row in rows:
            bucket = category_buckets.setdefault(row['category_name'], {
                'category_name': row['category_name'], 'subcategories': 0, 'items': 0})
            bucket['subcategories'] += 1
            bucket['items'] += row['item_count']

        info = {
            'company': company.company_name,
            'item_category': category.name if category else 'All Categories',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Sub-Categories', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Categories Covered', fmt_int(len(category_buckets)), color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='Sub-Categories by Category',
                rows=sorted(category_buckets.values(), key=lambda b: b['subcategories'], reverse=True),
                columns=[
                    column('category_name', 'Category', width=1.6, excel_width=24),
                    column('subcategories', 'Sub-Categories', FMT_INT, width=1.0,
                           excel_agg=countif('category_name', 'category_name')),
                    column('items', 'Items', FMT_INT, width=1.0),
                ],
                totals={'subcategories': 'sum', 'items': 'sum'},
            ),
            table_section(
                header='Item Sub-Categories',
                columns=[
                    column('code', 'Code', width=1.2, excel_width=18),
                    column('category_name', 'Category', width=1.4, excel_width=22),
                    column('category_code', 'Category Code', width=1.0, excel_width=16),
                    column('name', 'Sub-Category Name', width=1.4, excel_width=22),
                    column('item_count', 'Items', FMT_INT, width=0.8),
                ],
                rows=rows,
                empty_text='No item sub-category configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
