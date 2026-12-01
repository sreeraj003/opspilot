"""CSV: the exact delivered values, one header row of column names (Module 16).

UTF-8, comma separated, CRLF line ends (RFC 4180). Values are written exactly
as Module 12 delivered them (decimals as exact text, ISO dates, UTC
date-times); a missing value is an empty field. Text that a spreadsheet would
run as a formula is prefixed with ``'`` (the Module 12 rule). Only the
columns of the approved, permitted result are written.
"""

import csv
import io

from app.exports.document import ExportContent
from app.exports.formatting import csv_cell
from app.exports.generators.base import BoundedBuffer, Deadline, GeneratedFile, GenerationError

_BATCH = 500


def generate_csv(content: ExportContent, *, max_bytes: int, deadline: Deadline) -> GeneratedFile:
    table = content.table
    if table is None:
        raise GenerationError("EXPORT_FORMAT_NOT_SUPPORTED", "There is no result table to write as CSV.")
    names = [c.name for c in table.columns]
    out = BoundedBuffer(max_bytes)
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\r\n")
    if names:  # a result with no rows from the company API carries no column names: the file is empty
        writer.writerow([csv_cell(n) for n in names])
    for index, row in enumerate(table.rows):
        writer.writerow([csv_cell(row.get(name)) for name in names])
        if index % _BATCH == 0:
            deadline.check()
            out.write(text.getvalue().encode("utf-8"))
            text.seek(0)
            text.truncate()
    out.write(text.getvalue().encode("utf-8"))
    return GeneratedFile(out.getvalue(), "text/csv; charset=utf-8", "csv")
