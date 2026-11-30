import { EXECUTION_ID } from "@/test/queryExecutionFixtures";
import { GENERATION_ID } from "@/test/sqlGenerationFixtures";
import { QUERY_HASH } from "@/test/sqlSecurityFixtures";
import type { AnswerList, AnswerView, BusinessAnswer } from "@/types/answers";

export const ANSWER_ID = "abababab-abab-4bab-8bab-abababababab";
export const REGENERATED_ID = "cdcdcdcd-cdcd-4dcd-8dcd-cdcdcdcdcdcd";

export function makeBusinessAnswer(overrides: Partial<BusinessAnswer> = {}): BusinessAnswer {
  return {
    answer_id: ANSWER_ID,
    execution_id: EXECUTION_ID,
    original_question: "Revenue by month",
    answer_status: "answered",
    summary: "Revenue rose from USD 125,000.10 in 2026-10 to USD 142,000.00 in 2026-11.",
    direct_answer: "Revenue increased by 13.6% in 2026-11 compared with 2026-10.",
    key_findings: [
      {
        title: "Revenue increased",
        explanation: "Revenue was USD 142,000.00 in 2026-11, up from USD 125,000.10.",
        finding_type: "comparison",
        statement_type: "observed",
        supporting_value: "13.60",
        supporting_display: "+13.6%",
        supporting_column: "revenue",
        supporting_rows: [0, 1],
        fact_ids: ["F3"],
        verification: "verified",
        source: "model",
      },
    ],
    metrics: [
      {
        name: "Total revenue",
        value: "267000.10",
        display_value: "USD 267,000.10",
        unit: "USD",
        formatting_type: "currency",
        source_column: "revenue",
        calculation: "sum",
        label: null,
        supporting_rows: [0, 1],
      },
    ],
    comparisons: [
      {
        metric: "revenue",
        source_column: "revenue",
        current_label: "2026-11",
        previous_label: "2026-10",
        current_value: "142000",
        previous_value: "125000.10",
        absolute_change: "16999.90",
        percentage_change: "13.60",
        percentage_change_status: "ok",
        direction: "increase",
        current_display: "USD 142,000.00",
        previous_display: "USD 125,000.10",
        absolute_change_display: "USD 16,999.90",
        percentage_change_display: "+13.6%",
        supporting_rows: [0, 1],
      },
    ],
    trends: [],
    rankings: [],
    distributions: [],
    caveats: ["Figures cover the two months returned by the query."],
    data_limitations: [],
    confidence: "high",
    validation: { status: "verified", validated_findings: 1, rejected_claims: 0, corrected_claims: 0, regenerated: false, issues: [] },
    chart: { chart_type: "line", x_column: "month", y_column: "revenue", reason: "A metric over time." },
    formatting: { locale: "en-US", currency: "USD", timezone: "UTC" },
    row_count: 2,
    truncated: false,
    generated_at: "2026-11-27T10:02:00Z",
    provider: "nvidia",
    model: "test-model",
    prompt_version: "answer-generation-v1",
    ...overrides,
  };
}

export function makeAnswerView(overrides: Partial<AnswerView> = {}, answer: Partial<BusinessAnswer> = {}): AnswerView {
  const id = overrides.answer_id ?? ANSWER_ID;
  return {
    answer_id: id,
    execution_id: EXECUTION_ID,
    created_at: "2026-11-27T10:02:00Z",
    delivery: "delivered",
    delivery_message: null,
    answer: makeBusinessAnswer({ answer_id: id, ...answer }),
    source: { execution_id: EXECUTION_ID, generation_id: GENERATION_ID, query_hash: QUERY_HASH, sql_visible: false },
    regenerated_from_id: null,
    regenerations_left: 3,
    ...overrides,
  };
}

export function makeAnswerList(items: AnswerView[] = [], regenerationsLeft = 3): AnswerList {
  return {
    execution_id: EXECUTION_ID,
    regenerations_left: regenerationsLeft,
    items: items.map((view) => ({
      answer_id: view.answer_id,
      execution_id: view.execution_id,
      created_at: view.created_at,
      answer_status: view.answer?.answer_status ?? "answered",
      validation_status: view.answer?.validation.status ?? "verified",
      confidence: view.answer?.confidence ?? "high",
      provider: view.answer?.provider ?? null,
      model: view.answer?.model ?? null,
      regenerated_from_id: view.regenerated_from_id,
    })),
  };
}
