import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { answerText } from "@/features/answers/labels";
import { ExecutionResultView } from "@/features/queryExecution/ExecutionResultView";
import { ANSWER_ID, REGENERATED_ID, makeAnswerList, makeAnswerView, makeBusinessAnswer } from "@/test/answerFixtures";
import { EXPORT_ID, makeExportJob, makeExportOptions } from "@/test/exportFixtures";
import { EXECUTION_ID, makeExecution, makeFailure } from "@/test/queryExecutionFixtures";
import { errorResponse, jsonResponse, makeCurrentUser, renderWithProviders, routeFetch } from "@/test/utils";
import type { QueryExecutionResult } from "@/types/queryExecution";

const answerer = makeCurrentUser({ permissions: ["ai.sql.execute", "ai.answer.generate"] });
const runnerOnly = makeCurrentUser({ permissions: ["ai.sql.execute"] });

const LIST = `GET /api/v1/ai/executions/${EXECUTION_ID}/answers`;
const GENERATE = "POST /api/v1/ai/answers/generate";
const DETAIL = `GET /api/v1/ai/answers/${ANSWER_ID}`;
const REGENERATE = `POST /api/v1/ai/answers/${ANSWER_ID}/regenerate`;

type Routes = Record<string, () => Response | Promise<Response>>;

function setup(routes: Routes = {}, result: QueryExecutionResult = makeExecution(), user = answerer) {
  const fetchImpl = routeFetch({ [LIST]: () => jsonResponse(makeAnswerList()), ...routes });
  renderWithProviders(<ExecutionResultView result={result} />, fetchImpl, user);
  return { fetchImpl, user: userEvent.setup() };
}

async function generated(routes: Routes = {}, result?: QueryExecutionResult) {
  const ctx = setup(routes, result);
  await ctx.user.click(await screen.findByRole("button", { name: /Generate answer/ }));
  const article = await screen.findByRole("article", { name: "Business answer" });
  return { ...ctx, article };
}

describe("answer panel", () => {
  it("sends only the execution id and shows the server's verified answer", async () => {
    const { fetchImpl, article } = await generated({ [GENERATE]: () => jsonResponse(makeAnswerView()) });
    const sent = fetchImpl.mock.calls.find(([input, init]) => init?.method === "POST" && String(input).endsWith("/answers/generate"))!;
    expect(JSON.parse(String(sent[1]?.body))).toEqual({ execution_id: EXECUTION_ID });
    expect(within(article).getByText("Revenue increased by 13.6% in 2026-11 compared with 2026-10.")).toBeInTheDocument();
    expect(within(article).getByText(/Revenue rose from/)).toBeInTheDocument();
    expect(within(article).getByText("High confidence")).toBeInTheDocument();
    expect(within(article).getByText("Verified against data")).toBeInTheDocument();
    const findings = within(article).getByRole("region", { name: "Key findings" });
    expect(within(findings).getByText("Revenue increased")).toBeInTheDocument();
    expect(within(findings).getByText("+13.6%")).toBeInTheDocument();
    const metrics = within(article).getByRole("region", { name: "Metrics" });
    expect(within(metrics).getByText("USD 267,000.10")).toBeInTheDocument(); // the backend's display text, unchanged
    const comparisons = within(article).getByRole("region", { name: "Comparisons" });
    expect(within(comparisons).getByText("USD 16,999.90")).toBeInTheDocument();
    expect(within(article).getByText("Figures cover the two months returned by the query.")).toBeInTheDocument();
  });

  it("shows a loading state until the server answers", async () => {
    let release: (r: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => (release = resolve));
    // After generating, the answer list refreshes and the latest answer is read by id.
    const { user } = setup({ [GENERATE]: () => pending, [DETAIL]: () => jsonResponse(makeAnswerView()) });
    await user.click(await screen.findByRole("button", { name: /Generate answer/ }));
    expect(await screen.findByText(/Generating answer from the result/)).toBeInTheDocument();
    expect(screen.queryByRole("article", { name: "Business answer" })).not.toBeInTheDocument();
    release(jsonResponse(makeAnswerView()));
    // The answer list then refreshes, so the article may re-render once; wait for the settled view.
    await waitFor(() => expect(screen.getByRole("article", { name: "Business answer" })).toBeInTheDocument());
  });

  it("shows server errors", async () => {
    const { user } = setup({
      [GENERATE]: () => errorResponse(409, "ANSWER_RESULT_UNAVAILABLE", "The result is no longer stored. Run the query again to get an answer."),
    });
    await user.click(await screen.findByRole("button", { name: /Generate answer/ }));
    expect(await screen.findByText(/no longer stored/)).toBeInTheDocument();
  });

  it("shows rate limits as a wait message", async () => {
    const { user } = setup({ [GENERATE]: () => errorResponse(429, "RATE_LIMITED", "Too many requests.") });
    await user.click(await screen.findByRole("button", { name: /Generate answer/ }));
    expect(await screen.findByText(/Too many attempts/)).toBeInTheDocument();
  });

  it("explains an empty result without calling it zero", async () => {
    const empty = makeExecution({ rows: [], row_count: 0, rows_received: 0, rows_returned: 0 });
    const view = makeAnswerView({}, {
      answer_status: "no_data",
      direct_answer: "No matching records were returned for this question.",
      summary: "The query ran successfully but returned no rows. This does not mean the value is zero.",
      key_findings: [],
      metrics: [],
      comparisons: [],
      caveats: [],
      chart: null,
      confidence: "low",
      validation: { status: "deterministic", validated_findings: 0, rejected_claims: 0, corrected_claims: 0, regenerated: false, issues: [] },
      data_limitations: [{ code: "empty_result", message: "The query returned no matching records.", severity: "warning" }],
      row_count: 0,
    });
    const { article } = await generated({ [GENERATE]: () => jsonResponse(view) }, empty);
    expect(within(article).getAllByText("No matching records").length).toBeGreaterThan(0);
    expect(within(article).getByText(/not the same as a value of zero/)).toBeInTheDocument();
    expect(within(article).getByText("Written from data only")).toBeInTheDocument();
    expect(within(article).queryByRole("figure")).not.toBeInTheDocument();
  });

  it("warns when the answer covers a truncated result", async () => {
    const view = makeAnswerView({}, {
      truncated: true,
      confidence: "medium",
      data_limitations: [
        {
          code: "truncated",
          message: "The result is incomplete: only 2 of 5000 rows are available. Totals, rankings and shares describe the available rows only.",
          severity: "warning",
        },
      ],
    });
    const { article } = await generated({ [GENERATE]: () => jsonResponse(view) }, makeExecution({ truncated: true, rows_received: 5000 }));
    expect(within(article).getByText("Partial result")).toBeInTheDocument();
    expect(within(article).getByText(/only 2 of 5000 rows/)).toBeInTheDocument();
    expect(within(article).getByText("Medium confidence")).toBeInTheDocument();
  });

  it("marks corrected answers and interpretations", async () => {
    const answer = makeBusinessAnswer();
    const view = makeAnswerView({}, {
      validation: { ...answer.validation, status: "corrected", corrected_claims: 1 },
      key_findings: [{ ...answer.key_findings[0]!, verification: "corrected", statement_type: "interpretation" }],
    });
    const { article } = await generated({ [GENERATE]: () => jsonResponse(view) });
    expect(within(article).getAllByText("Corrected").length).toBe(2);
    expect(within(article).getByText("Interpretation")).toBeInTheDocument();
  });

  it("copies the answer with its caveats", async () => {
    const { user, article } = await generated({ [GENERATE]: () => jsonResponse(makeAnswerView()) });
    await user.click(within(article).getByRole("button", { name: /Copy answer/ }));
    expect(await within(article).findByText("Copied")).toBeInTheDocument();
    const copied = await navigator.clipboard.readText();
    expect(copied).toBe(answerText(makeBusinessAnswer()));
    expect(copied).toContain("Caveats:");
  });

  it("regenerates and shows the new answer", async () => {
    const next = makeAnswerView({ answer_id: REGENERATED_ID, regenerated_from_id: ANSWER_ID, regenerations_left: 2 }, {
      direct_answer: "Revenue was higher in 2026-11 than in 2026-10.",
    });
    const { user, article, fetchImpl } = await generated({
      [GENERATE]: () => jsonResponse(makeAnswerView()),
      [REGENERATE]: () => jsonResponse(next),
    });
    expect(within(article).getByText("3 regenerations left.", { exact: false })).toBeInTheDocument();
    await user.click(within(article).getByRole("button", { name: /Regenerate/ }));
    expect(await screen.findByText("Revenue was higher in 2026-11 than in 2026-10.")).toBeInTheDocument();
    const sent = fetchImpl.mock.calls.find(([input]) => String(input).endsWith("/regenerate"))!;
    expect(JSON.parse(String(sent[1]?.body))).toEqual({});
  });

  it("disables regeneration when none are left", async () => {
    const { article } = await generated({ [GENERATE]: () => jsonResponse(makeAnswerView({ regenerations_left: 0 })) });
    expect(within(article).getByRole("button", { name: /Regenerate/ })).toBeDisabled();
    expect(within(article).getByText(/No regenerations left/)).toBeInTheDocument();
  });

  it("shows the source query only when the server allows SQL visibility", async () => {
    const hidden = await generated({ [GENERATE]: () => jsonResponse(makeAnswerView()) }, makeExecution({ sql: "SELECT 1", sql_visible: true }));
    expect(within(hidden.article).queryByRole("button", { name: /View source query/ })).not.toBeInTheDocument();
  });

  it("reveals the source query when visible", async () => {
    const view = makeAnswerView({ source: { ...makeAnswerView().source, sql_visible: true } });
    const { user, article } = await generated(
      { [GENERATE]: () => jsonResponse(view) },
      makeExecution({ sql: "SELECT month, revenue FROM sales", sql_visible: true }),
    );
    await user.click(within(article).getByRole("button", { name: /View source query/ }));
    expect(within(article).getByLabelText("Source query")).toHaveTextContent("SELECT month, revenue FROM sales");
    expect(within(article).getByRole("link", { name: /View results/ })).toHaveAttribute("href", `#execution-result-${EXECUTION_ID}`);
  });

  it("loads the latest stored answer for the execution", async () => {
    setup({
      [LIST]: () => jsonResponse(makeAnswerList([makeAnswerView()])),
      [DETAIL]: () => jsonResponse(makeAnswerView()),
    });
    expect(await screen.findByRole("article", { name: "Business answer" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Generate answer/ })).not.toBeInTheDocument();
  });

  it("shows a withheld answer without its content", async () => {
    setup({
      [LIST]: () => jsonResponse(makeAnswerList([makeAnswerView()])),
      [DETAIL]: () =>
        jsonResponse(makeAnswerView({ delivery: "withheld", answer: null, delivery_message: "Your data permissions changed since this answer was made." })),
    });
    expect(await screen.findByText("Answer withheld")).toBeInTheDocument();
    expect(screen.getByText(/permissions changed/)).toBeInTheDocument();
    expect(screen.queryByText(/Revenue increased/)).not.toBeInTheDocument();
  });

  it("offers no answer without the permission or for undelivered results", async () => {
    const { fetchImpl } = setup({}, makeExecution(), runnerOnly);
    await screen.findByRole("table", { name: "Query result" });
    expect(screen.queryByRole("region", { name: "Answer" })).not.toBeInTheDocument();
    expect(fetchImpl.mock.calls.some(([input]) => String(input).includes("/answers"))).toBe(false);
  });

  it("offers no answer for a failed execution", async () => {
    setup({}, makeFailure());
    await screen.findByText("Failed");
    expect(screen.queryByRole("button", { name: /Generate answer/ })).not.toBeInTheDocument();
  });

  it("offers no answer for another user's execution", async () => {
    setup({}, makeExecution({ is_own: false }));
    await screen.findByRole("table", { name: "Query result" });
    await waitFor(() => expect(screen.queryByRole("region", { name: "Answer" })).not.toBeInTheDocument());
  });

  it("exports the answer as a PDF by id when the user may export", async () => {
    const exporter = makeCurrentUser({ permissions: ["ai.sql.execute", "ai.answer.generate", "ai.sql.result.export"] });
    const fetchImpl = routeFetch({
      [LIST]: () => jsonResponse(makeAnswerList()),
      [GENERATE]: () => jsonResponse(makeAnswerView()),
      "GET /api/v1/exports/options": () => jsonResponse(makeExportOptions()),
      "POST /api/v1/exports": () => jsonResponse(makeExportJob({ status: "pending", processing_mode: "background", downloadable: false, cancellable: true }), 202),
      [`GET /api/v1/exports/${EXPORT_ID}`]: () => jsonResponse(makeExportJob({ status: "running", downloadable: false })),
    });
    renderWithProviders(<ExecutionResultView result={makeExecution({ can_export: true })} />, fetchImpl, exporter);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Generate answer/ }));
    const article = await screen.findByRole("article", { name: "Business answer" });
    await user.click(await within(article).findByRole("button", { name: /Export answer/ }));
    await user.click(await screen.findByRole("menuitem", { name: "This answer as PDF" }));
    await waitFor(() => expect(fetchImpl.mock.calls.some(([url, init]) => init?.method === "POST" && String(url).endsWith("/api/v1/exports"))).toBe(true));
    const sent = fetchImpl.mock.calls.find(([url, init]) => init?.method === "POST" && String(url).endsWith("/api/v1/exports"))!;
    expect(JSON.parse(String(sent[1]?.body))).toEqual({ source_type: "answer", format: "pdf", answer_id: ANSWER_ID });
  });

  it("offers no answer export without the export permission", async () => {
    const { article } = await generated({ [GENERATE]: () => jsonResponse(makeAnswerView()) }, makeExecution({ can_export: true }));
    expect(within(article).queryByRole("button", { name: /Export answer/ })).not.toBeInTheDocument();
  });
});
