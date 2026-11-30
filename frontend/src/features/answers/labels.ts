import type { Tone } from "@/components/ui/tones";
import type { AnswerStatus, BusinessAnswer, ChangeDirection, Confidence, TrendDirection, ValidationStatus } from "@/types/answers";

export const CONFIDENCE: Record<Confidence, { tone: Tone; label: string }> = {
  high: { tone: "success", label: "High confidence" },
  medium: { tone: "warning", label: "Medium confidence" },
  low: { tone: "danger", label: "Low confidence" },
};

export const VALIDATION: Record<ValidationStatus, { tone: Tone; label: string; title: string }> = {
  verified: { tone: "success", label: "Verified against data", title: "Every statement matched the query result." },
  corrected: {
    tone: "warning",
    label: "Corrected",
    title: "Statements the data did not support were corrected or removed before the answer was shown.",
  },
  deterministic: { tone: "neutral", label: "Written from data only", title: "Written by OpsPilot from the result without the AI model." },
};

export const ANSWER_STATUS: Record<AnswerStatus, string> = {
  answered: "Answered",
  no_data: "No matching records",
  insufficient_data: "Not enough data",
};

export const TREND: Record<TrendDirection, string> = {
  increasing: "Increasing",
  decreasing: "Decreasing",
  stable: "Stable",
  fluctuating: "Fluctuating",
};

export const CHANGE: Record<ChangeDirection, string> = {
  increase: "Increase",
  decrease: "Decrease",
  no_change: "No change",
  undefined: "Not calculable",
};

/** Plain text for the clipboard: the answer exactly as shown, with its caveats and limitations. */
export function answerText(answer: BusinessAnswer): string {
  const lines = [answer.direct_answer, "", answer.summary];
  if (answer.key_findings.length) {
    lines.push("", "Key findings:");
    for (const finding of answer.key_findings) lines.push(`- ${finding.title}: ${finding.explanation}`);
  }
  if (answer.metrics.length) {
    lines.push("", "Metrics:");
    for (const metric of answer.metrics) lines.push(`- ${metric.label ? `${metric.name} (${metric.label})` : metric.name}: ${metric.display_value}`);
  }
  if (answer.caveats.length) {
    lines.push("", "Caveats:");
    for (const caveat of answer.caveats) lines.push(`- ${caveat}`);
  }
  if (answer.data_limitations.length) {
    lines.push("", "Data limitations:");
    for (const limitation of answer.data_limitations) lines.push(`- ${limitation.message}`);
  }
  return lines.join("\n");
}
