"""
Declarative section spec shared by the PDF and Excel renderers.

A report's ``utils.py`` returns an ordered list of sections; both renderers walk
the same list. That is what keeps the two formats in sync — a column added to a
report appears in the PDF table *and* the Excel sheet (with its formula) without
touching either renderer.

Section kinds
-------------
``cards``      KPI strip across the top of the report.
``info``       Two-column "Report Parameters" block (company, filters, period).
``breakdown``  A titled summary table, optionally paired with a chart.
``chart``      Sugar for a breakdown that is mostly there for its chart.
``table``      The detail table: columns, rows, totals, per-column formulas.
``note``       A short explanatory paragraph (policy notes, caveats).

Formula templates
-----------------
``column(..., formula='={quantity}*{unit_cost}')`` — the Excel renderer replaces
each ``{key}`` with that column's letter at the current row, so the workbook
recomputes when a user edits a cell. The PDF renders the pre-computed Python
value from the row dict, so both agree on first open.

Grouped detail tables
----------------------
A ``table_section`` may interleave ordinary row dicts with two marker kinds,
built by :func:`group_row` and :func:`subtotal_row`, and pass ``grouped=True``.
Both renderers recognise a marker via :func:`is_marker` and never send one
through a formatter, a ``'sum'`` total, or the serial (S/L) counter — the
counter restarts at 1 immediately after a group row. This is additive: a report
that never emits a marker (every existing inventory report) renders identically
to before.
"""

from .formatting import to_decimal

# Column formats understood by both renderers.
FMT_TEXT = 'text'
FMT_NUMBER = 'number'      # 3dp, thousands separated
FMT_INT = 'int'
FMT_MONEY = 'money'        # 3dp, thousands separated (base currency)
FMT_PERCENT = 'percent'
FMT_DATE = 'date'

NUMERIC_FORMATS = (FMT_NUMBER, FMT_INT, FMT_MONEY, FMT_PERCENT)

# ── grouped-table row markers ─────────────────────────────────────────────────

GROUP_ROW = '__group__'
SUBTOTAL_ROW = '__subtotal__'


def group_row(label, level=0, meta=None):
    """
    A full-width banner row inside a grouped detail table.

    ``level`` 0 is the outermost band (e.g. Project), increasing for each
    nested level (Date, then Requisition No). ``meta`` carries small extra
    facts a report wants shown on the banner (status, priority, requester)
    that the renderers may render as a trailing note — see each report's
    ``utils.py`` for what it puts there.
    """
    return {'__kind__': GROUP_ROW, '__level__': level, '__label__': label, '__meta__': meta or {}}


def subtotal_row(label, values, level=0, grand=False):
    """
    A bold totals row closing the group opened at ``level``.

    ``values`` is ``{column_key: number}`` for the columns this subtotal
    covers — a snapshot column with no meaningful sum is simply omitted, and
    the renderer leaves that cell blank rather than defaulting it to zero.
    ``grand=True`` marks the outermost close (the report's Grand Total), which
    renders with a stronger accent than an inner subtotal.
    """
    return {'__kind__': SUBTOTAL_ROW, '__level__': level, '__label__': label,
            '__grand__': grand, **values}


def is_marker(row):
    return isinstance(row, dict) and '__kind__' in row


def is_group_row(row):
    return isinstance(row, dict) and row.get('__kind__') == GROUP_ROW


def is_subtotal_row(row):
    return isinstance(row, dict) and row.get('__kind__') == SUBTOTAL_ROW


def column(key, label, fmt=FMT_TEXT, align=None, width=1.0, formula=None,
           excel_width=None, excel_agg=None):
    """
    One table column.

    ``width``      relative share of the available page width (PDF).
    ``formula``    Excel formula template over other column keys. ``{key}`` is
                   that column's cell on the same row (``'={quantity}*{unit_cost}'``);
                   ``{@key}`` is that column's whole absolute range, for
                   share-of-total formulas (``'=IF(SUM({@value})=0,0,{value}/SUM({@value})*100)'``).
                   A formula column must still carry its computed Python value in
                   the row dict — that is what the PDF prints.
    ``excel_agg``  breakdown columns only — see :func:`sumif` / :func:`countif`;
                   makes the summary cell a live aggregate of the detail table.
    """
    if align is None:
        align = 'right' if fmt in NUMERIC_FORMATS else ('center' if fmt == FMT_DATE else 'left')
    return {
        'key': key, 'label': label, 'fmt': fmt, 'align': align,
        'width': width, 'formula': formula, 'excel_width': excel_width,
        'excel_agg': excel_agg,
    }


def sumif(criteria_key, criteria_column, value_column):
    """
    Wire a breakdown cell to ``=SUMIF(detail_criteria_range, key, detail_value_range)``.

    ``criteria_key``     row-dict key holding the value to match (e.g. ``'status'``).
    ``criteria_column``  detail-table column key to match against.
    ``value_column``     detail-table column key to sum.
    """
    return {'agg': 'sumif', 'criteria_key': criteria_key,
            'criteria_column': criteria_column, 'value_column': value_column}


def countif(criteria_key, criteria_column):
    """Wire a breakdown cell to ``=COUNTIF(detail_criteria_range, key)``."""
    return {'agg': 'countif', 'criteria_key': criteria_key,
            'criteria_column': criteria_column}


def card(label, value, color=None, excel_sum=None, excel_formula=None, fmt=FMT_NUMBER):
    """
    One KPI card.

    ``value``          pre-computed display value (used by the PDF and as the
                       Excel fallback when no formula is supplied).
    ``excel_sum``      detail-table column key — Excel writes ``=SUM(range)`` so
                       the card tracks edits to the detail rows. When the detail
                       table is grouped, this becomes ``=SUBTOTAL(9,range)`` so it
                       does not double-count the group subtotal rows.
    ``excel_formula``  raw formula template over detail column keys, for cards
                       that are not a plain sum (e.g. a ratio).
    """
    return {
        'label': label, 'value': value, 'color': color, 'fmt': fmt,
        'excel_sum': excel_sum, 'excel_formula': excel_formula,
    }


def cards_section(items, header='Summary'):
    return {'kind': 'cards', 'header': header, 'items': list(items)}


def info_section(data, header='Report Parameters'):
    """``data`` is an ordered dict of label -> value; keys are title-cased for display."""
    return {'kind': 'info', 'header': header, 'data': data}


def breakdown_section(header, rows, columns, chart=None, share_column=None,
                      totals=None, empty_text=None):
    """
    A titled summary table.

    ``chart``          see :func:`chart` — rendered beside the table in the PDF and
                       bound to this table's written range in Excel.
    ``share_column``   column key whose share of the section total is appended as a
                       trailing "Share" column (percentage of the column total).
    """
    return {
        'kind': 'breakdown', 'header': header, 'rows': list(rows or []),
        'columns': list(columns), 'chart': chart, 'share_column': share_column,
        'totals': totals or {}, 'empty_text': empty_text,
    }


def chart(kind, label_column, value_column, title=None, series=None, size=None):
    """
    Chart descriptor attached to a breakdown.

    ``kind``    'donut' | 'pie' | 'bar' | 'stacked_bar' | 'grouped_bar' | 'line'
                | 'pareto'
    ``series``  for stacked_bar / grouped_bar: list of ``(column_key, label)``
                pairs, with ``value_column`` left as ``None``.
    """
    return {
        'kind': kind, 'label_column': label_column, 'value_column': value_column,
        'title': title, 'series': list(series or []), 'size': size,
    }


def chart_section(kind, header, rows, label_column, value_column, columns=None,
                  series=None, share_column=None):
    """Sugar: a breakdown that exists mainly to carry a chart."""
    return breakdown_section(
        header=header, rows=rows,
        columns=columns or [column(label_column, header), column(value_column, 'Value', FMT_MONEY)],
        chart=chart(kind, label_column, value_column, title=header, series=series),
        share_column=share_column,
    )


def table_section(header, columns, rows, totals=None, empty_text=None,
                  serial=True, repeat_header=True, chart=None, grouped=False):
    """
    The detail table.

    ``totals``   ``{column_key: 'sum'}`` (Excel writes ``=SUM(range)``, or
                ``=SUBTOTAL(9,range)`` when ``grouped``) or
                ``{column_key: literal}`` for a pre-computed figure.
    ``serial``   prepend an ``S/L`` column.
    ``grouped``  ``rows`` interleaves plain row dicts with :func:`group_row` /
                ``subtotal_row`` markers (see module docstring). The serial
                counter restarts inside each innermost group, and marker rows
                are excluded from ``'sum'`` totals.
    """
    return {
        'kind': 'table', 'header': header, 'columns': list(columns),
        'rows': list(rows or []), 'totals': totals or {}, 'serial': serial,
        'repeat_header': repeat_header, 'empty_text': empty_text, 'chart': chart,
        'grouped': grouped,
    }


def note_section(text, header=None):
    return {'kind': 'note', 'header': header, 'text': text}


def find_detail_section(sections):
    """The first ``table`` section — what card sums and formulas resolve against."""
    for section in sections:
        if section.get('kind') == 'table':
            return section
    return None


def resolve_totals(totals, rows):
    """
    Turn a section's ``totals`` spec into figures: ``'sum'`` adds the column up,
    anything else is already a figure and passes through. Group/subtotal marker
    rows are never part of a sum, they already carry a subtotal of their own.

    The PDF and the on-screen preview both use this, so they cannot disagree.
    """
    plain_rows = [row for row in rows if not is_marker(row)]
    return {
        key: (sum((to_decimal(row.get(key)) for row in plain_rows), to_decimal(0))
              if spec == 'sum' else spec)
        for key, spec in (totals or {}).items()
    }


def paginate_grouped_rows(rows, page_size):
    """
    Chunk pre-grouped detail rows (already interleaved with :func:`group_row` /
    :func:`subtotal_row` markers by ``build()``) into pages of whole top-level
    (level 0) groups, packing consecutive groups toward ``page_size`` so a
    banner is never split from its rows. Mirrors the frontend's client-side
    ``paginateGrouped`` (now used only as a fallback before this ran).
    """
    chunks, current = [], []
    for row in rows:
        if is_group_row(row) and row.get('__level__', 0) == 0 and current:
            chunks.append(current)
            current = []
        current.append(row)
    if current:
        chunks.append(current)

    pages, page, count = [], [], 0
    for chunk in chunks:
        if page and count + len(chunk) > page_size:
            pages.append(page)
            page, count = [], 0
        page.extend(chunk)
        count += len(chunk)
    if page:
        pages.append(page)
    return pages if pages else [rows]
