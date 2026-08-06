"""
Excel template generation.

This is where most of the "make it easy to fill in correctly" value lives. The
whole point is that a user picks from dropdowns instead of typing codes, so most
rows are valid before they ever upload.

Three techniques matter:

1. **Locked sheet, unlocked data grid.** Headers, titles and reference data
   cannot be edited, so a returning file always parses. Copied from the one good
   precedent in this codebase, `accounting/journal/util_funcs/journal_entry_line_utils.py`.

2. **Reference sheets + defined names** driving `DataValidation(type='list')`, so
   a code column is a dropdown of that company's real values. The dropdown lists
   `code — name` labels, never bare codes: nobody can pick a GL account from a
   column of numbers, and Excel's dropdown type-ahead can only match text it is
   displaying. Reference sheets stay locked but keep their AutoFilter enabled, so
   even an Excel without dropdown search can filter the list by name and copy the
   value back. `ColumnSpec.coerce` strips the label to the code on the way in, so
   nothing downstream of the parser knows this happens.

3. **Dependent dropdowns** — pick a category and the sub-category dropdown shows
   only that category's children. Implemented with a sorted two-column map sheet
   and `OFFSET`/`MATCH`/`COUNTIF` rather than one defined name per parent. That
   choice is deliberate: per-parent defined names would need the parent code
   mangled into a legal Excel name (`IC-001` → `SUB_IC_001`) and the formula would
   have to reproduce that mangling exactly, which silently breaks for any code
   containing a character the substitution does not cover. The map approach has
   no name-legality constraint at all.

Dropdowns are a convenience, never a guarantee — Excel validation can be pasted
straight past. Every rule is re-checked server-side.
"""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from ..spec import KIND_CHOICE, KIND_DATE, KIND_DECIMAL, KIND_INT
from ..utils.filenames import company_short_label

# ── Layout ───────────────────────────────────────────────────────────────────
TITLE_ROW = 1
SUBTITLE_ROW = 2
INSTRUCTION_ROW = 3
HEADER_ROW = 4
DATA_START_ROW = 5

#: How far down the grid gets per-cell borders and dropdowns. Kept modest on
#: purpose: styling N rows x M columns means N*M openpyxl cell objects, and a
#: 30-column template would spend seconds and a lot of memory on rows nobody
#: fills. Uploads are NOT limited to this — see `constants.MAX_ROWS`. Pasting
#: past this row still works because the *column* carries the unlocked default
#: (see `_prepare_data_area`); such rows simply have no borders or dropdown.
DATA_END_ROW = 1000

TEMPLATE_SHEET = 'Template'

#: Column A of every reference sheet — the label a dropdown offers. Named on the
#: sheet so it is obvious which of the three columns to copy.
REFERENCE_VALUE_HEADER = 'Value to paste'

#: Bounded range for reference/map lookups. Full-column refs work but make Excel
#: re-evaluate every dropdown far more than necessary.
REF_MAX_ROW = 20000

# ── Styling ──────────────────────────────────────────────────────────────────
FILL_REQUIRED = PatternFill('solid', start_color='C6E0B4', end_color='C6E0B4')
FILL_OPTIONAL = PatternFill('solid', start_color='D9D9D9', end_color='D9D9D9')
FILL_LOCKED = PatternFill('solid', start_color='BDD7EE', end_color='BDD7EE')
FILL_COMPUTED = PatternFill('solid', start_color='FFF2CC', end_color='FFF2CC')
FILL_TITLE = PatternFill('solid', start_color='F2F2F2', end_color='F2F2F2')

THIN = Side(style='thin', color='BFBFBF')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

BOLD = Font(bold=True)
TITLE_FONT = Font(bold=True, size=14)
MUTED = Font(size=9, color='7F7F7F')

NUMBER_FORMATS = {
    KIND_INT: '#,##0',
    KIND_DECIMAL: '#,##0.000',
    KIND_DATE: 'yyyy-mm-dd',
}

#: Excel refuses an inline list literal longer than this, so long choice sets get
#: promoted to a hidden reference sheet instead.
INLINE_LIST_LIMIT = 250


def _safe_sheet_title(raw, used):
    """Excel sheet titles: <=31 chars, no []:*?/\\, and unique in the workbook."""
    title = str(raw or 'Sheet')
    for bad in '[]:*?/\\':
        title = title.replace(bad, '-')
    title = title[:31].strip() or 'Sheet'
    candidate, suffix = title, 2
    while candidate in used:
        tail = f'~{suffix}'
        candidate = f'{title[:31 - len(tail)]}{tail}'
        suffix += 1
    used.add(candidate)
    return candidate


def _defined_name(spec_key, reference_key):
    """A legal, collision-resistant Excel defined name for a reference list."""
    token = ''.join(
        ch if ch.isalnum() else '_' for ch in f'{spec_key}_{reference_key}'
    ).upper()
    if token and token[0].isdigit():
        token = f'R_{token}'
    return f'REF_{token}'[:255]


def build_xlsx_template(spec, ctx):
    """Build the workbook and return its bytes."""
    workbook = Workbook()
    used_titles = set()

    if spec.is_sectioned:
        _build_sectioned_workbook(workbook, spec, ctx, used_titles)
    else:
        sheet = workbook.active
        sheet.title = _safe_sheet_title(TEMPLATE_SHEET, used_titles)

        columns = list(spec.columns)
        width = max(len(columns), 1)

        _write_header_block(sheet, spec, ctx, width)
        _write_column_headers(sheet, columns)
        _prepare_data_area(sheet, columns)

        reference_data = _write_reference_sheets(workbook, spec, ctx, used_titles)
        _apply_validations(workbook, sheet, spec, columns, reference_data, used_titles)

        _write_rows(sheet, columns, spec.prepopulate(ctx) or [], reference_data)
        _write_computed_formulas(sheet, columns)

        sheet.freeze_panes = f'A{DATA_START_ROW}'
        sheet.protection.sheet = True
        sheet.protection.autoFilter = False
        sheet.protection.sort = False
        sheet.protection.enable()

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


# ── Sectioned (multi-sheet) workbooks ───────────────────────────────────────

def _build_sectioned_workbook(workbook, spec, ctx, used_titles):
    """
    One worksheet per `SectionSpec`, sharing one set of reference sheets.

    Sections are written in declaration order, and a column may only draw its
    `cross_sheet_source` from a section written *before* it — the master
    template's Works -> BOQ Items -> Budget Items ordering exists for exactly
    this reason.
    """
    # The default blank sheet a fresh Workbook() ships with — every sheet here
    # is a named section instead.
    workbook.remove(workbook.active)

    reference_data = _write_reference_sheets(workbook, spec, ctx, used_titles)

    prepopulated = spec.prepopulate(ctx) or {}
    if not isinstance(prepopulated, dict):
        prepopulated = {}

    section_letters = {}       # section_key -> {column_key: letter}
    section_sheet_titles = {}  # section_key -> actual (deduped) sheet title
    section_count = len(spec.sections)

    for section_index, section in enumerate(spec.sections, start=1):
        sheet = workbook.create_sheet(
            title=_safe_sheet_title(section.title, used_titles),
        )
        section_sheet_titles[section.key] = sheet.title

        columns = list(section.columns)
        width = max(len(columns), 1)

        _write_section_header_block(
            sheet, spec, section, ctx, width, section_index, section_count,
        )
        _write_column_headers(sheet, columns)
        _prepare_data_area(sheet, columns)

        section_letters[section.key] = {
            column.key: get_column_letter(i) for i, column in enumerate(columns, start=1)
        }

        _apply_section_validations(
            workbook, sheet, spec, section, columns, reference_data,
            section_letters, section_sheet_titles, used_titles,
        )

        _write_rows(
            sheet, columns, prepopulated.get(section.key) or [], reference_data,
        )
        _write_computed_formulas(sheet, columns)

        sheet.freeze_panes = f'A{DATA_START_ROW}'
        sheet.protection.sheet = True
        sheet.protection.autoFilter = False
        sheet.protection.sort = False
        sheet.protection.enable()


def _write_section_header_block(sheet, spec, section, ctx, width, section_index, section_count):
    from django.utils.timezone import localtime, now

    last_col = get_column_letter(width)

    sheet.merge_cells(f'A{TITLE_ROW}:{last_col}{TITLE_ROW}')
    title = sheet[f'A{TITLE_ROW}']
    title.value = getattr(ctx.company, 'company_name', None) or company_short_label(ctx.company)
    title.font = TITLE_FONT
    title.alignment = Alignment(horizontal='center', vertical='center')
    title.fill = FILL_TITLE
    sheet.row_dimensions[TITLE_ROW].height = 24

    sheet.merge_cells(f'A{SUBTITLE_ROW}:{last_col}{SUBTITLE_ROW}')
    stamp = localtime(now()).strftime('%d-%m-%Y %H:%M')
    subtitle = sheet[f'A{SUBTITLE_ROW}']
    subtitle.value = (
        f'{spec.label} — {section.title} (sheet {section_index} of {section_count})'
        f'  ·  generated {stamp}  ·  do not add, remove or reorder columns or sheets'
    )
    subtitle.font = BOLD
    subtitle.alignment = Alignment(horizontal='center', vertical='center')

    lines = list(section.instructions) or list(spec.instructions) or [
        'Fill one row per record, starting on row 5.',
    ]
    if any(column.cross_sheet_source for column in section.columns):
        lines.append(
            'Columns with a dropdown sourced from another sheet only offer '
            'values already typed on that sheet — fill earlier sheets first.'
        )
    if section.references or any(column.reference for column in section.columns):
        lines.append(
            'Dropdowns show "code — name": start typing any part of either to '
            'filter the list, or open a "Ref - …" sheet and use its filter arrows.'
        )
    lines.append(
        'Colour key — green: required · grey: optional · '
        'blue: pre-filled, do not edit · yellow: auto-filled reference'
    )
    sheet.merge_cells(f'A{INSTRUCTION_ROW}:{last_col}{INSTRUCTION_ROW}')
    instructions = sheet[f'A{INSTRUCTION_ROW}']
    instructions.value = '   •   '.join(lines)
    instructions.font = MUTED
    instructions.alignment = Alignment(horizontal='left', vertical='center')
    sheet.row_dimensions[INSTRUCTION_ROW].height = 18


def _apply_section_validations(workbook, sheet, spec, section, columns, reference_data,
                                section_letters, section_sheet_titles, used_titles):
    """Like `_apply_validations`, plus `cross_sheet_source` dynamic dropdowns."""
    letters = section_letters[section.key]

    for column in columns:
        if column.locked or column.computed:
            continue

        letter = letters[column.key]
        target = f'{letter}{DATA_START_ROW}:{letter}{DATA_END_ROW}'
        validation = None

        if column.cross_sheet_source:
            source_key, source_column_key = column.cross_sheet_source
            source_letters = section_letters.get(source_key)
            source_title = section_sheet_titles.get(source_key)
            source_letter = (source_letters or {}).get(source_column_key)
            if source_letters and source_title and source_letter:
                quoted = f"'{source_title}'"
                column_range = (
                    f'{quoted}!${source_letter}${DATA_START_ROW}:'
                    f'${source_letter}${DATA_END_ROW}'
                )
                # Grows with the source column: OFFSET the anchor cell down by
                # zero and out by however many non-blank cells COUNTA finds —
                # bounded to DATA_END_ROW, the same row this sheet's own
                # per-cell styling stops at.
                validation = DataValidation(
                    type='list',
                    allow_blank=not column.required,
                    showErrorMessage=True,
                    formula1=(
                        f'=OFFSET({quoted}!${source_letter}${DATA_START_ROW},0,0,'
                        f'COUNTA({column_range}),1)'
                    ),
                )
                validation.errorTitle = 'Not on the source sheet'
                source_section = spec.section(source_key)
                source_label = source_section.title if source_section else source_title
                validation.error = (
                    f'Pick a {column.header} that was already entered on the '
                    f'"{source_label}" sheet.'
                )

        elif column.depends_on and column.reference:
            info = reference_data.get(column.reference)
            parent_letter = letters.get(column.depends_on)
            if info and parent_letter and info['reference'].parent_field:
                parent_column = section.column(column.depends_on)
                parent_info = reference_data.get(
                    parent_column.reference if parent_column else None
                )
                mapping = _write_dependency_map(
                    workbook, spec, info, parent_info, used_titles,
                )
                if mapping:
                    quoted = f"'{mapping['sheet']}'"
                    parent_cell = f'${parent_letter}{DATA_START_ROW}'
                    validation = DataValidation(
                        type='list',
                        allow_blank=True,
                        showErrorMessage=True,
                        formula1=(
                            f'=OFFSET({quoted}!$B$1,'
                            f'MATCH({parent_cell},{quoted}!$A$2:$A${REF_MAX_ROW},0),0,'
                            f'COUNTIF({quoted}!$A$2:$A${REF_MAX_ROW},{parent_cell}),1)'
                        ),
                    )
                    validation.errorTitle = 'Not in the selected parent'
                    validation.error = (
                        f'Choose a {column.header} that belongs to the '
                        f'{section.column(column.depends_on).header} on this row.'
                    )
                    validation.promptTitle = column.header
                    validation.prompt = (
                        column.help_text
                        or f'Pick the {section.column(column.depends_on).header} first.'
                    )

        elif column.reference:
            info = reference_data.get(column.reference)
            if info and info['count']:
                validation = DataValidation(
                    type='list',
                    allow_blank=not column.required,
                    showErrorMessage=True,
                    formula1=f'={info["name"]}',
                )
                validation.errorTitle = 'Not a known value'
                validation.error = (
                    f'Pick a {column.header} from the dropdown — it lists every '
                    f'valid code with its name. To search, open the '
                    f'"{info["sheet"]}" sheet, filter it, and copy the '
                    f'"{REFERENCE_VALUE_HEADER}" column.'
                )

        elif column.kind == KIND_CHOICE and column.choices:
            literal = ','.join(str(choice) for choice in column.choices)
            if len(literal) <= INLINE_LIST_LIMIT:
                validation = DataValidation(
                    type='list',
                    allow_blank=not column.required,
                    showErrorMessage=True,
                    formula1=f'"{literal}"',
                )
                validation.errorTitle = 'Not an allowed value'
                validation.error = f'Allowed values: {literal}'
            else:
                validation = _choice_sheet_validation(
                    workbook, spec, column, used_titles,
                    namespace=f'{spec.key}_{section.key}',
                )

        if validation is None and column.help_text:
            validation = DataValidation(type=None, allow_blank=True)

        if validation is None:
            continue

        if not validation.promptTitle:
            validation.promptTitle = column.header
        if not validation.prompt and column.help_text:
            validation.prompt = column.help_text
        validation.showInputMessage = bool(validation.prompt)

        sheet.add_data_validation(validation)
        validation.add(target)


# ── Header block ─────────────────────────────────────────────────────────────

def _write_header_block(sheet, spec, ctx, width):
    from django.utils.timezone import localtime, now

    last_col = get_column_letter(width)

    sheet.merge_cells(f'A{TITLE_ROW}:{last_col}{TITLE_ROW}')
    title = sheet[f'A{TITLE_ROW}']
    title.value = getattr(ctx.company, 'company_name', None) or company_short_label(ctx.company)
    title.font = TITLE_FONT
    title.alignment = Alignment(horizontal='center', vertical='center')
    title.fill = FILL_TITLE
    sheet.row_dimensions[TITLE_ROW].height = 24

    sheet.merge_cells(f'A{SUBTITLE_ROW}:{last_col}{SUBTITLE_ROW}')
    stamp = localtime(now()).strftime('%d-%m-%Y %H:%M')
    subtitle = sheet[f'A{SUBTITLE_ROW}']
    subtitle.value = (
        f'{spec.label} — Bulk Upload Template  ·  generated {stamp}  ·  '
        f'do not add, remove or reorder columns'
    )
    subtitle.font = BOLD
    subtitle.alignment = Alignment(horizontal='center', vertical='center')

    lines = list(spec.instructions) or [
        'Fill one row per record, starting on row 5.',
        'Columns with a dropdown must use a value from the list.',
    ]
    if spec.references:
        lines.append(
            'Dropdowns show "code — name": start typing any part of either to '
            'filter the list, or open a "Ref - …" sheet and use its filter arrows '
            'to search, then copy the "Value to paste" column'
        )
    lines.append(
        'Colour key — green: required · grey: optional · '
        'blue: pre-filled, do not edit · yellow: auto-filled reference'
    )
    sheet.merge_cells(f'A{INSTRUCTION_ROW}:{last_col}{INSTRUCTION_ROW}')
    instructions = sheet[f'A{INSTRUCTION_ROW}']
    instructions.value = '   •   '.join(lines)
    instructions.font = MUTED
    instructions.alignment = Alignment(horizontal='left', vertical='center', wrap_text=False)
    sheet.row_dimensions[INSTRUCTION_ROW].height = 18


def _write_column_headers(sheet, columns):
    for index, column in enumerate(columns, start=1):
        letter = get_column_letter(index)
        cell = sheet[f'{letter}{HEADER_ROW}']
        cell.value = f'{column.header} *' if column.required else column.header
        cell.font = BOLD
        cell.border = BORDER
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)

        if column.computed:
            cell.fill = FILL_COMPUTED
        elif column.locked:
            cell.fill = FILL_LOCKED
        elif column.required:
            cell.fill = FILL_REQUIRED
        else:
            cell.fill = FILL_OPTIONAL

        sheet.column_dimensions[letter].width = column.width
    sheet.row_dimensions[HEADER_ROW].height = 30


def _prepare_data_area(sheet, columns):
    """
    Unlock the input grid and apply number formats.

    Done at two levels deliberately. The **column** default carries the unlocked
    state and number format, which is what lets a user paste past
    `DATA_END_ROW` on a protected sheet — Excel applies a column's style to any
    cell in it that has no style of its own. The **per-cell** pass then adds
    borders so the fillable area is visually obvious, but only for the first
    `DATA_END_ROW` rows so generation stays fast.
    """
    for index, column in enumerate(columns, start=1):
        letter = get_column_letter(index)
        number_format = column.number_format or NUMBER_FORMATS.get(column.kind)
        editable = not (column.locked or column.computed)

        dimension = sheet.column_dimensions[letter]
        if editable:
            dimension.protection = Protection(locked=False)
        if number_format:
            dimension.number_format = number_format

        for row in range(DATA_START_ROW, DATA_END_ROW + 1):
            cell = sheet.cell(row=row, column=index)
            cell.border = BORDER
            if number_format:
                cell.number_format = number_format
            if editable:
                cell.protection = Protection(locked=False)


# ── Reference sheets ─────────────────────────────────────────────────────────

def _write_reference_sheets(workbook, spec, ctx, used_titles):
    """
    Write one locked, filterable sheet per reference list.

    Column A is the **label** (`code — name`) — the value the dropdown offers and
    the value the cell ends up holding. The reference's own declared columns
    follow from B, so a user who wants the bare code can still see it.

    The sheet is protected but its AutoFilter and sort are left enabled, which is
    what makes a long list searchable in *every* Excel version: filter `Name`
    contains "inventory", copy the label from column A. (Excel for Microsoft 365
    also filters the dropdown itself as you type, which is why the label carries
    the name at all.)

    Returns `{reference_key: {'sheet', 'name', 'rows', 'labels', 'count'}}` for
    the validation pass. Uses `spec.all_references`, which for an ordinary
    (non-sectioned) spec is just `spec.references` — sectioned specs additionally
    get every section's own references folded in, so one shared sheet backs a
    reference no matter which sheet(s) use it.
    """
    result = {}
    for reference in spec.all_references:
        try:
            rows = [dict(row) for row in (reference.loader(ctx) or [])]
        except Exception:
            # A broken lookup must not fail the whole download; the column simply
            # loses its dropdown and stays server-validated.
            rows = []

        title = _safe_sheet_title(reference.title, used_titles)
        sheet = workbook.create_sheet(title=title)

        headings = [REFERENCE_VALUE_HEADER] + [
            field_name.replace('_', ' ').title()
            for field_name in reference.columns
        ]
        for col_index, heading in enumerate(headings, start=1):
            cell = sheet.cell(row=1, column=col_index)
            cell.value = heading
            cell.font = BOLD
            cell.fill = FILL_OPTIONAL
            sheet.column_dimensions[get_column_letter(col_index)].width = (
                44 if col_index == 1 else (22 if col_index == 2 else 34)
            )

        for row_index, row in enumerate(rows, start=2):
            sheet.cell(row=row_index, column=1).value = reference.label_for(row)
            for offset, field_name in enumerate(reference.columns, start=2):
                value = row.get(field_name)
                sheet.cell(row=row_index, column=offset).value = (
                    '' if value is None else str(value)
                )

        last_column = get_column_letter(len(headings))
        sheet.auto_filter.ref = f'A1:{last_column}{max(len(rows) + 1, 2)}'
        sheet.freeze_panes = 'A2'
        sheet.protection.sheet = True
        # Locked against edits, but still searchable — see the docstring.
        sheet.protection.autoFilter = False
        sheet.protection.sort = False
        sheet.protection.enable()

        name = _defined_name(spec.key, reference.key)
        if rows:
            workbook.defined_names.add(
                DefinedName(
                    name,
                    attr_text=f"'{title}'!$A$2:$A${len(rows) + 1}",
                )
            )

        result[reference.key] = {
            'sheet': title,
            'name': name,
            'rows': rows,
            'labels': reference.label_map(rows),
            'count': len(rows),
            'reference': reference,
        }
    return result


def _write_dependency_map(workbook, spec, reference_info, parent_info, used_titles):
    """
    A sorted two-column (parent, child) sheet backing a dependent dropdown.

    Both columns hold **labels**, not codes: the formula matches column A against
    whatever the parent cell contains, and that cell was filled from the parent's
    own dropdown — which offers labels. `parent_info` is the parent column's
    reference data, and is what translates this reference's stored parent *code*
    into the label the user will actually be looking at.

    Sorting by parent is load-bearing: the OFFSET/MATCH/COUNTIF formula assumes
    every parent's children are contiguous.
    """
    reference = reference_info['reference']
    parent_field = reference.parent_field
    parent_labels = (parent_info or {}).get('labels') or {}

    pairs = []
    for row in reference_info['rows']:
        parent = row.get(parent_field)
        child = reference.label_for(row)
        if parent and child:
            parent = str(parent).strip()
            pairs.append((parent_labels.get(parent.lower(), parent), child))
    if not pairs:
        return None

    pairs.sort(key=lambda pair: (pair[0], pair[1]))

    title = _safe_sheet_title(f'Map {reference.key}', used_titles)
    sheet = workbook.create_sheet(title=title)
    sheet['A1'] = 'Parent'
    sheet['B1'] = 'Value'
    sheet['A1'].font = BOLD
    sheet['B1'].font = BOLD
    for index, (parent, child) in enumerate(pairs, start=2):
        sheet.cell(row=index, column=1).value = parent
        sheet.cell(row=index, column=2).value = child

    sheet.protection.sheet = True
    sheet.protection.enable()
    # Keep the plumbing out of the user's way — Excel still resolves formulas
    # against a hidden sheet.
    sheet.sheet_state = 'hidden'

    return {'sheet': title, 'count': len(pairs)}


# ── Data validation ──────────────────────────────────────────────────────────

def _apply_validations(workbook, sheet, spec, columns, reference_data, used_titles):
    letters = {column.key: get_column_letter(i) for i, column in enumerate(columns, start=1)}

    for column in columns:
        if column.locked or column.computed:
            continue

        letter = letters[column.key]
        target = f'{letter}{DATA_START_ROW}:{letter}{DATA_END_ROW}'
        validation = None

        if column.depends_on and column.reference:
            info = reference_data.get(column.reference)
            parent_letter = letters.get(column.depends_on)
            if info and parent_letter and info['reference'].parent_field:
                parent_column = spec.column(column.depends_on)
                parent_info = reference_data.get(
                    parent_column.reference if parent_column else None
                )
                mapping = _write_dependency_map(
                    workbook, spec, info, parent_info, used_titles,
                )
                if mapping:
                    quoted = f"'{mapping['sheet']}'"
                    parent_cell = f'${parent_letter}{DATA_START_ROW}'
                    validation = DataValidation(
                        type='list',
                        allow_blank=True,
                        showErrorMessage=True,
                        formula1=(
                            f'=OFFSET({quoted}!$B$1,'
                            f'MATCH({parent_cell},{quoted}!$A$2:$A${REF_MAX_ROW},0),0,'
                            f'COUNTIF({quoted}!$A$2:$A${REF_MAX_ROW},{parent_cell}),1)'
                        ),
                    )
                    validation.errorTitle = 'Not in the selected parent'
                    validation.error = (
                        f'Choose a {column.header} that belongs to the '
                        f'{spec.column(column.depends_on).header} on this row.'
                    )
                    validation.promptTitle = column.header
                    validation.prompt = (
                        column.help_text
                        or f'Pick the {spec.column(column.depends_on).header} first.'
                    )

        elif column.reference:
            info = reference_data.get(column.reference)
            if info and info['count']:
                validation = DataValidation(
                    type='list',
                    allow_blank=not column.required,
                    showErrorMessage=True,
                    formula1=f'={info["name"]}',
                )
                validation.errorTitle = 'Not a known value'
                validation.error = (
                    f'Pick a {column.header} from the dropdown — it lists every '
                    f'valid code with its name. To search, open the '
                    f'"{info["sheet"]}" sheet, filter it, and copy the '
                    f'"{REFERENCE_VALUE_HEADER}" column.'
                )

        elif column.kind == KIND_CHOICE and column.choices:
            literal = ','.join(str(choice) for choice in column.choices)
            if len(literal) <= INLINE_LIST_LIMIT:
                validation = DataValidation(
                    type='list',
                    allow_blank=not column.required,
                    showErrorMessage=True,
                    formula1=f'"{literal}"',
                )
                validation.errorTitle = 'Not an allowed value'
                validation.error = f'Allowed values: {literal}'
            else:
                validation = _choice_sheet_validation(
                    workbook, spec, column, used_titles,
                )

        if validation is None and column.help_text:
            # No list to enforce, but the guidance is still worth surfacing as
            # Excel's own input prompt.
            validation = DataValidation(type=None, allow_blank=True)

        if validation is None:
            continue

        if not validation.promptTitle:
            validation.promptTitle = column.header
        if not validation.prompt and column.help_text:
            validation.prompt = column.help_text
        validation.showInputMessage = bool(validation.prompt)

        sheet.add_data_validation(validation)
        validation.add(target)


def _choice_sheet_validation(workbook, spec, column, used_titles, namespace=None):
    """Long choice sets outgrow Excel's inline list literal; use a sheet."""
    title = _safe_sheet_title(f'Ref {column.header}', used_titles)
    sheet = workbook.create_sheet(title=title)
    sheet['A1'] = column.header
    sheet['A1'].font = BOLD
    for index, choice in enumerate(column.choices, start=2):
        sheet.cell(row=index, column=1).value = str(choice)
    sheet.column_dimensions['A'].width = 32
    sheet.protection.sheet = True
    sheet.protection.enable()
    sheet.sheet_state = 'hidden'

    # Namespaced by section for a sectioned spec — two sheets may each declare a
    # choice column with the same key but a different choice set (e.g. both
    # name a "type" column), and the defined name must not collide between them.
    name = _defined_name(namespace or spec.key, f'choice_{column.key}')
    workbook.defined_names.add(
        DefinedName(name, attr_text=f"'{title}'!$A$2:$A${len(column.choices) + 1}")
    )
    validation = DataValidation(
        type='list',
        allow_blank=not column.required,
        showErrorMessage=True,
        formula1=f'={name}',
    )
    validation.errorTitle = 'Not an allowed value'
    validation.error = f'Pick a {column.header} from the dropdown.'
    return validation


# ── Row data ─────────────────────────────────────────────────────────────────

def _as_label(column, value, reference_data):
    """A lookup column's code → the label its dropdown offers. Anything else, as-is."""
    if not column.reference or value in (None, ''):
        return value
    info = (reference_data or {}).get(column.reference)
    if not info:
        return value
    return info['labels'].get(str(value).strip().lower(), value)


def _write_rows(sheet, columns, rows, reference_data=None):
    """
    Write pre-populated rows (QC ships every uninspected GRN line this way).

    A pre-filled lookup value arrives as a bare code, but the column's dropdown
    now offers labels — writing the code straight in would leave every
    pre-filled cell looking like it violates its own validation.
    """
    for offset, row in enumerate(rows):
        excel_row = DATA_START_ROW + offset
        if excel_row > DATA_END_ROW:
            break
        for index, column in enumerate(columns, start=1):
            if column.computed:
                continue
            if column.key not in row:
                continue
            value = _as_label(column, row.get(column.key), reference_data)
            cell = sheet.cell(row=excel_row, column=index)
            cell.value = value
            if column.locked:
                cell.fill = FILL_LOCKED
                cell.protection = Protection(locked=True)


def _write_computed_formulas(sheet, columns):
    """
    Fill display-only helper columns (e.g. the name beside a picked code).

    These are never read back — the parser drops them by header.
    """
    for index, column in enumerate(columns, start=1):
        if not (column.computed and column.formula):
            continue
        for row in range(DATA_START_ROW, DATA_END_ROW + 1):
            cell = sheet.cell(row=row, column=index)
            cell.value = column.formula.format(row=row)
            cell.font = MUTED
