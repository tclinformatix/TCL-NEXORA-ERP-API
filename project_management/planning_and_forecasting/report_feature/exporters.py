"""
Phase 9 · Part 1 — Report exporters (format-agnostic, over ``result_json``).

A report's materialised ``result_json`` has the canonical shape
``{columns, rows, summary, meta}``. Exporters render that payload into a target
format. ``to_json``/``to_csv`` return ``str``; ``to_xlsx`` (openpyxl) and
``to_pdf`` (reportlab) return ``bytes`` — both libs are already in requirements.
Exporters are reused by the snapshot export endpoint and by scheduled delivery
(Part 3).
"""

import csv
import io
import json

# Formats whose exporter returns ``bytes`` (vs ``str``) + their MIME types.
BINARY_FORMATS = ('xlsx', 'pdf')
CONTENT_TYPES = {
    'json': 'application/json',
    'csv': 'text/csv',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'pdf': 'application/pdf',
}


def _columns(payload):
    """Resolve an ordered list of (key, label) from the payload, inferring from rows if absent."""
    cols = payload.get('columns') or []
    if cols:
        return [(c.get('key'), c.get('label', c.get('key'))) for c in cols]
    rows = payload.get('rows') or []
    if rows and isinstance(rows[0], dict):
        return [(k, k) for k in rows[0].keys()]
    return []


def to_json(payload):
    """Pretty JSON string of the full payload (columns + rows + summary + meta)."""
    return json.dumps(payload, indent=2, ensure_ascii=False, default=str)


def to_csv(payload):
    """
    Flat CSV of the tabular ``rows`` (header from ``columns``). Nested values
    (lists/dicts) are JSON-encoded into the cell so the row stays flat.
    """
    buf = io.StringIO()
    writer = csv.writer(buf)
    cols = _columns(payload)
    if not cols:
        return buf.getvalue()
    writer.writerow([label for _key, label in cols])
    for row in payload.get('rows') or []:
        out = []
        for key, _label in cols:
            value = row.get(key) if isinstance(row, dict) else None
            if isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False, default=str)
            out.append('' if value is None else value)
        writer.writerow(out)
    return buf.getvalue()


def to_xlsx(payload):
    """Workbook bytes: a 'Report' sheet (columns header + rows) + a 'Summary' sheet
    carrying the report's provenance and any provider summary."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = 'Report'
    cols = _columns(payload)
    if cols:
        ws.append([label for _key, label in cols])
        for row in payload.get('rows') or []:
            line = []
            for key, _label in cols:
                value = row.get(key) if isinstance(row, dict) else None
                if isinstance(value, (list, dict)):
                    value = json.dumps(value, ensure_ascii=False, default=str)
                line.append('' if value is None else value)
            ws.append(line)

    summary = payload.get('summary') or {}
    meta = payload.get('meta') or {}
    if summary or meta:
        sheet = wb.create_sheet('Summary')
        sheet.append(['Key', 'Value'])
        # Provenance first, so a forwarded workbook says what it is and when it
        # was taken without anyone having to ask.
        for key in ('title', 'code', 'scope', 'as_of', 'generated_at'):
            if meta.get(key):
                sheet.append([key.replace('_', ' ').title(), meta[key]])
        if summary and meta:
            sheet.append([])
        for key, value in summary.items():
            if isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False, default=str)
            sheet.append([key, '' if value is None else value])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(payload):
    """PDF bytes: a titled table of columns + rows (truncated cells for fit)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4))
    styles = getSampleStyleSheet()
    elements = []

    meta = payload.get('meta') or {}
    title = meta.get('title') or 'Report'
    elements.append(Paragraph(str(title), styles['Title']))
    # Provenance under the title: a table of numbers with no scope or date on it
    # is not something anyone can safely forward.
    subtitle = ' · '.join(str(v) for v in [
        meta.get('scope') and f"Scope: {meta['scope']}",
        meta.get('as_of') and f"As of {meta['as_of']}",
        meta.get('generated_at') and f"Generated {meta['generated_at']}",
    ] if v)
    if subtitle:
        elements.append(Paragraph(subtitle, styles['Normal']))
    elements.append(Spacer(1, 12))

    cols = _columns(payload)
    if cols:
        header = [label for _key, label in cols]
        data = [header]
        for row in payload.get('rows') or []:
            line = []
            for key, _label in cols:
                value = row.get(key) if isinstance(row, dict) else None
                if isinstance(value, (list, dict)):
                    value = json.dumps(value, ensure_ascii=False, default=str)
                text = '' if value is None else str(value)
                line.append(text[:60])
            data.append(line)
        table = Table(data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#34495e')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTSIZE', (0, 0), (-1, -1), 7),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.grey),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f2f4f6')]),
        ]))
        elements.append(table)
    else:
        elements.append(Paragraph('No data.', styles['Normal']))

    doc.build(elements)
    return buf.getvalue()


# Exporter dispatch table.
EXPORTERS = {
    'json': to_json,
    'csv': to_csv,
    'xlsx': to_xlsx,
    'pdf': to_pdf,
}


def export(payload, fmt):
    """Render ``payload`` to ``fmt``; raises ValueError for an unsupported format."""
    fn = EXPORTERS.get(fmt)
    if fn is None:
        raise ValueError(f"Unsupported export format '{fmt}'. Available: {sorted(EXPORTERS)}")
    return fn(payload)
