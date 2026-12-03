"""Plain-language reasons for the chat's "Security validation" step.

The SQL security guard's own messages are written for administrators ("Qualify columns with their
table alias only"). In chat, the person asking is usually a manager, so each rejection category is
explained in everyday words with what to do next. The guard's messages and internal reasons are
unchanged and stay on the administrator pages; nothing here names tables, columns or rules.
"""

_TRY_AGAIN = "Please ask again, maybe in simpler words. If it keeps happening, let your administrator know."

PLAIN_REASONS: dict[str, str] = {
    "connector_unavailable": (
        "OpsPilot isn't connected to the company data yet, so nothing was looked up. An administrator needs to "
        "switch the data connection on: Data sources, Connectors, open the connector and click Activate."
    ),
    "schema_unavailable": "The company data this conversation uses isn't available any more. Start a new conversation.",
    "schema_changed": "The company data changed while this question was being prepared. Please ask it again.",
    "permission_denied": (
        "This question needs information you don't have access to, so it wasn't looked up. "
        "Ask your administrator if you need it."
    ),
    "row_security_unenforceable": (
        "OpsPilot couldn't apply your data access limits to this lookup, so it wasn't run to keep the data safe. "
        + _TRY_AGAIN
    ),
    "complexity_limit": (
        "This question needs a lookup that is too large or complicated to run safely. Try asking for less at once, "
        "for example one period or fewer details."
    ),
    "result_limit": "This question would return too many rows. Ask for a total, a summary or the top few instead.",
    "generation_not_ready": "OpsPilot couldn't prepare a lookup for this question. " + _TRY_AGAIN,
    "integrity_failure": "Something went wrong while preparing this lookup, so it wasn't run. Please ask again.",
}

# Every other category means the lookup OpsPilot wrote broke one of the safety rules.
DEFAULT_REASON = "The lookup OpsPilot wrote for this question didn't meet the safety rules, so it wasn't run. " + _TRY_AGAIN

APPROVED_SUMMARY = "Passed the safety checks and was approved to run once."


def plain_reason(category: str | None) -> str:
    return PLAIN_REASONS.get(category or "", DEFAULT_REASON)
