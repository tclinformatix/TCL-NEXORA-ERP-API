from rest_framework.permissions import IsAuthenticated
from django.http import HttpResponse
from .pdf_export_utils import PDFExportUtil
from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from accounting.accounts.utility_funcs.account_funcs import AccountUtils
from snapshot.models import CompanyModelSnapShot

#sample export pdf for reference
class PDFExportView(viewsets.ViewSet):
    
    @action(detail=False, methods=['GET'], url_path='sample-export', permission_classes=[IsAuthenticated])
    def sample_export(self, request):
        file_name = request.query_params.get('file_name','System_File')
        company_reference_id = 1
        pdf_util = PDFExportUtil(
            request=request,
            title="Employee Salary Report",
            sub_header="January 2026",
            page_size='A4',
            is_landscape=False,
            alternate_row_colors=False
        )

        table_data = {
            "Employee Name": ["John Doe", "Jane Smith", "Alex Brown"],
            "Department": ["HR", "Finance", "IT"],
            "Salary": [50000, 60000, 55000]
        }

        total_columns = {
            "Salary": 165000
        }

        pdf_util.add_table(
            name="salary_table",
            data_dict=table_data,
            order=1,
            total_columns=total_columns
        )
        
        # company = CompanyModelSnapShot.objects.get(reference_id=1)
        # tree_data = AccountUtils.get_company_coa_hierarchies(company=company)

        # pdf_util = PDFExportUtil(
        #     request=request,
        #     title='Chart of Accounts',
        #     sub_header=f'Company: {company.company_name}',
        #     is_landscape=True
        # )

        # order = 1

        # if 'single' in tree_data:
        #     pdf_util.add_table(
        #         name='single_coa',
        #         data_dict=tree_data['single'],
        #         order=order,
        #         include_serial=False
        #     )
        # else:
        #     if 'mother' in tree_data and tree_data['mother']['Account Name']:
        #         pdf_util.add_table(
        #             name='mother_coa',
        #             data_dict=tree_data['mother'],
        #             order=order,
        #             include_serial=False
        #         )
        #         order += 1

        #     if 'entities' in tree_data:
        #         for entity_type, entities in tree_data['entities'].items():
        #             for ref_id, entity_data in entities.items():
        #                 if entity_data['tree']['Account Name']:  # Only add if has data
        #                     pdf_util.add_table(
        #                         name=f'{entity_type}_{ref_id}',
        #                         data_dict=entity_data['tree'],
        #                         order=order,
        #                         include_serial=False
        #                     )
        #                     order += 1

        return pdf_util.generate_pdf(file_name)

    
    