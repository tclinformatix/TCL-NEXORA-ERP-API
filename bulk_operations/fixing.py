"""What a rejected row needs in order to be corrected in place.

The error report tells somebody *what* is wrong. It does not give them
anywhere to put the right answer, and for the rows this engine now receives
there is often no spreadsheet to go back and edit — Nexora AI reads a BOQ out
of a scanned PDF and posts the rows straight in. `Unit "Sqm" was not found for
this company` was, until this module existed, the end of that import: eighteen
good line items lost to a spelling their own document used.

So a rejected row is handed back with three things beside it:

* **the column schema** — from `templates_engine.json_builder`, the same
  description the JSON template already publishes. Reused rather than
  reimplemented so a spec that gains a column gains it in the fix form too,
  and so the two can never disagree about what a column accepts;
* **the reference lists** — the company data that backs the template's Excel
  dropdowns, which is exactly what turns "Sqm was not found" from a complaint
  into a list of the units that *do* exist;
* **its raw values** — what was actually sent, never the validator's
  normalisation of it. Somebody correcting an OCR misread has to be able to
  see the misread.

Nothing here validates. The corrected rows go back through the ordinary
validation path as a new job, so a correction that is still wrong is rejected
again. This is a loop, not a bypass.
"""
import logging

from .spec import KIND_CHOICE
from .templates_engine.json_builder import _column_schema, _section_column_schema

logger = logging.getLogger(__name__)

#: Reference rows sent per list. Long enough for a real unit or category list,
#: short enough that a form for eighteen rows does not ship a 20,000-row item
#: catalogue with it. Past this the column stays a free-text field and the
#: validator remains the thing that decides — which is what it was anyway.
MAX_REFERENCE_ROWS = 500


def fix_columns(spec):
    """The editable columns, flat or per section, as the template describes them.

    `computed` columns are left out: the template writes them and the parser
    ignores them on the way back, so offering one to edit would be offering a
    field that cannot have any effect.
    """
    sections = tuple(getattr(spec, 'sections', ()) or ())
    if not sections:
        return {'rows': [_column_schema(spec, column)
                         for column in spec.columns if column.is_input]}

    references_by_key = {reference.key: reference
                         for reference in spec.all_references}
    return {
        section.key: [
            _section_column_schema(section, references_by_key, column)
            for column in section.columns if column.is_input
        ]
        for section in sections
    }


def fix_references(spec, ctx):
    """`{key: [{value, label, parent}]}` — the dropdowns, company-scoped.

    `label` is `ReferenceSpec.label_for`, which is the same string the Excel
    template puts in the cell, so a person who has used the spreadsheet sees
    the words they already know. `parent` carries the dependent-dropdown key
    when there is one, so "only this category's sub-categories" still holds.

    A loader that raises yields an empty list rather than a failed request: the
    form is still usable with that one column as free text, and refusing the
    whole form because one lookup is slow would take away the only route
    forward this module exists to provide.
    """
    payload = {}
    for reference in spec.all_references:
        try:
            rows = list(reference.loader(ctx) or [])
        except Exception:
            logger.warning('Could not load reference %s for %s',
                           reference.key, spec.key, exc_info=True)
            rows = []

        # One entry per code, first occurrence winning.
        #
        # Real company data has exact duplicates in it -- one catalogue here
        # holds "Not Applicable - N/A" four times -- and a dropdown offering
        # the same code four times asks somebody to choose between four
        # identical answers. The validator matches on the code, so they *are*
        # one choice; repeating them only makes the list longer and the picker
        # look broken.
        #
        # Case is left alone deliberately: `box` and `Box` may be two units
        # this company really keeps apart, and collapsing them here would hide
        # one of them from the only screen that can fix a rejected row.
        entries, seen = [], set()
        for row in rows[:MAX_REFERENCE_ROWS]:
            value = str(row.get(reference.value_field) or '').strip()
            if not value or value in seen:
                continue
            seen.add(value)
            entry = {'value': value, 'label': reference.label_for(row)}
            if reference.parent_field:
                entry['parent'] = str(row.get(reference.parent_field) or '')
            entries.append(entry)

        payload[reference.key] = {
            'rows': entries,
            # Said plainly rather than left for the UI to infer from a round
            # number: a truncated list must not be rendered as a closed one, or
            # a real value that exists past the cut looks unavailable.
            'truncated': len(rows) > MAX_REFERENCE_ROWS,
        }
    return payload


def choice_values(column):
    """A `KIND_CHOICE` column's allowed values, as strings."""
    if column.kind != KIND_CHOICE:
        return ()
    return tuple(str(choice) for choice in (column.choices or ()))
