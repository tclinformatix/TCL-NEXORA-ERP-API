from decimal import Decimal

from django.utils.timezone import localtime

from project_management.models import Project
from requisition_management.utils.requisition_utils import RequisitionUtils
from .pdf_export_utils import ItemHistoryPDFExportUtil
from .excel_export_utils import ItemHistoryExcelExportUtil


# Detail table column order — shared by PDF and Excel so formula/column indices align.
DETAIL_COLUMNS = [
    'S/L', 'Requisition No', 'Date', 'Project Work',
    'BOQ Item', 'Budgeting Item', 'Status', 'Quantity', 'Unit Price', 'Line Total',
]

# Budget-context columns dropped when the item has no budget history at all
# (i.e. it is only ever requisitioned as a general item in this project).
BUDGET_COLUMNS = ('Project Work', 'BOQ Item', 'Budgeting Item')


class ItemRequisitionHistoryExportUtils:
    """Builds the context for the Item Requisition History PDF / Excel report."""

    def __init__(self, request):
        self.request = request
        self.title = 'Item Requisition History'
        self.detail_table_header = 'Requisition Records'
        self.info_table_header = 'Report Information'
        self.requisition_utils = RequisitionUtils(request)

    def _boq_item_name(self, line):
        try:
            return line.boq_budgeting_line.boq_budgeting_header.boq_header_line.item_name or ''
        except AttributeError:
            return ''

    def _budget_title(self, line):
        try:
            return line.boq_budgeting_line.boq_budgeting_header.title or ''
        except AttributeError:
            return ''

    def _build_context(self, params):
        qs = self.requisition_utils.get_matched_line_items(params)
        summary_bundle = self.requisition_utils.get_item_history_summary(params)
        summary = summary_bundle['summary']
        facets = summary_bundle.get('facets', {})

        # An item with no project-work / BOQ / budget facets is only ever
        # requisitioned as a general item → drop the budget columns (and the
        # empty by-project-work breakdown / context lists fall away on their own).
        has_budget_context = bool(
            (facets.get('project_works') or [])
            or (facets.get('boq_items') or [])
            or (facets.get('budget_items') or [])
        )
        column_names = (
            list(DETAIL_COLUMNS) if has_budget_context
            else [c for c in DETAIL_COLUMNS if c not in BUDGET_COLUMNS]
        )

        project = (
            Project.objects.select_related('project_type__company')
            .filter(project_code=params.get('project_code'))
            .first()
        )
        if project:
            company = project.project_type.company
            company_name = company.company_name
            company_reference_id = company.reference_id
            project_name = project.project_name
        else:
            company_name = 'NEXORA'
            company_reference_id = ''
            project_name = ''

        # ── Detail rows ────────────────────────────────────────────────────
        # Row dict key order MUST match column_names so Excel formula/column
        # indices align — both derive from DETAIL_COLUMNS order.
        line_items = []
        for idx, line in enumerate(qs, start=1):
            created = line.requisition.created_at
            row = {
                'S/L': idx,
                'Requisition No': line.requisition.requisition_no,
                'Date': localtime(created).strftime('%d %b %Y') if created else '',
                'Project Work': line.project_work.project_work_id if line.project_work else '',
                'BOQ Item': self._boq_item_name(line),
                'Budgeting Item': self._budget_title(line),
                'Status': line.requisition.get_requisition_status_display(),
                'Quantity': line.requisition_quantity,
                'Unit Price': line.unit_price,
                'Line Total': line.line_total,
            }
            if not has_budget_context:
                row = {k: v for k, v in row.items() if k not in BUDGET_COLUMNS}
            line_items.append({str(idx): row})

        unit = summary.get('unit_symbol') or ''
        info_data = {
            'item': summary.get('item_name') or '',
            'project': project_name,
            'unit': unit or '—',
            'status_filter': self._label_status_filter(params.get('status')),
            'date_from': params.get('date_from') or '—',
            'date_to': params.get('date_to') or '—',
        }

        totals = {
            'Quantity': summary.get('total_quantity', Decimal('0')),
            'Line Total': summary.get('total_amount', Decimal('0')),
        }

        return {
            'company_name': company_name,
            'company_reference_id': company_reference_id,
            'project_name': project_name,
            'item_name': summary.get('item_name') or '',
            'info_data': info_data,
            'column_names': column_names,
            'line_items': line_items,
            'totals': totals,
            'summary': summary,
        }

    @staticmethod
    def _label_status_filter(status_param):
        if not status_param:
            return 'All Statuses'
        return ', '.join(s.strip().title() for s in status_param.split(','))

    def _file_name(self, context):
        item = (context.get('item_name') or 'item').replace(' ', '-')
        project = (context.get('project_name') or 'project').replace(' ', '-')
        return f'{project}-{item}-Requisition-History'

    def generate_pdf(self, params):
        context = self._build_context(params)
        pdf_util = ItemHistoryPDFExportUtil(
            request=self.request,
            title=context['company_name'],
            sub_header=f"{self.title} — {context['item_name']}" if context['item_name'] else self.title,
            is_landscape=True,
            company_reference_id=context['company_reference_id'],
        )
        return pdf_util.generate_item_history_pdf(
            file_name=self._file_name(context),
            info_data=context['info_data'],
            info_table_header=self.info_table_header,
            summary=context['summary'],
            column_names=context['column_names'],
            line_items=context['line_items'],
            line_items_table_header=self.detail_table_header,
            totals=context['totals'],
        )

    def generate_excel(self, params):
        context = self._build_context(params)
        util = ItemHistoryExcelExportUtil(
            title=context['company_name'],
            sub_header=f"{self.title} — {context['item_name']}" if context['item_name'] else self.title,
            request=self.request,
            company_reference_id=context['company_reference_id'],
        )
        util.build(
            info_data=context['info_data'],
            info_table_header=self.info_table_header,
            summary=context['summary'],
            column_names=context['column_names'],
            line_items=context['line_items'],
            line_items_table_header=self.detail_table_header,
        )
        return util.generate_excel(file_name=self._file_name(context))
