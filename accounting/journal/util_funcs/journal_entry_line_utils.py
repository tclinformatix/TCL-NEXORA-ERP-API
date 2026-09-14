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
from ...serializers import AccountListSerializer
from cost_center.serializers.cost_center_serializers import CostCenterListSerializer
from ...models import Account,CompanyAccountingConfig
from openpyxl import load_workbook
from django.db import transaction
from decimal import Decimal
from .journal_entry_utils import JournalEntryUtils
from openpyxl.formatting.rule import FormulaRule
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from audit.models import CRUDLog
from django.utils.timezone import localtime, now
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from django.db.models import Q
import logging
logger = logging.getLogger(__name__)


class JournalEntryLineUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)
        self.user_companies = self.user_access_service_utils.get_user_company()[1]

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    @property
    def journal_entry_utils(self):
        return JournalEntryUtils(self.request)
    
    def utility_informations(self):
        """Helper functions to fetch utility informations"""
        try:
            informations = {}
            account_search = self.request.query_params.get('account_search',None)
            cost_center_search = self.request.query_params.get('cost_center_search',None)

            informations['accounts'] = self._get_company_accounts(account_search)
            informations['cost_centers'] = self._get_company_cost_centers(cost_center_search)
            return informations
        except Exception as e:
            logger.error(f"Error getting Utility Informations from JournalUtils: {str(e)}",exc_info=True)
            raise

    def _get_company_accounts(self,account_search):
        try:
            company_uuid = self.request.query_params.get('company_id')
            if not company_uuid:
                raise ValidationError("Company ID is required")
            accounts = []
            if account_search:
                try:
                    company = CompanyModelSnapShot.objects.get(id=company_uuid)
                    company_accounting_configuration = CompanyAccountingConfig.objects.get(company=company)
                except CompanyModelSnapShot.DoesNotExist:
                    logger.error(f"Error getting company with this uuid: {company_uuid}",exc_info=True)
                    raise
                if company_accounting_configuration.coa_type == 'SINGLE':
                    accounts = Account.objects.select_related('parent').filter(company=company,coa_entity_id='').filter(
                        Q(code__icontains=account_search)|
                        Q(name__icontains=account_search)
                    )
                else:
                    coa_entity_id = self.request.query_params.get('coa_entity_id')
                    accounts = Account.objects.select_related('parent').filter(company=company,coa_entity_id=coa_entity_id).filter(
                        Q(code__icontains=account_search)|
                        Q(name__icontains=account_search)
                    )
            return AccountListSerializer(accounts,many=True).data
        except Exception:
            raise

    def _get_company_cost_centers(self,cost_center_search):
        try:
            company_uuid = self.request.query_params.get('company_id')
            if not company_uuid:
                raise ValidationError("Company ID is required")
            cost_centers = []
            if cost_center_search:
                try:
                    company = CompanyModelSnapShot.objects.get(id=company_uuid)
                except CompanyModelSnapShot.DoesNotExist:
                    logger.error(f"Error getting company with this uuid: {company_uuid}",exc_info=True)
                    raise
                cost_centers = CostCenter.objects.filter(cost_center_type__company = company).filter(
                    Q(cost_center_name__icontains=cost_center_search)|
                    Q(short_name__icontains=cost_center_search)
                )
            return CostCenterListSerializer(cost_centers,many=True).data
        except Exception:
            raise
    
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
                if not entity.is_active:
                    raise ValidationError("Subsidiary entity with this ID is inactive.")
                
        except Exception:
            raise
    
    def export_bulk_upload_journal_line_template(self, journal_entry_id):
        try:
            journal = JournalEntry.objects.select_related('company').get(id=journal_entry_id)
            SystemManager._check_user_company_permission(self.user_companies,journal.company.id)
            wb = Workbook()
            
            ws = wb.active
            ws.title = "Template - Voucher Entry Line Item"
            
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

            # Pre-populate existing lines so the user edits in-place rather than starting blank
            existing_lines = JournalLine.objects.select_related(
                'account', 'cost_center', 'subsidiary_entity'
            ).filter(entry_id=journal_entry_id).order_by('line_no')

            for line_idx, line in enumerate(existing_lines, start=data_start_row):
                ws.cell(row=line_idx, column=1).value = line.account.code
                ws.cell(row=line_idx, column=2).value = str(line.cost_center.id)
                ws.cell(row=line_idx, column=3).value = str(line.subsidiary_entity.id) if line.subsidiary_entity else None
                ws.cell(row=line_idx, column=4).value = line.description
                ws.cell(row=line_idx, column=5).value = float(line.debit)
                ws.cell(row=line_idx, column=6).value = float(line.credit)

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

            time = localtime(now()).strftime("ExportDate_%d-%m-%y")
            filename = f"Voucher_Entry_{journal_entry_id}_Lines_{time}.xlsx"
            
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
                raise ValidationError("Voucher Entry ID is required")
            
            data_dictionary = self.extract_bulk_upload_data(file_obj=file)
            JournalLine.objects.filter(entry_id=journal_entry_id).delete()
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
            return True, "Voucher Lines added to Voucher entry"
        except Exception as e:
            logger.error(f"Error creating voucher lines from bulk upload: {str(e)}")
            raise 

    def get_journal_line_history(self,pk):
        try:
            journal_line = SystemManager.validate_user_access(JournalLine,pk,self.user_companies,{"entry__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(journal_line).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(journal_line.pk),
                    "line_no":journal_line.line_no,
                    "cost_center":journal_line.cost_center.cost_center_name,
                    "total_changes":0,
                    "message":"No history available for this voucher line",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":localtime(log_entry.timestamp).isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        old_value=change_data.get('old','N/A')
                        new_value=change_data.get('new','N/A')
                        
                        # Create human-readable field display
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "Voucher Line created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Voucher Line deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "id":str(journal_line.pk),
                "line_no":journal_line.line_no,
                "cost_center":journal_line.cost_center.cost_center_name,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Voucher Line for the voucher entry doc: {journal_line.entry.doc_no}")
            
            return response_data
        
        except JournalLine.DoesNotExist:
            logger.warning(f"Voucher Line with ID {pk} does not exist.")
            raise ValidationError(f"Voucher Line with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching voucher line history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching voucher line history: {str(e)}", exc_info=True)
            raise
