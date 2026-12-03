import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { makePermission, makePermissionDetail, page, PERMISSION_ID } from "@/test/rbacFixtures";
import { jsonResponse, makeAdmin, renderRoute, routeFetch } from "@/test/utils";

const admin = makeAdmin();
const chat = makePermission({
  id: PERMISSION_ID,
  key: "chat",
  name: "Chat",
  description: "Ask questions in chat.",
  resource_type: "system",
  action: "chat",
  is_system: true,
  group: "Use OpsPilot",
  role_count: 2,
});
const manage = makePermission({
  id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
  key: "administration.manage",
  name: "Manage administration",
  resource_type: "system",
  action: "administration.manage",
  is_system: true,
  group: "Administration",
  administrator_only: true,
  role_count: 1,
});

describe("PermissionsPage", () => {
  it("lists the built-in permissions by use case and offers no way to create or edit them", async () => {
    const fetchImpl = routeFetch({ "GET /api/v1/permissions": () => jsonResponse(page([manage, chat])) });
    renderRoute("/admin/permissions", fetchImpl, admin);

    const use = await screen.findByRole("list", { name: "Use OpsPilot permissions" });
    expect(within(use).getByRole("link", { name: "Chat" })).toBeInTheDocument();
    expect(within(use).getByText("In 2 roles")).toBeInTheDocument();
    const administration = screen.getByRole("list", { name: "Administration permissions" });
    expect(within(administration).getByText("Administrator role only")).toBeInTheDocument();
    // Use OpsPilot comes before Administration.
    expect(use.compareDocumentPosition(administration) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    expect(screen.queryByRole("link", { name: /create permission/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delete|deactivate|edit/i })).not.toBeInTheDocument();
    const urls = fetchImpl.mock.calls.map(([url]) => String(url));
    expect(urls.some((url) => url.includes("resource_type=system"))).toBe(true);
  });

  it("shows a permission read-only, with its roles", async () => {
    const fetchImpl = routeFetch({
      [`GET /api/v1/permissions/${PERMISSION_ID}`]: () =>
        jsonResponse(makePermissionDetail({ ...chat, roles: [{ id: "r1", key: "analyst", name: "Analyst", is_system: false, is_active: true }] })),
    });
    renderRoute(`/admin/permissions/${PERMISSION_ID}`, fetchImpl, admin);

    expect(await screen.findByRole("heading", { name: "Chat" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Analyst" })).toBeInTheDocument();
    expect(screen.getByText(/cannot be changed/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /save/i })).not.toBeInTheDocument();
  });

  it("sends the old create page back to the list", async () => {
    const fetchImpl = routeFetch({ "GET /api/v1/permissions": () => jsonResponse(page([chat])) });
    const { router } = renderRoute("/admin/permissions/new", fetchImpl, admin);
    await waitFor(() => expect(router.state.location.pathname).toBe("/admin/permissions"));
  });
});
