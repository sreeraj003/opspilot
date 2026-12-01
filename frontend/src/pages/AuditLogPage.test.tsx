import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { RECORD_ID, makeAuditDetail, makeAuditFacets, makeAuditPage, makeAuditRecord, makeRetentionStatus } from "@/test/adminFixtures";
import { jsonResponse, makeAdmin, makeCurrentUser, renderRoute, routeFetch } from "@/test/utils";

type Handler = (init: RequestInit | undefined, url: string) => Response | Promise<Response>;

const auditor = makeCurrentUser({ permissions: ["audit.read"] });

function api(overrides: Record<string, Handler> = {}) {
  return routeFetch({
    "GET /api/v1/admin/audit/facets": () => jsonResponse(makeAuditFacets()),
    "GET /api/v1/admin/audit/records": () =>
      jsonResponse(makeAuditPage([makeAuditRecord(), makeAuditRecord({ id: "authentication:b1b1b1b1-b1b1-4b1b-8b1b-b1b1b1b1b1b1", source: "authentication", source_label: "Sign-in and accounts", action: "login_succeeded", outcome: "success", actor: null, resource_type: null })])),
    [`GET /api/v1/admin/audit/records/${encodeURIComponent(RECORD_ID)}`]: () => jsonResponse(makeAuditDetail()),
    "GET /api/v1/admin/audit/retention": () => jsonResponse(makeRetentionStatus()),
    ...overrides,
  });
}

function lastSearch(fetchImpl: ReturnType<typeof api>): URLSearchParams {
  const urls = fetchImpl.mock.calls.map(([input]) => String(input)).filter((url) => url.includes("/admin/audit/records?"));
  return new URL(urls.at(-1)!).searchParams;
}

describe("audit log", () => {
  it("lists records with actor, action and outcome", async () => {
    const fetchImpl = api();
    renderRoute("/admin/audit", fetchImpl, auditor);
    const table = await screen.findByRole("table");
    expect(within(table).getByText("Executed")).toBeInTheDocument();
    expect(within(table).getByText("Failure")).toBeInTheDocument();
    expect(within(table).getByText("Installation Admin")).toBeInTheDocument();
    expect(within(table).getByText("Login succeeded")).toBeInTheDocument();
    expect(within(table).getByText("System")).toBeInTheDocument();
    // A bounded range is always sent.
    expect(lastSearch(fetchImpl).get("date_from")).toBeTruthy();
    expect(lastSearch(fetchImpl).get("limit")).toBe("25");
  });

  it("filters by area, action, outcome, actor and date range", async () => {
    const fetchImpl = api();
    renderRoute("/admin/audit", fetchImpl, auditor);
    const u = userEvent.setup();
    await screen.findByRole("table");
    expect(screen.getByLabelText("Filter by action")).toBeDisabled();
    await u.selectOptions(screen.getByLabelText("Filter by area"), "connector");
    await u.selectOptions(screen.getByLabelText("Filter by action"), "tested");
    await u.selectOptions(screen.getByLabelText("Filter by outcome"), "denied");
    await u.type(screen.getByLabelText("Filter by actor id"), "00000000-0000-4000-8000-000000000001");
    const before = lastSearch(fetchImpl).get("date_from")!;
    await u.selectOptions(screen.getByLabelText("Date range"), "90d");
    await waitFor(() => {
      const params = lastSearch(fetchImpl);
      expect(params.get("source")).toBe("connector");
      expect(params.get("action")).toBe("tested");
      expect(params.get("outcome")).toBe("denied");
      expect(params.get("actor_user_id")).toBe("00000000-0000-4000-8000-000000000001");
      expect(new Date(params.get("date_from")!).getTime()).toBeLessThan(new Date(before).getTime());
    });
  });

  it("opens a redacted detail view", async () => {
    renderRoute("/admin/audit", api(), auditor);
    const table = await screen.findByRole("table");
    await userEvent.setup().click(within(table).getByRole("button", { name: "View Executed record" }));
    const dialog = await screen.findByRole("dialog", { name: "Audit record" });
    const metadata = await within(dialog).findByLabelText("Record metadata");
    expect(metadata.textContent).toContain("[REDACTED]");
    expect(metadata.textContent).toContain("region = '?'");
  });

  it("says when metadata needs another permission", async () => {
    renderRoute(
      "/admin/audit",
      api({ [`GET /api/v1/admin/audit/records/${encodeURIComponent(RECORD_ID)}`]: () => jsonResponse(makeAuditDetail({ metadata: {}, metadata_restricted: true })) }),
      auditor,
    );
    await userEvent.setup().click(within(await screen.findByRole("table")).getByRole("button", { name: "View Executed record" }));
    expect(await screen.findByText(/needs an additional permission/)).toBeInTheDocument();
  });

  it("offers retention only to people who manage the audit log", async () => {
    renderRoute("/admin/audit", api(), auditor);
    expect(await screen.findByText("90 days")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Remove expired records/ })).not.toBeInTheDocument();
  });

  it("applies retention for administrators", async () => {
    const fetchImpl = api({
      "POST /api/v1/admin/audit/retention/apply": () =>
        jsonResponse({ deleted: { connector_audit_events: 3 }, complete: true, audit_cutoff: "2026-09-02T09:30:00Z", usage_cutoff: null }),
    });
    renderRoute("/admin/audit", fetchImpl, makeAdmin());
    await userEvent.setup().click(await screen.findByRole("button", { name: /Remove expired records/ }));
    expect(await screen.findByText("Removed 3 records.")).toBeInTheDocument();
  });

  it("offers no way to change or delete a record", async () => {
    renderRoute("/admin/audit", api(), auditor);
    const table = await screen.findByRole("table");
    expect(within(table).queryByRole("button", { name: /Delete|Edit/ })).not.toBeInTheDocument();
  });

  it("is hidden and unreachable without audit.read", async () => {
    renderRoute("/admin/audit", api(), makeCurrentUser({ permissions: ["usage.read"] }));
    expect(await screen.findByRole("heading", { name: "Not available" })).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Audit log" })).not.toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Usage" })).toBeInTheDocument();
  });
});
