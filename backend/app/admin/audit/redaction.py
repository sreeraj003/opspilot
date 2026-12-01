"""Redaction of audit metadata before it is stored or shown (Module 17).

Every area already keeps credentials, SQL text and result values out of its
audit rows. This is the second line of defence, applied to every value the
audit explorer returns and to every Module 17 audit record:

* members whose name looks like a credential (``*password*``, ``*token*``,
  ``*api_key*``, ``*secret*``, ...) are replaced by ``[REDACTED]``;
* members that could hold user content (SQL, prompts, questions, rows, values)
  are replaced by ``[REDACTED]``;
* strings that look like SQL have their literals masked (``'Karnataka'`` and
  ``42`` become ``?``), so a statement's shape stays readable;
* strings that look like bearer tokens or provider keys are replaced;
* long strings are shortened, deep or large structures are cut.
"""

import re
from typing import Any

from app.core.logging import REDACTED, is_sensitive_key

MAX_STRING_LENGTH = 300
MAX_ITEMS = 50
MAX_DEPTH = 4

CONTENT_KEYS = frozenset({
    "sql", "raw_sql", "exact_sql", "approved_sql", "statement", "query", "query_text", "prompt", "messages",
    "question", "question_text", "response", "response_body", "body", "rows", "row", "values", "value",
    "result", "results", "content", "answer_text", "headers",
})

_SQL_RE = re.compile(r"\b(select|insert|update|delete|with|merge|drop|alter|create)\b.+\b(from|into|set|table|as)\b",
                     re.IGNORECASE | re.DOTALL)
_STRING_LITERAL_RE = re.compile(r"'(?:[^']|'')*'")
_NUMBER_LITERAL_RE = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")
_TOKEN_RE = re.compile(r"(?i)\b(bearer\s+\S+|sk-[A-Za-z0-9_-]{12,}|nvapi-[A-Za-z0-9_-]{12,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+)")


def mask_sql_literals(text: str) -> str:
    return _NUMBER_LITERAL_RE.sub("?", _STRING_LITERAL_RE.sub("'?'", text))


def redact_text(text: str) -> str:
    text = _TOKEN_RE.sub(REDACTED, text)
    if _SQL_RE.search(text):
        text = mask_sql_literals(text)
    if len(text) > MAX_STRING_LENGTH:
        text = text[:MAX_STRING_LENGTH] + "…"
    return text


def _sensitive(key: str) -> bool:
    return is_sensitive_key(key) or key.lower() in CONTENT_KEYS


def redact_metadata(value: Any, depth: int = 0) -> Any:
    """A redacted copy of ``value`` (any JSON value)."""
    if isinstance(value, dict):
        if depth >= MAX_DEPTH:
            return "[…]"
        result: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_ITEMS:
                result["…"] = f"{len(value) - MAX_ITEMS} more"
                break
            name = str(key)
            result[name] = REDACTED if _sensitive(name) and item not in (None, "", [], {}) else redact_metadata(item, depth + 1)
        return result
    if isinstance(value, list):
        if depth >= MAX_DEPTH:
            return ["…"]
        items = [redact_metadata(item, depth + 1) for item in value[:MAX_ITEMS]]
        if len(value) > MAX_ITEMS:
            items.append(f"… {len(value) - MAX_ITEMS} more")
        return items
    if isinstance(value, str):
        return redact_text(value)
    return value
