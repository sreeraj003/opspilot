import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EXPORT_ID, makeExportConfig, makeExportJob, makeExportOptions, makeExportPage } from "@/test/exportFixtures";
import { errorResponse, jsonResponse, makeAdmin, makeCurrentUser, renderRoute, routeFetch } from "@/test/utils";

const exporter = makeCurrentUser({ permissions: ["ai.sql.execute", "ai.sql.result.export"] });
const viewer = makeCurrentUser({ permissions: ["ai.sql.execute"] });

const OTHER_ID = "f2f2f2f2-f2f2-4f2f-8f2f-f2f2f2f2f2f2";
const QUEUED_ID = "c3c3c3c3-c3c3-4c3c-8c3c-c3c3c3c3c3c3";
const HISTORY = makeExportPage([
  makeExportJob(),
  makeExportJob({ export_id: OTHER_ID, status: "revoked", downloadable: false, file_name: "opspilot-report-20261130-1000.pdf", format: "pdf", source_type: "report" }),
  makeExportJob({ export_id: QUEUED_ID, status: "pending", processing_mode: "background", downloadable: false, cancellable: true, file_name: null, format: "xlsx" }),
]);

let saved: string[];

beforeEach(() => {
  saved = [];
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:test"), revokeObjectURL: vi.fn() }));
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(this.download);
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function api(overrides: Record<string, (init: RequestInit | undefined, url: string) => Response | Promise<Response>> = {}) {
  return routeFetch({
    "GET /api/v1/exports/options": () => jsonResponse(makeExportOptions()),
    "GET /api/v1/exports": () => jsonResponse(HISTORY),
    ...overrides,
  });
}

describe("export history", () => {
  it("lists own exports with their states and downloads ready files", async () => {
    const fetchImpl = api({ [`GET /api/v1/exports/${EXPORT_ID}/download`]: () => new Response("a,b\r\n", { status: 200 }) });
    renderRoute("/admin/exports", fetchImpl, exporter);
    const table = await screen.findByRole("table");
    expect(within(table).getByText("Ready")).toBeInTheDocument();
    expect(within(table).getByText("Access revoked")).toBeInTheDocument();
    expect(within(table).getByText(/permissions changed after it was generated/)).toBeInTheDocument();
    expect(within(table).getByText("Queued")).toBeInTheDocument();
    // Only the ready export can be downloaded; only the queued one can be cancelled.
    const downloads = within(table).getAllByRole("button", { name: /^Download/ });
    expect(downloads).toHaveLength(1);
    expect(within(table).getAllByRole("button", { name: /Cancel/ })).toHaveLength(1);

    await userEvent.setup().click(downloads[0]!);
    await waitFor(() => expect(saved).toEqual(["opspilot-query-result-20261201-0930.csv"]));
    // No settings for people without settings permissions.
    expect(screen.queryByRole("form", { name: "Export settings" })).not.toBeInTheDocument();
  });

  it("filters by status and format and shows an expired download clearly", async () => {
    const fetchImpl = api({
      [`GET /api/v1/exports/${EXPORT_ID}/download`]: () => errorResponse(410, "EXPORT_EXPIRED", "This export has expired. Create a new one."),
    });
    renderRoute("/admin/exports", fetchImpl, exporter);
    const u = userEvent.setup();
    const table = await screen.findByRole("table");
    await u.click(within(table).getByRole("button", { name: /^Download/ }));
    expect(await screen.findByText("This export has expired. Create a new one.")).toBeInTheDocument();

    await u.selectOptions(screen.getByLabelText("Filter by status"), "completed");
    await u.selectOptions(screen.getByLabelText("Filter by format"), "pdf");
    await waitFor(() => {
      const urls = fetchImpl.mock.calls.map(([input]) => String(input)).filter((url) => url.includes("/api/v1/exports?"));
      expect(urls.at(-1)).toContain("status=completed");
      expect(urls.at(-1)).toContain("format=pdf");
    });
  });

  it("is not reachable without the export or settings permission", async () => {
    renderRoute("/admin/exports", api(), viewer);
    expect(await screen.findByRole("heading", { name: "Not available" })).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("lets administrators change limits and retention", async () => {
    const fetchImpl = api({
      "GET /api/v1/exports/config": () => jsonResponse(makeExportConfig()),
      "PUT /api/v1/exports/config": (init) => {
        const body = JSON.parse(String(init?.body));
        return jsonResponse(makeExportConfig({ values: body, customized: true }));
      },
      "POST /api/v1/exports/cleanup": () => jsonResponse({ expired: 2, files_deleted: 2, failed_interrupted: 0 }),
    });
    renderRoute("/admin/exports", fetchImpl, makeAdmin());
    const u = userEvent.setup();
    const form = await screen.findByRole("form", { name: "Export settings" });
    await u.click(within(form).getByLabelText("PNG image"));
    const retention = within(form).getByLabelText(/Keep files for/);
    await u.clear(retention);
    await u.type(retention, "48");
    await u.click(within(form).getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fetchImpl.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(true));
    const sent = fetchImpl.mock.calls.find(([, init]) => init?.method === "PUT")!;
    expect(JSON.parse(String(sent[1]?.body))).toMatchObject({ enabled_formats: ["csv", "xlsx", "pdf"], retention_hours: 48 });
    expect(await screen.findByText("Customized")).toBeInTheDocument();

    await u.click(within(await screen.findByRole("form", { name: "Export settings" })).getByRole("button", { name: /Clean up/ }));
    expect(await screen.findByText(/2 expired, 2 files deleted/)).toBeInTheDocument();
  });
});
