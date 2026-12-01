"""Builders for Module 16 unit tests: export content from real result structures, no database."""

import io
import uuid
from datetime import UTC, datetime
from typing import Any

from openpyxl import load_workbook

from app.ai.answers.formatters.values import FormattingPreferences
from app.ai.answers.services.result_context import build_table, classify_columns
from app.ai.understanding.schemas.intent import BusinessIntent
from app.ai.visualizations.schemas.config import VisualizationConfig
from app.exports.document import ExportContent, TableContent
from app.exports.generators.base import Deadline
from tests.answers.helpers import intent, result  # noqa: F401  (re-exported builders)

PREFS = FormattingPreferences(locale="en-US", currency="USD", timezone="UTC")
NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)

MIXED_COLUMNS = [("order_id", "integer"), ("region", "string"), ("revenue", "decimal"), ("placed_on", "date"),
                 ("placed_at", "datetime"), ("is_paid", "boolean"), ("note", "string")]
MIXED_ROWS: list[dict[str, Any]] = [
    {"order_id": 1, "region": "Kerala", "revenue": "125000.50", "placed_on": "2026-11-03",
     "placed_at": "2026-11-03T18:45:00Z", "is_paid": True, "note": "=HYPERLINK(\"http://evil\")"},
    {"order_id": 2, "region": "Goa", "revenue": None, "placed_on": None, "placed_at": None, "is_paid": False,
     "note": None},
    {"order_id": 3, "region": "Delhi <b>", "revenue": "12345678901234567.25", "placed_on": "2026-11-05",
     "placed_at": "2026-11-05T01:15:00Z", "is_paid": None, "note": "A long note " * 40},
]


def content(columns: list[tuple[str, str]] | None = None, rows: list[dict[str, Any]] | None = None, *,
            fmt: str = "xlsx", source: str = "query_result", prefs: FormattingPreferences = PREFS,
            business_intent: BusinessIntent | None = None, charts: list[VisualizationConfig] | None = None,
            **result_kwargs: Any) -> ExportContent:
    res = result(columns or MIXED_COLUMNS, MIXED_ROWS if rows is None else rows, **result_kwargs)
    table = build_table(res)
    classify_columns(table, business_intent)
    return ExportContent(
        source_type=source, export_format=fmt, execution_id=uuid.uuid4(), title="Query result", prefs=prefs,
        generated_at=NOW, generated_by="Asha Analyst", executed_at=NOW, question="Which orders were placed?",
        table=TableContent(columns=table.columns, rows=table.rows, rows_received=table.rows_received,
                           truncated=table.truncated, limit_reached=table.limit_reached,
                           query_row_limit=table.query_row_limit),
        charts=charts or [],
    )


def deadline(seconds: float = 30) -> Deadline:
    return Deadline(seconds)


def workbook_rows(body: bytes, sheet: str = "Result") -> list[list[Any]]:
    workbook = load_workbook(io.BytesIO(body))
    return [[cell.value for cell in row] for row in workbook[sheet].iter_rows()]


def workbook_cells(body: bytes, sheet: str = "Result") -> list[list[Any]]:
    workbook = load_workbook(io.BytesIO(body))
    return [list(row) for row in workbook[sheet].iter_rows()]


def pdf_text(body: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(body))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def pdf_pages(body: bytes) -> int:
    from pypdf import PdfReader

    return len(PdfReader(io.BytesIO(body)).pages)
