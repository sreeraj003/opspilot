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
    Stage.UNDERSTANDING: "ask questions",
    Stage.GENERATING_SQL: "look up data",
    Stage.VALIDATING_SQL: "look up data",
    Stage.EXECUTING_QUERY: "look up data",
    Stage.GENERATING_ANSWER: "get written answers",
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
    Failure.PERMISSION_DENIED: "You don't have permission to {activity} yet. Ask your administrator for access.",
    Failure.INTENT_REJECTED: "I'm not sure I understood that. Could you put it another way? For example: \"What were "
                             "total sales last month?\" or \"Who are our top 5 customers?\"",
    Failure.ACCESS_DENIED: "Sorry, that needs information you don't have access to. If you need it, ask your "
                           "administrator.",
    Failure.CLARIFICATION_UNRESOLVED: "I still couldn't work out what you meant. Could you ask the whole question "
                                      "again with a little more detail?",
    Failure.CLARIFICATION_EXPIRED: "My earlier question expired, so I treated your reply as a new question.",
    Failure.SQL_GENERATION_FAILED: "I couldn't find a way to answer that from the data. Could you try asking it a "
                                   "different way?",
    Failure.SQL_REJECTED: "I stopped before looking this up because it didn't pass the safety checks. Try asking it a "
                          "different way.",
    Failure.APPROVAL_EXPIRED: "This took too long, so I didn't look it up. Please ask again.",
    Failure.CONNECTOR_UNAVAILABLE: "I'm not connected to the company data yet, so I couldn't look this up. Ask "
                                   "your administrator to switch the data connection on (Data sources, Connectors, "
                                   "Activate).",
    Failure.EXECUTION_FAILED: "I couldn't get the data for this question. Please try again in a moment.",
    Failure.EXECUTION_OUTCOME_UNKNOWN: "The company data didn't respond in time, so I can't be sure the lookup "
                                       "finished. I haven't retried it automatically; ask again if you still need it.",
    Failure.RESULT_UNAVAILABLE: "That result is no longer available to you.",
    Failure.ANSWER_GENERATION_FAILED: "I found the data but couldn't write the answer. You can ask me to write it "
                                      "again without looking the data up again.",
    Failure.SCHEMA_UNAVAILABLE: "The data for this conversation isn't available any more. Start a new conversation "
                                "to keep going.",
    Failure.PROVIDER_UNAVAILABLE: "The AI service isn't available right now. Please try again in a moment.",
    Failure.RATE_LIMITED: "That's a lot of questions in a short time. Wait a minute and try again.",
    Failure.INTERRUPTED: "I stopped before the answer was ready. Nothing will be re-run automatically; ask again if "
                         "you still need it.",
    Failure.CANCELLED: "Cancelled before anything was looked up.",
    Failure.INTERNAL_ERROR: "Something went wrong on my side. Please ask the question again.",
}

# Failures for which asking the same question again is safe (nothing reached the company API).
RETRYABLE_FAILURES = frozenset({
    Failure.INTENT_REJECTED, Failure.SQL_GENERATION_FAILED, Failure.SQL_REJECTED, Failure.APPROVAL_EXPIRED,
    Failure.PROVIDER_UNAVAILABLE, Failure.RATE_LIMITED, Failure.CANCELLED, Failure.CONNECTOR_UNAVAILABLE,
})


def safe_message(failure: Failure, *, activity: str | None = None) -> str:
    return SAFE_MESSAGES[failure].format(activity=activity or "use this feature")
