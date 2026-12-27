"""
ReportLab chart builders for the inventory report engine.

Every chart returns a ``Drawing`` sized to the caller's box, or ``None`` when
there is nothing meaningful to plot (all-zero or empty data) — the renderers
treat ``None`` as "just show the table".

The palette is shared with the Excel renderer so a report's donut is the same
colours in both formats.
"""

from decimal import Decimal, InvalidOperation

from reportlab.lib import colors
from reportlab.graphics.shapes import Drawing, String, Rect
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.charts.doughnut import Doughnut
from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
from reportlab.graphics.charts.lineplots import LinePlot

# Categorical palette — colour-blind-safe ordering, reused by the Excel charts.
PALETTE_HEX = [
    '4E79A7', '59A14F', 'E15759', 'F28E2B', 'B07AA1',
    '76B7B2', 'EDC948', '9C755F', 'FF9DA7', '8CD17D',
]
PALETTE = [colors.HexColor(f'#{h}') for h in PALETTE_HEX]

# Semantic colours used by KPI cards and status charts.
ACCENT = {
    'primary': colors.HexColor('#4E79A7'),
    'success': colors.HexColor('#59A14F'),
    'danger': colors.HexColor('#E15759'),
    'warning': colors.HexColor('#F28E2B'),
    'info': colors.HexColor('#76B7B2'),
    'muted': colors.HexColor('#6c757d'),
}

STATUS_COLORS = {
    'AVAILABLE': ACCENT['success'],
    'QUARANTINE': ACCENT['warning'],
    'REJECTED': ACCENT['danger'],
}

_AXIS_LABEL_FONT = 'Helvetica'
_AXIS_LABEL_SIZE = 6.5


def _num(value):
    try:
        return float(Decimal(str(value if value not in (None, '') else 0)))
    except (InvalidOperation, ValueError, TypeError):
        return 0.0


def _pairs(rows, label_key, value_key, limit=None, drop_zero=True, positive_only=True):
    """
    (label, value) pairs, optionally top-N by magnitude.

    ``positive_only`` is about what the *shape* can express, not about the data.
    A pie or donut slice of a negative number is meaningless, and so is a
    cumulative percentage built from one, so those keep it on. A bar chart is
    the opposite case: a negative bar is exactly the thing the reader is looking
    for — a loss-making project's margin, an over-consumed budget — and dropping
    it renders no chart at all on precisely the portfolio that most needs one.

    ``drop_zero`` stays on throughout: a zero bar carries no information and only
    eats axis space, and the paired table lists the row regardless.
    """
    data = [(str(r.get(label_key) or '—'), _num(r.get(value_key))) for r in (rows or [])]
    if positive_only:
        data = [(lbl, val) for lbl, val in data if val > 0]
    elif drop_zero:
        data = [(lbl, val) for lbl, val in data if val != 0]
    if limit and len(data) > limit:
        data = sorted(data, key=lambda p: abs(p[1]), reverse=True)[:limit]
    return data


def _shorten(text, width=18):
    text = str(text)
    return text if len(text) <= width else text[:width - 1] + '…'


def _slice_labels(data, total, min_share=4.0):
    """
    Percentage labels for pie/donut slices, blanked below ``min_share`` — a 0%
    label on a sliver collides with its neighbours and tells the reader nothing.
    The paired breakdown table carries the exact figure either way.
    """
    labels = []
    for _, value in data:
        share = value / total * 100 if total else 0
        labels.append(f'{share:.0f}%' if share >= min_share else '')
    return labels


def _draw_legend(drawing, series, start_x, y=2, max_width=None):
    """Swatch + label strip along the bottom of a multi-series chart."""
    x = start_x
    limit = max_width or drawing.width
    for i, (_, label) in enumerate(series):
        text = _shorten(label, 13)
        span = 9 + len(text) * 3.2 + 8
        if x + span > limit:  # wrap rather than run off the drawing
            break
        drawing.add(Rect(x, y, 6, 6, fillColor=PALETTE[i % len(PALETTE)], strokeColor=None))
        drawing.add(String(x + 9, y + 0.5, text,
                           fontName=_AXIS_LABEL_FONT, fontSize=_AXIS_LABEL_SIZE))
        x += span


def _color_for(index, label=None):
    if label and str(label).upper() in STATUS_COLORS:
        return STATUS_COLORS[str(label).upper()]
    return PALETTE[index % len(PALETTE)]


# ── pie / donut ──────────────────────────────────────────────────────────────

def build_donut(rows, label_key, value_key, size=120, hole=0.45, limit=8):
    """Donut with in-slice percentage labels. Legend is the paired table."""
    data = _pairs(rows, label_key, value_key, limit=limit)
    if not data:
        return None
    total = sum(val for _, val in data) or 1.0

    drawing = Drawing(size, size)
    pie = Doughnut()
    pie.x, pie.y = 4, 4
    pie.width = pie.height = size - 8
    pie.data = [val for _, val in data]
    pie.innerRadiusFraction = hole
    pie.labels = _slice_labels(data, total)
    pie.simpleLabels = 1
    pie.slices.fontName = 'Helvetica-Bold'
    pie.slices.fontSize = 7
    pie.slices.strokeWidth = 0.6
    pie.slices.strokeColor = colors.white
    for i, (label, _) in enumerate(data):
        pie.slices[i].fillColor = _color_for(i, label)
    drawing.add(pie)
    return drawing


def build_pie(rows, label_key, value_key, size=120, limit=8):
    data = _pairs(rows, label_key, value_key, limit=limit)
    if not data:
        return None
    total = sum(val for _, val in data) or 1.0

    drawing = Drawing(size, size)
    pie = Pie()
    pie.x, pie.y = 4, 4
    pie.width = pie.height = size - 8
    pie.data = [val for _, val in data]
    pie.labels = _slice_labels(data, total)
    pie.simpleLabels = 1
    pie.slices.labelRadius = 0.62
    pie.slices.fontName = 'Helvetica-Bold'
    pie.slices.fontSize = 7
    pie.slices.fontColor = colors.white
    pie.slices.strokeWidth = 0.5
    pie.slices.strokeColor = colors.white
    for i, (label, _) in enumerate(data):
        pie.slices[i].fillColor = _color_for(i, label)
    drawing.add(pie)
    return drawing


# ── bars ─────────────────────────────────────────────────────────────────────

def build_ranked_bar(rows, label_key, value_key, width=300, height=140, limit=10):
    """Horizontal ranked bar — the readable choice for long item/warehouse names."""
    # Negatives are kept — see `_pairs`. A ranked bar of margins is the one
    # chart where a value below zero is the point of drawing it.
    data = _pairs(rows, label_key, value_key, limit=limit, positive_only=False)
    if not data:
        return None
    data = sorted(data, key=lambda p: p[1])  # smallest at the bottom of the axis

    drawing = Drawing(width, height)
    chart = HorizontalBarChart()
    chart.x, chart.y = 78, 14
    chart.width = width - chart.x - 12
    chart.height = height - 24
    chart.data = [[val for _, val in data]]
    chart.categoryAxis.categoryNames = [_shorten(lbl) for lbl, _ in data]
    chart.categoryAxis.labels.fontName = _AXIS_LABEL_FONT
    chart.categoryAxis.labels.fontSize = _AXIS_LABEL_SIZE
    chart.categoryAxis.labels.dx = -3
    chart.categoryAxis.labels.boxAnchor = 'e'
    # The axis has to reach whichever side the data is on. Pinning valueMin to 0
    # (as this did) clips every negative bar to nothing, so a chart of losses
    # drew an empty frame; pinning valueMax to 0 would do the same to an
    # all-negative chart's baseline.
    values = [val for _, val in data]
    chart.valueAxis.valueMin = min(0, min(values))
    if min(values) < 0:
        # Only pinned when there is something on the negative side; leaving it
        # automatic for the ordinary all-positive chart keeps ReportLab's nicer
        # rounded upper bound, which is what every existing report renders with.
        chart.valueAxis.valueMax = max(0, max(values))
    chart.valueAxis.labels.fontName = _AXIS_LABEL_FONT
    chart.valueAxis.labels.fontSize = _AXIS_LABEL_SIZE
    chart.barSpacing = 1.5
    chart.groupSpacing = 3
    chart.bars.strokeWidth = 0
    for i, (label, _) in enumerate(data):
        chart.bars[(0, i)].fillColor = _color_for(len(data) - 1 - i, label)
    drawing.add(chart)
    return drawing


def build_stacked_bar(rows, label_key, series, width=340, height=150, limit=10):
    """
    Stacked vertical bars. ``series`` is a list of ``(column_key, label)`` — one
    stack segment per series, one bar per row (e.g. ageing buckets by warehouse).
    """
    rows = list(rows or [])[:limit]
    if not rows or not series:
        return None
    matrix = [[_num(r.get(key)) for r in rows] for key, _ in series]
    if not any(any(v > 0 for v in line) for line in matrix):
        return None

    drawing = Drawing(width, height)
    chart = VerticalBarChart()
    chart.x, chart.y = 42, 34
    chart.width = width - chart.x - 10
    chart.height = height - 48
    chart.data = matrix
    chart.categoryAxis.categoryNames = [_shorten(str(r.get(label_key) or '—'), 12) for r in rows]
    chart.categoryAxis.labels.fontName = _AXIS_LABEL_FONT
    chart.categoryAxis.labels.fontSize = _AXIS_LABEL_SIZE
    chart.categoryAxis.labels.angle = 20
    chart.categoryAxis.labels.boxAnchor = 'ne'
    chart.categoryAxis.labels.dy = -2
    chart.valueAxis.valueMin = 0
    chart.valueAxis.labels.fontName = _AXIS_LABEL_FONT
    chart.valueAxis.labels.fontSize = _AXIS_LABEL_SIZE
    chart.categoryAxis.style = 'stacked'
    chart.barSpacing = 1
    chart.groupSpacing = 6
    chart.bars.strokeWidth = 0
    for i in range(len(series)):
        chart.bars[i].fillColor = PALETTE[i % len(PALETTE)]
    drawing.add(chart)

    # Compact legend strip under the plot.
    _draw_legend(drawing, series, chart.x)
    return drawing


def build_grouped_bar(rows, label_key, series, width=340, height=150, limit=10):
    """Side-by-side bars — for comparisons like system-vs-counted or opening-vs-closing."""
    rows = list(rows or [])[:limit]
    if not rows or not series:
        return None
    matrix = [[_num(r.get(key)) for r in rows] for key, _ in series]
    if not any(any(abs(v) > 0 for v in line) for line in matrix):
        return None

    drawing = Drawing(width, height)
    chart = VerticalBarChart()
    chart.x, chart.y = 42, 34
    chart.width = width - chart.x - 10
    chart.height = height - 48
    chart.data = matrix
    chart.categoryAxis.categoryNames = [_shorten(str(r.get(label_key) or '—'), 12) for r in rows]
    chart.categoryAxis.labels.fontName = _AXIS_LABEL_FONT
    chart.categoryAxis.labels.fontSize = _AXIS_LABEL_SIZE
    chart.categoryAxis.labels.angle = 20
    chart.categoryAxis.labels.boxAnchor = 'ne'
    chart.valueAxis.labels.fontName = _AXIS_LABEL_FONT
    chart.valueAxis.labels.fontSize = _AXIS_LABEL_SIZE
    chart.barSpacing = 0.5
    chart.groupSpacing = 6
    chart.bars.strokeWidth = 0
    for i in range(len(series)):
        chart.bars[i].fillColor = PALETTE[i % len(PALETTE)]
    drawing.add(chart)

    _draw_legend(drawing, series, chart.x)
    return drawing


def _label_positions(count, most=6):
    """Evenly spread point positions to label, the first and last always among them."""
    if count <= most:
        return list(range(count))
    return [round(i * (count - 1) / (most - 1)) for i in range(most)]


# ── line ─────────────────────────────────────────────────────────────────────

def build_line(rows, label_key, value_key, width=340, height=150, limit=60):
    """Balance-over-time line (stock card). Points are evenly spaced by sequence."""
    rows = list(rows or [])
    if len(rows) < 2:
        return None
    if len(rows) > limit:  # keep the shape, drop the density
        step = len(rows) / float(limit)
        rows = [rows[int(i * step)] for i in range(limit)]
    points = [(i, _num(r.get(value_key))) for i, r in enumerate(rows)]

    drawing = Drawing(width, height)
    plot = LinePlot()
    plot.x, plot.y = 44, 29
    plot.width = width - plot.x - 10
    plot.height = height - 43
    plot.data = [points]
    plot.lines[0].strokeColor = PALETTE[0]
    plot.lines[0].strokeWidth = 1.4
    plot.lines[0].symbol = None
    plot.xValueAxis.valueMin = 0
    plot.xValueAxis.valueMax = max(1, len(points) - 1)
    plot.xValueAxis.visibleTicks = 0
    plot.xValueAxis.labels.fontSize = _AXIS_LABEL_SIZE
    # Ticks only on real points. Left to itself the axis also ticks between them, and
    # each of those took the label of the point before it.
    plot.xValueAxis.valueSteps = _label_positions(len(rows))
    plot.xValueAxis.labelTextFormat = lambda v: _shorten(
        str(rows[int(round(v))].get(label_key) or ''), 15)  # "September 2026", year included
    plot.xValueAxis.labels.angle = 20
    plot.xValueAxis.labels.boxAnchor = 'ne'
    plot.yValueAxis.labels.fontName = _AXIS_LABEL_FONT
    plot.yValueAxis.labels.fontSize = _AXIS_LABEL_SIZE
    drawing.add(plot)
    return drawing


# ── pareto (bar + cumulative %) ──────────────────────────────────────────────

def build_pareto(rows, label_key, value_key, cumulative_key,
                 width=380, height=160, limit=15):
    """ABC's signature chart: value bars with the cumulative-% curve over them."""
    rows = [r for r in (rows or []) if _num(r.get(value_key)) > 0][:limit]
    if len(rows) < 2:
        return None
    values = [_num(r.get(value_key)) for r in rows]
    cumulative = [_num(r.get(cumulative_key)) for r in rows]
    peak = max(values) or 1.0

    drawing = Drawing(width, height)
    chart = VerticalBarChart()
    chart.x, chart.y = 44, 30
    chart.width = width - chart.x - 30
    chart.height = height - 44
    chart.data = [values]
    chart.categoryAxis.categoryNames = [_shorten(str(r.get(label_key) or '—'), 10) for r in rows]
    chart.categoryAxis.labels.fontName = _AXIS_LABEL_FONT
    chart.categoryAxis.labels.fontSize = _AXIS_LABEL_SIZE
    chart.categoryAxis.labels.angle = 30
    chart.categoryAxis.labels.boxAnchor = 'ne'
    chart.valueAxis.valueMin = 0
    chart.valueAxis.valueMax = peak * 1.05
    chart.valueAxis.labels.fontName = _AXIS_LABEL_FONT
    chart.valueAxis.labels.fontSize = _AXIS_LABEL_SIZE
    chart.bars.strokeWidth = 0
    chart.bars[0].fillColor = PALETTE[0]
    drawing.add(chart)

    # Cumulative curve, rescaled onto the bar axis (100% == the tallest bar).
    span = chart.width / max(1, len(rows))
    curve = [(chart.x + span * (i + 0.5),
              chart.y + (pct / 100.0) * chart.height) for i, pct in enumerate(cumulative)]
    plot = LinePlot()
    plot.x, plot.y = 0, 0
    plot.width, plot.height = width, height
    plot.data = [curve]
    plot.xValueAxis.valueMin, plot.xValueAxis.valueMax = 0, width
    plot.yValueAxis.valueMin, plot.yValueAxis.valueMax = 0, height
    plot.xValueAxis.visible = 0
    plot.yValueAxis.visible = 0
    plot.lines[0].strokeColor = ACCENT['danger']
    plot.lines[0].strokeWidth = 1.2
    plot.lines[0].symbol = None
    drawing.add(plot)
    drawing.add(String(chart.x + chart.width + 2, chart.y + chart.height - 4, '100%',
                       fontName=_AXIS_LABEL_FONT, fontSize=_AXIS_LABEL_SIZE,
                       fillColor=ACCENT['danger']))
    return drawing


BUILDERS = {
    'donut': build_donut,
    'pie': build_pie,
    'bar': build_ranked_bar,
    'stacked_bar': build_stacked_bar,
    'grouped_bar': build_grouped_bar,
    'line': build_line,
    'pareto': build_pareto,
}
