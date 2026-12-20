from ...utils import AccountingReportUtils
from ....accounting_movement.utils.account_balance_utils import AccountBalanceUtils
from ....accounting_movement.utils.company_access import accessible_company_id, company_record
from django.core.exceptions import ValidationError
from ....models import Account
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch, mm, cm
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, 
    Spacer, Image, PageBreak
)
from reportlab.pdfgen import canvas
from io import BytesIO
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas
from django.http import HttpResponse

import logging
logger = logging.getLogger(__name__)

class AccountingMovementJournalLineReportUtils:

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
            Paragraph(main_info.get('title', 'Journal Entries'), subtitle_style),
            Paragraph(f"Period: {main_info.get('from', '')} - {main_info.get('to', '')}", subtitle_style),
        ]
        
        # Build header table: [Logo | Title Info | Logo]
        header_data = [[
            company_logo,
            center_content,
            nexora_logo
        ]]
        
        # Calculate widths (A4 width - margins = ~535 points)
        col_widths = [80, 622, 80]  # Adjust based on your needs
        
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

        link_style = ParagraphStyle(
            'LinkCell',
            parent=styles['Normal'],
            fontSize=8,
            alignment=TA_LEFT,
            textColor=colors.HexColor('#0000EE'),  # Blue color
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
            Paragraph('Date', header_style),
            Paragraph('Journal Voucher No.', header_style),
            Paragraph('Narration', header_style),
            Paragraph('Debit Balance', header_style),
            Paragraph('Credit Balance', header_style),
            Paragraph('Balance', header_style),
        ]
        
        table_data = [headers]
        main_account_balance_information = data.get('main_account_balance_information',{})
        opening_balance_date = main_account_balance_information.get('opening_date')
        opening_balance = main_account_balance_information.get('opening_balance',0)
        closing_balance_row = [
            Paragraph(opening_balance_date, cell_style),
            Paragraph('',cell_style),
            Paragraph('OPENING BALANCE',cell_style),
            Paragraph('',cell_style),
            Paragraph('',cell_style),
            Paragraph(self._format_currency(opening_balance),cell_style_right)
        ]

        table_data.append(closing_balance_row)
        
        # Add data rows
        journal_lines = data.get('journal_lines', {})
        for value in journal_lines.values():

            date = value.get('date','')
            journal_entry_link = value.get('journal_entry_link','')
            narration = value.get('narration','')
            debit_balance = value.get('debit_balance',0)
            credit_balance = value.get('credit_balance',0)
            balance = value.get('balance',0)
            journal_doc_no = Paragraph(
                f'<a href="{journal_entry_link}" color="blue">{value.get("journal_doc_no","")}</a>',
                link_style
            )

            row = [
                Paragraph(date, cell_style),
                journal_doc_no,
                Paragraph(narration, cell_style) if narration else Paragraph('', cell_style),
                Paragraph(self._format_currency(debit_balance), cell_style_right),
                Paragraph(self._format_currency(credit_balance), cell_style_right),
                Paragraph(self._format_currency(balance), cell_style_right),
            ]
            table_data.append(row)

        totals = data.get('main_account_balance_information', {})
        closing_balance = totals.get('closing_balance', 0)
        
        closing_color = '#38a169' if totals.get('closing_balance', 0) > 0 else '#e53e3e'

        total_row = [
            Paragraph('CLOSING BALANCE:', total_label_style),
            Paragraph('', total_style),  # Empty cell for journal doc
            Paragraph('', total_style),  # Empty cell for narration
            Paragraph(self._format_currency(totals.get('total_debit', 0)), total_style),
            Paragraph(self._format_currency(totals.get('total_credit', 0)), total_style),
            Paragraph(
                f'<font color="{closing_color}">{self._format_currency(closing_balance)}</font>',
                total_style
            ),
        ]
        table_data.append(total_row)

        # Column widths
        last_row_index = len(table_data) - 1
        col_widths = [70, 120, 270, 100, 100, 102]
        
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
            ('SPAN', (0, last_row_index), (2, last_row_index)),
            ('ALIGN', (0, last_row_index), (2, last_row_index), 'RIGHT'),

            # Borders
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e0')),

            # Padding
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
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
            alignment=TA_CENTER,
        )
        
        main_info = data.get('main_account_information', {})
        
        return [
            Paragraph(f"Account Name: {main_info.get('account_name', '')}", bold_style),
            Spacer(1, 4),
            Paragraph(f"Account Code: {main_info.get('account_code', '')}", bold_style),
            Spacer(1, 15),
        ]

    
    def _generate_pdf(self, data: dict) -> BytesIO:
        """
        Main method to generate the complete PDF report with HeaderFooterCanvas
        """
        buffer = BytesIO()
        company_name = data.get('main_account_information', {}).get('company_name')
        acc_code = data.get('main_account_information', {}).get('account_code')
        time = timezone.now().strftime("ExportDate_%d-%m-%y")
        file_name = f"{company_name}_AccCode:{acc_code}_Journal_Lines_Report_{time}"
        doc = SimpleDocTemplate(
            buffer,
            pagesize=landscape(A4),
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
        
        doc.build(elements, canvasmaker=lambda *args, **kwargs: HeaderFooterCanvas(*args,request=self.request,**kwargs))
        
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(), 
            content_type='application/pdf'
        )
        disposition = 'inline' if self.inline_pdf else 'attachment'
        response['Content-Disposition'] = f'{disposition}; filename="{file_name}.pdf"'
        return response
        
    
    def export_accounting_movement_journal_lines(self):
        """
        Fetches accounting movement information
        """
        try:

            company_id = self.request.query_params.get('company_reference_id',None)
            start_date = self.request.query_params.get('start_date',None)
            end_date = self.request.query_params.get('end_date',str(timezone.now().date()))
            account_id = self.request.query_params.get('account_id',None)
            export_type = self.request.query_params.get('export_type','PDF').lower()

            if not company_id:
                raise ValidationError("Company ID is required")
            company_id = accessible_company_id(self.request, company_id)
            if not start_date:
                raise ValidationError("Start Date is required")
            if not account_id:
                raise ValidationError("Account ID is required")
            
            account = company_record(Account, account_id, company_id, "Account")
            if account.has_children:
                raise ValidationError("Account has children. Try fetching acconting movement first")
            
            accounting_balance_utils = AccountBalanceUtils(request=self.request,company_id=company_id,
                                                           start_date=start_date,
                                                           end_date=end_date)
            
            journal_lines_data = accounting_balance_utils._get_account_journal_lines(account)
            
            # export method call
            if export_type == "pdf":
                return self._generate_pdf(journal_lines_data)


        except Exception as e:
            logger.error(
                f"Error exporting accounting movement: {str(e)}",
                exc_info=True
            )
            raise


    def _format_currency(self, value) -> str:
        """Format number as currency"""
        try:
            return f"{float(value):,.3f}"
        except (ValueError, TypeError):
            return "0.00"

    

