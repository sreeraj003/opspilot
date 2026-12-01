import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ExecutionResultView } from "@/features/queryExecution/ExecutionResultView";
import { makeExportJob, makeExportOptions } from "@/test/exportFixtures";
import { EXECUTION_ID } from "@/test/queryExecutionFixtures";
import { makeGeneration } from "@/test/sqlGenerationFixtures";
import { makeOptions } from "@/test/understandingFixtures";
import { errorResponse, jsonResponse, makeCurrentUser, renderRoute, renderWithProviders, routeFetch } from "@/test/utils";
import {
  DRILL_INTENT_ID,
  SAVED_ID,
  makeBarConfig,
  makeDrillOptions,
  makeDrillView,
  makeKpiConfig,
  makeLineConfig,
  makeRegionResult,
  makeSavedList,
  makeSavedView,
  makeTwoSeriesConfig,
  makeVisualizationSet,
} from "@/test/visualizationFixtures";
import type { QueryExecutionResult } from "@/types/queryExecution";

const viewer = makeCurrentUser({ permissions: ["ai.sql.execute", "ai.visualization.use"] });
const driller = makeCurrentUser({ permissions: ["ai.sql.execute", "ai.visualization.use", "ai.sql.generate", "ai.question.understand"] });

const GENERATE = "POST /api/v1/ai/visualizations/generate";
const LIST = `GET /api/v1/ai/executions/${EXECUTION_ID}/visualizations`;
const SAVE = "POST /api/v1/ai/visualizations";
const SAVED = `GET /api/v1/ai/visualizations/${SAVED_ID}`;
const PATCH = `PATCH /api/v1/ai/visualizations/${SAVED_ID}`;
const DELETE = `DELETE /api/v1/ai/visualizations/${SAVED_ID}`;
const OPTIONS = "POST /api/v1/ai/visualizations/drilldown/options";
const DRILL = "POST /api/v1/ai/visualizations/drilldown";

type Routes = Record<string, (init?: RequestInit) => Response | Promise<Response>>;

function setup(routes: Routes = {}, result: QueryExecutionResult = makeRegionResult(), user = viewer) {
  const fetchImpl = routeFetch({
    [GENERATE]: () => jsonResponse(makeVisualizationSet()),
    [LIST]: () => jsonResponse(makeSavedList()),
    ...routes,
  });
  renderWithProviders(<ExecutionResultView result={result} />, fetchImpl, user);
  return { fetchImpl, user: userEvent.setup() };
}

const panel = () => screen.findByRole("region", { name: "Visualizations" });

function body(fetchImpl: ReturnType<typeof routeFetch>, method: string, suffix: string): unknown {
  const call = fetchImpl.mock.calls.find(([url, init]) => String(url).endsWith(suffix) && (init?.method ?? "GET") === method);
  return call ? JSON.parse(String(call[1]?.body)) : undefined;
}

describe("VisualizationPanel", () => {
  it("draws the recommended chart from the delivered rows and sends only the execution id", async () => {
    const { fetchImpl } = setup();
    const section = await panel();
    const figure = await within(section).findByRole("figure", { name: "Revenue by region" });
    expect(figure).toHaveAttribute("data-chart-type", "bar");
    expect(within(figure).getByText("Compares revenue across regions.")).toBeInTheDocument();
    expect(body(fetchImpl, "POST", "/visualizations/generate")).toEqual({ execution_id: EXECUTION_ID });
    expect(within(section).getByText(/do not run a new query or change anyone's data access/)).toBeInTheDocument();
  });

  it("is not shown without the visualization permission or for another user's result", async () => {
    const fetchImpl = routeFetch({});
    renderWithProviders(<ExecutionResultView result={makeRegionResult()} />, fetchImpl, makeCurrentUser({ permissions: ["ai.sql.execute"] }));
    renderWithProviders(<ExecutionResultView result={makeRegionResult({ is_own: false })} />, fetchImpl, viewer);
    expect(await screen.findAllByRole("table", { name: "Query result" })).toHaveLength(2);
    expect(screen.queryByRole("region", { name: "Visualizations" })).not.toBeInTheDocument();
    expect(fetchImpl.mock.calls.some(([url]) => String(url).includes("visualizations"))).toBe(false);
  });

  it("shows the table view with exact values and no value for missing cells", async () => {
    const { user } = setup();
    const figure = await within(await panel()).findByRole("figure", { name: "Revenue by region" });
    await user.click(within(figure).getByRole("button", { name: "Show table" }));
    const table = within(figure).getByRole("table", { name: "Revenue by region data" });
    const rows = within(table).getAllByRole("row");
    expect(rows.map((row) => row.textContent)).toEqual(["regionrevenue", "Kerala125,000.50", "Goa42,000.00", "DelhiNo value"]);
  });

  it("filters categories locally without another request", async () => {
    const { user, fetchImpl } = setup();
    const figure = await within(await panel()).findByRole("figure", { name: "Revenue by region" });
    const calls = fetchImpl.mock.calls.length;
    await user.click(within(figure).getByRole("button", { name: "Categories" }));
    await user.click(within(figure).getByRole("checkbox", { name: "Goa" }));
    await user.click(within(figure).getByRole("button", { name: "Show table" }));
    const table = within(figure).getByRole("table", { name: "Revenue by region data" });
    expect(within(table).queryByText("Goa")).not.toBeInTheDocument();
    expect(within(figure).getByRole("button", { name: "Categories (2 of 3)" })).toBeInTheDocument();
    expect(fetchImpl.mock.calls.length).toBe(calls);
  });

  it("switches chart type among the suitable alternatives", async () => {
    const { user } = setup();
    const figure = await within(await panel()).findByRole("figure", { name: "Revenue by region" });
    const select = within(figure).getByRole("combobox", { name: "Chart type" });
    expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual(["Bar chart", "Donut chart", "Table"]);
    await user.selectOptions(select, "donut");
    expect(figure).toHaveAttribute("data-chart-type", "donut");
    expect(within(figure).getByRole("list", { name: "Legend" })).toHaveTextContent("KeralaGoa");
  });

  it("toggles series from the legend but keeps one visible", async () => {
    const { user } = setup({ [GENERATE]: () => jsonResponse(makeVisualizationSet({ visualizations: [makeTwoSeriesConfig()] })) });
    const figure = await within(await panel()).findByRole("figure", { name: "Revenue and orders by region" });
    const legend = within(figure).getByRole("list", { name: "Legend" });
    const orders = within(legend).getByRole("button", { name: "Orders" });
    await user.click(orders);
    expect(orders).toHaveAttribute("aria-pressed", "false");
    const revenue = within(legend).getByRole("button", { name: "Revenue" });
    await user.click(revenue);
    expect(revenue).toHaveAttribute("aria-pressed", "true");
  });

  it("shows key figures, partial-result and empty states", async () => {
    setup({
      [GENERATE]: () =>
        jsonResponse(makeVisualizationSet({ visualizations: [makeKpiConfig()], truncation_notice: "Partial result: 3 of 10 rows.", result_complete: false })),
    });
    const section = await panel();
    expect(await within(section).findByRole("group", { name: "Revenue" })).toHaveTextContent("125,000.50");
    expect(within(section).getByText("Partial result: 3 of 10 rows.")).toBeInTheDocument();
  });

  it("explains an empty result instead of drawing zeros", async () => {
    setup({ [GENERATE]: () => jsonResponse(makeVisualizationSet({ status: "empty", visualizations: [], message: "No rows were returned. That is not the same as zero." })) });
    expect(await within(await panel()).findByText(/not the same as zero/)).toBeInTheDocument();
  });

  it("shows server errors", async () => {
    setup({ [GENERATE]: () => errorResponse(409, "VISUALIZATION_RESULT_UNAVAILABLE", "The result is no longer available.") });
    expect(await within(await panel()).findByText("The result is no longer available.")).toBeInTheDocument();
  });

  it("offers more views behind a toggle", async () => {
    const line = makeLineConfig({ visualization_id: "19191919-1919-4919-8919-191919191919", metadata: { ...makeLineConfig().metadata, primary: false } });
    const { user } = setup({ [GENERATE]: () => jsonResponse(makeVisualizationSet({ visualizations: [makeBarConfig(), line] })) });
    const section = await panel();
    await user.click(await within(section).findByRole("button", { name: "More views (1)" }));
    expect(within(section).getByRole("figure", { name: "Revenue by month" })).toBeInTheDocument();
  });

  it("saves the configuration only, never rows", async () => {
    const { user, fetchImpl } = setup({ [SAVE]: () => jsonResponse(makeSavedView(), 201) });
    const figure = await within(await panel()).findByRole("figure", { name: "Revenue by region" });
    await user.click(within(figure).getByRole("button", { name: "Save" }));
    const dialog = await screen.findByRole("dialog", { name: "Save visualization" });
    await user.clear(within(dialog).getByRole("textbox", { name: "Title" }));
    await user.type(within(dialog).getByRole("textbox", { name: "Title" }), "Regional revenue");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Save visualization" })).not.toBeInTheDocument());
    const sent = body(fetchImpl, "POST", "/api/v1/ai/visualizations") as { execution_id: string; config: Record<string, unknown> };
    expect(sent.execution_id).toBe(EXECUTION_ID);
    expect(sent.config.title).toBe("Regional revenue");
    expect(JSON.stringify(sent)).not.toContain("Kerala");
    expect(sent.config).not.toHaveProperty("rows");
  });

  it("opens, updates and deletes saved visualizations", async () => {
    const summary = { ...makeSavedView() } as Record<string, unknown>;
    for (const key of ["delivery", "delivery_message", "config", "data_notice", "data_as_of"]) delete summary[key];
    const { user, fetchImpl } = setup({
      [LIST]: () => jsonResponse(makeSavedList([summary as never])),
      [SAVED]: () => jsonResponse(makeSavedView()),
      [PATCH]: () => jsonResponse(makeSavedView({ updated_at: "2026-11-27T10:05:00Z" })),
      [DELETE]: () => new Response(null, { status: 204 }),
    });
    const saved = await screen.findByRole("region", { name: "Saved visualizations" });
    await user.click(within(saved).getByRole("button", { name: /Open/ }));
    const figure = await within(saved).findByRole("figure", { name: "Regional revenue" });
    await user.click(within(figure).getByRole("button", { name: "Save changes" }));
    const dialog = await screen.findByRole("dialog", { name: "Save changes" });
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(body(fetchImpl, "PATCH", `/visualizations/${SAVED_ID}`)).toMatchObject({ chart_type: "bar", hidden_series: [], filters: [] }));

    await user.click(within(saved).getByRole("button", { name: "Delete Regional revenue" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Delete saved visualization?" });
    await user.click(within(confirm).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(fetchImpl.mock.calls.some(([url, init]) => String(url).endsWith(`/visualizations/${SAVED_ID}`) && init?.method === "DELETE")).toBe(true));
  });

  it("says when a saved visualization's result is withheld", async () => {
    const summary = { visualization_id: SAVED_ID, execution_id: EXECUTION_ID, answer_id: null, chart_type: "bar", title: "Regional revenue", created_at: "2026-11-27T10:03:00Z", updated_at: "2026-11-27T10:03:00Z" };
    const { user } = setup({
      [LIST]: () => jsonResponse(makeSavedList([summary as never])),
      [SAVED]: () => jsonResponse(makeSavedView({ delivery: "withheld", config: null, delivery_message: "Your data permissions changed." })),
    });
    const saved = await screen.findByRole("region", { name: "Saved visualizations" });
    await user.click(within(saved).getByRole("button", { name: /Open/ }));
    expect(await within(saved).findByText("Your data permissions changed.")).toBeInTheDocument();
  });

  it("drills down into a new question that must be generated and approved again", async () => {
    const fetchImpl = routeFetch({
      [`GET /api/v1/ai/sql/executions/${EXECUTION_ID}`]: () => jsonResponse(makeRegionResult()),
      [GENERATE]: () => jsonResponse(makeVisualizationSet()),
      [LIST]: () => jsonResponse(makeSavedList()),
      [OPTIONS]: () => jsonResponse(makeDrillOptions()),
      [DRILL]: () => jsonResponse(makeDrillView(), 201),
      "GET /api/v1/ai/understand/options": () => jsonResponse(makeOptions()),
      "POST /api/v1/ai/sql/generate": () => jsonResponse(makeGeneration()),
    });
    renderRoute(`/admin/sql-executions/${EXECUTION_ID}`, fetchImpl, driller);
    const user = userEvent.setup();
    const figure = await screen.findByRole("figure", { name: "Revenue by region" }, { timeout: 3000 });
    await user.click(within(figure).getByRole("button", { name: /Drill down into a region/ }));
    const dialog = await screen.findByRole("dialog", { name: "Drill down" });
    expect(await within(dialog).findByText("Show revenue for region Kerala")).toBeInTheDocument();
    await user.selectOptions(within(dialog).getByRole("combobox", { name: /Break down by/ }), "sales.products.category");
    await user.click(within(dialog).getByRole("button", { name: "Create follow-up question" }));
    expect(body(fetchImpl, "POST", "/visualizations/drilldown")).toEqual({
      execution_id: EXECUTION_ID,
      column: "region",
      value: "Kerala",
      breakdown: "sales.products.category",
    });

    const card = await screen.findByRole("region", { name: "Follow-up from a chart" }, { timeout: 3000 });
    expect(within(card).getByText("Show revenue by category for region Kerala")).toBeInTheDocument();
    await user.click(within(card).getByRole("button", { name: "Generate SQL" }));
    await waitFor(() => expect(body(fetchImpl, "POST", "/ai/sql/generate")).toMatchObject({ intent_id: DRILL_INTENT_ID }));
  });

  it("exports the recommended chart by execution id and chart type, never rows", async () => {
    const exporter = makeCurrentUser({ permissions: ["ai.sql.execute", "ai.visualization.use", "ai.sql.result.export"] });
    const { fetchImpl, user } = setup(
      {
        "GET /api/v1/exports/options": () => jsonResponse(makeExportOptions()),
        "POST /api/v1/exports": () => jsonResponse(makeExportJob({ status: "failed", downloadable: false, error: { code: "X", message: "Generation failed." } }), 201),
      },
      { ...makeRegionResult(), can_export: true },
      exporter,
    );
    const figure = await within(await panel()).findByRole("figure", { name: "Revenue by region" });
    await user.click(within(figure).getByRole("button", { name: /^Export/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Chart as PNG image" }));
    await waitFor(() => expect(body(fetchImpl, "POST", "/api/v1/exports")).toEqual({
      source_type: "visualization",
      format: "png",
      execution_id: EXECUTION_ID,
      chart_type: "bar",
    }));
    expect(await within(figure).findByText("Generation failed.")).toBeInTheDocument();
  });
});
