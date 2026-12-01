import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ExportMenu, type ExportChoice } from "@/features/exports/ExportMenu";
import { EXPORT_ID, makeExportJob, makeExportOptions } from "@/test/exportFixtures";
import { errorResponse, jsonResponse, makeCurrentUser, renderWithProviders, routeFetch } from "@/test/utils";

const EXECUTION_ID = "b2b2b2b2-b2b2-4b2b-8b2b-b2b2b2b2b2b2";
const user = makeCurrentUser({ permissions: ["ai.sql.execute", "ai.sql.result.export"] });

const CHOICES: ExportChoice[] = [
  { id: "csv", label: "Result data as CSV", request: { source_type: "query_result", format: "csv", execution_id: EXECUTION_ID } },
  { id: "png", label: "Result as PNG", request: { source_type: "visualization", format: "png", execution_id: EXECUTION_ID } },
  { id: "report", label: "Full report as PDF", request: { source_type: "report", format: "pdf", execution_id: EXECUTION_ID } },
];

function fileResponse(): Response {
  return new Response("region,revenue\r\n", { status: 200, headers: { "Content-Type": "text/csv" } });
}

function render(fetchImpl: typeof fetch, choices: ExportChoice[] = CHOICES) {
  return renderWithProviders(
    <MemoryRouter>
      <ExportMenu choices={choices} />
    </MemoryRouter>,
    fetchImpl,
    user,
  );
}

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

async function choose(name: string) {
  const u = userEvent.setup();
  await u.click(await screen.findByRole("button", { name: /Export/ }));
  await u.click(await screen.findByRole("menuitem", { name }));
  return u;
}

describe("export menu", () => {
  it("offers only the formats the server allows and sends ids only", async () => {
    const fetchImpl = routeFetch({
      "GET /api/v1/exports/options": () =>
        jsonResponse(makeExportOptions({ sources: [{ source_type: "query_result", formats: ["csv"] }, { source_type: "report", formats: ["pdf"] }] })),
      "POST /api/v1/exports": () => jsonResponse(makeExportJob(), 201),
      [`GET /api/v1/exports/${EXPORT_ID}/download`]: () => fileResponse(),
    });
    render(fetchImpl);
    const u = userEvent.setup();
    await u.click(await screen.findByRole("button", { name: /Export/ }));
    const menu = await screen.findByRole("menu");
    expect(within(menu).getByRole("menuitem", { name: "Result data as CSV" })).toBeInTheDocument();
    expect(within(menu).queryByRole("menuitem", { name: "Result as PNG" })).not.toBeInTheDocument();
    await u.click(within(menu).getByRole("menuitem", { name: "Result data as CSV" }));

    await waitFor(() => expect(saved).toEqual(["opspilot-query-result-20261201-0930.csv"]));
    const sent = fetchImpl.mock.calls.find(([, init]) => init?.method === "POST")!;
    expect(JSON.parse(String(sent[1]?.body))).toEqual({ source_type: "query_result", format: "csv", execution_id: EXECUTION_ID });
    expect(await screen.findByText("Export downloaded")).toBeInTheDocument();
  });

  it("is hidden when the user cannot export", async () => {
    const fetchImpl = routeFetch({ "GET /api/v1/exports/options": () => jsonResponse(makeExportOptions({ can_export: false, sources: [] })) });
    render(fetchImpl);
    await waitFor(() => expect(fetchImpl).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: /Export/ })).not.toBeInTheDocument();
  });

  it("follows a background export and downloads it when ready", async () => {
    const states = [makeExportJob({ status: "running", processing_mode: "background", downloadable: false, cancellable: true }), makeExportJob({ processing_mode: "background" })];
    const fetchImpl = routeFetch({
      "GET /api/v1/exports/options": () => jsonResponse(makeExportOptions()),
      "POST /api/v1/exports": () =>
        jsonResponse(makeExportJob({ status: "pending", processing_mode: "background", downloadable: false, cancellable: true, file_name: null }), 202),
      [`GET /api/v1/exports/${EXPORT_ID}`]: () => jsonResponse(states.length > 1 ? states.shift()! : states[0]!),
      [`GET /api/v1/exports/${EXPORT_ID}/download`]: () => fileResponse(),
    });
    render(fetchImpl);
    await choose("Result data as CSV");
    expect(await screen.findByText(/your CSV export/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Export history" })).toHaveAttribute("href", "/admin/exports");
    await waitFor(() => expect(saved).toEqual(["opspilot-query-result-20261201-0930.csv"]), { timeout: 4000 });
  });

  it("cancels a queued export", async () => {
    const queued = makeExportJob({ status: "pending", processing_mode: "background", downloadable: false, cancellable: true, file_name: null });
    const fetchImpl = routeFetch({
      "GET /api/v1/exports/options": () => jsonResponse(makeExportOptions()),
      "POST /api/v1/exports": () => jsonResponse(queued, 202),
      [`GET /api/v1/exports/${EXPORT_ID}`]: () => jsonResponse(queued),
      [`POST /api/v1/exports/${EXPORT_ID}/cancel`]: () => jsonResponse({ ...queued, status: "cancelled", cancellable: false }),
    });
    render(fetchImpl);
    const u = await choose("Full report as PDF");
    await u.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("The export was cancelled.")).toBeInTheDocument();
    expect(saved).toEqual([]);
  });

  it("explains permission denials and failed generation", async () => {
    let attempt = 0;
    const fetchImpl = routeFetch({
      "GET /api/v1/exports/options": () => jsonResponse(makeExportOptions()),
      "POST /api/v1/exports": () =>
        ++attempt === 1
          ? errorResponse(403, "EXPORT_DATA_NOT_PERMITTED", "Your data permissions do not allow exporting this result.")
          : jsonResponse(makeExportJob({ status: "failed", downloadable: false, file_name: null, error: { code: "EXPORT_FILE_TOO_LARGE", message: "The file would be larger than allowed." } }), 201),
      [`GET /api/v1/exports/${EXPORT_ID}`]: () =>
        jsonResponse(makeExportJob({ status: "failed", downloadable: false, file_name: null, error: { code: "EXPORT_FILE_TOO_LARGE", message: "The file would be larger than allowed." } })),
    });
    render(fetchImpl);
    const u = await choose("Result data as CSV");
    expect(await screen.findByText("Your data permissions do not allow exporting this result.")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: /Export/ }));
    await u.click(await screen.findByRole("menuitem", { name: "Result data as CSV" }));
    expect(await screen.findByText("The file would be larger than allowed.")).toBeInTheDocument();
    expect(saved).toEqual([]);
  });
});
