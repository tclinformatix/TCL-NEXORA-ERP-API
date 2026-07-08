# from decimal import Decimal
# from ....budgeting_and_estimation.models import BOQBudgetVersion,BOQBudgetingLine
# from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
# class BOQBudgetingItemAndHeaderExportUtils:


#     def __init__(self,request):
#         self.request = request
#         self.title = 'BOQ Item Statement'
#         self.first_table_header_name = ''
#         self.second_table_header_name = 'BOQ'
#         self.erp_signatory_approval_util = ERPSignatoryApprovalUtils(self.request)

#     def _build_context(self,boq_budgeting_version_id):
#         try:
#             boq_budgeting_version = BOQBudgetVersion.objects.select_related('budget_header','budget_header__boq_header_line',
#                                                                             'budget_header__boq_header_line',
#                                                                             'budget_header__boq_header_line__boq_header',
#                                                                             'budget_header__boq_header_line__boq_header__project').get(pk=boq_budgeting_version_id)
#             budget_header = boq_budgeting_version.budget_header
#             boq_header_lines = budget_header.boq_header_line
#             boq_header = boq_header_lines.boq_header
#             lines = BOQBudgetingLine.objects.select_related('boq_item').filter(boq_budgeting_header=budget_header,version_id=boq_budgeting_version)
#             project = budget_header.boq_header_line.boq_header.project
#             work = budget_header.boq_header_line.boq_header.project_work
#             signatory_approval_details = self.erp_signatory_approval_util.get_signatory_details(self.request,boq_budgeting_version,all_false=True)

#             header_details = {
#                 "title":project.project_type.company.company_name,
#                 "sub_header":self.title, 
#             }
#             first_table_details = {
#                 'table_header':self.first_table_header_name,
#                 'table_data':{
#                     'left_column_data':{
#                         'Type':project.project_type.type_name,
#                         'Work ID':work.project_work_id,
#                         'BOQ Item':boq_header_lines.item_name,
#                         'BOQ Reference':boq_header_lines.reference_to_client_BOQ,
#                         'Is VAT': True if budget_header.vat else False,
#                         'Quantity':boq_header_lines.quantity,
#                         'Total Amount':boq_header_lines.estimated_cost,
#                         'Unit':boq_header_lines.unit.symbol
#                     },
#                     'right_column_data':{
#                         'Project':project.project_name,
#                         'Work Name':work.project_work_name,
#                         'BOQ No':boq_header_lines.code,
#                         'Remarks':boq_header_lines.description,
#                         'VAT':budget_header.vat,
#                         'Unit Price':boq_header_lines.rate,
#                         'Location':project.project_location.location_name
#                     }
#                 }
#             }
#             second_table_details = {
#                 'table_header':self.second_table_header_name,
#                 'table_data':{


#                 }
#             }
#         except Exception:
#             raise

#     def generate_pdf(self):
#         try:
#             pass
#         except Exception:
#             raise

#     def generate_excel(self):
#         try:
#             pass
#         except Exception:
#             raise