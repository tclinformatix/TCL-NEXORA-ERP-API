from ....requisition_summary.models import DailyRequisitionSummaryLineItem, RequisitionSummaryHeader
from ..common.one_page_pdf import export_file_name
from .pdf_export_utils import DailySiteRequisitionPDFExportUtil
from .excel_export_utils import DailySiteRequisitionExcelExportUtil
from decimal import Decimal
from datetime import datetime

ZERO = Decimal('0.00')


class ExportDailySiteRequisitionSummaryUtils:

    def __init__(self, request):
        self.request = request

    HEADER_TYPE_ORDER = [
        RequisitionSummaryHeader.DISEL,
        RequisitionSummaryHeader.SUB_CONTRACTOR_FOODING,
        RequisitionSummaryHeader.BOQ_ITEM,
        RequisitionSummaryHeader.STAFF_MESS_FOODING,
        RequisitionSummaryHeader.OVERHEAD,
    ]

    def _build_context(self, date, project_id=None):
        try:
            line_items = DailyRequisitionSummaryLineItem.objects.select_related(
                'summary_header__project__project_type__company',
                'requisition_line__requisition',
                'requisition_line__requisition_item',
                'requisition_line__unit',
                'added_by',
            ).filter(summary_header__date=date).order_by('summary_header__project__project_name', 'id')
            if project_id:
                line_items = line_items.filter(summary_header__project__project_code=project_id)
            line_items = list(line_items)
            if not line_items:
                return {}

            company = line_items[0].summary_header.project.project_type.company
            labels = dict(RequisitionSummaryHeader.choices)

            # Group by header_type, keyed by the stored value so each item lands once.
            bucket = {}
            for item in line_items:
                bucket.setdefault(item.header_type, []).append(item)
            ordered_types = [ht for ht in self.HEADER_TYPE_ORDER if ht in bucket]
            ordered_types += [ht for ht in bucket if ht not in self.HEADER_TYPE_ORDER]

            project_names, added_by = [], []
            sections = []
            grand = {'amount': ZERO, 'paid': ZERO, 'due': ZERO, 'approved_amount': ZERO}
            for ht in ordered_types:
                rows = []
                totals = {'amount': ZERO, 'paid': ZERO, 'due': ZERO, 'approved_amount': ZERO}
                for i in bucket[ht]:
                    line = i.requisition_line
                    project_name = i.summary_header.project.project_name
                    if project_name not in project_names:
                        project_names.append(project_name)
                    if i.added_by and i.added_by.employee_full_name not in added_by:
                        added_by.append(i.added_by.employee_full_name)
                    staged = i.staged_quantity if i.staged_quantity is not None else line.requisition_quantity
                    rows.append({
                        'project_name': project_name,
                        'requisition_no': line.requisition.requisition_no,
                        'item_name': line.requisition_item.name if line.requisition_item_id else '',
                        'description': line.requisition_remarks or '',
                        'staged_quantity': staged,
                        'requisition_quantity': line.requisition_quantity,
                        'is_partial': staged is not None and line.requisition_quantity is not None and staged < line.requisition_quantity,
                        'unit': (line.unit.symbol or line.unit.name) if line.unit_id else '',
                        'unit_price': line.unit_price,
                        'amount': i.amount,
                        'paid': i.paid,
                        'due': i.due,
                        'approved_amount': i.approved_amount,
                        'remarks': i.remarks or '',
                    })
                    for key in totals:
                        totals[key] += getattr(i, key) or ZERO
                for key in grand:
                    grand[key] += totals[key]
                sections.append({'header_type': ht, 'label': labels.get(ht, ht), 'line_items': rows, 'totals': totals})

            return {
                'company': company,
                'scope': project_names[0] if len(project_names) == 1 else 'All Projects',
                'company_reference_id': company.reference_id,
                'title': company.company_name,
                'sub_title': 'Daily Site Requisition Summary',
                'project_names': ', '.join(project_names),
                'added_by': ', '.join(added_by),
                'date': datetime.strptime(date, "%Y-%m-%d").strftime("%d/%m/%Y"),
                'sections': sections,
                'grand_totals': grand,
            }

        except Exception:
            raise

    def _file_name(self, date, context, project_id=None):
        return export_file_name(context['company'], 'Daily Site Requisition', date, context['scope'])

    def _pdf_exporter(self, date, project_id):
        context = self._build_context(date, project_id)
        if not context:
            raise ValueError("No daily site requisitions found for the given parameters.")
        exporter = DailySiteRequisitionPDFExportUtil(
            request=self.request,
            context=context,
            title=context.get('title', ''),
            company_reference_id=context.get('company_reference_id', ''),
        )
        return exporter, self._file_name(date, context, project_id)

    def generate_pdf(self, date, project_id=None, download=False):
        try:
            exporter, file_name = self._pdf_exporter(date, project_id)
            return exporter.pdf_response(file_name, download=download)
        except Exception:
            raise

    def generate_image(self, date, project_id=None):
        try:
            exporter, file_name = self._pdf_exporter(date, project_id)
            return exporter.png_response(file_name)
        except Exception:
            raise

    def generate_excel(self, date, project_id=None):
        try:
            context = self._build_context(date, project_id)
            if not context:
                raise ValueError("No daily site requisitions found for the given parameters.")

            exporter = DailySiteRequisitionExcelExportUtil(
                title=context.get('title', ''),
                sub_title=context.get('sub_title', ''),
                date=context.get('date', ''),
                project_names=context.get('project_names', ''),
                added_by=context.get('added_by', ''),
            )
            exporter.build(context)
            return exporter.generate_excel(self._file_name(date, context, project_id))
        except Exception:
            raise
