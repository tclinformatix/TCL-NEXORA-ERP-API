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
"""

# Column formats understood by both renderers.
FMT_TEXT = 'text'
FMT_NUMBER = 'number'      # 3dp, thousands separated
FMT_INT = 'int'
FMT_MONEY = 'money'        # 3dp, thousands separated (base currency)
FMT_PERCENT = 'percent'
FMT_DATE = 'date'

NUMERIC_FORMATS = (FMT_NUMBER, FMT_INT, FMT_MONEY, FMT_PERCENT)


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
                       the card tracks edits to the detail rows.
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

    ``kind``    'donut' | 'pie' | 'bar' | 'stacked_bar' | 'line' | 'pareto'
    ``series``  for stacked_bar / pareto: list of ``(column_key, label)`` pairs.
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
                  serial=True, repeat_header=True, chart=None):
    """
    The detail table.

    ``totals``  ``{column_key: 'sum'}`` (Excel writes ``=SUM(range)``) or
                ``{column_key: literal}`` for a pre-computed figure.
    ``serial``  prepend an ``S/L`` column.
    """
    return {
        'kind': 'table', 'header': header, 'columns': list(columns),
        'rows': list(rows or []), 'totals': totals or {}, 'serial': serial,
        'repeat_header': repeat_header, 'empty_text': empty_text, 'chart': chart,
    }


def note_section(text, header=None):
    return {'kind': 'note', 'header': header, 'text': text}


def find_detail_section(sections):
    """The first ``table`` section — what card sums and formulas resolve against."""
    for section in sections:
        if section.get('kind') == 'table':
            return section
    return None
