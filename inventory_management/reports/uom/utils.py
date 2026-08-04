"""
Masters — Units of Measure.

An overview of every UOM configured for a company, how heavily each one is
used (as an item's base/purchase/sale unit and in conversion rules), and the
conversion rules between them — so a duplicate or unused UOM is visible
before anyone tries to clean it up.
"""

from django.db.models import Count, Q

from inventory_management.models import Item, UnitOfMeasure, UoMConversion

from ..base import (
    FMT_INT, FMT_NUMBER,
    BaseInventoryReport, card, cards_section, column, fmt_int,
    info_section, table_section,
)


class UOMReport(BaseInventoryReport):

    REPORT_NAME = 'Units of Measure'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'UOM'

    @staticmethod
    def _usage_counts(company, uom_ids, field):
        rows = (Item.objects.filter(company=company, **{f'{field}_id__in': uom_ids})
                .values(f'{field}_id').annotate(c=Count('id')))
        return {row[f'{field}_id']: row['c'] for row in rows}

    def build(self, params):
        company = self.ctx.resolve_company(params)
        search = (params.get('search_name') or '').strip()

        uoms = UnitOfMeasure.objects.filter(company=company)
        if search:
            uoms = uoms.filter(Q(name__icontains=search) | Q(symbol__icontains=search))
        uom_list = list(uoms.order_by('name'))
        uom_ids = [u.id for u in uom_list]

        base_counts = self._usage_counts(company, uom_ids, 'base_uom')
        purchase_counts = self._usage_counts(company, uom_ids, 'purchase_uom')
        sale_counts = self._usage_counts(company, uom_ids, 'sale_uom')
        from_counts = {
            row['from_uom_id']: row['c'] for row in
            UoMConversion.objects.filter(company=company, from_uom_id__in=uom_ids)
            .values('from_uom_id').annotate(c=Count('id'))
        }
        to_counts = {
            row['to_uom_id']: row['c'] for row in
            UoMConversion.objects.filter(company=company, to_uom_id__in=uom_ids)
            .values('to_uom_id').annotate(c=Count('id'))
        }

        rows = [{
            'name': u.name,
            'symbol': u.symbol,
            'used_as_base': base_counts.get(u.id, 0),
            'used_as_purchase': purchase_counts.get(u.id, 0),
            'used_as_sale': sale_counts.get(u.id, 0),
            'conversions_from': from_counts.get(u.id, 0),
            'conversions_to': to_counts.get(u.id, 0),
        } for u in uom_list]

        conversions = (UoMConversion.objects.filter(company=company)
                       .select_related('from_uom', 'to_uom')
                       .order_by('from_uom__name', 'to_uom__name'))
        conversion_rows = [{
            'from_uom': f'{c.from_uom.name} ({c.from_uom.symbol})',
            'to_uom': f'{c.to_uom.name} ({c.to_uom.symbol})',
            'conversion_type': c.get_conversion_type_display(),
            'factor': c.factor,
            'formula': c.formula or '—',
            'inverse_formula': c.inverse_formula or '—',
            'active': 'Yes' if c.is_active else 'No',
        } for c in conversions]

        info = {
            'company': company.company_name,
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total UOMs', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Conversion Rules', fmt_int(len(conversion_rows)), color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            table_section(
                header='Units of Measure',
                columns=[
                    column('name', 'Name', width=1.6, excel_width=22),
                    column('symbol', 'Symbol', width=0.8, align='center', excel_width=12),
                    column('used_as_base', 'Used as Base UOM', FMT_INT, width=1.0),
                    column('used_as_purchase', 'Used as Purchase UOM', FMT_INT, width=1.1),
                    column('used_as_sale', 'Used as Sale UOM', FMT_INT, width=1.0),
                    column('conversions_from', 'Conversions (From)', FMT_INT, width=1.1),
                    column('conversions_to', 'Conversions (To)', FMT_INT, width=1.0),
                ],
                rows=rows,
                empty_text='No unit of measure configured for this company.',
            ),
            table_section(
                header='UOM Conversion Rules',
                columns=[
                    column('from_uom', 'From UOM', width=1.6, excel_width=22),
                    column('to_uom', 'To UOM', width=1.6, excel_width=22),
                    column('conversion_type', 'Type', width=1.0, excel_width=14),
                    column('factor', 'Factor', FMT_NUMBER, width=0.9),
                    column('formula', 'Formula', width=1.6, excel_width=22),
                    column('inverse_formula', 'Inverse Formula', width=1.6, excel_width=22),
                    column('active', 'Active', width=0.7, align='center'),
                ],
                rows=conversion_rows,
                empty_text='No conversion rule configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
