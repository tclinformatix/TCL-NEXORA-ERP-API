"""
Phase 9 · Part 1 — Report exporters (format-agnostic, over ``result_json``).

A report's materialised ``result_json`` has the canonical shape
``{columns, rows, summary, meta}``. Exporters render that payload into a target
format. Part 1 ships ``to_json`` + ``to_csv``; ``to_xlsx`` (openpyxl) and
``to_pdf`` (reportlab) are added in Part 2 — both libs are already in
requirements. Exporters are reused by the snapshot export endpoint and by
scheduled delivery (Part 3).
"""

import csv
import io
import json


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


# Exporter dispatch table (extended with xlsx/pdf in Part 2).
EXPORTERS = {
    'json': to_json,
    'csv': to_csv,
}


def export(payload, fmt):
    """Render ``payload`` to ``fmt``; raises ValueError for an unsupported format."""
    fn = EXPORTERS.get(fmt)
    if fn is None:
        raise ValueError(f"Unsupported export format '{fmt}'. Available: {sorted(EXPORTERS)}")
    return fn(payload)
