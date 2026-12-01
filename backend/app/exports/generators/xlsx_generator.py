"""XLSX: a readable workbook of the result, with its context (Module 16).

Two sheets:

* **Result**: a bold, frozen header of column names with filters, then one row
  per delivered row. Cells keep their type: numbers with a number format from
  the company conventions (currency code, percentage points, fixed fraction
  digits), dates and date-times (in the company timezone) with the locale's day
  order, booleans, and text. Text is always stored as text, so it can never run
  as a formula. A number with more than 15 significant digits is stored as exact
  text, because a spreadsheet number would lose digits. Missing values are empty
  cells (never 0).
* **About**: the question, when and by whom the export was generated, the
  execution, row counts, partial-result notices and the formatting conventions.

Written with openpyxl's streaming (write-only) mode.
"""

from contextlib import suppress
from typing import Any

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.exports.document import ExportContent
from app.exports.formatting import (
    ColumnPresentation,
    excel_digits_exceeded,
    generated_at_text,
    presentations,
    sheet_cell,
)
from app.exports.generators.base import BoundedBuffer, Deadline, GeneratedFile, GenerationError

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXCEL_MAX_CELL_CHARS = 32_767
_BATCH = 500
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
_LABEL_FONT = Font(bold=True)
_WRAP = Alignment(wrap_text=True, vertical="top")


def _text(value: str) -> str:
    if len(value) > EXCEL_MAX_CELL_CHARS:
        raise GenerationError("EXPORT_VALUE_TOO_LONG",
                              "A value is longer than a spreadsheet cell can hold. Export this result as CSV instead.")
    # Control characters cannot be stored in XLSX; they are shown as U+FFFD (noted on the About sheet).
    return ILLEGAL_CHARACTERS_RE.sub("�", value)


def _width(column: ColumnPresentation, rows: list[dict[str, Any]]) -> float:
    longest = len(column.name) + (14 if column.data_type == "datetime" else 2)
    for row in rows[:200]:
        value = row.get(column.name)
        if value is not None:
            longest = max(longest, min(len(str(value)), 60))
    return float(min(max(longest + 2, 10), 62))


def generate_xlsx(content: ExportContent, *, max_bytes: int, deadline: Deadline) -> GeneratedFile:
    workbook = Workbook(write_only=True)
    try:
        return _generate(workbook, content, max_bytes=max_bytes, deadline=deadline)
    except BaseException:
        for sheet in workbook.worksheets:  # release the streaming writers' temporary files
            with suppress(Exception):
                sheet.close()  # type: ignore[union-attr]
        raise


def _generate(workbook: Workbook, content: ExportContent, *, max_bytes: int, deadline: Deadline) -> GeneratedFile:
    table = content.table
    if table is None:
        raise GenerationError("EXPORT_FORMAT_NOT_SUPPORTED", "There is no result table to write as a spreadsheet.")
    prefs = content.prefs
    columns = presentations(table.columns, table.rows, prefs)
    sheet = workbook.create_sheet("Result")
    for index, column in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = _width(column, table.rows)
    sheet.freeze_panes = "A2"
    if columns:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{max(table.row_count + 1, 1)}"

    header = []
    for column in columns:
        label = column.name + (f" ({prefs.timezone})" if column.data_type == "datetime" else "")
        cell = WriteOnlyCell(sheet, value=_text(label))
        cell.data_type = "s"
        cell.font, cell.fill = _HEADER_FONT, _HEADER_FILL
        header.append(cell)
    sheet.append(header)

    replaced = False
    for index, row in enumerate(table.rows):
        if index % _BATCH == 0:
            deadline.check()
        cells = []
        for column in columns:
            spec = sheet_cell(row.get(column.name), column, prefs)
            if spec.text:
                text = _text(str(spec.value))
                replaced = replaced or text != spec.value
                cell = WriteOnlyCell(sheet, value=text)
                cell.data_type = "s"  # never a formula
            else:
                cell = WriteOnlyCell(sheet, value=spec.value)
                if spec.number_format:
                    cell.number_format = spec.number_format
            cells.append(cell)
        sheet.append(cells)

    about = workbook.create_sheet("About")
    about.column_dimensions["A"].width = 26
    about.column_dimensions["B"].width = 100
    for label, value in _about_rows(content, columns, replaced):
        name = WriteOnlyCell(about, value=label)
        name.font = _LABEL_FONT
        name.data_type = "s"
        text = WriteOnlyCell(about, value=_text(value))
        text.data_type = "s"
        text.alignment = _WRAP
        about.append([name, text])

    deadline.check()
    out = BoundedBuffer(max_bytes)
    workbook.save(out)
    return GeneratedFile(out.getvalue(), XLSX_CONTENT_TYPE, "xlsx")


def _about_rows(content: ExportContent, columns: list[ColumnPresentation], replaced: bool) -> list[tuple[str, str]]:
    table = content.table
    assert table is not None
    prefs = content.prefs
    rows: list[tuple[str, str]] = [
        ("Report", content.title),
        ("Question", content.question or "Not recorded"),
        ("Generated", generated_at_text(content.generated_at, prefs)),
        ("Generated by", content.generated_by),
        ("Execution", str(content.execution_id)),
    ]
    if content.executed_at is not None:
        rows.append(("Query run", generated_at_text(content.executed_at, prefs)))
    rows.append(("Rows", f"{table.row_count} rows, {len(columns)} columns"))
    notice = table.partial_notice()
    rows.append(("Completeness", notice or "Complete: every row the query returned is included."))
    if table.withheld_columns_count:
        rows.append(("Removed columns", f"{table.withheld_columns_count} column(s) the approved query did not select "
                                        "were removed and are not exported."))
    rows.append(("Conventions", f"Locale {prefs.locale}, currency {prefs.currency or 'not configured'}, "
                                f"timezone {prefs.timezone}. Date-times are shown in the company timezone."))
    rows.append(("Empty cells", "An empty cell means the value was missing in the result. It is not zero."))
    if excel_digits_exceeded(table.rows, columns):
        rows.append(("Exact numbers", "Numbers with more than 15 significant digits are stored as text so that no "
                                      "digit is lost."))
    if replaced:
        rows.append(("Control characters", "Characters that a spreadsheet cannot store are shown as �."))
    rows.append(("Access", "Exported with your data permissions at the time of export. Columns and rows you may not "
                           "see are never included."))
    return rows
