from ...utils import AccountingReportUtils
from ....accounting_movement.utils.account_balance_utils import AccountBalanceUtils
from ....accounting_movement.utils.company_access import accessible_company_id, company_record
from django.core.exceptions import ValidationError
from ....models import JournalEntry
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, 
    Spacer
)
from io import BytesIO
from xml.sax.saxutils import escape
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas
from django.http import HttpResponse
from system_manager.signatory_layer.models import (ERPSignatoryApproval)
from datetime import datetime
from django.contrib.contenttypes.models import ContentType
from django.utils.timezone import localtime
from itertools import groupby
from collections import defaultdict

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
        
        cell_style_right = ParagraphStyle(
            'TableCellRight',
            parent=styles['Normal'],
            fontSize=8,
            alignment=TA_RIGHT,
            wordWrap='CJK'
        )

        cell_style_center = ParagraphStyle(
            'TableCellCenter',
            parent=styles['Normal'],
            fontSize=8,
            alignment=TA_CENTER,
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
            Paragraph('S/L', header_style),
            Paragraph('Control Head', header_style),
            Paragraph('Account Code', header_style),
            Paragraph('Account Name', header_style),
            Paragraph('Project', header_style),
            Paragraph('Cost Center', header_style),
            Paragraph('Description', header_style),
            Paragraph('Subsidiary', header_style),
            Paragraph('Debit Balance', header_style),
            Paragraph('Credit Balance', header_style),
        ]
        
        table_data = [headers]
        
        # Add data rows
        journal_lines = data.get('journal_lines', {})
        for sl, value in enumerate(journal_lines.values(), start=1):

            control_head = value.get('control_head','')
            account_code = value.get('account_code','')
            account_name = value.get('account_name','')
            project = value.get('project','')
            cost_center = value.get('cost_center','')
            particulars = value.get('particulars','')
            subsidiary_entity_type = value.get('subsidiary_entity_type','')
            subsidiary_code = value.get('subsidiary_code','')
            subsidiary_name = value.get('subsidiary_name','')
            debit_balance = value.get('debit_balance',0)
            credit_balance = value.get('credit_balance',0)

            
            subsidiary = f"{subsidiary_entity_type}\n{subsidiary_name}:{subsidiary_code}" if subsidiary_entity_type else ''

            row = [
                Paragraph(str(sl), cell_style_center),
                Paragraph(control_head, cell_style) if control_head else Paragraph('-', cell_style_center),
                Paragraph(account_code, cell_style),
                Paragraph(account_name, cell_style),
                Paragraph(project, cell_style) if project else Paragraph('-', cell_style_center),
                Paragraph(cost_center, cell_style) if cost_center else Paragraph('-', cell_style_center),
                Paragraph(particulars, cell_style) if particulars else Paragraph('-', cell_style_center),
                Paragraph(subsidiary, cell_style) if subsidiary else Paragraph('-', cell_style_center),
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
        col_widths = [35, 80, 60, 95, 85, 85, 130, 95, 76, 76]
        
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
            ('ALIGN', (7, 1), (8, -1), 'RIGHT'),  
            
            # last row styling
            ('BACKGROUND', (0, last_row_index), (-1, last_row_index), colors.HexColor('#edf2f7')),
            ('FONTNAME', (0, last_row_index), (-1, last_row_index), 'Helvetica-Bold'),
            ('FONTSIZE', (0, last_row_index), (-1, last_row_index), 9),
            ('SPAN', (0, last_row_index), (7, last_row_index)),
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
        """Narration on the left; voucher number and voucher date on the right."""
        styles = getSampleStyleSheet()
        narration_style = ParagraphStyle(
            'NarrationLeft',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.black,
            alignment=TA_LEFT,
        )
        bold_right_style = ParagraphStyle(
            'BoldRight',
            parent=styles['Normal'],
            fontSize=10,
            fontName='Helvetica-Bold',
            textColor=colors.black,
            alignment=TA_RIGHT,
        )

        main_info = data.get('main_account_information', {})
        narration = escape(main_info.get('narration') or '')

        sub_header = Table([[
            Paragraph(f"<b>Narration:</b> {narration}", narration_style),
            [
                Paragraph(f"Voucher Number: {main_info.get('journal_doc_no') or ''}", bold_right_style),
                Spacer(1, 2),
                Paragraph(f"Voucher Date: {main_info.get('date', '')}", bold_right_style),
            ],
        ]], colWidths=[532, 250])  # Matches the 782pt header width
        sub_header.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))

        return [
            sub_header,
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

        debit_amount_in_words = main_account_balances.get('debit_amount_in_words', 'Zero')
        credit_amount_in_words = main_account_balances.get('credit_amount_in_words', 'Zero')

        # Narration is printed in the sub-header, at the top-left of the page.
        equal = False
        if debit_amount_in_words == credit_amount_in_words:
            equal = True
        
        result = []
        result.append(Spacer(1, 10))
        if equal:
            result.append(
                Paragraph(
                    f"<b>Amount In Words:</b> {debit_amount_in_words}", 
                    footer_style
                )
            )
        else:
            result.append(
                Paragraph(
                    f"<b>Debit Amount In Words:</b> {debit_amount_in_words}", 
                    footer_style
                )
            )
            result.append(
                Paragraph(
                    f"<b>Credit Amount In Words:</b> {credit_amount_in_words}", 
                    footer_style
                )
            )
        result.append(Spacer(1, 10))
        
        return result
    
    def get_approval_action_history(self,approval):
        """
        Returns approval actions excluding auto approvals.
        Distinguishes between normal approval and override.
        """
        history = []

        for ts, meta in approval.meta_data.items():
            if not isinstance(meta, dict):
                continue
            if "Auto Approved," in meta.get("auto",""):
                continue
            history.append({
                "timestamp": localtime(datetime.fromisoformat(ts)),
                "employee_id": meta.get("employee_id"),
                "employee_name": meta.get("employee_name"),
                "company": meta.get("employee_company"),
                "layer": meta.get("layer_number"),
                "role": meta.get("role_type"),
                "role_approver_name":meta.get("role_approver"),
                "role_approver_id":meta.get("role_approver_id"),
                "comment": meta.get("comment"),
                "is_override": meta.get("override") is True,
            })
        return sorted(history, key=lambda x: x["timestamp"])
    
    def _build_signatory_layer(self, data):
    
        main_account_information = data.get('main_account_information')
        journal_entry_id = main_account_information.get('journal_id')
        
        journal_entry = JournalEntry.objects.get(id=journal_entry_id)
        created_by = main_account_information.get('created_by', '')
        submitted_by = main_account_information.get('submitted_by', '')
        content_type = ContentType.objects.get_for_model(journal_entry)
        
        approvals = ERPSignatoryApproval.objects.select_related('action_by').filter(
            task_content_type=content_type,
            task_object_id=journal_entry_id
        ).order_by('sequence')

        
        approval_result = {}
        approval_result["-1"] = {
            "approved_by": created_by,
            "approved_at": "",
            "status": "Created",
            "override": False
        }
        approval_result["0"] = {
            "approved_by": submitted_by,
            "approved_at": "",
            "status": "Submitted",
            "override": False
        }

        approvals_list = list(approvals)
        sequence_groups = defaultdict(list)
        for approval in approvals_list:
            sequence_groups[approval.sequence].append(approval)
        
        for sequence, group in sorted(sequence_groups.items()):
            # Collect ALL approvals in this sequence that have history
            acted_approvals = []
            pending_only = []

            for approval in group:
                history = self.get_approval_action_history(approval)
                if history:
                    acted_approvals.append((approval, history))
                else:
                    pending_only.append(approval)

            if acted_approvals:
                if len(acted_approvals) == 1 and pending_only:
                    # Only one person acted, rest are pending siblings — show only the actor
                    approval, history = acted_approvals[0]
                    last_action = history[-1]
                    is_override = last_action.get('is_override', False)

                    action_by_name = last_action.get('employee_name') or approval.action_by_name
                    action_by_id = last_action.get('employee_id') or approval.action_by_employee_id
                    role_approver_name = last_action.get('role_approver_name') or approval.approver_name
                    role_approver_id = last_action.get('role_approver_id') or approval.approver_employee_id

                    approval_result[str(sequence)] = {
                        "action_by": f"{action_by_name} ({action_by_id})" if action_by_name else "",
                        "role_approvers": [],
                        "role_approver": f"{role_approver_name} ({role_approver_id})" if role_approver_name else "",
                        "approved_at": last_action["timestamp"].strftime("%d/%m/%Y %I:%M:%S %p"),
                        "status": approval.status,
                        "sequence_number": approval.sequence,
                        "override": is_override
                    }
                else:
                    # Multiple (or all) siblings have acted — check if this is an override
                    # Override: one person acted on behalf of all, same action_by across all rows
                    unique_actors = set(
                        a.action_by_employee_id for a, _ in acted_approvals if a.action_by_employee_id
                    )

                    if len(unique_actors) == 1:
                        # Single actor — override scenario, only show the actor's own approval row
                        # (the one where they are also a role_approver), skip the rest
                        actor_id = next(iter(unique_actors))
                        own_approval = next(
                            (
                                (approval, history)
                                for approval, history in acted_approvals
                                if approval.role_approvers.filter(employee_id=actor_id).exists()
                            ),
                            acted_approvals[0]  # fallback to first if no match
                        )
                        approval, history = own_approval
                        last_action = history[-1]
                        is_override = last_action.get('is_override', False)

                        action_by_name = last_action.get('employee_name') or approval.action_by_name
                        action_by_id = last_action.get('employee_id') or approval.action_by_employee_id
                        role_approver_name = last_action.get('role_approver_name') or approval.approver_name
                        role_approver_id = last_action.get('role_approver_id') or approval.approver_employee_id

                        approval_result[f"{sequence}_0"] = {
                            "action_by": f"{action_by_name} ({action_by_id})" if action_by_name else "",
                            "role_approvers": [],
                            "role_approver": f"{role_approver_name} ({role_approver_id})" if role_approver_name else "",
                            "approved_at": last_action["timestamp"].strftime("%d/%m/%Y %I:%M:%S %p"),
                            "status": approval.status,
                            "sequence_number": approval.sequence,
                            "override": is_override
                        }
                    else:
                        # Genuinely multiple different people acted — show each one
                        for idx, (approval, history) in enumerate(acted_approvals):
                            last_action = history[-1]
                            is_override = last_action.get('is_override', False)

                            action_by_name = last_action.get('employee_name') or approval.action_by_name
                            action_by_id = last_action.get('employee_id') or approval.action_by_employee_id
                            role_approver_name = last_action.get('role_approver_name') or approval.approver_name
                            role_approver_id = last_action.get('role_approver_id') or approval.approver_employee_id

                            approval_result[f"{sequence}_{idx}"] = {
                                "action_by": f"{action_by_name} ({action_by_id})" if action_by_name else "",
                                "role_approvers": [],
                                "role_approver": f"{role_approver_name} ({role_approver_id})" if role_approver_name else "",
                                "approved_at": last_action["timestamp"].strftime("%d/%m/%Y %I:%M:%S %p"),
                                "status": approval.status,
                                "sequence_number": approval.sequence,
                                "override": is_override
                            }
            else:
                # Nobody has acted yet — show each pending approver separately
                for approval in group:
                    role_approvers = approval.role_approvers.all()
                    if role_approvers.exists():
                        approver_list = [
                            f"{a.employee_full_name} ({a.employee_id})" for a in role_approvers
                        ]
                    elif approval.approver_name:
                        approver_list = [f"{approval.approver_name} ({approval.approver_employee_id})"]
                    else:
                        approver_list = []

                    approval_result[f"{sequence}_{approval.id}"] = {
                        "action_by": "",
                        "role_approvers": approver_list,
                        "role_approver": "",
                        "approved_at": "",
                        "status": approval.status,
                        "sequence_number": approval.sequence,
                        "override": False
                    }

        return approval_result
    
    def _build_signatory_section(self, data) -> list:
    
        styles = getSampleStyleSheet()
        
        # Styles
        label_style = ParagraphStyle(
            'LabelStyle',
            parent=styles['Normal'],
            fontSize=9,
            fontName='Helvetica-Bold',
            alignment=TA_CENTER,
        )
        
        name_style = ParagraphStyle(
            'NameStyle',
            parent=styles['Normal'],
            fontSize=9,
            alignment=TA_CENTER,
        )
        
        time_style = ParagraphStyle(
            'TimeStyle',
            parent=styles['Normal'],
            fontSize=7,
            alignment=TA_CENTER,
            textColor=colors.HexColor('#666666'),
        )
        
        section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=styles['Normal'],
            fontSize=11,
            fontName='Helvetica-Bold',
            alignment=TA_CENTER,
        )
        
        status_style = ParagraphStyle(
            'StatusStyle',
            parent=styles['Normal'],
            fontSize=11,
            fontName='Helvetica-Bold',
            alignment=TA_CENTER,
        )

        sequence_style = ParagraphStyle(
            'SequenceStyle',
            parent=styles['Normal'],
            fontSize=8,
            alignment=TA_CENTER,
            textColor=colors.HexColor('#444444'),
        )

        override_by_style = ParagraphStyle(
            'OverrideByStyle',
            parent=styles['Normal'],
            fontSize=8,
            fontName='Helvetica-Oblique',  # Italic
            alignment=TA_CENTER,
            textColor=colors.HexColor('#555555'),
            spaceAfter=0
        )
        
        # Get approval data
        approval_data = self._build_signatory_layer(data)
        elements = []
        
        created_info = approval_data.get("-1", {})
        submitted_info = approval_data.get("0", {})
        
        created_by_cell = [
            Paragraph("Created By", label_style),
            Spacer(1, 5),
            Paragraph(created_info.get('approved_by', ''), name_style),
            Paragraph("_" * 25, name_style),
            Spacer(1, 3),
        ]
        
        submitted_by_cell = [
            Paragraph("Submitted By", label_style),
            Spacer(1, 5),
            Paragraph(submitted_info.get('approved_by', ''), name_style),
            Paragraph("_" * 25, name_style),
            Spacer(1, 3),
        ]
        
        creator_table_data = [[created_by_cell, '', submitted_by_cell]]
        creator_table = Table(creator_table_data, colWidths=[260, 242, 260])
        creator_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        
        elements.append(Spacer(1, 20))
        elements.append(creator_table)
        elements.append(Spacer(1, 20))

        approvers = {k: v for k, v in approval_data.items() if not k.startswith("-1") and not k.startswith("0")}
        
        if approvers:
            elements.append(Paragraph("Posting Approvals", section_header_style))
            elements.append(Spacer(1, 15))
            approval_cells = []
            
            for seq, info in sorted(approvers.items(), key=lambda x: int(x[0].split('_')[0])):
                status = info.get('status', 'Pending')
                action_by = info.get('action_by', '')
                role_approver = info.get('role_approver', '')
                timestamp = info.get('approved_at', '')
                sequence_number = info.get('sequence_number', '')
                is_override = info.get('override', False)
                
                if status.lower() == 'approved':
                    status_color = '#38a169'  # Green
                elif status.lower() == 'rejected':
                    status_color = '#e53e3e'  # Red
                else:
                    status_color = '#718096'  # Pending
                
                if is_override:
                    display_status = f"Override: {status}"
                    approval_cell = [
                        Paragraph(f'<font color="{status_color}">{display_status}</font>', status_style),
                        Paragraph(f"by {action_by}", override_by_style),
                        Spacer(1, 5),
                        Paragraph("_" * 20, name_style),
                        Spacer(1, 3),
                        Paragraph(role_approver, name_style),
                        Spacer(1, 3),
                        Paragraph(f"Layer: {sequence_number}", sequence_style),
                        Spacer(1, 2),
                        Paragraph(timestamp, time_style),
                    ]
                elif status.lower() == 'pending':
                    role_approvers = info.get('role_approvers', [])
                    approval_cell = [
                        Paragraph(f'<font color="{status_color}">{status}</font>', status_style),
                        Spacer(1, 5),
                    ]
                    for approver in role_approvers:
                        approval_cell += [
                            Paragraph("_" * 20, name_style),
                            Spacer(1, 3),
                            Paragraph(approver, name_style),
                            Spacer(1, 3),
                        ]
                    approval_cell += [
                        Paragraph(f"Layer: {sequence_number}", sequence_style),
                    ]
                else:
                    approval_cell = [
                        Paragraph(f'<font color="{status_color}">{status}</font>', status_style),
                        Spacer(1, 20),
                        Paragraph("_" * 20, name_style),
                        Spacer(1, 3),
                        Paragraph(action_by, name_style),
                        Spacer(1, 3),
                        Paragraph(f"Layer: {sequence_number}", sequence_style),
                        Spacer(1, 2),
                        Paragraph(timestamp, time_style),
                    ]
                
                approval_cells.append(approval_cell)
            
            # Calculate column widths based on number of approvers
            num_approvers = len(approval_cells)
            if num_approvers > 0:
                col_width = 762 // num_approvers
                col_widths = [col_width] * num_approvers
                
                approval_table_data = [approval_cells]
                approval_table = Table(approval_table_data, colWidths=col_widths)
                approval_table.setStyle(TableStyle([
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ]))
                
                elements.append(approval_table)
        
        return elements

    
    def _generate_pdf(self, data: dict) -> BytesIO:
        """
        Main method to generate the complete PDF report with HeaderFooterCanvas
        """
        buffer = BytesIO()
        company_name = data.get('main_account_information', {}).get('company_name')
        journal_code = data.get('main_account_information', {}).get('journal_doc_no')
        time = timezone.now().strftime("ExportDate_%d-%m-%y")
        file_name = f"{company_name}_JournalCode:{journal_code}_Journal_Voucher_Report_{time}"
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

        footer_sub_elements = self._build_sub_footer(data)
        elements.extend(footer_sub_elements)

        signatory_elements = self._build_signatory_section(data)
        elements.extend(signatory_elements)
        
        doc.build(elements, canvasmaker=lambda *args, **kwargs: HeaderFooterCanvas(*args,request=self.request,**kwargs))
        
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(), 
            content_type='application/pdf'
        )
        disposition = 'inline' if self.inline_pdf else 'attachment'
        response['Content-Disposition'] = f'{disposition}; filename="{file_name}.pdf"'
        return response

    def _generate_excel(self, data: dict) -> HttpResponse:
        """
        Excel version of the voucher report: the same sections as _generate_pdf.
        """
        from .journal_voucher_excel_export_utils import JournalVoucherExcelExportUtil

        main_info = data.get('main_account_information', {}) or {}
        company_name = main_info.get('company_name') or ''
        journal_code = main_info.get('journal_doc_no') or ''
        time = timezone.now().strftime("ExportDate_%d-%m-%y")
        file_name = f"{company_name}_JournalCode-{journal_code}_Journal_Voucher_Report_{time}"

        util = JournalVoucherExcelExportUtil(
            title=company_name,
            sub_header=main_info.get('title', 'Journal'),
        )
        util.build(data, self._build_signatory_layer(data))
        return util.generate_excel(file_name=file_name)

    
    def export_journal_entry_information(self):
        """
        Fetches the journal entry information
        """
        try:
            journal_entry_id = self.request.query_params.get('journal_entry_id',None)
            company_id = self.request.query_params.get('company_reference_id',None)
            start_date = self.request.query_params.get('start_date',None)
            end_date = self.request.query_params.get('end_date',str(timezone.now().date()))
            export_type = self.request.query_params.get('export_type','PDF').lower()

            if not company_id:
                raise ValidationError("Company ID is required")
            company_id = accessible_company_id(self.request, company_id)
            if not start_date:
                raise ValidationError("Start Date is required")
            if not journal_entry_id:
                raise ValidationError("Jounral Entry ID is required")
            
            journal_entry = company_record(JournalEntry, journal_entry_id, company_id, "Journal Entry")

            accounting_balance_utils = AccountBalanceUtils(request=self.request,company_id=company_id,
                                                           start_date=start_date,
                                                           end_date=end_date)
    
            
            journal_entry = accounting_balance_utils._get_journal_entry_information(journal_entry)
            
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
            return f"{float(value):,.3f}"
        except (ValueError, TypeError):
            return "0.00"

    

