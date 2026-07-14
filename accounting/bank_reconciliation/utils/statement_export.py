"""
Reconciliation statement export — render a BankStatement (its lines, match status
and the bank's GL balance) to PDF (ReportLab) or XLSX (openpyxl). Read-only: it
touches no data, it just formats what reconciliation already produced.
"""

import io
from decimal import Decimal

from django.utils import timezone

from accounting.bank_management.utils.bank_account_service import BankAccountService
from accounting.bank_reconciliation.models import LineMatchStatus


def _fmt(amount):
    try:
        return f"{Decimal(str(amount)):,.3f}"
    except Exception:
        return str(amount)


def _matched_doc(line):
    gl = line.matched_journal_line
    if gl and gl.entry_id:
        return gl.entry.doc_no or ""
    return ""


def _gather(statement):
    lines = list(statement.lines.select_related(
        'matched_journal_line', 'matched_journal_line__entry').all())
    matched = [l for l in lines if l.match_status == LineMatchStatus.MATCHED]
    unmatched = [l for l in lines if l.match_status not in (
        LineMatchStatus.MATCHED, LineMatchStatus.IGNORED)]
    gl_balance = BankAccountService().get_gl_balance(statement.bank_account)
    return {
        'lines': lines, 'matched': matched, 'unmatched': unmatched,
        'gl_balance': gl_balance,
        'matched_total': sum((l.amount for l in matched), Decimal('0')),
        'unmatched_total': sum((l.amount for l in unmatched), Decimal('0')),
    }


def _account_label(statement):
    ba = statement.bank_account
    return f"{getattr(ba, 'account_number', '') or ''} — {getattr(ba.bank, 'name', '') if ba.bank_id else ''}".strip(" —")


# ── PDF ──────────────────────────────────────────────────────────────────────
def build_pdf(statement):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer

    data = _gather(statement)
    styles = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm,
                            title="Bank Reconciliation Statement")
    elems = [
        Paragraph("Bank Reconciliation Statement", styles['Title']),
        Paragraph(f"Account: {_account_label(statement)}", styles['Normal']),
        Paragraph(f"Period: {statement.period_start or '—'} to {statement.period_end or '—'} "
                  f"&nbsp;·&nbsp; Statement date: {statement.statement_date}", styles['Normal']),
        Paragraph(f"Generated: {timezone.now().strftime('%Y-%m-%d %H:%M')}", styles['Normal']),
        Spacer(1, 8),
    ]

    summary = [
        ["GL balance", _fmt(data['gl_balance'])],
        ["Statement closing balance", _fmt(statement.closing_balance)],
        ["Matched lines", f"{len(data['matched'])}  ({_fmt(data['matched_total'])})"],
        ["Unmatched lines", f"{len(data['unmatched'])}  ({_fmt(data['unmatched_total'])})"],
    ]
    st = Table(summary, colWidths=[60 * mm, 60 * mm])
    st.setStyle(TableStyle([
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('TEXTCOLOR', (0, 0), (0, -1), colors.grey),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    elems += [st, Spacer(1, 10), Paragraph("Statement lines", styles['Heading3'])]

    rows = [["Date", "Description", "Ref", "Amount", "Status", "GL Doc"]]
    for l in data['lines']:
        rows.append([
            str(l.line_date), (l.description or '')[:48], (l.bank_ref or '')[:14],
            _fmt(l.amount), l.match_status, _matched_doc(l),
        ])
    lt = Table(rows, colWidths=[22 * mm, 62 * mm, 22 * mm, 26 * mm, 24 * mm, 24 * mm], repeatRows=1)
    lt.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#34406b')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTSIZE', (0, 0), (-1, -1), 7.5),
        ('ALIGN', (3, 0), (3, -1), 'RIGHT'),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f4f6fa')]),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cfd4da')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    elems.append(lt)
    doc.build(elems)
    return buf.getvalue()


# ── XLSX ─────────────────────────────────────────────────────────────────────
def build_xlsx(statement):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    data = _gather(statement)
    wb = Workbook()
    ws = wb.active
    ws.title = "Reconciliation"

    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="34406B")
    head_font = Font(bold=True, color="FFFFFF")

    ws["A1"] = "Bank Reconciliation Statement"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"], ws["B2"] = "Account", _account_label(statement)
    ws["A3"], ws["B3"] = "Period", f"{statement.period_start or '—'} → {statement.period_end or '—'}"
    ws["A4"], ws["B4"] = "Statement date", str(statement.statement_date)
    ws["A5"], ws["B5"] = "GL balance", float(data['gl_balance'])
    ws["A6"], ws["B6"] = "Statement closing", float(statement.closing_balance)
    ws["A7"], ws["B7"] = "Matched / Unmatched", f"{len(data['matched'])} / {len(data['unmatched'])}"
    for r in range(2, 8):
        ws[f"A{r}"].font = bold

    header_row = 9
    headers = ["Date", "Description", "Ref", "Amount", "Status", "GL Doc"]
    for c, h in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=c, value=h)
        cell.fill = head_fill
        cell.font = head_font
    for i, l in enumerate(data['lines'], start=header_row + 1):
        ws.cell(row=i, column=1, value=str(l.line_date))
        ws.cell(row=i, column=2, value=l.description or "")
        ws.cell(row=i, column=3, value=l.bank_ref or "")
        ws.cell(row=i, column=4, value=float(l.amount)).alignment = Alignment(horizontal="right")
        ws.cell(row=i, column=5, value=l.match_status)
        ws.cell(row=i, column=6, value=_matched_doc(l))

    widths = [13, 48, 16, 16, 14, 16]
    for c, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + c)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_statement(statement, fmt):
    fmt = (fmt or "pdf").lower()
    if fmt == "pdf":
        return build_pdf(statement), "application/pdf", "pdf"
    if fmt in ("xlsx", "excel"):
        return build_xlsx(statement), \
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    from django.core.exceptions import ValidationError
    raise ValidationError(f"Unsupported export format: {fmt!r} (use pdf or xlsx).")
