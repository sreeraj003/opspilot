import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { formatCell } from "@/features/queryExecution/labels";
import { makeExportOptions } from "@/test/exportFixtures";
import { EXECUTION_ID, makeExecution, makeFailure, makePage, makeSummary } from "@/test/queryExecutionFixtures";
import { GENERATION_ID, makeGeneration, makeUnderstanding } from "@/test/sqlGenerationFixtures";
import { APPROVAL_ID, makeApproval, makeValidation } from "@/test/sqlSecurityFixtures";
import { makeOptions } from "@/test/understandingFixtures";
import { errorResponse, jsonResponse, makeCurrentUser, renderRoute, routeFetch } from "@/test/utils";

const runner = makeCurrentUser({ permissions: ["ai.question.understand", "ai.sql.generate", "ai.sql.validate", "ai.sql.execute"] });
const exporter = makeCurrentUser({
  permissions: ["ai.question.understand", "ai.sql.generate", "ai.sql.validate", "ai.sql.execute", "ai.sql.result.export"],
});
const auditor = makeCurrentUser({ permissions: ["ai.sql.execute", "ai.sql.execution.read_all"] });
const noExecute = makeCurrentUser({ permissions: ["ai.sql.generate"] });

const EXECUTE = `POST /api/v1/ai/sql/approvals/${APPROVAL_ID}/execute`;
const DETAIL = `GET /api/v1/ai/sql/executions/${EXECUTION_ID}`;

function api(overrides: Record<string, () => Response | Promise<Response>> = {}) {
  return routeFetch({
    "GET /api/v1/ai/understand/options": () => jsonResponse(makeOptions()),
    "POST /api/v1/ai/understand": () => jsonResponse(makeUnderstanding()),
    "POST /api/v1/ai/sql/generate": () => jsonResponse(makeGeneration()),
    [`POST /api/v1/ai/sql/generations/${GENERATION_ID}/validate`]: () => jsonResponse(makeValidation()),
    [`GET /api/v1/ai/sql/approvals/${APPROVAL_ID}`]: () => jsonResponse(makeApproval()),
    ...overrides,
  });
}

async function approve() {
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText(/Business question/), "Revenue by month");
  await user.click(screen.getByRole("button", { name: "Generate SQL" }));
  const security = await screen.findByRole("region", { name: "Security validation" });
  await user.click(within(security).getByRole("button", { name: "Validate SQL" }));
  const panel = await screen.findByRole("region", { name: "Query execution" });
  return { user, panel };
}

describe("query execution", () => {
  it("runs an approval by id only and shows the server's result", async () => {
    const fetchImpl = api({ [EXECUTE]: () => jsonResponse(makeExecution()), [DETAIL]: () => jsonResponse(makeExecution()) });
    renderRoute("/admin/sql-generation", fetchImpl, runner);
    const { user, panel } = await approve();
    expect(within(panel).getByText("Awaiting execution")).toBeInTheDocument();
    expect(within(panel).queryByRole("table")).not.toBeInTheDocument();

    await user.click(within(panel).getByRole("button", { name: /Run query/ }));
    const table = await within(panel).findByRole("table", { name: "Query result" });
    expect(within(panel).getByText("Succeeded")).toBeInTheDocument();
    expect(within(panel).getByText("2 rows")).toBeInTheDocument();
    expect(within(table).getByText("month")).toBeInTheDocument();
    expect(within(table).getByText("125,000.10")).toBeInTheDocument(); // exact decimal, grouped, not rounded
    const sent = fetchImpl.mock.calls.find(([input, init]) => init?.method === "POST" && String(input).endsWith("/execute"))!;
    expect(JSON.parse(String(sent[1]?.body))).toEqual({});
    expect(within(panel).queryByText("Executed SQL")).not.toBeInTheDocument(); // no SQL view permission
  });

  it("never shows success before the server confirms it", async () => {
    let release: (r: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => (release = resolve));
    renderRoute("/admin/sql-generation", api({ [EXECUTE]: () => pending }), runner);
    const { user, panel } = await approve();
    await user.click(within(panel).getByRole("button", { name: /Run query/ }));
    expect(await within(panel).findByText("Executing")).toBeInTheDocument();
    expect(within(panel).queryByText("Succeeded")).not.toBeInTheDocument();
    expect(within(panel).queryByRole("table")).not.toBeInTheDocument();
    release(jsonResponse(makeFailure()));
    expect(await within(panel).findByText("Failed")).toBeInTheDocument();
    expect(within(panel).getByText(/could not be reached/)).toBeInTheDocument();
  });

  it("shows an empty result state", async () => {
    const empty = makeExecution({ rows: [], row_count: 0, rows_received: 0, rows_returned: 0 });
    renderRoute("/admin/sql-generation", api({ [EXECUTE]: () => jsonResponse(empty), [DETAIL]: () => jsonResponse(empty) }), runner);
    const { user, panel } = await approve();
    await user.click(within(panel).getByRole("button", { name: /Run query/ }));
    expect(await within(panel).findByText("No rows")).toBeInTheDocument();
  });

  it("warns about truncated results", async () => {
    const partial = makeExecution({ truncated: true, rows_received: 5000, truncation_reasons: ["row_limit"] });
    renderRoute("/admin/sql-generation", api({ [EXECUTE]: () => jsonResponse(partial), [DETAIL]: () => jsonResponse(partial) }), runner);
    const { user, panel } = await approve();
    await user.click(within(panel).getByRole("button", { name: /Run query/ }));
    expect(await within(panel).findByText("Partial result")).toBeInTheDocument();
    expect(within(panel).getByText(/Showing 2 of 5000 rows/)).toBeInTheDocument();
  });

  it("explains an unknown outcome without claiming failure or success", async () => {
    const unknown = makeFailure({
      status: "outcome_unknown",
      outcome_known: false,
      error: { category: "outcome_unknown", message: "The connection to the company API was lost after the query was sent." },
    });
    renderRoute("/admin/sql-generation", api({ [EXECUTE]: () => jsonResponse(unknown), [DETAIL]: () => jsonResponse(unknown) }), runner);
    const { user, panel } = await approve();
    await user.click(within(panel).getByRole("button", { name: /Run query/ }));
    expect(await within(panel).findAllByText("Outcome unknown")).not.toHaveLength(0);
    expect(within(panel).getByText(/not retried automatically/)).toBeInTheDocument();
  });

  it("shows server errors and offers no run without permission", async () => {
    renderRoute(
      "/admin/sql-generation",
      api({ [EXECUTE]: () => errorResponse(429, "SQL_EXECUTION_CONCURRENCY_LIMIT", "You already have the maximum number of queries running.") }),
      runner,
    );
    const { user, panel } = await approve();
    await user.click(within(panel).getByRole("button", { name: /Run query/ }));
    expect(await within(panel).findByText(/maximum number of queries running/)).toBeInTheDocument();
  });

  it("hides the run action without ai.sql.execute", async () => {
    renderRoute("/admin/sql-generation", api(), makeCurrentUser({ permissions: ["ai.question.understand", "ai.sql.generate", "ai.sql.validate"] }));
    const { panel } = await approve();
    expect(within(panel).queryByRole("button", { name: /Run query/ })).not.toBeInTheDocument();
  });

  it("shows SQL only when the server returns it and export only when permitted", async () => {
    const visible = makeExecution({ sql: "SELECT 1 AS x", sql_visible: true, can_export: true });
    renderRoute(
      "/admin/sql-generation",
      api({
        [EXECUTE]: () => jsonResponse(visible),
        [DETAIL]: () => jsonResponse(visible),
        "GET /api/v1/exports/options": () => jsonResponse(makeExportOptions()),
      }),
      exporter,
    );
    const { user, panel } = await approve();
    await user.click(within(panel).getByRole("button", { name: /Run query/ }));
    expect(await within(panel).findByLabelText("Executed SQL")).toHaveTextContent("SELECT 1 AS x");
    await user.click(await within(panel).findByRole("button", { name: /^Export/ }));
    for (const name of ["Result data as CSV", "Result data as Excel", "Result data as PDF", "Full report as PDF"]) {
      expect(screen.getByRole("menuitem", { name })).toBeInTheDocument();
    }
  });
});

describe("execution history", () => {
  it("lists own executions with status, duration and rows, linking to the detail", async () => {
    const page = makePage([makeSummary(), makeSummary({ execution_id: "a1a1a1a1-a1a1-4a1a-8a1a-a1a1a1a1a1a1", status: "timed_out", outcome_known: false, rows_returned: null, duration_ms: 30000 })]);
    const fetchImpl = routeFetch({ "GET /api/v1/ai/sql/executions": () => jsonResponse(page) });
    renderRoute("/admin/sql-executions", fetchImpl, runner);
    const table = await screen.findByRole("table");
    expect(within(table).getByText("Succeeded")).toBeInTheDocument();
    expect(within(table).getByText("Timed out")).toBeInTheDocument();
    expect(within(table).getByText("120 ms")).toBeInTheDocument();
    expect(within(table).getAllByRole("link")[0]).toHaveAttribute("href", `/admin/sql-executions/${EXECUTION_ID}`);
    expect(screen.queryByLabelText("Whose executions")).not.toBeInTheDocument();
    expect(screen.queryByText(/SELECT/)).not.toBeInTheDocument();
  });

  it("filters by status", async () => {
    const fetchImpl = routeFetch({ "GET /api/v1/ai/sql/executions": () => jsonResponse(makePage([makeSummary()])) });
    renderRoute("/admin/sql-executions", fetchImpl, runner);
    await screen.findByRole("table");
    await userEvent.setup().selectOptions(screen.getByLabelText("Filter by status"), "failed");
    await waitFor(() => expect(fetchImpl.mock.calls.some(([input]) => String(input).includes("status=failed"))).toBe(true));
  });

  it("lets auditors list everyone's executions without links to others' results", async () => {
    const other = makeSummary({ is_own: false, requested_by: { user_id: "u", full_name: "Asha Analyst", email: "a@example.com" } });
    const fetchImpl = routeFetch({ "GET /api/v1/ai/sql/executions": () => jsonResponse(makePage([other])) });
    renderRoute("/admin/sql-executions", fetchImpl, auditor);
    await screen.findByRole("table");
    await userEvent.setup().selectOptions(screen.getByLabelText("Whose executions"), "all");
    expect(await screen.findByText("Asha Analyst")).toBeInTheDocument();
    expect(within(screen.getByRole("table")).queryByRole("link")).not.toBeInTheDocument();
    expect(fetchImpl.mock.calls.some(([input]) => String(input).includes("scope=all"))).toBe(true);
  });

  it("shows a not-found error for executions the user cannot open", async () => {
    renderRoute(
      `/admin/sql-executions/${EXECUTION_ID}`,
      routeFetch({ [DETAIL]: () => errorResponse(404, "SQL_EXECUTION_NOT_FOUND", "The execution was not found.") }),
      runner,
    );
    expect(await screen.findByText("The execution was not found.")).toBeInTheDocument();
  });

  it("is not reachable without ai.sql.execute", async () => {
    renderRoute("/admin/sql-executions", routeFetch({}), noExecute);
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Query executions" })).not.toBeInTheDocument());
  });
});

describe("cell formatting", () => {
  const col = (data_type: string, timezone: "utc" | "naive" | null = null) =>
    ({ name: "c", data_type, nullable: true, timezone, type_source: "inferred" }) as never;
  it("keeps exact numbers and dates", () => {
    expect(formatCell("12345678901234567890.123", col("decimal"), "en-US")).toBe("12,345,678,901,234,567,890.123");
    expect(formatCell("9007199254740993", col("integer"), "en-US")).toBe("9,007,199,254,740,993");
    expect(formatCell(1500, col("integer"), "en-US")).toBe("1,500");
    expect(formatCell(null, col("string"))).toBe("—");
    expect(formatCell("2026-10-01", col("date"), "en-US")).toBe("Oct 1, 2026");
    expect(formatCell("2026-10-01T04:30:00Z", col("datetime", "utc"), "en-US")).toMatch(/Oct 1, 2026.*4:30:00.*UTC/);
    expect(formatCell(true, col("boolean"))).toBe("true");
  });
});
