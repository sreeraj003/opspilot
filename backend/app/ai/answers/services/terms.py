"""Business terminology relevant to one answer (Module 13).

Only terms the originating intent used (by id) or whose name matches a result
column or intent metric are included, at most ``MAX_TERMS``. Terms reach the
answer context with their name and definition only (no related tables or
columns), so nothing about the schema beyond the result is disclosed.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from app.ai.answers.services.result_context import ResultTable, norm
from app.ai.understanding.schemas.intent import BusinessIntent
from app.models.business_term import BusinessTerm

MAX_TERMS = 10


@dataclass(frozen=True, slots=True)
class TermDefinition:
    name: str
    description: str


def relevant_terms(terms: Sequence[BusinessTerm], intent: BusinessIntent | None, table: ResultTable) -> list[TermDefinition]:
    ids = set()
    names = {norm(c.name) for c in table.columns} | {norm(c.metric_name) for c in table.columns if c.metric_name}
    if intent is not None:
        ids = {m.term_id for m in intent.requested_metrics if m.term_id} | {
            d.term_id for d in intent.requested_dimensions if d.term_id}
        names |= {norm(m.name) for m in intent.requested_metrics} | {norm(m.term_name) for m in intent.requested_metrics}
    names.discard("")
    selected = [t for t in terms if t.id in ids or norm(t.name) in names]
    return [TermDefinition(name=t.name, description=t.description) for t in selected[:MAX_TERMS]]
