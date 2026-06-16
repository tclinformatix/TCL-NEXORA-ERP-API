from ...quotation.models import SupplierQuotationComparison
from ...rfq.serializers.quotation_comparison_serializers import ComparisonDetailSerializer
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from .pdf_export_utils import ComparisonStatementPDFExportUtil
from decimal import Decimal, InvalidOperation
from rest_framework.exceptions import ValidationError


class ExportComparativeStatementUtils:

    def __init__(self, request):
        self.request = request
        self.title = 'Comparative Statement'
        self.first_table_header_name = 'Comparison Information'
        self.award_summary_header_name = 'Award Summary by Supplier'
        self.second_table_header_name = 'Comparison Grid'
        self.erp_signatory_approval_util = ERPSignatoryApprovalUtils(self.request)

    def _get_comparison(self, pk):
        try:
            return SupplierQuotationComparison.objects.select_related(
                'rfq', 'created_by', 'approved_by', 'rejected_by', 'last_updated_by',
            ).prefetch_related(
                'compared_quotations__supplier',
                'line_awards__rfq_line_item',
                'line_awards__awarded_quotation_line__supplier_quotation__supplier',
            ).get(pk=pk)
        except SupplierQuotationComparison.DoesNotExist:
            raise ValidationError('Comparative Statement not found.')

    def _to_decimal(self, value):
        try:
            return Decimal(str(value))
        except (InvalidOperation, TypeError):
            return None

    def _build_context(self, comparative_statement_pk):
        try:
            cs = self._get_comparison(comparative_statement_pk)
            data = ComparisonDetailSerializer(cs, context={'request': self.request}).data

            company_reference_id = cs.created_by.company_reference_id
            company_name = cs.created_by.company_name

            info_data = {
                'rfq_no': data.get('rfq_no'),
                'requisition_no': data.get('requisition_no'),
                'po_no': data.get('po_no') or '-',
                'status': data.get('status_display'),
                'created_by': data.get('created_by_name'),
                'recommendation_notes': data.get('recommendation_notes') or '-',
            }

            award_summary = [
                {
                    'supplier_name': entry.get('supplier_name'),
                    'total_awarded_lines': entry.get('total_awarded_lines'),
                    'awarded_grand_total': entry.get('awarded_grand_total'),
                }
                for entry in data.get('supplier_summary', [])
            ]

            # Suppliers in a stable order, taken from the compared quotations list
            suppliers = [
                {'supplier_id': sq.get('supplier_id'), 'supplier_name': sq.get('supplier_name')}
                for sq in data.get('compared_quotations_info', [])
            ]

            grid_rows = []
            grid_totals = {supplier['supplier_id']: {
                'unit_price': Decimal('0.00'),
                'vat_pct': Decimal('0.00'),
                'ait_pct': Decimal('0.00'),
                'discount': Decimal('0.00'),
                'line_total': Decimal('0.00'),
            } for supplier in suppliers}

            for grid_line in data.get('comparison_grid', []):
                current_award = grid_line.get('current_award') or {}
                award_to = current_award.get('awarded_to_supplier_name') or '-'

                supplier_values = {}
                supplier_prices = grid_line.get('supplier_prices', {})
                for supplier in suppliers:
                    supplier_id = supplier['supplier_id']
                    price = supplier_prices.get(supplier_id)
                    if not price:
                        continue
                    supplier_values[supplier_id] = {
                        'unit_price': price.get('unit_price'),
                        'vat_pct': price.get('vat_pct'),
                        'ait_pct': price.get('ait_pct'),
                        'discount': price.get('discount'),
                        'line_total': price.get('line_total'),
                    }
                    for field in ('unit_price', 'vat_pct', 'ait_pct', 'discount', 'line_total'):
                        amount = self._to_decimal(price.get(field))
                        if amount is not None:
                            grid_totals[supplier_id][field] += amount

                grid_rows.append({
                    'line_no': grid_line.get('line_no'),
                    'item_name': grid_line.get('item_name'),
                    'quantity': grid_line.get('quantity'),
                    'supplier_values': supplier_values,
                    'award_to': award_to,
                })

            grid_totals = {
                supplier_id: {field: str(value) for field, value in totals.items()}
                for supplier_id, totals in grid_totals.items()
            }

            signatory_data = {}
            for sequence, approvals in (data.get('signatory_details') or {}).items():
                approved = [
                    {
                        'id': a['action_by_information'].get('id'),
                        'full_name': a['action_by_information'].get('full_name'),
                        'department_name': a['action_by_information'].get('department_name'),
                        'designation_title': a['action_by_information'].get('designation_title'),
                        'comments': a['sequence_approver_informtion'].get('comments'),
                        'action_at': a['action_at'],
                    }
                    for a in approvals
                    if a['status'] == 'Approved' and a['action_by_information']
                ]
                if approved:
                    signatory_data[sequence] = approved

            information = {
                'title': company_name,
                'sub_header': self.title,
                'company_reference_id': company_reference_id,
                'comparison_no': data.get('comparison_no'),
                'info_data': info_data,
                'award_summary': award_summary,
                'suppliers': suppliers,
                'grid_rows': grid_rows,
                'grid_totals': grid_totals,
                'signatory_data': signatory_data,
            }
            return information
        except ValidationError:
            raise
        except Exception:
            raise

    def generate_pdf(self, comparative_statement_pk):
        try:
            context = self._build_context(comparative_statement_pk)

            company_reference_id = context.get('company_reference_id')
            title = context.get('title') or 'Comparative Statement'
            sub_header = context.get('sub_header', '')
            comparison_no = context.get('comparison_no', '')

            pdf_util = ComparisonStatementPDFExportUtil(
                request=self.request,
                title=title,
                sub_header=sub_header,
                is_landscape=True,
                company_reference_id=company_reference_id
            )

            return pdf_util.generate_comparison_statement_pdf(
                file_name=f'{comparison_no}-Comparative-Statement',
                info_data=context.get('info_data'),
                info_table_header=self.first_table_header_name,
                award_summary=context.get('award_summary'),
                award_summary_header=self.award_summary_header_name,
                suppliers=context.get('suppliers'),
                grid_rows=context.get('grid_rows'),
                grid_totals=context.get('grid_totals'),
                grid_table_header=self.second_table_header_name,
                signatory_data=context.get('signatory_data'),
            )
        except Exception:
            raise
