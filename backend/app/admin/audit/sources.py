"""The audit trail's sources: one per append-only event table of Modules 03 to 17 (and 14).

Each area keeps writing its own event table (nothing is copied or duplicated).
An ``AuditSource`` maps one table onto the common audit record shape (actor,
action, resource, time, outcome) as SQL expressions, so the explorer can search
all of them together with one ``UNION ALL`` whose filters are applied inside
every branch (each branch uses its table's ``created_at`` index).
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Text, Uuid, case, cast, func, literal, null
from sqlalchemy.sql.elements import ColumnElement

from app.core.authorization import Permission
from app.models.admin_audit import AdminAuditEvent, AdminAuditEventType
from app.models.ai_answer import ANSWER_EVENT_TYPES, AIAnswerEvent
from app.models.ai_visualization import VISUALIZATION_EVENT_TYPES, AIVisualizationEvent
from app.models.auth_event import AuthEvent, AuthEventType
from app.models.business_term import UNDERSTANDING_STATUSES, QuestionUnderstandingEvent
from app.models.chat import CHAT_EVENT_TYPES, ChatEvent
from app.models.connector import ConnectorAuditEvent, ConnectorOperation
from app.models.export_job import EXPORT_EVENT_TYPES, ExportEvent
from app.models.rbac import RbacAuditEvent, RbacEventType
from app.models.schema_registry import SchemaChangeEvent, SchemaChangeType
from app.models.sql_execution import EXECUTION_EVENT_TYPES, SQLExecutionEvent
from app.models.sql_generation import GENERATION_STATUSES, SQLGenerationEvent
from app.models.sql_security import SECURITY_EVENT_TYPES, SQLSecurityEvent

OUTCOMES = ("success", "failure", "denied")


def _text(value: str | None) -> ColumnElement[Any]:
    return cast(null(), Text) if value is None else literal(value, Text)


def _uuid_null() -> ColumnElement[Any]:
    return cast(null(), Uuid)


def _id_text(column: Any) -> ColumnElement[Any]:
    return cast(column, Text)


@dataclass(frozen=True, slots=True)
class Projection:
    action: ColumnElement[Any]
    actor: ColumnElement[Any]
    subject: ColumnElement[Any]
    resource_type: ColumnElement[Any]
    resource_id: ColumnElement[Any]
    outcome: ColumnElement[Any]
    request_id: ColumnElement[Any]


@dataclass(frozen=True, slots=True)
class AuditSource:
    name: str
    label: str
    category: str
    model: Any
    actions: tuple[str, ...]
    project: Callable[[], Projection]
    # Holders of audit.read see the record; its metadata also needs this permission when set.
    detail_permission: Permission | None = None
    # Columns left out of the detail view (internal plumbing, never secrets: there are none).
    hidden_columns: frozenset[str] = field(default_factory=frozenset)


def _auth() -> Projection:
    m = AuthEvent
    failures = (AuthEventType.LOGIN_FAILED,)
    denials = (AuthEventType.REFRESH_TOKEN_REUSE,)
    return Projection(
        action=m.event_type, actor=func.coalesce(m.actor_user_id, m.user_id), subject=m.user_id,
        resource_type=_text("user"), resource_id=_id_text(m.user_id),
        outcome=case(
            (m.event_type.in_(failures), "failure"),
            (m.event_type.in_(denials), "denied"),
            ((m.event_type == AuthEventType.AI_PROVIDER_TESTED) & (m.details["status"].astext == "failed"), "failure"),
            else_="success",
        ),
        request_id=_text(None),
    )


def _rbac() -> Projection:
    m = RbacAuditEvent
    return Projection(
        action=m.event_type, actor=m.actor_user_id, subject=m.target_user_id,
        resource_type=case((m.role_id.is_not(None), "role"), (m.permission_id.is_not(None), "permission"), else_="user"),
        resource_id=_id_text(func.coalesce(m.role_id, m.permission_id, m.target_user_id)),
        outcome=_text("success"), request_id=_text(None),
    )


def _schema() -> Projection:
    m = SchemaChangeEvent
    return Projection(
        action=m.event_type, actor=m.actor_user_id, subject=_uuid_null(),
        resource_type=cast(m.entity_type, Text), resource_id=_id_text(func.coalesce(m.entity_id, m.schema_source_id)),
        outcome=_text("success"), request_id=_text(None),
    )


def _connector() -> Projection:
    m = ConnectorAuditEvent
    return Projection(
        action=cast(m.operation_type, Text), actor=m.requesting_user_id, subject=_uuid_null(),
        resource_type=_text("connector"), resource_id=_id_text(m.connector_id),
        outcome=case((m.status == "failure", "failure"), (m.status == "rejected", "denied"), else_="success"),
        request_id=cast(m.execution_reference, Text),
    )


def _understanding() -> Projection:
    m = QuestionUnderstandingEvent
    return Projection(
        action=literal("question_", Text) + m.status, actor=m.user_id, subject=_uuid_null(),
        resource_type=_text("business_intent"), resource_id=_id_text(m.intent_id),
        outcome=case((m.status.in_(("access_denied", "rejected")), "denied"), (m.status == "failed", "failure"),
                     else_="success"),
        request_id=cast(m.request_id, Text),
    )


def _generation() -> Projection:
    m = SQLGenerationEvent
    return Projection(
        action=literal("sql_", Text) + m.status, actor=m.user_id, subject=_uuid_null(),
        resource_type=_text("sql_generation"), resource_id=_id_text(m.generation_id),
        outcome=case((m.failure_category == "permission_denied", "denied"), (m.status == "generation_failed", "failure"),
                     else_="success"),
        request_id=cast(m.request_id, Text),
    )


def _security() -> Projection:
    m = SQLSecurityEvent
    return Projection(
        action=m.event_type, actor=func.coalesce(m.actor_user_id, m.user_id), subject=m.user_id,
        resource_type=case((m.approval_id.is_not(None), "approval"), else_="sql_validation"),
        resource_id=_id_text(func.coalesce(m.approval_id, m.validation_id)),
        outcome=case(
            ((m.event_type == "execution_rejected") | (m.status == "rejected"), "denied"),
            (m.status == "validation_failed", "failure"),
            else_="success",
        ),
        request_id=cast(m.request_id, Text),
    )


def _execution() -> Projection:
    m = SQLExecutionEvent
    return Projection(
        action=m.event_type, actor=func.coalesce(m.actor_user_id, m.user_id), subject=m.user_id,
        resource_type=_text("execution"), resource_id=_id_text(m.execution_id),
        outcome=case(
            (m.event_type.in_(("execution_rejected", "result_withheld", "columns_withheld")), "denied"),
            (m.event_type.in_(("execution_failed", "execution_timed_out", "execution_outcome_unknown")), "failure"),
            else_="success",
        ),
        request_id=cast(m.request_id, Text),
    )


def _answer() -> Projection:
    m = AIAnswerEvent
    return Projection(
        action=m.event_type, actor=m.user_id, subject=_uuid_null(),
        resource_type=_text("answer"), resource_id=_id_text(func.coalesce(m.answer_id, m.execution_id)),
        outcome=case((m.event_type == "answer_withheld", "denied"),
                     ((m.event_type == "answer_rejected") | m.error_category.is_not(None), "failure"),
                     else_="success"),
        request_id=cast(m.request_id, Text),
    )


def _visualization() -> Projection:
    m = AIVisualizationEvent
    return Projection(
        action=m.event_type, actor=m.user_id, subject=_uuid_null(),
        resource_type=_text("visualization"), resource_id=_id_text(func.coalesce(m.visualization_id, m.execution_id)),
        outcome=case(
            (m.event_type.in_(("visualization_withheld",)) | (m.error_category == "not_permitted"), "denied"),
            (m.event_type.in_(("visualization_rejected", "drilldown_rejected")) | m.error_category.is_not(None),
             "failure"),
            else_="success",
        ),
        request_id=cast(m.request_id, Text),
    )


def _export() -> Projection:
    m = ExportEvent
    return Projection(
        action=m.event_type, actor=m.user_id, subject=_uuid_null(),
        resource_type=_text("export"), resource_id=_id_text(m.export_id),
        outcome=case((m.event_type.in_(("export_denied", "download_denied")), "denied"),
                     (m.event_type == "export_failed", "failure"), else_="success"),
        request_id=cast(m.request_id, Text),
    )


def _chat() -> Projection:
    m = ChatEvent
    return Projection(
        action=m.event_type, actor=m.user_id, subject=_uuid_null(),
        resource_type=case((m.message_id.is_not(None), "chat_message"), else_="chat_session"),
        resource_id=_id_text(func.coalesce(m.message_id, m.session_id)),
        outcome=case(
            ((m.event_type == "access_denied") | m.failure_category.in_(("permission_denied", "access_denied")),
             "denied"),
            ((m.event_type == "message_failed") | m.failure_category.is_not(None), "failure"),
            else_="success",
        ),
        request_id=cast(m.correlation_id, Text),
    )


def _admin() -> Projection:
    m = AdminAuditEvent
    return Projection(
        action=m.event_type, actor=m.actor_user_id, subject=_uuid_null(),
        resource_type=cast(m.resource_type, Text), resource_id=cast(m.resource_id, Text),
        outcome=cast(m.outcome, Text), request_id=cast(m.request_id, Text),
    )


def _constants(cls: type) -> tuple[str, ...]:
    return tuple(v for k, v in vars(cls).items() if k.isupper() and isinstance(v, str))


SOURCES: tuple[AuditSource, ...] = (
    AuditSource("authentication", "Authentication and accounts", "authentication", AuthEvent, _constants(AuthEventType),
                _auth, hidden_columns=frozenset({"ip_address"})),
    AuditSource("access", "Roles and permissions", "access", RbacAuditEvent, _constants(RbacEventType), _rbac),
    AuditSource("schema", "Schema registry", "schema", SchemaChangeEvent, _constants(SchemaChangeType), _schema),
    AuditSource("connector", "Connectors", "connector", ConnectorAuditEvent, _constants(ConnectorOperation), _connector),
    AuditSource("question_understanding", "Question understanding", "ai", QuestionUnderstandingEvent,
                tuple(f"question_{s}" for s in UNDERSTANDING_STATUSES), _understanding),
    AuditSource("sql_generation", "SQL generation", "ai", SQLGenerationEvent,
                tuple(f"sql_{s}" for s in GENERATION_STATUSES), _generation),
    AuditSource("sql_security", "SQL validation and approval", "sql", SQLSecurityEvent, SECURITY_EVENT_TYPES,
                _security, detail_permission=Permission.AI_SQL_SECURITY_AUDIT),
    AuditSource("query_execution", "Query execution and results", "sql", SQLExecutionEvent, EXECUTION_EVENT_TYPES,
                _execution),
    AuditSource("answers", "Business answers", "ai", AIAnswerEvent, ANSWER_EVENT_TYPES, _answer),
    AuditSource("visualizations", "Charts", "ai", AIVisualizationEvent, VISUALIZATION_EVENT_TYPES, _visualization),
    AuditSource("exports", "Exports and downloads", "export", ExportEvent, EXPORT_EVENT_TYPES, _export),
    AuditSource("conversations", "Conversations", "ai", ChatEvent, CHAT_EVENT_TYPES, _chat),
    AuditSource("administration", "Administration and security", "administration", AdminAuditEvent,
                _constants(AdminAuditEventType), _admin),
)
SOURCE_BY_NAME: dict[str, AuditSource] = {s.name: s for s in SOURCES}
# Every table the audit trail reads, protected by the append-only triggers of migration 0014.
AUDIT_TABLES: tuple[str, ...] = tuple(s.model.__tablename__ for s in SOURCES)
