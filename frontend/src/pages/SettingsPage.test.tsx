import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { makeInstallationSettings, makeSection } from "@/test/adminFixtures";
import { makeExportConfig } from "@/test/exportFixtures";
import { errorResponse, jsonResponse, makeAdmin, makeCurrentUser, renderRoute, routeFetch } from "@/test/utils";

type Handler = (init: RequestInit | undefined, url: string) => Response | Promise<Response>;

const reader = makeCurrentUser({ permissions: ["settings:read"] });

function api(overrides: Record<string, Handler> = {}, settings = makeInstallationSettings()) {
  return routeFetch({
    "GET /api/v1/admin/settings": () => jsonResponse(settings),
    ...overrides,
  });
}

function body(fetchImpl: ReturnType<typeof api>, method: string, path: string): unknown {
  const call = fetchImpl.mock.calls.find(([input, init]) => (init?.method ?? "GET") === method && String(input).includes(path));
  return call ? JSON.parse(String(call[1]?.body)) : undefined;
}

describe("installation settings", () => {
  it("shows every section with where each value comes from", async () => {
    renderRoute("/admin/settings?tab=query_limits", api(), makeAdmin());
    const form = await screen.findByRole("form", { name: "Query and execution limits settings" });
    expect(within(form).getByLabelText("Most rows per execution")).toHaveValue(500);
    expect(within(form).getByText("Customized")).toBeInTheDocument();
    expect(within(form).getByText("Without the setting: 1000")).toBeInTheDocument();
    expect(within(form).getAllByText(/settings can only tighten it/).length).toBeGreaterThan(0);
    const tabs = screen.getByRole("tablist", { name: "Settings sections" });
    for (const name of ["General", "AI provider", "Query limits", "Retention", "Security", "Exports", "Connectors"]) {
      expect(within(tabs).getByRole("tab", { name })).toBeInTheDocument();
    }
  });

  it("validates, then saves only the changed values", async () => {
    const fetchImpl = api({
      "POST /api/v1/admin/settings/query_limits/validate": () =>
        jsonResponse({ valid: true, problems: [], changes: [{ field: "exec_max_rows", old: 500, new: 400 }] }),
      "PUT /api/v1/admin/settings/query_limits": () => jsonResponse(makeSection({ name: "query_limits", title: "Query and execution limits" })),
    });
    renderRoute("/admin/settings?tab=query_limits", fetchImpl, makeAdmin());
    const u = userEvent.setup();
    const form = await screen.findByRole("form", { name: "Query and execution limits settings" });
    const save = within(form).getByRole("button", { name: "Save changes" });
    expect(save).toBeDisabled();

    const rows = within(form).getByLabelText("Most rows per execution");
    await u.clear(rows);
    await u.type(rows, "400");
    await u.click(within(form).getByRole("button", { name: "Validate" }));
    expect(await within(form).findByText(/Saving would change: exec max rows/)).toBeInTheDocument();
    expect(body(fetchImpl, "POST", "/validate")).toEqual({ values: { exec_max_rows: 400 } });

    await u.click(save);
    await waitFor(() => expect(body(fetchImpl, "PUT", "/admin/settings/query_limits")).toEqual({ values: { exec_max_rows: 400 } }));
  });

  it("shows the server's field problems when a value would loosen a limit", async () => {
    const fetchImpl = api({
      "PUT /api/v1/admin/settings/query_limits": () =>
        jsonResponse(
          {
            success: false,
            error: {
              code: "SETTINGS_INVALID",
              message: "The settings are not valid.",
              details: [{ field: "exec_max_rows", message: "At most 1000: settings can only tighten the environment limit." }],
              request_id: "r",
            },
          },
          422,
        ),
    });
    renderRoute("/admin/settings?tab=query_limits", fetchImpl, makeAdmin());
    const u = userEvent.setup();
    const form = await screen.findByRole("form", { name: "Query and execution limits settings" });
    const rows = within(form).getByLabelText("Most rows per execution");
    await u.clear(rows);
    await u.type(rows, "900");
    await u.click(within(form).getByRole("button", { name: "Save changes" }));
    expect(await within(form).findByText(/At most 1000/)).toBeInTheDocument();
  });

  it("resets an override so the environment value applies again", async () => {
    const fetchImpl = api({
      "PUT /api/v1/admin/settings/query_limits": () => jsonResponse(makeSection({ name: "query_limits", title: "Query and execution limits" })),
    });
    renderRoute("/admin/settings?tab=query_limits", fetchImpl, makeAdmin());
    const form = await screen.findByRole("form", { name: "Query and execution limits settings" });
    await userEvent.setup().click(within(form).getByRole("button", { name: /Reset most rows per execution/ }));
    await waitFor(() => expect(body(fetchImpl, "PUT", "/admin/settings/query_limits")).toEqual({ values: { exec_max_rows: null } }));
  });

  it("is read only without the manage permission", async () => {
    renderRoute("/admin/settings?tab=query_limits", api({}, makeInstallationSettings({ can_manage: false })), reader);
    const form = await screen.findByRole("form", { name: "Query and execution limits settings" });
    expect(within(form).getByLabelText("Most rows per execution")).toBeDisabled();
    expect(within(form).queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    expect(screen.getByText("Read only")).toBeInTheDocument();
  });

  it("stores API keys write-only and tests unsaved AI settings", async () => {
    const fetchImpl = api({
      "PUT /api/v1/admin/settings/ai/credentials/openai_compatible": () => new Response(null, { status: 204 }),
      "POST /api/v1/admin/settings/ai/test": () =>
        jsonResponse({
          status: "passed",
          provider: "nvidia",
          model: "meta/llama-next",
          message: "The provider answered.",
          latency_ms: 120,
          attempts: 1,
          finish_reason: "stop",
          usage_available: false,
          input_tokens: null,
          output_tokens: null,
          total_tokens: null,
          request_id: "req-ai",
          error_category: null,
          error_code: null,
          response_preview: "OK",
          tested_at: "2026-12-01T09:30:00Z",
        }),
    });
    renderRoute("/admin/settings?tab=ai", fetchImpl, makeAdmin());
    const u = userEvent.setup();

    const credential = await screen.findByRole("group", { name: "OpenAI-compatible API key" });
    await u.type(within(credential).getByLabelText("New API key"), "sk-new-key-123456");
    await u.click(within(credential).getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(body(fetchImpl, "PUT", "/credentials/openai_compatible")).toEqual({ api_key: "sk-new-key-123456" }));
    await waitFor(() => expect(within(credential).getByLabelText("New API key")).toHaveValue(""));

    const form = screen.getByRole("form", { name: "AI provider settings" });
    const model = within(form).getByLabelText("NVIDIA model");
    await u.clear(model);
    await u.type(model, "meta/llama-next");
    await u.click(within(form).getByRole("button", { name: "Test these values" }));
    expect(await screen.findByText("Test passed")).toBeInTheDocument();
    expect(screen.getByText("Not reported by the provider")).toBeInTheDocument();
    expect(body(fetchImpl, "POST", "/ai/test")).toEqual({ values: { nvidia_model: "meta/llama-next" } });
  });

  it("offers conversation retention and summarizes connectors", async () => {
    renderRoute("/admin/settings?tab=retention", api(), makeAdmin());
    expect(await screen.findByLabelText(/Conversation retention/)).toBeInTheDocument();
    expect(screen.queryByText(/not applicable/)).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("tab", { name: "Connectors" }));
    expect(await screen.findByText("2 (1 active, 1 inactive)")).toBeInTheDocument();
  });

  it("holds the export limits and retention (moved from Export history)", async () => {
    const fetchImpl = api({
      "GET /api/v1/exports/config": () => jsonResponse(makeExportConfig()),
      "PUT /api/v1/exports/config": (init) => {
        const sent = JSON.parse(String(init?.body));
        return jsonResponse(makeExportConfig({ values: sent, customized: true }));
      },
      "POST /api/v1/exports/cleanup": () => jsonResponse({ expired: 2, files_deleted: 2, failed_interrupted: 0 }),
    });
    renderRoute("/admin/settings?tab=exports", fetchImpl, makeAdmin());
    const u = userEvent.setup();
    const form = await screen.findByRole("form", { name: "Export settings" });
    await u.click(within(form).getByLabelText("PNG image"));
    const retention = within(form).getByLabelText(/Keep files for/);
    await u.clear(retention);
    await u.type(retention, "48");
    await u.click(within(form).getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(body(fetchImpl, "PUT", "/exports/config")).toMatchObject({ enabled_formats: ["csv", "xlsx", "pdf"], retention_hours: 48 }));
    expect(await screen.findByText("Customized")).toBeInTheDocument();

    await u.click(within(await screen.findByRole("form", { name: "Export settings" })).getByRole("button", { name: /Clean up/ }));
    expect(await screen.findByText(/2 expired, 2 files deleted/)).toBeInTheDocument();
  });

  it("is not reachable without settings:read", async () => {
    renderRoute("/admin/settings", api(), makeCurrentUser({ permissions: ["usage.read"] }));
    expect(await screen.findByRole("heading", { name: "Not available" })).toBeInTheDocument();
  });

  it("reports a load failure", async () => {
    renderRoute("/admin/settings", api({ "GET /api/v1/admin/settings": () => errorResponse(503, "SERVICE_UNAVAILABLE", "The database is unavailable.") }), makeAdmin());
    expect(await screen.findByText("The database is unavailable.")).toBeInTheDocument();
  });
});
