from decimal import Decimal
from django.db.models import Sum
from django.core.exceptions import ValidationError
from ...budgeting_and_estimation.models import BOQBudgetVersion, BOQBudgetingLine
from requisition_management.models import RequisitionLineItem
from procurement.purchase_order.models import PurchaseOrderLineItems
from .pdf_export_utils import BOQItemStatementPDFExportUtil

# PO statuses under which a line's quantity/amount counts as "purchased" against a
# requisition line. Mirrors requisition_management.utils.fulfilment_sync._ORDERED_PO_STATUSES
# so the Purchase Qty/Amount columns stay on the same basis as RequisitionLineItem.ordered_quantity.
_ORDERED_PO_STATUSES = (
    'APPROVED',
    'SENT_TO_VENDOR',
    'PARTIALLY_RECEIVED',
    'FULLY_RECEIVED',
    'PARTIALLY_BILLED',
    'FULLY_BILLED',
    'CLOSED',
)

_TOTAL_KEYS = (
    'budgeting_qty', 'budgeting_total',
    'requisition_qty', 'requisition_amount',
    'purchase_qty', 'purchase_amount',
    'consume_qty', 'consume_amount',
)


class BOQBudgetingItemAndHeaderExportUtils:


    def __init__(self,request):
        self.request = request
        self.title = 'BOQ Item Statement'
        self.first_table_header_name = ''
        self.second_table_header_name = 'BOQ'

    def _zero_totals(self):
        return {key: Decimal('0') for key in _TOTAL_KEYS}

    def _build_item_row(self, line):
        req_agg = RequisitionLineItem.objects.filter(boq_budgeting_line=line).aggregate(
            qty=Sum('requisition_quantity'), amount=Sum('line_total')
        )
        requisition_qty = req_agg['qty'] or Decimal('0')
        requisition_amount = req_agg['amount'] or Decimal('0')

        purchase_agg = PurchaseOrderLineItems.objects.filter(
            tagged_requisition_line__boq_budgeting_line=line,
            purchase_order__status__in=_ORDERED_PO_STATUSES,
        ).aggregate(qty=Sum('ordered_quantity'), amount=Sum('line_total'))
        purchase_qty = purchase_agg['qty'] or Decimal('0')
        purchase_amount = purchase_agg['amount'] or Decimal('0')

        consume_qty = line.consumption or Decimal('0')
        consume_amount = consume_qty * line.planned_rate if line.planned_rate else Decimal('0')

        return {
            'name': line.boq_item.name.capitalize(),
            'budgeting_qty': line.planned_quantity or Decimal('0'),
            'budgeting_unit_price': line.planned_rate or Decimal('0'),
            'budgeting_total': line.planned_cost or Decimal('0'),
            'requisition_qty': requisition_qty,
            'requisition_amount': requisition_amount,
            'purchase_qty': purchase_qty,
            'purchase_amount': purchase_amount,
            'consume_qty': consume_qty,
            'consume_amount': consume_amount,
        }

    def _build_context(self,boq_header_line_item_id):
        try:
            boq_budgeting_version = BOQBudgetVersion.objects.select_related(
                'budget_header', 'budget_header__boq_header_line',
                'budget_header__boq_header_line__boq_header',
                'budget_header__boq_header_line__boq_header__project',
            ).filter(
                budget_header__boq_header_line__id=boq_header_line_item_id,
                version_status='approved',
            ).order_by('-version_no').first()

            if not boq_budgeting_version:
                raise ValidationError('No approved BOQ budgeting version found for this BOQ item.')

            budget_header = boq_budgeting_version.budget_header
            boq_header_lines = budget_header.boq_header_line
            boq_header = boq_header_lines.boq_header
            lines = BOQBudgetingLine.objects.select_related(
                'boq_item', 'boq_item__sub_category', 'boq_item__sub_category__category'
            ).filter(
                boq_budgeting_header=budget_header, version_id=boq_budgeting_version
            ).order_by(
                '-boq_item__sub_category__category__category_priority',
                'boq_item__sub_category__name',
                'boq_item__name',
            )
            project = budget_header.boq_header_line.boq_header.project
            work = budget_header.boq_header_line.boq_header.project_work

            header_details = {
                "title":project.project_type.company.company_name,
                "sub_header":self.title,
            }
            first_table_details = {
                'table_header':self.first_table_header_name,
                'table_data':{
                    'left_column_data':{
                        'Type':project.project_type.type_name,
                        'Work ID':work.project_work_id,
                        'BOQ Item':boq_header_lines.item_name,
                        'BOQ Reference':boq_header_lines.reference_to_client_BOQ,
                        'Is VAT': "Yes" if budget_header.vat > 0 else "No",
                        'Quantity':boq_header_lines.quantity,
                        'Total Amount':boq_header_lines.estimated_cost,
                        'Unit':boq_header_lines.unit.symbol
                    },
                    'right_column_data':{
                        'Project':project.project_name,
                        'Work Name':work.project_work_name,
                        'BOQ No':boq_header_lines.code,
                        'Remarks':boq_header_lines.description,
                        'VAT':budget_header.vat,
                        'Unit Price':boq_header_lines.rate,
                        'Location':project.project_location.location_name
                    }
                }
            }

            # Category -> Sub-category -> Item breakdown (mirrors BOQBudgetingLine's own
            # ordering by boq_item__sub_category__category__category_priority).
            categories = {}
            category_order = []
            grand_totals = self._zero_totals()

            for line in lines:
                category = line.boq_item.sub_category.category
                sub_category = line.boq_item.sub_category

                if category.id not in categories:
                    categories[category.id] = {
                        'label': category.name,
                        'subcategories': {},
                        'subcategory_order': [],
                        'totals': self._zero_totals(),
                    }
                    category_order.append(category.id)
                category_entry = categories[category.id]

                if sub_category.id not in category_entry['subcategories']:
                    category_entry['subcategories'][sub_category.id] = {
                        'label': sub_category.name,
                        'items': [],
                        'totals': self._zero_totals(),
                    }
                    category_entry['subcategory_order'].append(sub_category.id)
                subcategory_entry = category_entry['subcategories'][sub_category.id]

                item_row = self._build_item_row(line)
                subcategory_entry['items'].append(item_row)

                for key in _TOTAL_KEYS:
                    subcategory_entry['totals'][key] += item_row[key]
                    category_entry['totals'][key] += item_row[key]
                    grand_totals[key] += item_row[key]

            category_list = []
            for category_id in category_order:
                category_entry = categories[category_id]
                subcategory_list = [
                    category_entry['subcategories'][sub_id]
                    for sub_id in category_entry['subcategory_order']
                ]
                category_list.append({
                    'label': category_entry['label'],
                    'subcategories': subcategory_list,
                    'totals': category_entry['totals'],
                })

            second_table_details = {
                'table_header': self.second_table_header_name,
                'categories': category_list,
                'grand_totals': grand_totals,
            }

            information = {
                **header_details,
                **first_table_details,
                **second_table_details,
                'project_name': project.project_name,
                'company_reference_id': project.project_type.company.reference_id,
            }

            return information
        except Exception:
            raise

    def generate_pdf(self, boq_header_line_item_id):
        try:
            context = self._build_context(boq_header_line_item_id)

            company_reference_id = context.get('company_reference_id')
            project_name = context.get('project_name', '').replace(' ', '-')
            title = context.get('title', 'Requisition')
            sub_header = context.get('sub_header', '')
            info_data = context.get('table_data', {})
            categories = context.get('categories', [])
            grand_totals = context.get('grand_totals', {})

            pdf_util = BOQItemStatementPDFExportUtil(
                request=self.request,
                title=title,
                sub_header=sub_header,
                is_landscape=True,
                company_reference_id=company_reference_id,
            )

            return pdf_util.generate_pdf(
                file_name=f'{project_name}-BOQ-Item-Statement',
                info_data=info_data,
                info_table_header=self.first_table_header_name,
                second_table_header=self.second_table_header_name,
                categories=categories,
                grand_totals=grand_totals,
            )
        except Exception:
            raise

    def generate_excel(self):
        try:
            pass
        except Exception:
            raise
