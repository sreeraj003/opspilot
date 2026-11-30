"""The actual result a visualization is built from and checked against (Module 15).

``VisualizationContext`` wraps the Module 13 ``ResultTable`` (built only from a
result the server delivered to its requesting user, integrity-checked and with
column roles classified) together with the originating intent, the company's
formatting preferences and the delivery decision. Nothing in it comes from a
client.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.ai.answers.formatters.values import FormattingPreferences
from app.ai.answers.services.result_context import (
    NUMERIC_TYPES,
    ColumnRole,
    ResultColumn,
    ResultTable,
    label_text,
)
from app.ai.understanding.schemas.intent import BusinessIntent


@dataclass(slots=True)
class VisualizationContext:
    table: ResultTable
    prefs: FormattingPreferences
    intent: BusinessIntent | None = None
    answer_id: uuid.UUID | None = None
    data_as_of: datetime | None = None
    export_allowed: bool = False
    _distinct: dict[str, int] = field(default_factory=dict)

    @property
    def execution_id(self) -> uuid.UUID:
        return self.table.execution_id  # type: ignore[no-any-return]

    @property
    def row_count(self) -> int:
        return self.table.row_count

    @property
    def complete(self) -> bool:
        return self.table.complete

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.table.columns]

    def column(self, name: str) -> ResultColumn | None:
        return self.table.column(name)

    def measures(self) -> list[ResultColumn]:
        return [c for c in self.table.by_role(ColumnRole.MEASURE) if c.data_type in NUMERIC_TYPES]

    def numeric(self, name: str) -> bool:
        column = self.column(name)
        return column is not None and column.data_type in NUMERIC_TYPES

    def values(self, name: str) -> list[Any]:
        return [row.get(name) for row in self.table.rows]

    def numbers(self, name: str) -> list[Decimal | None]:
        return self.table.numbers(name)

    def present_numbers(self, name: str) -> list[Decimal]:
        return [v for v in self.numbers(name) if v is not None]

    def distinct_count(self, name: str) -> int:
        if name not in self._distinct:
            self._distinct[name] = len({label_text(v) for v in self.values(name)})
        return self._distinct[name]

    def unique_labels(self, name: str) -> bool:
        return self.distinct_count(name) == self.row_count

    def max_label_length(self, name: str) -> int:
        return max((len(label_text(v)) for v in self.values(name)), default=0)

    def truncation_notice(self) -> str | None:
        if self.table.truncated:
            received = self.table.rows_received
            more = f" of {received}" if received and received > self.row_count else ""
            return (f"Partial result: showing the {self.row_count}{more} rows that were delivered; the rest exceeded "
                    "this installation's result limits. Totals and shares may differ for the full data.")
        if self.table.limit_reached:
            return (f"The query's row limit ({self.table.query_row_limit}) was reached, so more matching rows may "
                    "exist. The chart shows only the returned rows.")
        return None
