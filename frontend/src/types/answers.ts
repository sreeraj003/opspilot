/**
 * Module 13: business answers. Every value arrives from the server as exact decimal text with a display string
 * the backend formatted; the browser never calculates or rounds an answer's numbers.
 */

export type AnswerStatus = "answered" | "no_data" | "insufficient_data";
export type ValidationStatus = "verified" | "corrected" | "deterministic";
export type Confidence = "high" | "medium" | "low";
export type FindingType = "metric" | "comparison" | "trend" | "ranking" | "distribution" | "observation" | "limitation";
export type CalcStatus = "ok" | "missing" | "undefined";
export type ChangeDirection = "increase" | "decrease" | "no_change" | "undefined";
export type TrendDirection = "increasing" | "decreasing" | "stable" | "fluctuating";

export interface DataLimitation {
  code: string;
  message: string;
  severity: "info" | "warning";
}

export interface KeyFinding {
  title: string;
  explanation: string;
  finding_type: FindingType;
  statement_type: "observed" | "interpretation";
  supporting_value: string | null;
  supporting_display: string | null;
  supporting_column: string | null;
  supporting_rows: number[];
  fact_ids: string[];
  verification: "verified" | "corrected";
  source: "model" | "backend";
}

export interface AnswerMetric {
  name: string;
  value: string | null;
  display_value: string;
  unit: string | null;
  formatting_type: string;
  source_column: string;
  calculation: "value" | "sum" | "average" | "minimum" | "maximum" | "count";
  label: string | null;
  supporting_rows: number[];
}

export interface AnswerComparison {
  metric: string;
  source_column: string;
  current_label: string;
  previous_label: string;
  current_value: string | null;
  previous_value: string | null;
  absolute_change: string | null;
  percentage_change: string | null;
  percentage_change_status: CalcStatus;
  direction: ChangeDirection;
  current_display: string;
  previous_display: string;
  absolute_change_display: string;
  percentage_change_display: string;
  supporting_rows: number[];
}

export interface DataPoint {
  label: string;
  value: string | null;
  display: string;
  row_index: number;
}

export interface PeriodChange {
  from_label: string;
  to_label: string;
  absolute_change: string;
  percentage_change: string | null;
  direction: ChangeDirection;
}

export interface AnswerTrend {
  metric: string;
  source_column: string;
  time_dimension: string;
  direction: TrendDirection;
  observations: string[];
  supporting_data_points: DataPoint[];
  notable_changes: PeriodChange[];
  overall_change: string | null;
  overall_percentage_change: string | null;
}

export interface RankedItem {
  rank: number;
  label: string;
  value: string;
  display: string;
  row_index: number;
}

export interface AnswerRanking {
  metric: string;
  source_column: string;
  dimension: string;
  top: RankedItem[];
  bottom: RankedItem[];
  complete: boolean;
  has_ties: boolean;
}

export interface ShareItem {
  label: string;
  value: string;
  share: string;
  display: string;
  share_display: string;
  row_index: number;
}

export interface AnswerDistribution {
  metric: string;
  source_column: string;
  dimension: string;
  total: string;
  total_display: string;
  items: ShareItem[];
  largest: ShareItem;
  smallest: ShareItem;
  top_share: string;
  top_three_share: string | null;
  category_count: number;
}

export interface ChartSuggestion {
  chart_type: "line" | "bar";
  x_column: string;
  y_column: string;
  reason: string;
}

export interface ValidationSummary {
  status: ValidationStatus;
  validated_findings: number;
  rejected_claims: number;
  corrected_claims: number;
  regenerated: boolean;
  issues: { code: string; location: string; action: "rejected" | "corrected" | "added" }[];
}

export interface AnswerFormatting {
  locale: string;
  currency: string | null;
  timezone: string;
}

export interface BusinessAnswer {
  answer_id: string;
  execution_id: string;
  original_question: string;
  answer_status: AnswerStatus;
  summary: string;
  direct_answer: string;
  key_findings: KeyFinding[];
  metrics: AnswerMetric[];
  comparisons: AnswerComparison[];
  trends: AnswerTrend[];
  rankings: AnswerRanking[];
  distributions: AnswerDistribution[];
  caveats: string[];
  data_limitations: DataLimitation[];
  confidence: Confidence;
  validation: ValidationSummary;
  chart: ChartSuggestion | null;
  formatting: AnswerFormatting;
  row_count: number;
  truncated: boolean;
  generated_at: string;
  provider: string | null;
  model: string | null;
  prompt_version: string;
}

export interface AnswerSource {
  execution_id: string;
  generation_id: string | null;
  query_hash: string | null;
  sql_visible: boolean;
}

export interface AnswerView {
  answer_id: string;
  execution_id: string;
  created_at: string;
  delivery: "delivered" | "withheld";
  delivery_message: string | null;
  answer: BusinessAnswer | null;
  source: AnswerSource;
  regenerated_from_id: string | null;
  regenerations_left: number;
}

export interface AnswerSummary {
  answer_id: string;
  execution_id: string;
  created_at: string;
  answer_status: AnswerStatus;
  validation_status: ValidationStatus;
  confidence: Confidence;
  provider: string | null;
  model: string | null;
  regenerated_from_id: string | null;
}

export interface AnswerList {
  execution_id: string;
  items: AnswerSummary[];
  regenerations_left: number;
}
