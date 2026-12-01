import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { makeConnectorHealth, makeSystemHealth, makeTimeseries, makeUsageSummary } from "@/test/adminFixtures";
import { errorResponse, jsonResponse, makeAdmin, makeCurrentUser, renderRoute, routeFetch } from "@/test/utils";

type Handler = (init: RequestInit | undefined, url: string) => Response | Promise<Response>;

const viewer = makeCurrentUser({ permissions: ["usage.read"] });

function api(overrides: Record<string, Handler> = {}) {
  return routeFetch({
    "GET /api/v1/admin/usage/summary": () => jsonResponse(makeUsageSummary()),
    "GET /api/v1/admin/usage/timeseries": (_init, url) => {
      const metric = new URL(url).searchParams.get("metric");
      return jsonResponse(makeTimeseries({ metric: metric as never }));
    },
    "GET /api/v1/admin/usage/connectors": () => jsonResponse(makeConnectorHealth()),
    "GET /api/v1/admin/usage/health": () => jsonResponse(makeSystemHealth()),
    ...overrides,
  });
}

function stat(label: string): string {
  return within(screen.getByRole("group", { name: label })).getByTestId("stat-value").textContent ?? "";
}

describe("usage overview", () => {
  it("shows recorded totals, rates and reported tokens", async () => {
    renderRoute("/admin/usage", api(), viewer);
    await screen.findByRole("group", { name: "Active users" });
    expect(stat("Active users")).toBe("3");
    expect(stat("AI requests")).toBe("3");
    expect(stat("AI success rate")).toBe("66.7%");
    expect(stat("Average AI latency")).toBe("200 ms");
    expect(stat("Total tokens")).toBe("15");
    expect(screen.getByText("Reported for 1 of 3 requests")).toBeInTheDocument();
    expect(stat("Cost")).toBe("Not available");
    expect(stat("Connector failure rate")).toBe("25%");
    // A model whose provider reported no tokens says so rather than showing 0.
    expect(within(screen.getByRole("table", { name: "AI requests by model" })).getByText("Not reported")).toBeInTheDocument();
  });

  it("distinguishes missing data from zero", async () => {
    const empty = makeUsageSummary();
    empty.ai = { ...empty.ai, requests: 2, requests_with_usage: 0, token_usage_available: false, input_tokens: null, output_tokens: null, total_tokens: null };
    empty.queries = { ...empty.queries, executions: 0, success_rate: null, avg_duration_ms: null };
    renderRoute("/admin/usage", api({ "GET /api/v1/admin/usage/summary": () => jsonResponse(empty) }), viewer);
    await screen.findByRole("group", { name: "Total tokens" });
    expect(stat("Total tokens")).toBe("Not reported");
    expect(screen.getByText("The provider reported no token counts")).toBeInTheDocument();
    expect(stat("Query success rate")).toBe("No finished executions");
  });

  it("draws time series and changes metric and range", async () => {
    const fetchImpl = api();
    renderRoute("/admin/usage", fetchImpl, viewer);
    const u = userEvent.setup();
    expect(await screen.findByRole("figure", { name: "AI requests" })).toBeInTheDocument();
    expect(await screen.findByRole("figure", { name: "Query executions" })).toBeInTheDocument();
    await u.selectOptions(within(screen.getByRole("figure", { name: "AI requests" })).getByLabelText("Metric"), "ai_latency_avg");
    expect(await screen.findByRole("figure", { name: "Average AI latency" })).toBeInTheDocument();
    await u.selectOptions(screen.getByLabelText("Date range"), "24h");
    await waitFor(() => {
      const urls = fetchImpl.mock.calls.map(([input]) => String(input)).filter((url) => url.includes("/usage/timeseries?"));
      expect(urls.some((url) => url.includes("metric=ai_latency_avg") && url.includes("interval=hour"))).toBe(true);
    });
  });

  it("lists connector health", async () => {
    renderRoute("/admin/usage", api(), viewer);
    const table = await screen.findByRole("table", { name: "Connector health" });
    expect(within(table).getByRole("link", { name: "Sales API" })).toBeInTheDocument();
    expect(within(table).getByText("Failed (Timeout)")).toBeInTheDocument();
    expect(within(table).getByText("66.7%")).toBeInTheDocument();
  });

  it("reports a failed load", async () => {
    renderRoute("/admin/usage", api({ "GET /api/v1/admin/usage/summary": () => errorResponse(422, "INVALID_DATE_RANGE", "The date range is too long.") }), viewer);
    expect(await screen.findByText("The date range is too long.")).toBeInTheDocument();
  });

  it("is hidden and unreachable without usage.read", async () => {
    renderRoute("/admin/usage", api(), makeCurrentUser({ permissions: ["audit.read"] }));
    expect(await screen.findByRole("heading", { name: "Not available" })).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Usage" })).not.toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "System health" })).not.toBeInTheDocument();
  });
});

describe("system health", () => {
  it("shows components and recent errors", async () => {
    renderRoute("/admin/health", api(), viewer);
    expect(await screen.findByText("Company API connectors")).toBeInTheDocument();
    expect(screen.getByText("Degraded")).toBeInTheDocument();
    const errors = screen.getByRole("list", { name: "Recent errors" });
    expect(within(errors).getByText("Executed")).toBeInTheDocument();
    // The audit log link needs audit.read.
    expect(screen.queryByRole("link", { name: "Open audit log" })).not.toBeInTheDocument();
  });

  it("links to the audit log for auditors", async () => {
    renderRoute("/admin/health", api(), makeAdmin());
    expect(await screen.findByRole("link", { name: "Open audit log" })).toHaveAttribute("href", "/admin/audit");
  });
});
