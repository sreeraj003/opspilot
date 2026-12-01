"""Pipeline stages, the permission each one needs, and the safe text shown for each failure.

Every message re-checks the system permissions of each step it runs, with the
user's *current* grants: a conversation never carries an earlier authorization
forward. Data permissions (tables, columns, rows, SQL visibility, export) are
checked by the modules themselves on every call.

The failure texts are written for the user. They never contain SQL, internal
reasons, policy details, restricted table or column names, or provider output.
Where a module already produced a safe, user-facing message (Module 11's
summary, Module 12's error message), that message is used instead.
"""

from enum import StrEnum

from app.core.authorization import Permission


class Stage(StrEnum):
    MESSAGE_RECEIVED = "message_received"
    UNDERSTANDING = "understanding_question"
    CLARIFICATION = "clarification_required"
    GENERATING_SQL = "generating_sql"
    VALIDATING_SQL = "validating_sql"
    EXECUTING_QUERY = "executing_query"
    GENERATING_ANSWER = "generating_answer"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STAGES = frozenset({Stage.CLARIFICATION, Stage.COMPLETED, Stage.FAILED, Stage.CANCELLED})

# Stages before the company API is called: a cancellation is honoured only here.
CANCELLABLE_STAGES = frozenset({Stage.MESSAGE_RECEIVED, Stage.UNDERSTANDING, Stage.GENERATING_SQL,
                                Stage.VALIDATING_SQL})

STAGE_PERMISSIONS: dict[Stage, tuple[Permission, ...]] = {
    Stage.UNDERSTANDING: (Permission.AI_QUESTION_UNDERSTAND,),
    Stage.GENERATING_SQL: (Permission.AI_SQL_GENERATE,),
    Stage.VALIDATING_SQL: (Permission.AI_SQL_VALIDATE,),
    Stage.EXECUTING_QUERY: (Permission.AI_SQL_EXECUTE,),
    Stage.GENERATING_ANSWER: (Permission.AI_ANSWER_GENERATE,),
}

STAGE_ACTIVITY: dict[Stage, str] = {
    Stage.UNDERSTANDING: "interpret questions",
    Stage.GENERATING_SQL: "generate queries",
    Stage.VALIDATING_SQL: "validate queries",
    Stage.EXECUTING_QUERY: "run queries",
    Stage.GENERATING_ANSWER: "generate business answers",
}


class Failure(StrEnum):
    PERMISSION_DENIED = "permission_denied"
    INTENT_REJECTED = "intent_rejected"
    ACCESS_DENIED = "access_denied"
    CLARIFICATION_UNRESOLVED = "clarification_unresolved"
    CLARIFICATION_EXPIRED = "clarification_expired"
    SQL_GENERATION_FAILED = "sql_generation_failed"
    SQL_REJECTED = "sql_rejected"
    APPROVAL_EXPIRED = "approval_expired"
    CONNECTOR_UNAVAILABLE = "connector_unavailable"
    EXECUTION_FAILED = "execution_failed"
    EXECUTION_OUTCOME_UNKNOWN = "execution_outcome_unknown"
    RESULT_UNAVAILABLE = "result_unavailable"
    ANSWER_GENERATION_FAILED = "answer_generation_failed"
    SCHEMA_UNAVAILABLE = "schema_unavailable"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    RATE_LIMITED = "rate_limited"
    INTERRUPTED = "interrupted"
    CANCELLED = "cancelled"
    INTERNAL_ERROR = "internal_error"


SAFE_MESSAGES: dict[Failure, str] = {
    Failure.PERMISSION_DENIED: "You do not have permission to {activity}. Ask an administrator for access.",
    Failure.INTENT_REJECTED: "The question could not be interpreted reliably. Try naming the measure, the period and "
                             "any grouping explicitly.",
    Failure.ACCESS_DENIED: "The question needs data you are not permitted to query.",
    Failure.CLARIFICATION_UNRESOLVED: "The question is still unclear after the clarifications. Please ask it again "
                                      "with the missing details.",
    Failure.CLARIFICATION_EXPIRED: "The clarification question expired, so your reply was treated as a new question.",
    Failure.SQL_GENERATION_FAILED: "A query for this question could not be generated. Try rephrasing the question.",
    Failure.SQL_REJECTED: "The generated query did not pass the security checks, so nothing was run.",
    Failure.APPROVAL_EXPIRED: "The query's approval expired before it was run, so nothing was run. Ask the question "
                              "again to validate a new query.",
    Failure.CONNECTOR_UNAVAILABLE: "The company data connection is not available. Ask an administrator.",
    Failure.EXECUTION_FAILED: "The query did not return a result.",
    Failure.EXECUTION_OUTCOME_UNKNOWN: "The company API did not confirm the result in time. The query may or may not "
                                       "have run; it was not retried automatically.",
    Failure.RESULT_UNAVAILABLE: "The result is no longer available to you.",
    Failure.ANSWER_GENERATION_FAILED: "The query ran, but the answer could not be written. The result is kept; you "
                                      "can generate the answer again without running the query again.",
    Failure.SCHEMA_UNAVAILABLE: "The data source of this conversation is not available. Start a new conversation "
                                "with an active data source.",
    Failure.PROVIDER_UNAVAILABLE: "The AI service is not available right now. Try again in a moment.",
    Failure.RATE_LIMITED: "Too many questions in a short time. Wait a minute and try again.",
    Failure.INTERRUPTED: "Processing stopped before an answer was ready. Nothing will be re-run automatically; ask "
                         "the question again if needed.",
    Failure.CANCELLED: "Cancelled before the query was run.",
    Failure.INTERNAL_ERROR: "Something went wrong while answering. Nothing was re-run; ask the question again.",
}

# Failures for which asking the same question again is safe (nothing reached the company API).
RETRYABLE_FAILURES = frozenset({
    Failure.INTENT_REJECTED, Failure.SQL_GENERATION_FAILED, Failure.SQL_REJECTED, Failure.APPROVAL_EXPIRED,
    Failure.PROVIDER_UNAVAILABLE, Failure.RATE_LIMITED, Failure.CANCELLED, Failure.CONNECTOR_UNAVAILABLE,
})


def safe_message(failure: Failure, *, activity: str | None = None) -> str:
    return SAFE_MESSAGES[failure].format(activity=activity or "use this feature")
