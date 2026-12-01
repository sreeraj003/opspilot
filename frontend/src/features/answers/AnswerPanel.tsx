import { Check, Copy, FileCode2, RefreshCw, Sparkles, TableProperties } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { SkeletonText } from "@/components/ui/Skeleton";
import { useAnswer, useExecutionAnswers, useGenerateAnswer, useRegenerateAnswer } from "@/features/answers/hooks";
import { ANSWER_STATUS, CHANGE, CONFIDENCE, TREND, VALIDATION, answerText } from "@/features/answers/labels";
import { ExportMenu } from "@/features/exports/ExportMenu";
import { usePermissions } from "@/features/permissions/permissionsContext";
import { SqlCode } from "@/features/sqlGeneration/SqlCode";
import type { AnswerView, BusinessAnswer } from "@/types/answers";
import type { QueryExecutionResult } from "@/types/queryExecution";
import { errorMessage } from "@/utils/errors";
import { formatDateTime } from "@/utils/format";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2" aria-label={title}>
      <h4 className="text-sm font-semibold text-fg">{title}</h4>
      {children}
    </section>
  );
}

function Findings({ answer }: { answer: BusinessAnswer }) {
  if (!answer.key_findings.length) return null;
  return (
    <Section title="Key findings">
      <ul className="space-y-2">
        {answer.key_findings.map((finding, index) => (
          <li key={index} className="rounded-md border border-line p-3">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-medium text-fg">{finding.title}</p>
              {finding.supporting_display && <Badge tone="accent">{finding.supporting_display}</Badge>}
              {finding.statement_type === "interpretation" && <Badge title="A plain-language reading of the facts, not a cause">Interpretation</Badge>}
              {finding.verification === "corrected" && <Badge tone="warning">Corrected</Badge>}
            </div>
            <p className="mt-1 text-sm text-fg-secondary">{finding.explanation}</p>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Metrics({ answer }: { answer: BusinessAnswer }) {
  if (!answer.metrics.length) return null;
  return (
    <Section title="Metrics">
      <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {answer.metrics.map((metric, index) => (
          <div key={index} className="rounded-md border border-line p-3">
            <dt className="text-xs text-fg-muted">
              {metric.name}
              {metric.label ? ` · ${metric.label}` : ""}
            </dt>
            <dd className="mt-0.5 text-lg font-semibold tabular-nums text-fg">{metric.display_value}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}

function Comparisons({ answer }: { answer: BusinessAnswer }) {
  if (!answer.comparisons.length) return null;
  return (
    <Section title="Comparisons">
      <ul className="space-y-2 text-sm">
        {answer.comparisons.map((comparison, index) => (
          <li key={index} className="rounded-md border border-line p-3">
            <p className="font-medium text-fg">{comparison.metric}</p>
            <p className="text-fg-secondary">
              {comparison.current_label}: <span className="tabular-nums">{comparison.current_display}</span> · {comparison.previous_label}:{" "}
              <span className="tabular-nums">{comparison.previous_display}</span>
            </p>
            <p className="text-fg-secondary">
              {CHANGE[comparison.direction]}: <span className="tabular-nums">{comparison.absolute_change_display}</span> (
              <span className="tabular-nums">{comparison.percentage_change_display}</span>)
            </p>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Trends({ answer }: { answer: BusinessAnswer }) {
  if (!answer.trends.length) return null;
  return (
    <Section title="Trends">
      <ul className="space-y-2 text-sm">
        {answer.trends.map((trend, index) => (
          <li key={index} className="rounded-md border border-line p-3">
            <div className="flex flex-wrap items-center gap-2">
              <p className="font-medium text-fg">
                {trend.metric} over {trend.time_dimension}
              </p>
              <Badge>{TREND[trend.direction]}</Badge>
            </div>
            <ul className="mt-1 list-disc space-y-0.5 pl-5 text-fg-secondary">
              {trend.observations.map((observation, i) => (
                <li key={i}>{observation}</li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Rankings({ answer }: { answer: BusinessAnswer }) {
  if (!answer.rankings.length) return null;
  return (
    <Section title="Rankings">
      {answer.rankings.map((ranking, index) => (
        <div key={index} className="rounded-md border border-line p-3 text-sm">
          <p className="font-medium text-fg">
            {ranking.metric} by {ranking.dimension}
          </p>
          {!ranking.complete && <p className="text-xs text-warning-text">Ranks the returned rows only; the result is incomplete.</p>}
          {ranking.has_ties && <p className="text-xs text-fg-muted">Some values are tied and share a rank.</p>}
          <ol className="mt-1 space-y-0.5 text-fg-secondary" aria-label={`Top ${ranking.dimension}`}>
            {ranking.top.map((item) => (
              <li key={`t${item.row_index}`}>
                {item.rank}. {item.label}: <span className="tabular-nums">{item.display}</span>
              </li>
            ))}
          </ol>
        </div>
      ))}
    </Section>
  );
}

function Distributions({ answer }: { answer: BusinessAnswer }) {
  if (!answer.distributions.length) return null;
  return (
    <Section title="Distribution">
      {answer.distributions.map((distribution, index) => (
        <div key={index} className="rounded-md border border-line p-3 text-sm">
          <p className="font-medium text-fg">
            {distribution.metric} by {distribution.dimension} (total <span className="tabular-nums">{distribution.total_display}</span>)
          </p>
          <ul className="mt-1 space-y-0.5 text-fg-secondary">
            {distribution.items.map((item) => (
              <li key={item.row_index}>
                {item.label}: <span className="tabular-nums">{item.display}</span> ({item.share_display})
              </li>
            ))}
          </ul>
        </div>
      ))}
    </Section>
  );
}

function CopyAnswer({ answer }: { answer: BusinessAnswer }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      size="sm"
      variant="secondary"
      onClick={async () => {
        try {
          await navigator.clipboard?.writeText(answerText(answer));
          setCopied(true);
        } catch {
          setCopied(false);
        }
      }}
    >
      {copied ? <Check aria-hidden="true" className="h-4 w-4" /> : <Copy aria-hidden="true" className="h-4 w-4" />}
      {copied ? "Copied" : "Copy answer"}
    </Button>
  );
}

function AnswerBody({
  view,
  answer,
  result,
  resultsAnchor,
  onRegenerate,
  regenerating,
}: {
  view: AnswerView;
  answer: BusinessAnswer;
  result: QueryExecutionResult;
  resultsAnchor: string;
  onRegenerate: () => void;
  regenerating: boolean;
}) {
  const [showSql, setShowSql] = useState(false);
  const confidence = CONFIDENCE[answer.confidence];
  const validation = VALIDATION[answer.validation.status];
  const canShowSql = view.source.sql_visible && Boolean(result.sql);
  const { hasPermission } = usePermissions();
  // A UI hint only: the server checks the export permissions and the data permission again for every export.
  const canExport = result.can_export && hasPermission("ai.sql.result.export");
  return (
    <div className="space-y-5" aria-label="Business answer" role="article">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={confidence.tone}>{confidence.label}</Badge>
        <Badge tone={validation.tone} title={validation.title}>
          {validation.label}
        </Badge>
        {answer.answer_status !== "answered" && <Badge tone="warning">{ANSWER_STATUS[answer.answer_status]}</Badge>}
      </div>

      <div className="space-y-2">
        <p className="text-base font-medium text-fg">{answer.direct_answer}</p>
        <p className="text-sm text-fg-secondary">{answer.summary}</p>
      </div>

      {answer.answer_status === "no_data" && (
        <Alert tone="info" title="No matching records">
          The query returned no rows for this question. That is not the same as a value of zero.
        </Alert>
      )}
      {answer.truncated && (
        <Alert tone="warning" title="Partial result">
          This answer describes only the {answer.row_count} rows that were returned. Totals, rankings and shares may differ for the full data.
        </Alert>
      )}

      <Findings answer={answer} />
      <Metrics answer={answer} />
      <Comparisons answer={answer} />
      <Trends answer={answer} />
      <Rankings answer={answer} />
      <Distributions answer={answer} />

      {answer.caveats.length > 0 && (
        <Section title="Caveats">
          <ul className="list-disc space-y-0.5 pl-5 text-sm text-fg-secondary">
            {answer.caveats.map((caveat, index) => (
              <li key={index}>{caveat}</li>
            ))}
          </ul>
        </Section>
      )}
      {answer.data_limitations.length > 0 && (
        <Section title="Data limitations">
          <div className="space-y-2">
            {answer.data_limitations.map((limitation) => (
              <Alert key={limitation.code} tone={limitation.severity === "warning" ? "warning" : "info"}>
                {limitation.message}
              </Alert>
            ))}
          </div>
        </Section>
      )}

      <div className="flex flex-wrap gap-2">
        <CopyAnswer answer={answer} />
        <Button size="sm" variant="secondary" onClick={onRegenerate} loading={regenerating} disabled={view.regenerations_left < 1}>
          <RefreshCw aria-hidden="true" className="h-4 w-4" /> Regenerate
        </Button>
        {canShowSql && (
          <Button size="sm" variant="secondary" aria-expanded={showSql} onClick={() => setShowSql((open) => !open)}>
            <FileCode2 aria-hidden="true" className="h-4 w-4" /> {showSql ? "Hide source query" : "View source query"}
          </Button>
        )}
        <a
          href={`#${resultsAnchor}`}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-surface px-2.5 text-xs font-medium text-fg-secondary shadow-xs hover:bg-surface-muted hover:text-fg"
        >
          <TableProperties aria-hidden="true" className="h-4 w-4" /> View results
        </a>
        {canExport && (
          <ExportMenu
            label="Export answer"
            choices={[
              { id: "answer-pdf", label: "This answer as PDF", request: { source_type: "answer", format: "pdf", answer_id: view.answer_id } },
              {
                id: "report-pdf",
                label: "Report with this answer as PDF",
                request: { source_type: "report", format: "pdf", execution_id: result.execution_id, answer_id: view.answer_id },
              },
            ]}
          />
        )}
      </div>
      <p className="text-xs text-fg-muted">
        {view.regenerations_left < 1 ? "No regenerations left for this result. " : `${view.regenerations_left} regeneration${view.regenerations_left === 1 ? "" : "s"} left. `}
        Generated {formatDateTime(answer.generated_at)}
        {answer.provider ? ` with ${answer.provider}${answer.model ? ` (${answer.model})` : ""}` : ""} · {answer.prompt_version}
      </p>
      {canShowSql && showSql && result.sql && <SqlCode sql={result.sql} label="Source query" />}
    </div>
  );
}

/**
 * Explains one delivered execution result in business language. The browser sends only the execution id; the
 * server reads the stored result, calculates every number and checks each statement against the data.
 */
export function AnswerPanel({ result, resultsAnchor }: { result: QueryExecutionResult; resultsAnchor: string }) {
  const history = useExecutionAnswers(result.execution_id);
  const [selected, setSelected] = useState<string>();
  const answerId = selected ?? history.data?.items[0]?.answer_id;
  const view = useAnswer(answerId);
  const generate = useGenerateAnswer();
  const regenerate = useRegenerateAnswer();
  const busy = generate.isPending || regenerate.isPending;
  const failure = generate.error ?? regenerate.error;

  const run = (action: Promise<AnswerView>) => void action.then((next) => setSelected(next.answer_id)).catch(() => undefined);
  const current = view.data;

  return (
    <section className="space-y-3 rounded-md border border-line p-4" aria-label="Answer">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-fg">
            <Sparkles aria-hidden="true" className="h-4 w-4 text-accent-text" /> Business answer
          </h3>
          <p className="text-xs text-fg-muted">Explained from this result. Every number is checked against the data before it is shown.</p>
        </div>
        {!current && !busy && !(answerId && view.isPending) && (
          <Button size="sm" onClick={() => run(generate.mutateAsync(result.execution_id))}>
            <Sparkles aria-hidden="true" className="h-4 w-4" /> Generate answer
          </Button>
        )}
      </div>

      {failure && <Alert tone="error">{errorMessage(failure, "The answer could not be generated.")}</Alert>}
      {view.isError && !busy && <Alert tone="error">{errorMessage(view.error, "The answer could not be loaded.")}</Alert>}

      {busy || (answerId && view.isPending) ? (
        <div role="status" aria-live="polite" className="space-y-2">
          <p className="text-sm text-fg-muted">{busy ? "Generating answer from the result…" : "Loading answer…"}</p>
          <SkeletonText lines={4} />
        </div>
      ) : current?.delivery === "withheld" ? (
        <Alert tone="warning" title="Answer withheld">
          {current.delivery_message ?? "This answer is no longer available to you."}
        </Alert>
      ) : current?.answer ? (
        <AnswerBody
          view={current}
          answer={current.answer}
          result={result}
          resultsAnchor={resultsAnchor}
          onRegenerate={() => run(regenerate.mutateAsync(current.answer_id))}
          regenerating={regenerate.isPending}
        />
      ) : null}
    </section>
  );
}
