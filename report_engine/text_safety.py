"""
Make arbitrary text safe to hand to ReportLab.

Two independent hazards, both of which fail *silently* and so corrupt a report
without anyone noticing:

1. **Glyph coverage.** ReportLab's built-in Type 1 fonts (Helvetica et al.) use
   WinAnsiEncoding, whose repertoire is effectively cp1252. A character outside
   it is dropped — it does not raise, it does not render a box, it simply is not
   there. That is how ``Opening + Receipts − Issues`` (U+2212 MINUS SIGN) prints
   as ``Opening + Receipts  Issues``, quietly inverting the meaning of a formula
   printed on a financial report.

2. **Markup.** A ``Paragraph`` parses its text as mini-HTML, so a bare ``&`` in a
   company or item name ("Rahman & Sons") raises a parse error mid-render.

The fix is deliberately exhaustive rather than a list of characters we happened
to trip over: substitute the ones with a meaning-preserving ASCII equivalent,
then run *everything else* through a decompose-and-check fallback so an unmapped
character degrades to something visible instead of vanishing.

Every string that reaches a ReportLab flowable in the inventory report engine —
cell values, section headers, info-block keys and values, the document
sub-header, notes — goes through :func:`pdf_safe` or :func:`escape_markup`.
"""

import unicodedata

#: Characters WinAnsi cannot encode that carry meaning worth preserving.
#: Only non-cp1252 characters belong here — en/em dash, curly quotes, bullet,
#: ellipsis, ±, ×, ÷, ° and € are all encodable and must be left alone.
SUBSTITUTIONS = {
    # Dashes and slashes that look like ASCII but are not
    '−': '-',      # MINUS SIGN
    '‐': '-',      # HYPHEN
    '‑': '-',      # NON-BREAKING HYPHEN
    '‒': '-',      # FIGURE DASH
    '⁃': '-',      # HYPHEN BULLET
    '⁄': '/',      # FRACTION SLASH
    '∕': '/',      # DIVISION SLASH
    # Spacing
    ' ': ' ',      # NO-BREAK SPACE (encodable, but breaks layout badly)
    ' ': ' ',      # FIGURE SPACE
    ' ': ' ',      # THIN SPACE
    ' ': ' ',      # HAIR SPACE
    ' ': ' ',      # NARROW NO-BREAK SPACE
    '​': '',       # ZERO WIDTH SPACE
    '⁠': '',       # WORD JOINER
    '﻿': '',       # ZERO WIDTH NO-BREAK SPACE / BOM
    # Comparison and arithmetic, common in report notes
    '≤': '<=',
    '≥': '>=',
    '≠': '!=',
    '≈': '~',
    '≡': '=',
    '√': 'sqrt',
    '∑': 'Sum',
    'Δ': 'Delta',
    '∆': 'Delta',
    # Arrows, used in flow descriptions ("QUARANTINE → AVAILABLE")
    '→': '->',
    '←': '<-',
    '↔': '<->',
    '⇒': '=>',
    '⇔': '<=>',
    # Separators used to write a hierarchy path in a header
    # ("Project ▸ Work Breakdown ▸ Item")
    '▸': '>',
    '‣': '>',
    '▹': '>',
    '»': '>',
    # Marks that turn up in status columns
    '✓': 'Yes',
    '✔': 'Yes',
    '✗': 'No',
    '✘': 'No',
}

_TRANSLATION = str.maketrans(
    {key: value for key, value in SUBSTITUTIONS.items() if len(key) == 1})

_REPLACEMENT = '?'


def _encodable(text):
    """True when every character survives WinAnsiEncoding (cp1252 repertoire)."""
    try:
        text.encode('cp1252')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return False
    return True


def _degrade(char):
    """
    Last resort for a character with no substitution: decompose it and keep the
    encodable part (so 'ā' becomes 'a', '½' becomes '1/2'). If nothing survives,
    emit a visible placeholder rather than losing the character silently.
    """
    kept = ''.join(
        part for part in unicodedata.normalize('NFKD', char)
        if not unicodedata.combining(part) and _encodable(part)
    )
    return kept or _REPLACEMENT


def pdf_safe(value):
    """Return ``value`` as a string every ReportLab built-in font can render."""
    if value is None:
        return ''
    text = str(value).translate(_TRANSLATION)
    if _encodable(text):
        return text
    return ''.join(char if _encodable(char) else _degrade(char) for char in text)


def escape_markup(value):
    """:func:`pdf_safe` plus the XML escaping a ``Paragraph`` needs."""
    return (pdf_safe(value)
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;'))


def unsupported_characters(value):
    """
    Diagnostic: the characters in ``value`` that would have been lost without
    this module. Used by the report-engine tests to assert the substitution
    table keeps up with the text the reports actually emit.
    """
    if value is None:
        return set()
    return {char for char in str(value)
            if not _encodable(char) and char not in SUBSTITUTIONS}
