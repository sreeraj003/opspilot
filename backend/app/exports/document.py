"""What one export contains, after loading and authorization (Module 16).

``ExportContent`` is built only by ``ExportSourceLoader`` from the server's own
records: the re-authorized Module 12 result (rows reduced to the approved,
permitted columns), a stored Module 13 answer and validated Module 15 chart
configurations. Generators turn it into a file; they never fetch anything.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.ai.answers.formatters.values import FormattingPreferences
from app.ai.answers.schemas.answer import BusinessAnswer
from app.ai.answers.services.result_context import ResultColumn
from app.ai.visualizations.schemas.config import VisualizationConfig


@dataclass(slots=True)
class TableContent:
    columns: list[ResultColumn]
    rows: list[dict[str, Any]]
    rows_received: int | None = None
    truncated: bool = False
    limit_reached: bool = False
    query_row_limit: int | None = None
    withheld_columns_count: int = 0

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def complete(self) -> bool:
        return not self.truncated and not self.limit_reached

    def partial_notice(self) -> str | None:
        parts: list[str] = []
        if self.truncated:
            received = self.rows_received if self.rows_received is not None else "more"
            parts.append(f"This result holds {self.row_count} of {received} rows the company API returned; the rest "
                         "exceeded the installation's result limits.")
        if self.limit_reached:
            parts.append(f"The query's row limit ({self.query_row_limit}) was reached, so more matching rows may exist.")
        return " ".join(parts) or None


@dataclass(slots=True)
class ExportContent:
    source_type: str
    export_format: str
    execution_id: uuid.UUID
    title: str
    prefs: FormattingPreferences
    generated_at: datetime
    generated_by: str
    executed_at: datetime | None = None
    question: str | None = None
    query_hash: str | None = None
    table: TableContent | None = None
    answer: BusinessAnswer | None = None
    charts: list[VisualizationConfig] = field(default_factory=list)
    # Delivered rows the charts are drawn from (kept even when a report leaves the result table out).
    chart_rows: list[dict[str, Any]] = field(default_factory=list)
    # Notices printed in the document (partial results, rows left out of a PDF table, and so on).
    notices: list[str] = field(default_factory=list)

    @property
    def row_count(self) -> int | None:
        if self.table is not None:
            return self.table.row_count
        return self.answer.row_count if self.answer is not None else None

    @property
    def column_count(self) -> int | None:
        return len(self.table.columns) if self.table is not None else None

    @property
    def truncated(self) -> bool:
        if self.table is not None:
            return not self.table.complete
        return bool(self.answer and self.answer.truncated)
