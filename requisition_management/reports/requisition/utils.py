from ...models import (Requisition,RequisitionLineItem)
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from .pdf_export_utils import RequisitionPDFExportUtil
from .excel_export_utils import RequisitionExcelExportUtil
from project_management.budgeting_and_estimation.utils.utils import BudgetUtils
from decimal import Decimal, InvalidOperation

# Placeholder for a missing/null value in the export — a multi-dash string reads
# more clearly in a printed table cell than a single dash or a blank.
EMPTY = '----'


def _accounting(value, decimal_places):
    """Format a number in accounting style: thousands separators, fixed decimals,
    negatives in parentheses. Blank/None -> EMPTY. Non-numeric -> passed through."""
    if value is None or value == '':
        return EMPTY
    try:
        num = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return str(value)
    formatted = f"{abs(num):,.{decimal_places}f}"
    return f"({formatted})" if num < 0 else formatted


def _fmt_qty(value):
    """Quantities: 3 decimal places (matches ModelSettings.DECIMAL_PLACES)."""
    return _accounting(value, 3)


def _fmt_amount(value):
    """Monetary values: 3 decimal places."""
    return _accounting(value, 3)


def _attr(obj, *path, default=EMPTY):
    """Safely walk a chain of attributes/relations, returning ``default`` as soon
    as any link in the chain is None or missing (e.g. a nullable FK)."""
    for name in path:
        if obj is None:
            return default
        obj = getattr(obj, name, None)
    return default if obj is None else obj


def _fmt_employee(employee):
    """``<full name> (<employee id>)`` — the house convention for crediting a
    document action (created/approved/rejected/submitted by...) to a specific
    person, already used across the codebase (``audit/utils.py``,
    ``requisition_by`` below, purchase order's purchaser/delivery contact,
    signatory overrides, etc). Dashed when there is no employee to credit, not a
    bare ``' ()'``.
    """
    if employee is None:
        return EMPTY
    name = _attr(employee, 'employee_full_name')
    emp_id = _attr(employee, 'employee_id')
    return f'{name} ({emp_id})' if emp_id and emp_id != EMPTY else name


class ExportRequisitionUtils:

    # Column headings that carry a grand total. Both the PDF and Excel writers place a total
    # by looking the key up in `column_names` and SILENTLY skip anything that does not match,
    # so these must be the exact strings used in the header row — hence the shared constants
    # rather than repeated literals. (A stale 'Total Price' key is what left the Total Amount
    # column without a total in both formats.)
    COL_REQUISITION_QUANTITY = 'Requisition Quantity'
    COL_UNIT_PRICE = 'Unit Price'
    COL_TOTAL_AMOUNT = 'Total Amount'

    def __init__(self,request):
        self.request = request
        self.title = 'Materials/Fund Requisition'
        self.first_table_header_name = 'Requisition Information'
        self.second_table_header_name = 'Requisition Details'
        self.erp_signatory_approval_util = ERPSignatoryApprovalUtils(self.request)

    def _build_context(self,requisition_id):
        try:
            requisition = Requisition.objects.select_related('project','project__project_type__company',
                                                             'from_store','to_store','requested_by').get(id=requisition_id)
            requisition_line_items = RequisitionLineItem.objects.select_related('project_work','requisition_item',
                                                                                'boq_budgeting_line__boq_budgeting_header__boq_header_line').filter(requisition=requisition).order_by('-created_at')
            signatory_approval_details = self.erp_signatory_approval_util.get_signatory_details(self.request,requisition,all_false=True)

            main_data = []
            grand_total_unit_price = Decimal('0.00')
            grand_total_price = Decimal('0.00')
            grand_total_requisition_budget_quantity = Decimal('0.00')
            for idx,item in enumerate(requisition_line_items,start=1):
                current_budget = BudgetUtils.get_line_item_current_budget_values(item)
                available_on_current_date = current_budget['available_quantity_of_budget_on_current_date']
                budget_unit = _attr(item, 'boq_budgeting_line', 'unit', 'symbol', default='')
                planned_qty = _fmt_qty(item.boq_budgeting_line.planned_quantity) if item.boq_budgeting_line else None
                req_unit = _attr(item, 'unit', 'symbol', default='')
                main_data.append({
                    f'{idx}':{
                        'S/L':idx,
                        'Project Work Name': _attr(item, 'project_work', 'project_work_name'),
                        'BOQ Item': _attr(item, 'boq_budgeting_line', 'boq_budgeting_header', 'boq_header_line', 'item_name'),
                        'Requisition Item': _attr(item, 'requisition_item', 'name'),
                        'Remarks':item.requisition_remarks or EMPTY,
                        'Planned Budget Quantity': f"{planned_qty} {budget_unit}".strip() if planned_qty is not None else EMPTY,
                        'Requisition Quantity': f"{_fmt_qty(item.requisition_quantity)} {req_unit}".strip(),
                        'Total Committed Requisition Quantity\n(On Requisition Date)': _fmt_qty(item.total_committed_quantity_on_requisition_date),
                        'Remaining Quantity from Budget\n(On Requisition Date)': _fmt_qty(item.remaining_quantity_on_requisition_date),
                        'Available Quantity from Budget\n(On Current Date)': _fmt_qty(available_on_current_date) if available_on_current_date is not None else EMPTY,
                        'Unit Price': _fmt_amount(item.unit_price),
                        'Total Amount': _fmt_amount(item.line_total)
                    }
                })
                grand_total_unit_price += item.unit_price or Decimal('0.00')
                grand_total_price += item.line_total or Decimal('0.00')
                grand_total_requisition_budget_quantity += item.requisition_quantity or Decimal('0.00')


            header_details = {
                "title": _attr(requisition, 'project', 'project_type', 'company', 'company_name'),
                "sub_header":self.title,
            }

            requested_by = requisition.requested_by
            requisition_by = (
                f"{requested_by.employee_full_name} ({requested_by.employee_id})"
                if requested_by else EMPTY
            )
            first_table_details = {
                'table_header':self.first_table_header_name,
                'table_data':{
                    'project_name': _attr(requisition, 'project', 'project_name'),
                    'requisition_from': (
                        _attr(requisition, 'from_store', 'name')
                        if requisition.from_store_id else 'Vendor purchase'
                    ),
                    'requisition_to': _attr(requisition, 'to_store', 'name'),
                    'requisition_by': requisition_by,
                    'requisition_no': requisition.requisition_no or EMPTY,
                    'requisition_date': requisition.created_at.strftime("%d-%m-%y") if requisition.created_at else EMPTY,
                    'remarks': requisition.remarks or EMPTY,
                    'status': (requisition.requisition_status or EMPTY).upper()
                }
            }

            second_table_details = {
                'table_header': self.second_table_header_name,
                'column_names': ['S/L','Project Work Name.','BOQ Item','Requisition Item','Remarks','Planned Budget Quantity',
                                 self.COL_REQUISITION_QUANTITY,
                                 'Total Committed Requisition Quantity (On Requisition Date)','Remaining Quantity from Budget (On Requisition Date)',
                                 'Available Quantity from Budget (On Current Date)',
                                 self.COL_UNIT_PRICE, self.COL_TOTAL_AMOUNT],
                'table_date': main_data
            }

            signatory_details = {}
            for sequence, approvals in signatory_approval_details.items():
                approved = [
                    {
                        'id': a['action_by_information'].get('id'),
                        'employee_id': a['action_by_information'].get('id'),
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
                    signatory_details[sequence] = approved
            information = {
                **header_details,
                **first_table_details,
                **second_table_details,
                **signatory_details,
                'project_name': _attr(requisition, 'project', 'project_name'),
                'company_reference_id': _attr(requisition, 'project', 'project_type', 'company', 'reference_id'),
                'grand_total_unit_price':grand_total_unit_price,
                'grand_total_price': grand_total_price,
                'grand_total_requisition_budget_quantity':grand_total_requisition_budget_quantity
            }
        
            return information
        except Exception:
            raise

    @classmethod
    def _build_totals(cls, context):
        """
        Grand totals for the line-items table, keyed by the exact column heading each one
        belongs under. Shared by both exporters — they previously carried their own copy of
        this dict, so a single wrong key broke the PDF and the Excel together.
        """
        return {
            cls.COL_REQUISITION_QUANTITY: _fmt_qty(
                context.get('grand_total_requisition_budget_quantity')),
            cls.COL_UNIT_PRICE: _fmt_amount(context.get('grand_total_unit_price')),
            cls.COL_TOTAL_AMOUNT: _fmt_amount(context.get('grand_total_price')),
        }

    @staticmethod
    def _build_export_file_name(context, requisition_id):
        company_name = context.get('title') or 'Company'
        project_name = context.get('project_name') or ''
        requisition_no = context.get('table_data', {}).get('requisition_no') or requisition_id
        parts = [company_name, project_name, 'Requisition', str(requisition_no)]
        file_name = '_'.join(str(part).strip() for part in parts if str(part).strip())
        return file_name.replace(' ', '_')

    def generate_pdf(self, requisition_id):
        try:
            context = self._build_context(requisition_id)

            company_reference_id = context.get('company_reference_id')
            title = context.get('title', 'Requisition')
            file_name = self._build_export_file_name(context, requisition_id)
            sub_header = context.get('sub_header', '')
            info_data = context.get('table_data', {})
            column_names = context.get('column_names', [])
            line_items = context.get('table_date', [])
            signatory_data = {k: v for k, v in context.items() if isinstance(k, int)}
            totals = self._build_totals(context)

            pdf_util = RequisitionPDFExportUtil(
                request=self.request,
                title=title,
                sub_header=sub_header,
                is_landscape=True,
                company_reference_id=company_reference_id
            )

            return pdf_util.generate_requisition_pdf(
                file_name=file_name,
                info_data=info_data,
                info_table_header=self.first_table_header_name,
                column_names=column_names,
                line_items=line_items,
                line_items_table_header=self.second_table_header_name,
                signatory_data=signatory_data,
                totals=totals,
            )
        except Exception:
            raise

    def generate_excel(self, requisition_id):
        try:
            context = self._build_context(requisition_id)

            title = context.get('title', 'Requisition')
            file_name = self._build_export_file_name(context, requisition_id)
            sub_header = context.get('sub_header', '')
            info_data = context.get('table_data', {})
            column_names = context.get('column_names', [])
            line_items = context.get('table_date', [])
            totals = self._build_totals(context)

            util = RequisitionExcelExportUtil(title=title, sub_header=sub_header)
            util.build(
                info_data=info_data,
                info_table_header=self.first_table_header_name,
                column_names=column_names,
                line_items=line_items,
                line_items_table_header=self.second_table_header_name,
                totals=totals,
            )
            return util.generate_excel(file_name=file_name)
        except Exception:
            raise
