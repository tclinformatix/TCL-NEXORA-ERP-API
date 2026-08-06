"""
Domain-neutral number/date formatting and filename conventions shared by every
report, regardless of which module's data it renders.
"""

import re
from datetime import datetime, date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils.timezone import localtime, now

ZERO = Decimal('0')

# House convention: three decimal places everywhere (ModelSettings.DECIMAL_PLACES).
QTY_DECIMALS = 3
MONEY_DECIMALS = 3

_SLUG_RE = re.compile(r'[^A-Za-z0-9]+')


def slug_part(value, fallback=''):
    """Filename-safe token: 'Tanvir Constructions Ltd.' -> 'Tanvir-Constructions-Ltd'."""
    text = _SLUG_RE.sub('-', str(value or '')).strip('-')
    return text or fallback


def build_report_filename(company, report_name):
    """
    House download-name convention:
    ``{company_short_name}-{report_name}-{YYYYMMDD-HHMMSS}``

    ``company_short_name`` is nullable on the snapshot, so fall back to the full
    company name and finally to NEXORA. The stamp is server-local time, i.e. the
    moment the user downloaded the report.
    """
    short = ''
    if company is not None:
        short = getattr(company, 'company_short_name', '') or getattr(company, 'company_name', '')
    stamp = localtime(now()).strftime('%Y%m%d-%H%M%S')
    return f"{slug_part(short, 'NEXORA')}-{slug_part(report_name, 'Report')}-{stamp}"


# ── number / date formatting shared by both renderers ────────────────────────

def to_decimal(value, default=ZERO):
    if value is None or value == '':
        return default
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return default


def fmt_number(value, decimals=QTY_DECIMALS):
    """Accounting-style thousands separators, e.g. 1,342.000. '' for blanks."""
    if value is None or value == '':
        return ''
    try:
        return f"{Decimal(str(value)):,.{decimals}f}"
    except (InvalidOperation, ValueError, TypeError):
        return str(value)


def fmt_int(value):
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value if value is not None else '')


def fmt_percent(value, decimals=1):
    if value is None or value == '':
        return ''
    try:
        return f"{Decimal(str(value)):,.{decimals}f}%"
    except (InvalidOperation, ValueError, TypeError):
        return str(value)


def fmt_date(value, pattern='%d %b %Y'):
    if not value:
        return ''
    if isinstance(value, datetime):
        value = localtime(value)
    try:
        return value.strftime(pattern)
    except AttributeError:
        return str(value)


def parse_date(value, field='date'):
    """Accept 'YYYY-MM-DD' (the shape every frontend filter sends). None passes through."""
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    for pattern in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
        try:
            return datetime.strptime(str(value).strip(), pattern).date()
        except ValueError:
            continue
    raise ValidationError(f"'{field}' must be a valid date (YYYY-MM-DD).")


def truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')
