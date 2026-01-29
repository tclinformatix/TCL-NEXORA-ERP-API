from ...utils import AccountingReportUtils
from ....accounting_movement.utils.account_balance_utils import AccountBalanceUtils
from django.core.exceptions import ValidationError
from ....models import JournalEntry
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, 
    Spacer
)
from io import BytesIO
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas
from django.http import HttpResponse

import logging
logger = logging.getLogger(__name__)

class AccountingMovementJournalEntryReportUtils:

    def __init__(self,
                 request,
                 main_table_header_color = colors.HexColor("#C0C0C0"),
                 inline_pdf=False
                 ):
        self.request = request
        self.accounting_report_utils = AccountingReportUtils(request)
        self.main_table_header_color = main_table_header_color
        self.inline_pdf=inline_pdf

    def _build_pdf_header(self, data: dict) -> Table:
        """
        Creates header with company logo (left) and nexora logo (right)
        """
        company_logo = self.accounting_report_utils._get_company_logo(width=100, height=60)
        nexora_logo = self.accounting_report_utils._get_nexora_logo(width=60, height=60)
        
        company_logo = company_logo if company_logo else ''
        nexora_logo = nexora_logo if nexora_logo else ''
        
        # Get company info
        main_info = data.get('main_account_information', {})
        
        # Create center content
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=16,
            alignment=TA_CENTER,
            spaceAfter=6,
            textColor=colors.HexColor("#000000")
        )
        subtitle_style = ParagraphStyle(
            'Subtitle',
            parent=styles['Normal'],
            fontSize=10,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#000000")
        )
        
        center_content = [
            Paragraph(main_info.get('company_name', ''), title_style),
            Paragraph(main_info.get('title', 'Journal'), subtitle_style)
        ]
        
        # Build header table: [Logo | Title Info | Logo]
        header_data = [[
            company_logo,
            center_content,
            nexora_logo
        ]]
        
        # Calculate widths (A4 width - margins = ~535 points)
        col_widths = [80, 375, 80]  # Adjust based on your needs
        
        header_table = Table(header_data, colWidths=col_widths)
        header_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),      # Left logo
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),    # Center content
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),     # Right logo
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), # Vertical center all
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        
        return header_table
    
    def _build_pdf_data_table(self, data: dict) -> Table:
        """
        Creates the main data table with colored headers
        """
        styles = getSampleStyleSheet()
        
        # Define custom paragraph styles for table cells
        header_style = ParagraphStyle(
            'TableHeader',
            parent=styles['Normal'],
            fontSize=9,
            textColor=colors.black,
            alignment=TA_CENTER,
            fontName='Helvetica-Bold'
        )
        
        cell_style = ParagraphStyle(
            'TableCell',
            parent=styles['Normal'],
            fontSize=8,
            alignment=TA_LEFT,
            wordWrap='CJK'
        )
        
        cell_style_right = ParagraphStyle(
            'TableCellRight',
            parent=styles['Normal'],
            fontSize=8,
            alignment=TA_RIGHT,
            wordWrap='CJK'
        )

        total_style = ParagraphStyle(
            'TotalCell',
            parent=styles['Normal'],
            fontSize=9,
            fontName='Helvetica-Bold',
            alignment=TA_RIGHT,
        )
        
        total_label_style = ParagraphStyle(
            'TotalLabel',
            parent=styles['Normal'],
            fontSize=9,
            fontName='Helvetica-Bold',
            alignment=TA_LEFT,
        )
        
        # Table Headers
        headers = [
            Paragraph('Control Head', header_style),
            Paragraph('Account Code', header_style),
            Paragraph('Account Name', header_style),
            Paragraph('Cost Center', header_style),
            Paragraph('Particulars', header_style),
            Paragraph('Subsidiary', header_style),
            Paragraph('Debit Balance', header_style),
            Paragraph('Credit Balance', header_style),
        ]
        
        table_data = [headers]
        
        # Add data rows
        journal_lines = data.get('journal_lines', {})
        for value in journal_lines.values():

            control_head = value.get('control_head','')
            account_code = value.get('account_code','')
            account_name = value.get('account_name','')
            cost_center = value.get('cost_center','')
            particulars = value.get('particulars','')
            subsidiary_entity_type = value.get('subsidiary_entity_type','')
            subsidiary_code = value.get('subsidiary_code','')
            subsidiary_name = value.get('subsidiary_name','')
            debit_balance = value.get('debit_balance',0)
            credit_balance = value.get('credit_balance',0)

            
            subsidiary = f"{subsidiary_entity_type}\n{subsidiary_name}:{subsidiary_code}" if subsidiary_entity_type else ''

            row = [
                Paragraph(control_head, cell_style),
                Paragraph(account_code, cell_style),
                Paragraph(account_name, cell_style),
                Paragraph(cost_center, cell_style) if cost_center else '',
                Paragraph(particulars, cell_style) if particulars else '',
                Paragraph(subsidiary, cell_style) if subsidiary else '',
                Paragraph(self._format_currency(debit_balance), cell_style_right),
                Paragraph(self._format_currency(credit_balance), cell_style_right),
            ]
            table_data.append(row)

        totals = data.get('main_account_balances', {})
        total_debit_balance = totals.get('total_debit', 0)
        total_credit_balance = totals.get('total_credit',0)
        
        
        total_debit_color = "#38a169" if total_debit_balance == total_credit_balance else '#e53e3e'
        total_credit_color = '#38a169' if total_debit_balance == total_credit_balance else '#e53e3e'

        total_row = [
            Paragraph('TOTAL:', total_label_style),
            Paragraph('', total_style), 
            Paragraph('', total_style),  
            Paragraph('', total_style), 
            Paragraph('', total_style), 
            Paragraph('', total_style),
            Paragraph(
                f'<font color="{total_debit_color}">{total_debit_balance}</font>',
                total_style
            ),
            Paragraph(
                f'<font color="{total_credit_color}">{total_credit_balance}</font>',
                total_style
            ),
        ]
        table_data.append(total_row)

        # Column widths
        last_row_index = len(table_data) - 1
        col_widths = [65, 50, 75, 70, 70, 105, 50, 50]
        
        table = Table(table_data, colWidths=col_widths, repeatRows=1)
        
        # Apply comprehensive styling
        table.setStyle(TableStyle([
            # Header styling
            ('BACKGROUND', (0, 0), (-1, 0), self.main_table_header_color),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 9),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            
            # Data rows styling
            ('FONTNAME', (0, 1), (-1, -2), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 8),
            ('ALIGN', (0, 1), (1, -1), 'LEFT'),       
            ('ALIGN', (0, 1), (2, -1), 'LEFT'), 
            ('ALIGN', (3, 1), (-1, -1), 'RIGHT'),    
            
            # last row styling
            ('BACKGROUND', (0, last_row_index), (-1, last_row_index), colors.HexColor('#edf2f7')),
            ('FONTNAME', (0, last_row_index), (-1, last_row_index), 'Helvetica-Bold'),
            ('FONTSIZE', (0, last_row_index), (-1, last_row_index), 9),
            ('SPAN', (0, last_row_index), (5, last_row_index)),
            ('ALIGN', (0, last_row_index), (5, last_row_index), 'LEFT'),

            # Borders
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e0')),

            # Padding
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ]))
        
        return table
    
    def _build_sub_header(self, data) -> list:
        """Creates account info section"""
        styles = getSampleStyleSheet()
        bold_style = ParagraphStyle(
            'BoldLeft',
            parent=styles['Normal'],
            fontSize=10,
            fontName='Helvetica-Bold',
            textColor=colors.black,
            alignment=TA_LEFT,
        )
        
        main_info = data.get('main_account_information', {})
        
        return [
            Paragraph(f"Journal Doc No. : {main_info.get('journal_doc_no', '')}", bold_style),
            Spacer(1, 2),
            Paragraph(f"Date: {main_info.get('date', '')}", bold_style),
            Spacer(1, 2),
            Paragraph(f"Created By: {main_info.get('created_by', '')}", bold_style),
            Spacer(1,2),
            Paragraph(f"Submitted By: {main_info.get('submitted_by', '')}", bold_style),
            Spacer(1, 15),
        ]
    
    def _build_sub_footer(self, data) -> list:

        styles = getSampleStyleSheet()
        
        # Single style for the combined paragraph
        footer_style = ParagraphStyle(
            'FooterStyle',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.black,
            alignment=TA_LEFT,
            leftIndent=0,  # Aligns with table left edge
        )
        
        main_account_balances = data.get('main_account_balances', {})
        main_account_information = data.get('main_account_information', {})
        
        amount_in_words = main_account_balances.get('amount_in_words', 'Zero')
        narration = main_account_information.get('narration', '')
        if not narration:
            narration = ''
        
        return [
            Spacer(1, 10),
            Paragraph(
                f"<b>Amount In Words:</b> {amount_in_words}", 
                footer_style
            ),
            Spacer(1, 5),
            Paragraph(
                f"<b>Narration:</b> {narration}", 
                footer_style
            ),
            Spacer(1, 10),
        ]

    
    def _generate_pdf(self, data: dict) -> BytesIO:
        """
        Main method to generate the complete PDF report with HeaderFooterCanvas
        """
        buffer = BytesIO()
        company_name = data.get('main_account_information', {}).get('company_name')
        journal_code = data.get('main_account_information', {}).get('journal_doc_no')
        time = timezone.now().strftime("ExportDate_%d-%m-%y")
        file_name = f"{company_name}_JournalCode:{journal_code}_Journal_Entry_Report_{time}"
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=30,
            leftMargin=30,
            topMargin=30,
            bottomMargin=50,  
            title=file_name
        )
        
        elements = []
        
        header = self._build_pdf_header(data)
        elements.append(header)
        elements.append(Spacer(1, 20))

        sub_header_elements = self._build_sub_header(data)
        elements.extend(sub_header_elements)
        
        data_table = self._build_pdf_data_table(data)
        elements.append(data_table)

        footer_sub_elements = self._build_sub_footer(data)
        elements.extend(footer_sub_elements)
        
        doc.build(elements, canvasmaker=HeaderFooterCanvas)
        
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(), 
            content_type='application/pdf'
        )
        disposition = 'inline' if self.inline_pdf else 'attachment'
        response['Content-Disposition'] = f'{disposition}; filename="{file_name}.pdf"'
        return response
        
    
    def export_journal_entry_information(self):
        """
        Fetches the journal entry information
        """
        try:
            journal_entry_id = self.request.query_params.get('journal_entry_id',None)
            company_id = self.request.query_params.get('company_reference_id',None)
            start_date = self.request.query_params.get('start_date',None)
            end_date = self.request.query_params.get('end_date',timezone.now().date())
            export_type = self.request.query_params.get('export_type','PDF').lower()

            if not company_id:
                raise ValidationError("Company ID is required")
            if not start_date:
                raise ValidationError("Start Date is required")
            if not journal_entry_id:
                raise ValidationError("Jounral Entry ID is required")
            
            journl_entry = JournalEntry.objects.get(id=journal_entry_id)

            accounting_balance_utils = AccountBalanceUtils(request=self.request,company_id=company_id,
                                                           start_date=start_date,
                                                           end_date=end_date)
    
            
            journal_entry = accounting_balance_utils._get_journal_entry_information(journl_entry)
            
            # export method call
            if export_type == "pdf":
                return self._generate_pdf(journal_entry)


        except Exception as e:
            logger.error(
                f"Error exporting accounting movement: {str(e)}",
                exc_info=True
            )
            raise


    def _format_currency(self, value) -> str:
        """Format number as currency"""
        try:
            return f"{float(value):,.2f}"
        except (ValueError, TypeError):
            return "0.00"

    

