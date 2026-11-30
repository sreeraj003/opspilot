"""Independent factual claim validation (Module 13).

The model never validates its own answer. ``FactualClaimValidator`` checks the
model's text against the actual result and the backend facts, sentence by
sentence, and decides for each claim: keep it, correct it deterministically,
or reject it. Rejected claims are never returned as findings.

Checks (docs/ANSWER_GENERATION.md section 6):

* every number is a result value, a period/label number, a count, or a backend
  fact value at the precision it was written (``validators.numbers``);
* every percentage is a backend percentage fact (or a value of a percentage-like
  column); a wrong one is replaced by the correct value when exactly one
  percentage fact can be meant, otherwise the sentence is rejected;
* trend and change vocabulary ("increased", "fell", "stable") matches the
  direction of the facts the sentence is about;
* "highest" / "lowest" statements name the category the data ranks there;
* cited fact ids exist; referenced columns exist; metric names match the
  intent, the business terms or the result columns; row references exist;
* no causal explanations ("because", "due to", "driven by"...), no statistical
  significance claims, no completeness claims ("overall", "across all") on an
  incomplete result;
* no mention of columns withheld from the result, and no SQL or code;
* required limitations (empty, truncated, row limit, incomplete comparison) are
  disclosed; when the model omits one, the backend adds it.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.ai.answers.formatters.values import FormattingPreferences, FormattingType, format_value
from app.ai.answers.insights.engine import DIRECTIONAL_KINDS, PERCENT_KINDS, Fact, FactKind, InsightBundle
from app.ai.answers.schemas.answer import (
    FindingType,
    KeyFinding,
    LimitationCode,
    StatementType,
    ValidationIssueView,
)
from app.ai.answers.schemas.llm_output import LLMAnswerOutput, LLMFinding
from app.ai.answers.services.calculations import to_decimal
from app.ai.answers.services.result_context import ColumnRole, ResultTable, norm
from app.ai.answers.validators.numbers import NumberClaim, extract_numbers, matches, numbers_in_label
from app.ai.answers.validators.sufficiency import Assessment
from app.ai.understanding.validators.safety import executable_content_problem


class IssueCode:
    UNSUPPORTED_NUMBER = "unsupported_number"
    INCORRECT_PERCENTAGE = "incorrect_percentage"
    UNKNOWN_COLUMN = "unknown_column"
    UNSUPPORTED_METRIC = "unsupported_metric"
    UNKNOWN_FACT = "unknown_fact"
    INVALID_ROW_REFERENCE = "invalid_row_reference"
    INCORRECT_TREND_DIRECTION = "incorrect_trend_direction"
    INCORRECT_RANKING = "incorrect_ranking"
    UNSUPPORTED_CAUSAL_CLAIM = "unsupported_causal_claim"
    UNSUPPORTED_SIGNIFICANCE = "unsupported_significance"
    OVERSTATED_COMPLETENESS = "overstated_completeness"
    MISSING_LIMITATION_DISCLOSURE = "missing_limitation_disclosure"
    RESTRICTED_DATA_REFERENCE = "restricted_data_reference"
    EXECUTABLE_CONTENT = "executable_content"
    EMPTY_ANSWER = "empty_answer"


# Feedback sent back to the model for a regeneration (our words; the model's text is never echoed).
FEEDBACK: dict[str, str] = {
    IssueCode.UNSUPPORTED_NUMBER: "A number did not appear in the supplied rows or facts. Use only supplied values.",
    IssueCode.INCORRECT_PERCENTAGE: "A percentage did not match the backend's calculation. Use the percentage facts.",
    IssueCode.UNKNOWN_COLUMN: "A supporting_column was not one of the result columns.",
    IssueCode.UNSUPPORTED_METRIC: "A metric name was not in the question, the business terms or the result columns.",
    IssueCode.UNKNOWN_FACT: "A fact id was cited that does not exist.",
    IssueCode.INVALID_ROW_REFERENCE: "A row reference did not exist in the result.",
    IssueCode.INCORRECT_TREND_DIRECTION: "A direction (increase, decrease, stable) contradicted the facts.",
    IssueCode.INCORRECT_RANKING: "A highest/lowest statement named the wrong item. Use the ranking facts.",
    IssueCode.UNSUPPORTED_CAUSAL_CLAIM: "A sentence explained a cause. The data shows what happened, not why.",
    IssueCode.UNSUPPORTED_SIGNIFICANCE: "A sentence claimed statistical significance, which was not tested.",
    IssueCode.OVERSTATED_COMPLETENESS: "The result is incomplete; do not describe totals or rankings as complete.",
    IssueCode.MISSING_LIMITATION_DISCLOSURE: "A required limitation was not mentioned in the caveats.",
    IssueCode.RESTRICTED_DATA_REFERENCE: "A sentence mentioned data that is not part of the result.",
    IssueCode.EXECUTABLE_CONTENT: "Text must be plain sentences without SQL, code or markup.",
    IssueCode.EMPTY_ANSWER: "The direct answer was empty after validation.",
}

_CAUSAL = re.compile(
    r"\b(because( of)?|due to|caused by|as a result of|driven by|thanks to|owing to|attributable to|attributed to|"
    r"led to|leads to|resulted in|results from|resulting from|on account of|the reason (is|was|for)|explains why|"
    r"was fuell?ed by|boosted by|hurt by|impacted by|influenced by)\b",
    re.IGNORECASE,
)
_DATA_LIMITATION = re.compile(r"\b(truncat\w*|row limit|limit\w*|missing|null|incomplete|not returned|no (matching )?"
                              r"(rows|records|data)|withheld|permissions?)\b", re.IGNORECASE)
_SIGNIFICANCE = re.compile(
    r"\b(statistically|statistical significance|significant(ly)?|p-value|confidence interval|correlat\w*)\b",
    re.IGNORECASE,
)
_COMPLETENESS = re.compile(
    r"\b(overall|across all|all of the|in total|grand total|entire|every (region|category|product|customer|month)|"
    r"complete (list|picture|ranking)|of all)\b",
    re.IGNORECASE,
)
_INCREASE = re.compile(r"\b(increas\w*|rise|rises|rising|rose|risen|grew|grow|grows|growing|growth|gain(s|ed)?|"
                       r"climb\w*|up by|higher than (in|during|last|the previous))\b", re.IGNORECASE)
_DECREASE = re.compile(r"\b(decreas\w*|declin\w*|fell|fall|falls|falling|drop|drops|dropped|dropping|shr[iau]nk\w*|"
                       r"reduc\w*|down by|lower than (in|during|last|the previous))\b", re.IGNORECASE)
_STABLE = re.compile(r"\b(stable|flat|unchanged|steady|no change|did not change|remained the same)\b", re.IGNORECASE)
_HIGHEST = re.compile(r"\b(highest|largest|biggest|most|top|leading|best)\b", re.IGNORECASE)
_LOWEST = re.compile(r"\b(lowest|smallest|least|bottom|weakest|worst)\b", re.IGNORECASE)
_CURRENCY_BEFORE = re.compile(r"([$€£¥₹]|\b[A-Z]{3})\s?$")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
_PERCENT_COLUMN_WORDS = ("pct", "percent", "percentage", "rate", "share", "ratio", "margin")

_DISCLOSURE_WORDS: dict[LimitationCode, re.Pattern[str]] = {
    LimitationCode.TRUNCATED: re.compile(r"\b(incomplete|truncat\w*|partial|not all|only the (first|returned|available)|"
                                         r"limit\w*|more rows)\b", re.IGNORECASE),
    LimitationCode.ROW_LIMIT_REACHED: re.compile(r"\b(row limit|limit\w*|more (matching )?rows|incomplete|partial|"
                                                 r"not all)\b", re.IGNORECASE),
    LimitationCode.INCOMPLETE_COMPARISON: re.compile(r"\b(cannot be (compared|calculated)|no comparison|"
                                                     r"comparison (is )?not|missing|not available|unavailable)\b",
                                                     re.IGNORECASE),
}


@dataclass(slots=True)
class ClaimIssue:
    code: str
    location: str
    action: str  # rejected | corrected | added

    def view(self) -> ValidationIssueView:
        return ValidationIssueView(code=self.code, location=self.location[:80], action=self.action)  # type: ignore[arg-type]


@dataclass(slots=True)
class ValidatedAnswer:
    direct_answer: str
    summary: str
    findings: list[KeyFinding]
    caveats: list[str]
    issues: list[ClaimIssue] = field(default_factory=list)

    @property
    def rejected(self) -> list[ClaimIssue]:
        return [i for i in self.issues if i.action == "rejected"]

    @property
    def corrected(self) -> list[ClaimIssue]:
        return [i for i in self.issues if i.action in ("corrected", "added")]

    @property
    def needs_regeneration(self) -> bool:
        return bool(self.rejected) or not self.direct_answer


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text.strip()) if s.strip()]


class FactualClaimValidator:
    def __init__(self, table: ResultTable, assessment: Assessment, bundle: InsightBundle, prefs: FormattingPreferences,
                 *, metric_names: list[str], limitation_codes: set[LimitationCode]) -> None:
        self.table = table
        self.assessment = assessment
        self.bundle = bundle
        self.prefs = prefs
        self.conventions = prefs.conventions
        self.limitation_codes = limitation_codes
        self.columns = {c.name for c in table.columns}
        self.column_norms = {norm(c.name) for c in table.columns} | {norm(c.display_name) for c in table.columns}
        self.metric_norms = {norm(n) for n in metric_names if n} | self.column_norms | {
            norm(c.metric_name) for c in table.columns if c.metric_name}
        self.withheld = [w for w in table.withheld_columns if w and norm(w) not in self.column_norms]
        self._references()

    # --- reference values ---------------------------------------------------------------------------

    def _references(self) -> None:
        values: list[Decimal] = []
        percents: list[Decimal] = []
        for fact in self.bundle.facts:
            if fact.value is None or fact.kind == FactKind.ROW_COUNT:
                continue  # counts are checked as counts (never next to a currency)
            (percents if fact.kind in PERCENT_KINDS else values).append(fact.value)
        for column in self.table.columns:
            raw = [row.get(column.name) for row in self.table.rows]
            if column.role in (ColumnRole.MEASURE, ColumnRole.IDENTIFIER) or column.data_type in (
                    "integer", "decimal", "float"):
                numbers = [n for n in (to_decimal(v) for v in raw) if n is not None]
                values.extend(numbers)
                if any(word in norm(column.name) for word in _PERCENT_COLUMN_WORDS):
                    percents.extend(numbers)
                    percents.extend(n * 100 for n in numbers if abs(n) <= 1)
            else:
                for value in raw:
                    if value is not None:
                        values.extend(numbers_in_label(str(value)))
        # Counts a sentence may use: rows, periods, categories, "top 3".
        small = {Decimal(n) for n in range(0, min(self.table.row_count, 10) + 1)}
        self.values = values
        self.small_counts = small | {Decimal(self.table.row_count)}
        self.percents = percents

    # --- public -------------------------------------------------------------------------------------

    def validate(self, output: LLMAnswerOutput) -> ValidatedAnswer:
        issues: list[ClaimIssue] = []
        direct = self._text(output.direct_answer, "direct_answer", [], issues)
        summary = self._text(output.summary, "summary", [], issues)
        findings: list[KeyFinding] = []
        for index, finding in enumerate(output.key_findings):
            kept = self._finding(finding, f"key_findings[{index}]", issues)
            if kept is not None:
                findings.append(kept)
        caveats = [c for i, caveat in enumerate(output.caveats)
                   if (c := self._text(caveat, f"caveats[{i}]", [], issues))]
        if not direct:
            issues.append(ClaimIssue(IssueCode.EMPTY_ANSWER, "direct_answer", "rejected"))
        all_text = " ".join([direct, summary, *caveats, *(f.explanation for f in findings)])
        for code, pattern in _DISCLOSURE_WORDS.items():
            if code in self.limitation_codes and not pattern.search(all_text):
                issues.append(ClaimIssue(IssueCode.MISSING_LIMITATION_DISCLOSURE, f"caveats:{code.value}", "added"))
        return ValidatedAnswer(direct_answer=direct, summary=summary, findings=findings, caveats=caveats, issues=issues)

    # --- findings -------------------------------------------------------------------------------------

    def _finding(self, finding: LLMFinding, location: str, issues: list[ClaimIssue]) -> KeyFinding | None:
        facts: list[Fact] = []
        corrected = False
        for fact_id in finding.fact_ids:
            fact = self.bundle.fact(fact_id)
            if fact is None:
                issues.append(ClaimIssue(IssueCode.UNKNOWN_FACT, f"{location}.fact_ids", "corrected"))
                corrected = True
            else:
                facts.append(fact)
        if finding.supporting_column is not None and finding.supporting_column not in self.columns:
            issues.append(ClaimIssue(IssueCode.UNKNOWN_COLUMN, f"{location}.supporting_column", "rejected"))
            return None
        if finding.metric is not None and norm(finding.metric) not in self.metric_norms:
            issues.append(ClaimIssue(IssueCode.UNSUPPORTED_METRIC, f"{location}.metric", "rejected"))
            return None
        rows = [r for r in finding.row_refs if r < self.table.row_count]
        if len(rows) != len(finding.row_refs):
            issues.append(ClaimIssue(IssueCode.INVALID_ROW_REFERENCE, f"{location}.row_refs", "corrected"))
            corrected = True
        before = len([i for i in issues if i.action == "corrected"])
        title_issues: list[ClaimIssue] = []
        title = self._text(finding.title, f"{location}.title", facts, title_issues)
        issues.extend(title_issues)
        if not title or any(i.action == "rejected" for i in title_issues):
            return None
        explanation = self._text(finding.explanation, f"{location}.explanation", facts, issues)
        if not explanation:
            return None
        corrected = corrected or len([i for i in issues if i.action == "corrected"]) > before
        primary = next((f for f in facts if f.value is not None), None)
        column = finding.supporting_column or (primary.metric_column if primary else None)
        supporting_rows = sorted(set(rows) | {r for f in facts for r in f.rows})[:50]
        return KeyFinding(
            title=title, explanation=explanation, finding_type=finding.finding_type,
            statement_type=finding.statement_type,
            supporting_value=format(primary.value, "f") if primary and primary.value is not None else None,
            supporting_display=primary.display if primary else None, supporting_column=column,
            supporting_rows=supporting_rows, fact_ids=[f.id for f in facts],
            verification="corrected" if corrected else "verified", source="model",
        )

    # --- sentences ------------------------------------------------------------------------------------

    def _text(self, text: str, location: str, facts: list[Fact], issues: list[ClaimIssue]) -> str:
        kept: list[str] = []
        for sentence in split_sentences(text):
            checked = self._sentence(sentence, location, facts, issues)
            if checked:
                kept.append(checked)
        return " ".join(kept).strip()

    def _sentence(self, sentence: str, location: str, facts: list[Fact], issues: list[ClaimIssue]) -> str | None:
        def reject(code: str) -> None:
            issues.append(ClaimIssue(code, location, "rejected"))

        if executable_content_problem(sentence):
            reject(IssueCode.EXECUTABLE_CONTENT)
            return None
        lowered = sentence.lower()
        for name in self.withheld:
            if re.search(rf"\b{re.escape(name.lower())}\b", lowered) or (
                    "_" in name and re.search(rf"\b{re.escape(name.lower().replace('_', ' '))}\b", lowered)):
                reject(IssueCode.RESTRICTED_DATA_REFERENCE)
                return None
        if _CAUSAL.search(sentence) and not (location.startswith("caveats") and _DATA_LIMITATION.search(sentence)):
            # A caveat may explain a data limitation ("because the result was truncated"); nothing may explain causes.
            reject(IssueCode.UNSUPPORTED_CAUSAL_CLAIM)
            return None
        if _SIGNIFICANCE.search(sentence):
            reject(IssueCode.UNSUPPORTED_SIGNIFICANCE)
            return None
        if not self.table.complete and _COMPLETENESS.search(sentence):
            reject(IssueCode.OVERSTATED_COMPLETENESS)
            return None

        matched: list[Fact] = []
        corrections: list[tuple[NumberClaim, str]] = []
        for claim in extract_numbers(sentence, self.conventions):
            if claim.is_percent:
                fact = self._percent_fact(claim)
                if fact is not None:
                    matched.append(fact)
                    continue
                if any(matches(claim, p) for p in self.percents):
                    continue
                replacement = self._correct_percent(claim, sentence, facts)
                if replacement is None:
                    reject(IssueCode.INCORRECT_PERCENTAGE)
                    return None
                corrections.append((claim, replacement[1]))
                matched.append(replacement[0])
                continue
            fact = self._value_fact(claim)
            if fact is not None:
                matched.append(fact)
                continue
            if any(matches(claim, v) for v in self.values):
                continue
            prefix = sentence[max(0, claim.start - 4):claim.start]
            if (claim.value in self.small_counts and claim.tolerance <= Decimal("0.5")
                    and not _CURRENCY_BEFORE.search(prefix)):
                continue
            reject(IssueCode.UNSUPPORTED_NUMBER)
            return None

        if not self._direction_ok(sentence, matched or facts):
            reject(IssueCode.INCORRECT_TREND_DIRECTION)
            return None
        if not self._ranking_ok(sentence):
            reject(IssueCode.INCORRECT_RANKING)
            return None

        for claim, replacement in sorted(corrections, key=lambda c: -c[0].start):
            sentence = sentence[:claim.start] + replacement + sentence[claim.end:]
            issues.append(ClaimIssue(IssueCode.INCORRECT_PERCENTAGE, location, "corrected"))
        return sentence

    # --- numbers ---------------------------------------------------------------------------------------

    def _percent_fact(self, claim: NumberClaim) -> Fact | None:
        return next((f for f in self.bundle.facts
                     if f.kind in PERCENT_KINDS and f.value is not None and matches(claim, f.value)), None)

    def _value_fact(self, claim: NumberClaim) -> Fact | None:
        return next((f for f in self.bundle.facts
                     if f.kind not in PERCENT_KINDS and f.value is not None and f.kind != FactKind.ROW_COUNT
                     and matches(claim, f.value)), None)

    def _correct_percent(self, claim: NumberClaim, sentence: str, facts: list[Fact]) -> tuple[Fact, str] | None:
        """The one percentage fact this claim can mean, with replacement text; ``None`` when it is ambiguous."""
        candidates = [f for f in facts if f.kind in PERCENT_KINDS and f.value is not None]
        if not candidates:
            lowered = sentence.lower()
            mentioned = [c.name for c in self.table.columns
                         if norm(c.name).replace("_", " ") in lowered or (c.metric_name and c.metric_name.lower() in lowered)]
            pool = [f for f in self.bundle.facts if f.kind in PERCENT_KINDS and f.value is not None]
            if mentioned:
                pool = [f for f in pool if f.metric_column in mentioned] or pool
            labelled = [f for f in pool if f.label and re.search(rf"\b{re.escape(f.label.lower())}\b", lowered)]
            if labelled:
                pool = labelled
            else:
                pool = [f for f in pool if f.kind == FactKind.PERCENTAGE_CHANGE]
            candidates = pool
        if len(candidates) != 1:
            return None
        fact = candidates[0]
        assert fact.value is not None
        shown = format_value(abs(fact.value), FormattingType.PERCENTAGE, self.prefs)
        if claim.negative and fact.value < 0:
            shown = "-" + shown
        return fact, shown

    # --- direction and ranking -----------------------------------------------------------------------------

    def _direction_ok(self, sentence: str, facts: list[Fact]) -> bool:
        up, down, flat = bool(_INCREASE.search(sentence)), bool(_DECREASE.search(sentence)), bool(_STABLE.search(sentence))
        if (up + down + flat) != 1:
            return True  # no direction, or several (for example "rose, then fell"): nothing single to check
        directional = [f for f in facts if f.kind in DIRECTIONAL_KINDS and f.direction]
        if not directional:
            all_directional = [f for f in self.bundle.facts if f.kind in DIRECTIONAL_KINDS and f.direction]
            columns = {f.metric_column for f in all_directional}
            lowered = sentence.lower()
            mentioned = {c for c in columns if c and (norm(c).replace("_", " ") in lowered)}
            directional = [f for f in all_directional if not mentioned or f.metric_column in mentioned]
            if len({f.metric_column for f in directional}) != 1:
                return True  # cannot tell which measure the sentence is about
            if not any(f.kind == FactKind.TREND for f in directional):
                directional = [f for f in directional if f.kind != FactKind.TREND]
        directions = {f.direction for f in directional}
        if not directions:
            return True
        if up:
            return bool(directions & {"increase", "increasing"})
        if down:
            return bool(directions & {"decrease", "decreasing"})
        return bool(directions & {"no_change", "stable"})

    def _ranking_ok(self, sentence: str) -> bool:
        high, low = bool(_HIGHEST.search(sentence)), bool(_LOWEST.search(sentence))
        if high == low or not self.bundle.rankings:
            return True
        lowered = sentence.lower()
        for ranking in self.bundle.rankings:
            labels = {item.label for item in [*ranking.top, *ranking.bottom]}
            named = [label for label in labels if len(label) > 1 and re.search(rf"\b{re.escape(label.lower())}\b", lowered)]
            if len(named) != 1:
                continue
            items = ranking.top if high else ranking.bottom
            best = items[0].value if items else None
            winners = {item.label for item in items if item.value == best}
            if named[0] not in winners:
                return False
        return True


def finding_from_fact(fact: Fact, finding_type: FindingType, title: str) -> KeyFinding:
    return KeyFinding(
        title=title[:160], explanation=fact.statement, finding_type=finding_type, statement_type=StatementType.OBSERVED,
        supporting_value=format(fact.value, "f") if fact.value is not None else None,
        supporting_display=fact.display if fact.value is not None else None, supporting_column=fact.metric_column,
        supporting_rows=fact.rows[:50], fact_ids=[fact.id], source="backend",
    )
