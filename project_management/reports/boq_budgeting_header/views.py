import logging

from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from project_management.budgeting_and_estimation.boq_budgeting_header.utils import BOQBudgetingHeaderUtils
from project_management.budgeting_and_estimation.models import BOQBudgetingHeader
from project_management.reports.boq_budgeting_header.budget_versioning_breakdown.pdf_export_utils import (
    BOQVersionBreakdownPDFExportUtil,
)
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)


class BOQBudgetingHeaderReportViewSet(viewsets.ViewSet):

    @property
    def _header_utils(self):
        return BOQBudgetingHeaderUtils(self.request)

    @require_hrm_permission('budget-management', 'view')
    @action(detail=False, methods=['GET'], url_path='version-breakdown/pdf', permission_classes=[IsAuthenticated])
    def export_version_breakdown_pdf(self, request):
        try:
            boq_budgeting_header_pk = request.query_params.get('boq_budgeting_header_id')
            if not boq_budgeting_header_pk:
                raise ValidationError('boq_budgeting_header_id is required.')

            boq_header = BOQBudgetingHeader.objects.select_related(
                'boq_header_line__boq_header__project',
                'created_by',
            ).get(id=boq_budgeting_header_pk)

            breakdown = self._header_utils.get_version_breakdown(boq_budgeting_header_pk)

            boq_header_line = boq_header.boq_header_line
            boq_mgmt_header = boq_header_line.boq_header if boq_header_line else None
            project = boq_mgmt_header.project if boq_mgmt_header else None

            info_data = {
                'Budgeting Title': boq_header.title,
                'BOQ Header Code': boq_mgmt_header.code if boq_mgmt_header else 'N/A',
                'Project Name': project.project_name if project else 'N/A',
                'Project Code': project.project_code if project else 'N/A',
                'Total Versions': len(breakdown['versions']),
            }

            company_reference_id = (
                boq_header.created_by.company_reference_id
                if boq_header.created_by
                else ''
            )

            pdf_util = BOQVersionBreakdownPDFExportUtil(
                request=request,
                title='BOQ Budget Version Breakdown',
                company_reference_id=company_reference_id,
            )

            file_name = f'BOQ_Version_Breakdown_{boq_header.title}'

            return pdf_util.generate_pdf(
                file_name=file_name,
                info_data=info_data,
                versions=breakdown['versions'],
                item_types=breakdown['item_types'],
                grand_totals=breakdown['grand_totals'],
            )

        except BOQBudgetingHeader.DoesNotExist:
            return Response({'error': 'BOQ Budgeting Header not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f'Error exporting BOQ version breakdown PDF: {message}', exc_info=True)
            return Response(
                {'error': f'Error exporting PDF. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
