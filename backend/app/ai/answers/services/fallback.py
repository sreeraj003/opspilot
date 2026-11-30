"""Deterministic answer text (Module 13).

Used when the result is empty or cannot answer the question (no model call is
made), when the model is unavailable, and in place of model text that failed
validation. Every sentence comes from backend facts, so it is correct by
construction; it is plainer than a model's explanation, never less accurate.
"""

from dataclasses import dataclass

from app.ai.answers.insights.engine import InsightBundle
from app.ai.answers.schemas.answer import AnswerStatus, KeyFinding
from app.ai.answers.validators.sufficiency import Assessment, ResultShape

NO_DATA_ANSWER = ("No matching records were returned for this question, so there is no value to report. "
                  "This does not mean the value is zero: no data matched the question's filters.")
INSUFFICIENT_ANSWER = "The result does not contain values that can answer this question."


@dataclass(frozen=True, slots=True)
class DeterministicText:
    direct_answer: str
    summary: str
    findings: list[KeyFinding]


def answer_status(assessment: Assessment) -> AnswerStatus:
    if assessment.shape == ResultShape.EMPTY:
        return AnswerStatus.NO_DATA
    if not assessment.answerable:
        return AnswerStatus.INSUFFICIENT_DATA
    return AnswerStatus.ANSWERED


def compose(assessment: Assessment, bundle: InsightBundle, row_count: int) -> DeterministicText:
    status = answer_status(assessment)
    if status == AnswerStatus.NO_DATA:
        return DeterministicText(NO_DATA_ANSWER, NO_DATA_ANSWER, [])
    if status == AnswerStatus.INSUFFICIENT_DATA:
        summary = f"The query returned {row_count} {'row' if row_count == 1 else 'rows'}, but none of them hold values " \
                  "that answer the question."
        return DeterministicText(INSUFFICIENT_ANSWER, summary, [])

    findings = bundle.findings
    order = ("comparison", "trend", "ranking", "metric", "distribution")
    primary = sorted(findings, key=lambda f: order.index(f.finding_type.value)
                     if f.finding_type.value in order else len(order))
    if primary:
        direct = primary[0].explanation
    else:
        direct = f"The query returned {row_count} {'row' if row_count == 1 else 'rows'}."
    parts = [f"The query returned {row_count} {'row' if row_count == 1 else 'rows'}."]
    parts.extend(f.explanation for f in primary[:3] if f.explanation != direct)
    if any(item.severity == "warning" for item in assessment.limitations):
        parts.append("Some limitations apply to this result; see the caveats.")
    return DeterministicText(direct, " ".join(parts), findings[:8])
