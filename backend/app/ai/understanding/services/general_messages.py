"""Replies to messages that are not data questions: greetings, thanks, "what can you do", "what data do you have".

The people using chat are managers. A "hello" or "thanks" should get a natural
reply, not a failure. Two routes lead here:

* ``detect`` recognises the obvious cases deterministically (a short greeting or
  thanks on its own), before any model call;
* the model marks anything else that is not a data question with
  ``general_message`` (see the understanding prompt).

Replies are composed by the backend. They never contain a figure: numbers only
ever come from executed queries. The overview of available data lists only
tables the user may query now, described in plain words, never by their
technical names alone when a description exists.
"""

import re
from collections.abc import Sequence

from app.ai.understanding.services.permission_view import PermissionView
from app.ai.understanding.services.schema_context import SchemaContext, TableInfo

MAX_AREAS = 8

_WORDS = r"[\s,.!?:;'’\-]*"
_GREETING = re.compile(
    rf"^(hi+|hey+|hello+|hiya|howdy|yo|greetings|good\s+(morning|afternoon|evening|day)|namaste)"
    rf"({_WORDS}(there|team|all|everyone|opspilot|assistant|bot))?"
    rf"({_WORDS}(how\s+are\s+(you|u)|how'?s\s+it\s+going|what'?s\s+up))?{_WORDS}$",
    re.IGNORECASE,
)
_THANKS = re.compile(
    rf"^((many\s+)?thanks?(\s+(you|a\s+lot|so\s+much|very\s+much))?|thank\s+(you|u)(\s+(so|very)\s+much)?|thx|ty|"
    rf"cheers|great|perfect|awesome|nice|cool|got\s+it|ok(ay)?|that'?s\s+(great|helpful|perfect))"
    rf"({_WORDS}(thanks?|thank\s+you))?{_WORDS}$",
    re.IGNORECASE,
)
_FAREWELL = re.compile(rf"^(bye+|goodbye|see\s+(you|ya)(\s+later)?|good\s*night|later|take\s+care){_WORDS}$", re.IGNORECASE)
_HELP = re.compile(
    rf"^(help|what\s+can\s+(you|u|i)\s+(do|ask)(\s+(for\s+me|you))?|how\s+(do|does)\s+(this|it|you)\s+work|"
    rf"who\s+are\s+you|what\s+are\s+you|how\s+can\s+you\s+help(\s+me)?|what\s+do\s+you\s+do){_WORDS}$",
    re.IGNORECASE,
)
_DATA_OVERVIEW = re.compile(
    rf"^(what|which)\s+(data|information|info|tables|reports?)\s+(do\s+(you|we)\s+have|can\s+(you|i)\s+(see|access|"
    rf"ask\s+about|query)|is\s+(there|available))(\s+(access\s+to|here|for\s+me))?{_WORDS}$|"
    rf"^what\s+can\s+i\s+ask(\s+(you|about))?{_WORDS}$",
    re.IGNORECASE,
)

GREETING = "greeting"
THANKS = "thanks"
FAREWELL = "farewell"
HELP = "help"
DATA_OVERVIEW = "data_overview"
OFF_TOPIC = "off_topic"
OTHER = "other"

_DIGIT = re.compile(r"\d")


def detect(message: str) -> str | None:
    """The kind of an obvious general message (a short greeting, thanks, ...), or None for anything else."""
    text = " ".join(message.split())
    if not text or len(text) > 80:
        return None
    for kind, pattern in ((GREETING, _GREETING), (THANKS, _THANKS), (FAREWELL, _FAREWELL), (HELP, _HELP),
                          (DATA_OVERVIEW, _DATA_OVERVIEW)):
        if pattern.match(text):
            return kind
    return None


def _humanize(name: str) -> str:
    return " ".join(name.replace("_", " ").split()).lower()


def _area(table: TableInfo) -> str:
    """A plain description of one table: its business purpose or description, else its name in words."""
    for text in (table.business_purpose, table.description):
        if text and text.strip():
            first = text.strip().split(". ")[0].rstrip(".")
            if len(first) <= 90 and not _DIGIT.search(first):
                return first[0].lower() + first[1:] if first[:1].isupper() and first[1:2].islower() else first
    return _humanize(table.table_name)


def available_areas(schema: SchemaContext, permissions: PermissionView) -> list[str]:
    """Plain descriptions of the tables this user may query now (at most ``MAX_AREAS``)."""
    areas: list[str] = []
    for table in schema.tables.values():
        if not permissions.table_allowed(table.qualified):
            continue
        area = _area(table)
        if area not in areas:
            areas.append(area)
    return areas[:MAX_AREAS]


def _join(items: Sequence[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _examples(schema: SchemaContext, permissions: PermissionView) -> list[str]:
    """Example questions that fit the data this user may query."""
    permitted = [t for t in schema.tables.values() if permissions.table_allowed(t.qualified)]
    names = sorted({_humanize(t.table_name) for t in permitted})
    dated = next((_humanize(t.table_name) for t in permitted
                  if any(c.category in ("date", "datetime") for c in permissions.visible_columns(t))), None)
    examples: list[str] = []
    if dated:
        examples.append(f"How many {dated} did we have last month?")
    customers = next((n for n in names if "customer" in n or "client" in n), None)
    if customers:
        examples.append(f"Who are our top 5 {customers}?")
    products = next((n for n in names if "product" in n or "item" in n), None)
    if products:
        examples.append(f"Which {products} sell the most?")
    if dated:
        examples.append(f"Show me the monthly trend of {dated} this year.")
    return examples[:3]


def reply(kind: str, schema: SchemaContext, permissions: PermissionView, model_reply: str | None = None) -> str:
    """The reply for a general message. Never contains a figure."""
    areas = available_areas(schema, permissions)
    examples = _examples(schema, permissions)
    about = f"I can answer questions about {_join(areas)}." if areas else "I can answer questions about your business data."
    try_this = (" You could ask, for example: " + " ".join(f"\"{e}\"" for e in examples)) if examples else ""
    if kind == GREETING:
        return f"Hello! Ask me anything about your business in plain words. {about}{try_this}"
    if kind == THANKS:
        return "You're welcome! Ask me anything else whenever you like."
    if kind == FAREWELL:
        return "Goodbye! Come back any time you have a question about the business."
    if kind in (HELP, DATA_OVERVIEW):
        return (f"{about} Just ask in everyday words, the way you would ask a colleague, and I'll look it up in the "
                f"data and explain the answer.{try_this}")
    lead = model_reply.strip() if model_reply and not _DIGIT.search(model_reply) else None
    if kind == OFF_TOPIC:
        return f"{lead + ' ' if lead else ''}That's outside what I can look up here. {about}{try_this}".strip()
    return f"{lead + ' ' if lead else ''}{about}{try_this}".strip()


__all__ = ["available_areas", "detect", "reply"]
