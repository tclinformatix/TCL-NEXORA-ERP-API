"""
The declarative contract a feature implements to gain bulk upload.

A spec says *what* its columns and reference lists are, and *how* to validate and
commit one row (or one document). Everything else — template generation in three
formats, parsing, async validation, per-row error persistence, progress, commit,
error reports, job history — is supplied by the engine and is written once.

Adding a feature should mean writing one file in
`inventory_management/bulk_upload/specs/` and registering it. If you find
yourself needing to touch the engine to add a feature, the spec contract is
missing something — extend it here rather than special-casing the engine.
"""
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Iterable, Optional

from django.utils.dateparse import parse_date

# ── Column kinds ─────────────────────────────────────────────────────────────

KIND_TEXT = 'text'
KIND_INT = 'int'
KIND_DECIMAL = 'decimal'
KIND_DATE = 'date'
KIND_BOOL = 'bool'
KIND_CHOICE = 'choice'
KIND_LOOKUP = 'lookup'

TRUTHY = {'1', 'true', 't', 'yes', 'y', 'on'}
FALSY = {'0', 'false', 'f', 'no', 'n', 'off'}

#: What separates a code from its name in a dropdown value — `1201 — Inventory`.
#:
#: A dropdown of bare codes is unusable: nobody knows which GL account `1201` is,
#: and Excel's type-ahead can only match text it is showing. So every lookup
#: dropdown offers `code<SEP>name`, and `KIND_LOOKUP` strips it back to the code
#: on the way in. A spaced em dash is the separator because no code in the system
#: contains one, and because splitting always takes the text before the **first**
#: occurrence — some reference *names* do contain it (`load_po_lines` builds
#: `'SKU — Item name (remaining 3)'`), and only the leading split is unambiguous.
LOOKUP_LABEL_SEPARATOR = ' — '


@dataclass
class ColumnSpec:
    """One column of the template."""

    key: str                                  # normalised dict key, snake_case
    header: str                               # header text shown in the template
    kind: str = KIND_TEXT
    required: bool = False
    help_text: str = ''
    width: int = 20

    #: Allowed values for KIND_CHOICE. Rendered as an inline Excel dropdown.
    choices: tuple = ()

    #: Reference key (a ReferenceSpec.key) backing this column's dropdown.
    reference: Optional[str] = None

    #: For dependent dropdowns: the key of the column that narrows this one.
    #: Items' `sub_category_code` depends_on `category_code`, which is what makes
    #: "pick a category, only see its sub-categories" work.
    depends_on: Optional[str] = None

    #: Pre-populated and read-only in the template (QC's received quantities).
    locked: bool = False

    #: A display-only helper column (e.g. a VLOOKUP showing a name next to a
    #: code). Written into the template, ignored entirely on the way back in.
    computed: bool = False
    #: Excel formula template for a computed column; `{row}` is substituted.
    formula: str = ''

    number_format: Optional[str] = None
    default: Any = None

    #: For a column of a sectioned ("master") spec only: draw this dropdown's
    #: values from an *earlier* section's column, given as
    #: `(section_key, column_key)` — the values the user typed there, not a
    #: company data lookup. This is what lets the Budget Items sheet offer the
    #: Item Refs the user invented on the BOQ Items sheet. See
    #: `templates_engine/xlsx_builder.py`'s sectioned validation pass.
    cross_sheet_source: Optional[tuple] = None

    @property
    def is_input(self):
        """Columns the parser should read back from an uploaded file."""
        return not self.computed

    def coerce(self, value):
        """
        Raw cell value → typed Python value.

        Raises ValueError with a message written for the person who filled in the
        spreadsheet, not for a developer.
        """
        if value is None:
            return None
        if isinstance(value, str):
            value = value.strip()
            if value == '':
                return None

        if self.kind == KIND_TEXT:
            return str(value).strip()

        if self.kind == KIND_INT:
            try:
                return int(str(value).strip().replace(',', ''))
            except (TypeError, ValueError):
                raise ValueError(f'"{value}" is not a whole number.')

        if self.kind == KIND_DECIMAL:
            try:
                return Decimal(str(value).strip().replace(',', ''))
            except (TypeError, ValueError, InvalidOperation):
                raise ValueError(f'"{value}" is not a valid number.')

        if self.kind == KIND_DATE:
            # openpyxl hands back real datetimes for date-formatted cells.
            if hasattr(value, 'date') and not isinstance(value, str):
                return value.date()
            if hasattr(value, 'year') and not isinstance(value, str):
                return value
            parsed = parse_date(str(value).strip()[:10])
            if parsed is None:
                raise ValueError(f'"{value}" is not a valid date. Use YYYY-MM-DD.')
            return parsed

        if self.kind == KIND_BOOL:
            if isinstance(value, bool):
                return value
            token = str(value).strip().lower()
            if token in TRUTHY:
                return True
            if token in FALSY:
                return False
            raise ValueError(f'"{value}" is not Yes/No.')

        if self.kind == KIND_CHOICE:
            token = str(value).strip()
            allowed = {str(c): str(c) for c in self.choices}
            # Accept a case-insensitive match, then return the canonical value.
            lowered = {str(c).lower(): str(c) for c in self.choices}
            if token in allowed:
                return token
            if token.lower() in lowered:
                return lowered[token.lower()]
            raise ValueError(
                f'"{value}" is not allowed. Choose one of: {", ".join(map(str, self.choices))}.'
            )

        if self.kind == KIND_LOOKUP:
            # Accept both what the dropdown inserts (`1201 — Inventory`) and a
            # bare code somebody typed or pasted. Every resolver downstream
            # matches on the code alone, so this is the only place that has to
            # know labels exist.
            token = str(value).strip()
            head, separator, _tail = token.partition(LOOKUP_LABEL_SEPARATOR)
            return head.strip() if separator else token

        return value


@dataclass
class ReferenceSpec:
    """
    A lookup list shipped with the template so users pick instead of type.

    The same declaration drives all three formats: an Excel dropdown backed by a
    locked reference sheet, a `reference-*.csv` inside the CSV zip, and a
    `references` block in the JSON envelope.
    """

    key: str                       # 'categories'
    title: str                     # 'Ref - Item Categories'
    #: Callable(SpecContext) -> iterable of dicts. Must be company-scoped.
    loader: Callable[['SpecContext'], Iterable[dict]]
    #: Dict keys to emit, in order. First is treated as the value/code column.
    columns: tuple = ('code', 'name')
    #: When this reference backs a dependent dropdown, the key in each row that
    #: identifies its parent (e.g. 'category_code' on a sub-category row).
    parent_field: Optional[str] = None

    @property
    def value_field(self):
        """The row key holding the code — by convention the first column."""
        return self.columns[0]

    def label_for(self, row):
        """
        What the dropdown shows and what the cell ends up holding.

        `code — name`, or just the code when there is no name worth adding. See
        `LOOKUP_LABEL_SEPARATOR` for why this is not merely cosmetic.
        """
        code = str(row.get(self.value_field) or '').strip()
        name = str(row.get('name') or '').strip() if 'name' in self.columns else ''
        if not name or name == code:
            return code
        return f'{code}{LOOKUP_LABEL_SEPARATOR}{name}'

    def label_map(self, rows):
        """`{lowercased code: label}` — how a parent code becomes a parent label."""
        result = {}
        for row in rows:
            code = str(row.get(self.value_field) or '').strip()
            if code:
                result.setdefault(code.lower(), self.label_for(row))
        return result


@dataclass
class SectionSpec:
    """
    One worksheet of a multi-sheet ("sectioned") spec.

    A sectioned spec is a `BulkUploadSpec` whose data spans several worksheets
    that reference each other by a key the user invents — a "master" template
    where sheet 1 is Works, sheet 2 is BOQ Items naming a Work, sheet 3 is
    Budget Items naming a BOQ Item. See `BulkUploadSpec.sections`,
    `cross_validate_sections`, and `commit_document_sections`.
    """

    key: str                       # 'works' — matches this section's sheet/member
    title: str                     # 'Works' — the worksheet title shown to the user
    columns: tuple = ()

    #: References used only by this section's dropdowns. A reference shared by
    #: several sections belongs on the owning spec's `references` instead —
    #: see `BulkUploadSpec.all_references`.
    references: tuple = ()

    #: Column in this section holding the document key that groups its rows
    #: with the matching rows of every other section into one document.
    document_key_column: Optional[str] = None

    #: Tuples of column keys that must not repeat within this section's sheet.
    unique_within_file: tuple = ()

    #: Instructional lines specific to this sheet, appended after the spec's own.
    instructions: tuple = ()

    #: What one row of this section is called, for error messages.
    noun: str = 'row'

    @property
    def input_columns(self):
        return tuple(c for c in self.columns if c.is_input)

    def column(self, key):
        for candidate in self.columns:
            if candidate.key == key:
                return candidate
        return None

    def reference(self, key):
        for candidate in self.references:
            if candidate.key == key:
                return candidate
        return None


@dataclass
class SpecContext:
    """
    What a spec gets instead of an HTTP request.

    Job bodies run with no request at all, so anything a spec needs must arrive
    here. `user_companies` is a single-element list holding the job's company:
    scope is checked once, at upload time, and the job's company is authoritative
    from then on.
    """

    company: Any
    employee: Any = None
    params: dict = field(default_factory=dict)
    request_stub: Any = None
    job: Any = None
    #: Free-form scratch space for a spec to cache things across rows within one
    #: run (pre-computed code sequences, resolved lookups). Never persisted.
    cache: dict = field(default_factory=dict)

    @property
    def company_id(self):
        return getattr(self.company, 'id', None)

    @property
    def user_companies(self):
        return [self.company] if self.company else []


def _comparable(value):
    """Loose equality for header-consistency checks: blank, case and spacing."""
    return str(value if value is not None else '').strip().lower()


class RowErrors(list):
    """Accumulator with the one error shape the whole system speaks."""

    def add(self, message, field_name=None):
        self.append({'field': field_name, 'message': str(message)})
        return self

    def extend_from_serializer(self, serializer_errors):
        """Flatten DRF `serializer.errors` into the standard shape."""
        if isinstance(serializer_errors, dict):
            for name, messages in serializer_errors.items():
                if isinstance(messages, (list, tuple)):
                    for message in messages:
                        self.add(message, None if name == 'non_field_errors' else name)
                else:
                    self.add(messages, None if name == 'non_field_errors' else name)
        elif isinstance(serializer_errors, (list, tuple)):
            for message in serializer_errors:
                self.add(message)
        else:
            self.add(serializer_errors)
        return self


class BulkUploadSpec:
    """
    Base class for a feature's bulk upload definition.

    Subclasses set the class attributes and override `validate_row` plus one of
    `commit_row` (flat) / `commit_document` (document-shaped).
    """

    # ── Identity ─────────────────────────────────────────────────────────────
    key: str = ''                    # registry key, e.g. 'item-subcategory'
    feature: str = ''                # permission feature, e.g. 'item-sub-category'
    label: str = ''                  # human label, used in filenames and the UI
    description: str = ''            # one-liner shown on the format chooser

    columns: tuple = ()
    references: tuple = ()

    #: Sections making this a multi-sheet ("master") spec. When set, `columns`
    #: and `document_key_column` on the spec itself are unused — each
    #: `SectionSpec` carries its own. See `is_sectioned`, `section()`,
    #: `section_columns()`, `all_references`.
    sections: tuple = ()

    #: Set to a column key to make this spec document-shaped: consecutive rows
    #: sharing that value collapse into one document.
    document_key_column: Optional[str] = None

    #: Column keys whose value must agree across every row of one document.
    #: The header of a document is taken from its *first* row, so without this a
    #: contradiction further down is silently discarded — the user gets a receipt
    #: into the wrong warehouse with no indication why. Enforced by
    #: `cross_validate`; only meaningful alongside `document_key_column`.
    document_header_columns: tuple = ()

    #: What one document is called, for error messages ('receipt', 'inspection').
    document_noun: str = 'document'

    #: Tuples of column keys that must not repeat *within one file*. Catches the
    #: case where two rows both create the same record — which a per-row DB check
    #: cannot see, because neither exists yet.
    unique_within_file: tuple = ()

    #: Take a per-company advisory lock for the whole commit. Needed where the
    #: model generates a sequential code on save (Item.sku, ItemCategory.code).
    needs_sequence_lock: bool = False

    #: True when `prepopulate()` returns data, so the UI can tell the user their
    #: template arrives pre-filled (QC ships every uninspected GRN line).
    prepopulates: bool = False

    #: Instructional lines written into every template.
    instructions: tuple = ()

    # ── Introspection helpers ────────────────────────────────────────────────

    @property
    def is_sectioned(self):
        return bool(self.sections)

    @property
    def is_document_shaped(self):
        if self.is_sectioned:
            # A sectioned spec's sections are, by construction, always grouped
            # into one document per key — see `commit_document_sections`.
            return any(section.document_key_column for section in self.sections)
        return bool(self.document_key_column)

    @property
    def input_columns(self):
        return tuple(c for c in self.columns if c.is_input)

    def column(self, key):
        for candidate in self.columns:
            if candidate.key == key:
                return candidate
        return None

    def reference(self, key):
        for candidate in self.references:
            if candidate.key == key:
                return candidate
        return None

    def section(self, key):
        for candidate in self.sections:
            if candidate.key == key:
                return candidate
        return None

    def section_columns(self, section_key):
        section = self.section(section_key)
        return section.columns if section else ()

    @property
    def all_references(self):
        """Every reference this spec uses, spec-level plus every section's."""
        seen = {}
        for reference in self.references:
            seen[reference.key] = reference
        for section in self.sections:
            for reference in section.references:
                seen.setdefault(reference.key, reference)
        return tuple(seen.values())

    # ── Template hooks ───────────────────────────────────────────────────────

    def prepopulate(self, ctx):
        """
        Rows to write into the template as starting data.

        Return a list of `{column_key: value}` dicts. QC uses this to ship every
        uninspected GRN line so the user only fills in results; most specs
        return nothing.

        For a sectioned spec, return `{section_key: [{column_key: value}, ...]}`
        instead — one list per sheet that needs starting data. A section with
        nothing to prepopulate can be omitted from the dict entirely.
        """
        return []

    def sample_row(self, ctx):
        """An illustrative row shown in the template. Never imported."""
        return {}

    # ── Validation hooks ─────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        """
        Check one already-coerced row and return the normalised dict to persist.

        Append to `errors` (a RowErrors) for anything wrong; returning normally
        with a non-empty `errors` marks the row invalid. Must not write to the
        database.
        """
        return row

    def cross_validate(self, ctx, rows):
        """
        Whole-file checks, after every row has been validated individually.

        `rows` is a list of `(row_number, normalized, errors)` tuples; mutate the
        error lists in place. The base implementation enforces
        `unique_within_file` and `document_header_columns`; override and call
        `super()` to add spec-specific cross-row rules.
        """
        self._check_unique_within_file(rows)
        if self.document_key_column and self.document_header_columns:
            self._check_document_headers(rows)

    def _check_unique_within_file(self, rows):
        for keys in self.unique_within_file:
            seen = {}
            for row_number, normalized, errors in rows:
                signature = tuple(
                    str(normalized.get(k) or '').strip().lower() for k in keys
                )
                if not any(signature):
                    continue
                if signature in seen:
                    label = ', '.join(
                        self.column(k).header if self.column(k) else k for k in keys
                    )
                    errors.add(
                        f'Duplicate {label} — same value as row {seen[signature]} '
                        f'in this file.',
                        keys[0],
                    )
                else:
                    seen[signature] = row_number

    def _check_document_headers(self, rows):
        """Fail a document whose rows disagree on a header value."""
        groups = {}
        for row_number, normalized, errors in rows:
            key = str(normalized.get(self.document_key_column) or '').strip()
            if key:
                groups.setdefault(key, []).append((row_number, normalized, errors))

        for key, group in groups.items():
            first_number, first, _first_errors = group[0]
            for column_key in self.document_header_columns:
                expected = _comparable(first.get(column_key))
                column = self.column(column_key)
                header = column.header if column else column_key
                for row_number, normalized, errors in group[1:]:
                    if _comparable(normalized.get(column_key)) != expected:
                        errors.add(
                            f'{header} differs from row {first_number}, the first '
                            f'row of "{key}". Every row of one '
                            f'{self.document_noun} must carry the same {header}.',
                            column_key,
                        )

    # ── Sectioned (multi-sheet) hooks ────────────────────────────────────────

    def validate_section_row(self, ctx, section_key, row, errors):
        """
        Check one already-coerced row of one section of a sectioned spec.

        Defaults to `validate_row`, so a spec whose sections share validation
        logic can ignore `section_key` entirely. Override when a section needs
        its own rules — most sectioned specs do, since each sheet has different
        columns.
        """
        return self.validate_row(ctx, row, errors)

    def cross_validate_sections(self, ctx, rows_by_section):
        """
        Whole-file checks for a sectioned spec, after every row of every
        section has been validated individually.

        `rows_by_section` is `{section_key: [(row_number, normalized, errors), ...]}`.
        The base implementation enforces each section's own `unique_within_file`.
        Override and call `super()` to add rules that span sections — e.g. every
        Work Key referenced on the BOQ Items sheet must exist on the Works sheet.
        """
        for section in self.sections:
            self._check_unique_within_file_for_section(
                section, rows_by_section.get(section.key, []),
            )

    def _check_unique_within_file_for_section(self, section, rows):
        for keys in section.unique_within_file:
            seen = {}
            for row_number, normalized, errors in rows:
                signature = tuple(
                    str(normalized.get(k) or '').strip().lower() for k in keys
                )
                if not any(signature):
                    continue
                if signature in seen:
                    label = ', '.join(
                        section.column(k).header if section.column(k) else k
                        for k in keys
                    )
                    errors.add(
                        f'Duplicate {label} — same value as row {seen[signature]} '
                        f'in the "{section.title}" sheet.',
                        keys[0],
                    )
                else:
                    seen[signature] = row_number

    # ── Commit hooks ─────────────────────────────────────────────────────────

    def commit_row(self, ctx, normalized):
        """
        Create one record from one validated row.

        Return `(object, label)`. Raise to fail just this row — the engine
        records the message against the row and carries on with the rest.
        Flat specs must implement this.
        """
        raise NotImplementedError(
            f'{type(self).__name__} must implement commit_row().'
        )

    def commit_document(self, ctx, document_key, normalized_rows):
        """
        Create one document (header + lines) from a group of validated rows.

        Return `(object, label)`. Runs inside its own transaction, so raising
        rolls back the whole document and nothing half-built is ever saved.
        Document-shaped specs must implement this.
        """
        raise NotImplementedError(
            f'{type(self).__name__} must implement commit_document().'
        )

    def commit_document_sections(self, ctx, document_key, rows_by_section):
        """
        Create one document from a sectioned spec's rows across every section.

        `rows_by_section` is `{section_key: [normalized_row, ...]}`, each list
        in the order its rows appeared on that section's sheet. Return
        `(object, label)`. Runs inside its own transaction, so raising rolls
        back everything the whole document touched — the master template's
        "a Work and everything under it commits as one unit" guarantee.
        Sectioned specs must implement this.
        """
        raise NotImplementedError(
            f'{type(self).__name__} must implement commit_document_sections().'
        )

    # ── Bulk submit hook ─────────────────────────────────────────────────────

    def submit_one(self, ctx, object_id):
        """
        Submit one existing draft document for approval.

        Return a label for the report. Raise to fail just this document. Only
        specs backing a submittable document need this.
        """
        raise NotImplementedError(
            f'{type(self).__name__} does not support bulk submit.'
        )

    def submittable_queryset(self, ctx):
        """Objects eligible for bulk submit — used to validate the id list."""
        raise NotImplementedError(
            f'{type(self).__name__} does not support bulk submit.'
        )
