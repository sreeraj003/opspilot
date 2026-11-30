"""Saved visualizations and their audit trail (Module 15).

* ``AIVisualization`` is one saved chart configuration (a conversation artifact):
  a reference to the execution (Module 12) and, when there is one, the answer
  (Module 13) it belongs to, the validated ``VisualizationConfig`` and its owner.
  It stores the configuration and the SHA-256 of the result the configuration
  was validated against, never the result rows: rows are read from the
  execution, re-authorized, whenever the chart is drawn. Module 14 (the
  conversational interface) is expected to reference these rows by id.
* ``AIVisualizationEvent`` is the append-only visualization audit log: ids,
  chart types, counts and error categories. No values, labels, SQL or rows.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, SmallInteger, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.base_model import UUIDPrimaryKeyMixin

VISUALIZATION_CHART_TYPES = ("bar", "line", "area", "pie", "donut", "scatter", "composed", "table", "kpi")
VISUALIZATION_EVENT_TYPES = (
    "visualizations_generated",
    "visualization_saved",
    "visualization_updated",
    "visualization_deleted",
    "visualization_withheld",
    "visualization_rejected",
    "drilldown_created",
    "drilldown_rejected",
)
VISUALIZATION_ERROR_CATEGORIES = (
    "execution_not_found",
    "execution_not_succeeded",
    "result_unavailable",
    "result_withheld",
    "integrity_failed",
    "invalid_config",
    "answer_not_found",
    "saved_limit",
    "context_unavailable",
    "invalid_selection",
    "not_supported",
    "not_permitted",
    "internal_error",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class AIVisualization(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "ai_visualizations"
    __table_args__ = (
        CheckConstraint(_in("chart_type", VISUALIZATION_CHART_TYPES), name="chart_type_valid"),
        CheckConstraint("jsonb_typeof(config) = 'object'", name="config_is_object"),
        CheckConstraint("char_length(result_hash) = 64", name="result_hash_length"),
        CheckConstraint("query_hash IS NULL OR char_length(query_hash) = 64", name="query_hash_length"),
        CheckConstraint("row_count >= 0", name="row_count_non_negative"),
        CheckConstraint("config_version >= 1", name="config_version_positive"),
        CheckConstraint("char_length(title) >= 1", name="title_not_empty"),
        Index("ix_ai_visualizations_execution_user", "execution_id", "user_id"),
        Index("ix_ai_visualizations_user_created", "user_id", "created_at"),
        {"comment": "Saved chart configurations (conversation artifacts). References executions; no result rows."},
    )

    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sql_execution_records.id", ondelete="CASCADE"))
    answer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ai_answer_records.id", ondelete="SET NULL"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    chart_type: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    # ``VisualizationConfig.model_dump(mode="json")``: validated against the result; column references only.
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    config_version: Mapped[int] = mapped_column(SmallInteger, default=1)
    # SHA-256 of the columns and rows the configuration was validated against (not the rows themselves).
    result_hash: Mapped[str] = mapped_column(String(64))
    query_hash: Mapped[str | None] = mapped_column(String(64))
    row_count: Mapped[int] = mapped_column(Integer)
    truncated: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    def __repr__(self) -> str:
        return f"AIVisualization(id={self.id!s}, chart_type={self.chart_type!r})"


class AIVisualizationEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "ai_visualization_events"
    __table_args__ = (
        CheckConstraint(_in("event_type", VISUALIZATION_EVENT_TYPES), name="event_type_valid"),
        CheckConstraint(f"error_category IS NULL OR {_in('error_category', VISUALIZATION_ERROR_CATEGORIES)}",
                        name="error_category_valid"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
        Index("ix_ai_visualization_events_execution", "execution_id"),
        Index("ix_ai_visualization_events_user_created", "user_id", "created_at"),
        Index("ix_ai_visualization_events_created_at", "created_at"),
        {"comment": "Append-only visualization audit log: ids, chart types and outcomes. No values, rows or SQL."},
    )

    event_type: Mapped[str] = mapped_column(String(32))
    visualization_id: Mapped[uuid.UUID | None]
    execution_id: Mapped[uuid.UUID | None]
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    error_category: Mapped[str | None] = mapped_column(String(40))
    request_id: Mapped[str | None] = mapped_column(String(128))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    def __repr__(self) -> str:
        return f"AIVisualizationEvent(event_type={self.event_type!r})"
