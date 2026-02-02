from audit.mixins import AuditLogMixin
from django.core.exceptions import ValidationError
from ...models import (JournalEntry,JournalLine,Account)
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Protection, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter
from django.http import HttpResponse
from io import BytesIO
from django.utils import timezone
from snapshot.models import CompanyModelSnapShot
from cost_center.models import CostCenter
from accounting.subsidiary_ledger_management.models import (SubsidiaryEntity,AccountSubLedgerPolicy,
                                                            SubLedgerStrictness)
from openpyxl import load_workbook
from django.db import transaction
from decimal import Decimal
from .journal_entry_utils import JournalEntryUtils
from openpyxl.formatting.rule import FormulaRule

import logging
logger = logging.getLogger(__name__)


class JournalEntryLineUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    @property
    def journal_entry_utils(self):
        return JournalEntryUtils(self.request)
    
    def _get_company_name(self):
        try:
            company_id = self.request.user.company_reference_id
            return CompanyModelSnapShot.objects.get(reference_id=company_id).company_name
        except Exception:
            raise
    
    def _validate_subsidiary(self,account_code,subsidiary_code):

        try:
            account = Account.objects.select_related('company').get(code=account_code)   
            policy=AccountSubLedgerPolicy.objects.filter(
                company=account.company,
                account=account,
                is_active=True
            ).first()

            if not policy: # no strict polict, skip even if code is provided
                return

            if policy and policy.strictness == SubLedgerStrictness.REQUIRED:
                if not subsidiary_code:
                    raise ValidationError("This account requires a subsidiary entity (subledger tag) ID.")

            if subsidiary_code:
                entity = SubsidiaryEntity.objects.get(id=subsidiary_code)
                policy.validate_entity(entity)
                if entity.is_active:
                    raise ValidationError("Subsidiary entity with this ID is inactive.")
                
        except Exception:
            raise
    
    def export_bulk_upload_journal_line_template(self, journal_entry_id):
        try:
            journal = JournalEntry.objects.get(id=journal_entry_id)
            wb = Workbook()
            
            ws = wb.active
            ws.title = "Template - Journal Entry Line Item"
            
            # Styles
            bold_font = Font(bold=True)
            red_font = Font(bold=True, color="FF0000") 
            
            header_fill = PatternFill(start_color="DDDDDD", end_color="DDDDDD", fill_type="solid")
            total_fill = PatternFill(start_color="FFFFCC", end_color="FFFFCC", fill_type="solid")
            error_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
            thin_border = Border(left=Side(style='thin'), right=Side(style='thin'), 
                                 top=Side(style='thin'), bottom=Side(style='thin'))

            # A. Company Name (Row 1)
            company_name = self._get_company_name()
            ws.merge_cells('A1:F1')
            title_cell = ws['A1']
            title_cell.value = company_name
            title_cell.font = Font(bold=True, size=14)
            title_cell.alignment = Alignment(horizontal='center')

            # B. Voucher Number (Row 2)
            journal_doc_no = f"Voucher No: {journal.doc_no}"
            ws.merge_cells('A2:F2')
            title_cell_2 = ws['A2']
            title_cell_2.value = journal_doc_no
            title_cell_2.font = Font(bold=True, size=14)
            title_cell_2.alignment = Alignment(horizontal='center')

            # C. Totals Section (Row 3)
            # D3 Label
            ws['D3'] = "TOTALS:"
            ws['D3'].font = bold_font
            ws['D3'].alignment = Alignment(horizontal='right')

            # Formulas for totals (Summing E and F now, not D and E)
            ws['E3'] = "=SUM(E5:E5000)"
            ws['F3'] = "=SUM(F5:F5000)"
            
            for cell in [ws['E3'], ws['F3']]:
                cell.font = bold_font
                cell.fill = total_fill
                cell.number_format = '#,##0.00'

            unbalanced_rule = FormulaRule(
                formula=['ABS($E$3-$F$3)>0.01'], 
                stopIfTrue=True, 
                fill=error_fill,
                font=red_font
            )
            ws.conditional_formatting.add('E3:F3', unbalanced_rule)

            # D. Headers (Row 4)
            headers = [
                ("Account Code", 20),      
                ("Cost Center Code", 50),  
                ("Subsidiary Entity Code", 50), 
                ("Description", 25),       
                ("Debit", 15),             
                ("Credit", 15)             
            ]

            for col_idx, (header_name, width) in enumerate(headers, 1):
                col_letter = get_column_letter(col_idx)
                cell = ws[f'{col_letter}4']
                cell.value = header_name
                cell.font = bold_font
                cell.fill = header_fill
                cell.border = thin_border
                cell.alignment = Alignment(horizontal='center')
                ws.column_dimensions[col_letter].width = width

            # E. Data Entry Area Setup & Validation
            data_start_row = 5
            max_rows = 1000
            
            dv_debit = DataValidation(
                type="custom", 
                formula1=f'=AND(ISNUMBER(E{data_start_row}),F{data_start_row}=0)', 
                allow_blank=True
            )
            dv_debit.error = 'Must be a number and you cannot have both Debit and Credit.'
            dv_debit.errorTitle = 'Invalid Entry'
            dv_debit.prompt = 'Enter Debit amount'
            
            dv_credit = DataValidation(
                type="custom", 
                formula1=f'=AND(ISNUMBER(F{data_start_row}),E{data_start_row}=0)', 
                allow_blank=True
            )
            dv_credit.error = 'Must be a number and you cannot have both Debit and Credit.'
            dv_credit.errorTitle = 'Invalid Entry'
            dv_credit.prompt = 'Enter Credit amount'
            
            ws.add_data_validation(dv_debit)
            ws.add_data_validation(dv_credit)

            # Unlock Cells
            for row in range(data_start_row, max_rows + 1):
                for col in range(1, 7): # Columns A to F (1 to 6)
                    cell = ws.cell(row=row, column=col)
                    cell.protection = Protection(locked=False) # Unlock
                    cell.border = thin_border
                    
                    # Apply specific number formats to DEBIT (5) and CREDIT (6)
                    if col in [5, 6]: 
                        cell.number_format = '#,##0.00'
                        
                        # Add validation to the specific cells
                        if col == 5:
                            dv_debit.add(cell)
                        elif col == 6:
                            dv_credit.add(cell)

            # Enable Sheet Protection
            ws.protection.sheet = True
            ws.protection.autoFilter = False
            ws.protection.enable()

            self._create_reference_sheet(wb, "Ref - Accounts", Account, ["code", "name"])
            self._create_reference_sheet(wb, "Ref - Cost Center", CostCenter, ["id", "cost_center_name"])
            self._create_reference_sheet(wb, "Ref - Subsidiary Entity", SubsidiaryEntity, ["id", "entity_type"])

            # Save to Memory Buffer
            buffer = BytesIO()
            wb.save(buffer)
            buffer.seek(0)

            time = timezone.now().strftime("ExportDate_%d-%m-%y")
            filename = f"Journal_Entry_{journal_entry_id}_Lines_{time}.xlsx"
            
            response = HttpResponse(
                buffer.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            return response

        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error generating template: {str(e)}")
            raise

    def _create_reference_sheet(self, wb, sheet_title, model_class, fields):

        ws = wb.create_sheet(title=sheet_title)
        
        # Headers
        ws['A1'] = "Code / ID"
        ws['B1'] = "Name / Description"
        ws['A1'].font = Font(bold=True)
        ws['B1'].font = Font(bold=True)
        ws.column_dimensions['A'].width = 20
        ws.column_dimensions['B'].width = 40

        # Filter data by company if applicable
        qs = model_class.objects.all()
        company_id = self.request.user.company_reference_id
        location_id = self.request.user.location_reference_id

        if hasattr(model_class, 'company'):
            qs = qs.filter(company__reference_id=company_id)
        if hasattr(model_class, 'is_active'):
             qs = qs.filter(is_active=True)
        # if hasattr(model_class,'cost_center_project'):
        #     qs = qs.filter(cost_center_project__project_type__company__reference_id = company_id)
        # if hasattr(model_class,'cost_center_location'):
        #     qs = qs.filter(cost_center_location__reference_id=location_id)

        # Write data
        for row_idx, obj in enumerate(qs, 2):
            # Dynamic attribute access based on fields list
            code_val = str(getattr(obj, fields[0], ''))
            name_val = getattr(obj, fields[1], '')
            
            ws[f'A{row_idx}'] = code_val
            ws[f'B{row_idx}'] = name_val

        # Lock this sheet entirely so users don't mess up reference data
        ws.protection.sheet = True
        ws.protection.enable()

    def extract_bulk_upload_data(self, file_obj):
        try:
            # data_only=True ensures we read the result of formulas (if any), not the formula itself
            wb = load_workbook(file_obj, data_only=True)
            ws = wb.active
            
            extracted_data = {}
            data_start_row = 5 
            total_debit_sum = Decimal('0.00')
            total_credit_sum = Decimal('0.00')
            for i, row in enumerate(ws.iter_rows(min_row=data_start_row, values_only=True), start=data_start_row):
                
                account_code = row[0]
                cost_center_code = row[1]
                subsidiary_code = row[2]
                description = row[3]
                debit = float(row[4]) if row[4] else 0.0
                credit = float(row[5]) if row[5] else 0.0

                total_debit_sum += Decimal(debit)
                total_credit_sum += Decimal(credit)

                # Skip rows that are completely empty to avoid processing infinite blank lines
                if not any([account_code, cost_center_code, debit, credit]):
                    continue
                try:
                    self._validate_subsidiary(account_code,subsidiary_code)
                except ValidationError as e:
                    raise ValidationError(f"Error in Row: {i}: Must provide {str(e)}")

                # Build the dictionary for this row
                row_item = {
                    "account_code": Account.objects.get(code=str(account_code)).pk if account_code else Exception(f"Account Code not found for row: {i}"),
                    "cost_center_code": str(cost_center_code).strip() if cost_center_code else None,
                    "subsidiary_entity_code": str(subsidiary_code).strip() if subsidiary_code else None,
                    "description": str(description).strip() if description else " ",
                    "debit": debit,
                    "credit": credit
                }

                extracted_data[i] = row_item

            if total_credit_sum != total_debit_sum:
                raise ValidationError("Total Debit and Credit Balance not equal")
            
            return extracted_data

        except Exception as e:
            logger.error(f"Error extracting bulk upload data: {str(e)}")
            raise

    @transaction.atomic
    def add_journal_lines_from_bulk_upload(self):
        try:
            file = self.request.FILES.get('file')
            journal_entry_id = self.request.data.get('journal_entry_id')

            if not file:
                raise ValidationError(f"No file found")
            if not journal_entry_id:
                raise ValidationError("Journal Entry ID is required")
            
            data_dictionary = self.extract_bulk_upload_data(file_obj=file)
            for row,items in data_dictionary.items():
                self.journal_entry_utils.add_lines_to_journal_entry(
                    entry = journal_entry_id,
                    account_id=items.get('account_code'),
                    cost_center_id=items.get('cost_center_code'),
                    description=items.get('description',''),
                    debit=items.get('debit'),
                    credit=items.get('credit'),
                    subsidiary_entity_id=items.get('subsidiary_entity_code',None)
                )
            return True, "Journal Lines added to Journal entry"
        except Exception as e:
            logger.error(f"Error creating journal lines from bulk upload: {str(e)}")
            raise 
