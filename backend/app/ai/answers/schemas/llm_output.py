"""The model's JSON output contract for answer generation (Module 13).

Strict: unknown fields are rejected and every list is bounded. The model writes
text and cites backend facts by id (``F1``...); it does not supply metrics,
comparisons or trends, and none of its numbers are trusted until the factual
validator has matched them to the data.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.ai.answers.schemas.answer import FindingType, StatementType

MAX_OUTPUT_CHARS = 20_000

_STRICT = ConfigDict(extra="forbid")

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
FactId = Annotated[str, StringConstraints(pattern=r"^F\d{1,4}$")]


class LLMFinding(BaseModel):
    model_config = _STRICT

    title: ShortText
    explanation: Text
    finding_type: FindingType
    statement_type: StatementType = StatementType.OBSERVED
    fact_ids: list[FactId] = Field(default_factory=list, max_length=8)
    supporting_column: Annotated[str, StringConstraints(max_length=200)] | None = None
    metric: Annotated[str, StringConstraints(max_length=160)] | None = None
    row_refs: list[Annotated[int, Field(ge=0, le=100_000)]] = Field(default_factory=list, max_length=20)


class LLMAnswerOutput(BaseModel):
    model_config = _STRICT

    status: Literal["answered", "cannot_answer"] = "answered"
    direct_answer: Text
    summary: Text
    key_findings: list[LLMFinding] = Field(default_factory=list, max_length=8)
    caveats: list[Text] = Field(default_factory=list, max_length=6)
