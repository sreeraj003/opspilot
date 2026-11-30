"""Text safety for chart configurations (Module 15).

A configuration is data for the renderer: labels are plain text and column
references are result column names. Nothing in a configuration may look like
code, markup, a template or an expression, because a configuration can come
back from a client (save, update) and is rendered by the browser.
"""

import re

from app.ai.understanding.validators.safety import executable_content_problem

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
# Markup, template and expression syntax that has no place in a label.
_EXPRESSION_RE = re.compile(r"[<>`]|\$\{|\{\{|\}\}|=>|\bfunction\s*\(|\bnew\s+Function\b|\bon[a-z]+\s*=|"
                            r"\b(javascript|data|vbscript)\s*:", re.IGNORECASE)
_UNSAFE_CHARS_RE = re.compile(r"[<>`{}$\x00-\x1f\x7f]")


def label_problem(text: str) -> str | None:
    """Why ``text`` cannot be a chart label, or ``None``. The reason never quotes the text."""
    if _CONTROL_RE.search(text):
        return "contains control characters"
    if _EXPRESSION_RE.search(text):
        return "contains markup or an expression"
    return executable_content_problem(text)


def ensure_safe_label(text: str) -> str:
    problem = label_problem(text)
    if problem is not None:
        raise ValueError(f"The label {problem}.")
    return text


def column_problem(name: str) -> str | None:
    if _CONTROL_RE.search(name):
        return "contains control characters"
    return None


def ensure_safe_column(name: str) -> str:
    problem = column_problem(name)
    if problem is not None:
        raise ValueError(f"The column reference {problem}.")
    return name


def clean_label(text: str, max_length: int) -> str:
    """A display label made from result column names or intent names: unsafe characters removed, shortened.

    Used by the generator only; the validator still checks every label it receives.
    """
    cleaned = _UNSAFE_CHARS_RE.sub(" ", text)
    cleaned = " ".join(cleaned.split()) or "Value"
    if label_problem(cleaned) is not None:
        cleaned = "Value"
    if len(cleaned) > max_length:
        cleaned = cleaned[: max(1, max_length - 1)].rstrip() + "…"
    return cleaned
