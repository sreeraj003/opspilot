import type { RouteObject } from "react-router";

import {
  AIProviderPage,
  AuditLogPage,
  BusinessTermsPage,
  ChatPage,
  ConnectorDetailPage,
  ConnectorsPage,
  ExportsPage,
  PermissionEditorPage,
  PermissionsPage,
  QuestionPreviewPage,
  RoleDetailPage,
  RolesPage,
  SchemaDetailPage,
  SchemasPage,
  SettingsPage,
  SqlGenerationPage,
  SystemHealthPage,
  QueryExecutionsPage,
  QueryExecutionDetailPage,
  UsagePage,
  UserDetailPage,
  UsersPage,
} from "@/app/lazyPages";
import type { RouteHandle } from "@/app/routeHandle";
import { RouteErrorFallback } from "@/components/ErrorBoundary";
import { RedirectIfAuthenticated, RequireAnyPermission, RequireAuth, RequirePermission } from "@/features/auth/guards";
import { AdminIndexRedirect, AdminLayout } from "@/layouts/AdminLayout";
import { AppLayout } from "@/layouts/AppLayout";
import { AuthLayout } from "@/layouts/AuthLayout";
import { PublicLayout } from "@/layouts/PublicLayout";
import { AccountPage } from "@/pages/AccountPage";
import { ForgotPasswordPage } from "@/pages/ForgotPasswordPage";
import { HomePage } from "@/pages/HomePage";
import { LoginPage } from "@/pages/LoginPage";
import { NotFoundPage } from "@/pages/NotFoundPage";
import { ResetPasswordPage } from "@/pages/ResetPasswordPage";

const crumb = (label: RouteHandle["crumb"], link = true): RouteHandle => ({ crumb: label, link });

/**
 * Route table. Layout routes, from the outside in:
 * - AuthLayout (under RedirectIfAuthenticated): sign-in and forgotten password.
 * - PublicLayout: pages anyone can open (password reset links).
 * - AppLayout (under RequireAuth): the authenticated shell.
 * - AdminLayout: the /admin area; each page adds RequirePermission.
 * To add a page: add a route here (with a ``handle`` crumb) and, if it belongs in
 * the sidebar, an item in app/navigation.ts.
 */
export const routes: RouteObject[] = [
  {
    errorElement: <RouteErrorFallback />,
    children: [
      {
        element: <RedirectIfAuthenticated />,
        children: [
          {
            element: <AuthLayout />,
            children: [
              { path: "/login", element: <LoginPage /> },
              { path: "/forgot-password", element: <ForgotPasswordPage /> },
            ],
          },
        ],
      },
      {
        element: <PublicLayout />,
        // Reachable whether or not someone is signed in (the link may be opened in any browser).
        children: [{ path: "/reset-password", element: <ResetPasswordPage /> }],
      },
      {
        element: <RequireAuth />,
        children: [
          {
            path: "/",
            element: <AppLayout />,
            children: [
              { index: true, element: <HomePage />, handle: crumb("Home") },
              { path: "account", element: <AccountPage />, handle: crumb("Your account") },
              {
                path: "chat",
                element: <RequirePermission permission="ai.chat.use" />,
                handle: crumb("Conversations"),
                children: [
                  { index: true, element: <ChatPage /> },
                  { path: ":sessionId", element: <ChatPage />, handle: crumb("Conversation") },
                ],
              },
              {
                path: "admin",
                element: <AdminLayout />,
                handle: crumb("Administration", false),
                children: [
                  { index: true, element: <AdminIndexRedirect /> },
                  {
                    path: "users",
                    element: <RequirePermission permission="users:read" />,
                    handle: crumb("Users"),
                    children: [
                      { index: true, element: <UsersPage /> },
                      { path: ":userId", element: <UserDetailPage />, handle: crumb("User details") },
                    ],
                  },
                  {
                    path: "roles",
                    element: <RequirePermission permission="roles:read" />,
                    handle: crumb("Roles"),
                    children: [
                      { index: true, element: <RolesPage /> },
                      { path: ":roleId", element: <RoleDetailPage />, handle: crumb("Role details") },
                    ],
                  },
                  {
                    path: "permissions",
                    element: <RequirePermission permission="permissions:read" />,
                    handle: crumb("Permissions"),
                    children: [
                      { index: true, element: <PermissionsPage /> },
                      {
                        path: ":permissionId",
                        element: <PermissionEditorPage />,
                        handle: crumb((params) => (params.permissionId === "new" ? "New permission" : "Permission details")),
                      },
                    ],
                  },
                  {
                    path: "schemas",
                    element: <RequirePermission permission="schema.read" />,
                    handle: crumb("Schemas"),
                    children: [
                      { index: true, element: <SchemasPage /> },
                      { path: ":schemaId", element: <SchemaDetailPage />, handle: crumb("Schema details") },
                    ],
                  },
                  {
                    path: "connectors",
                    element: <RequirePermission permission="connector.read" />,
                    handle: crumb("Connectors"),
                    children: [
                      { index: true, element: <ConnectorsPage /> },
                      { path: ":connectorId", element: <ConnectorDetailPage />, handle: crumb("Connector details") },
                    ],
                  },
                  {
                    path: "ai",
                    element: <RequireAnyPermission permissions={["ai.provider.read", "ai.provider.test", "ai.usage.read"]} />,
                    handle: crumb("AI provider"),
                    children: [{ index: true, element: <AIProviderPage /> }],
                  },
                  {
                    path: "business-terms",
                    element: <RequirePermission permission="business_term.read" />,
                    handle: crumb("Business terms"),
                    children: [{ index: true, element: <BusinessTermsPage /> }],
                  },
                  {
                    path: "question-preview",
                    element: <RequirePermission permission="ai.question.preview" />,
                    handle: crumb("Question preview"),
                    children: [{ index: true, element: <QuestionPreviewPage /> }],
                  },
                  {
                    path: "sql-generation",
                    element: <RequirePermission permission="ai.sql.generate" />,
                    handle: crumb("SQL generation"),
                    children: [{ index: true, element: <SqlGenerationPage /> }],
                  },
                  {
                    path: "sql-executions",
                    element: <RequirePermission permission="ai.sql.execute" />,
                    handle: crumb("Query executions"),
                    children: [
                      { index: true, element: <QueryExecutionsPage /> },
                      { path: ":executionId", element: <QueryExecutionDetailPage />, handle: crumb("Execution") },
                    ],
                  },
                  {
                    path: "exports",
                    element: <RequireAnyPermission permissions={["ai.sql.result.export", "settings:read"]} />,
                    handle: crumb("Export history"),
                    children: [{ index: true, element: <ExportsPage /> }],
                  },
                  {
                    path: "settings",
                    element: <RequirePermission permission="settings:read" />,
                    handle: crumb("Installation settings"),
                    children: [{ index: true, element: <SettingsPage /> }],
                  },
                  {
                    path: "audit",
                    element: <RequirePermission permission="audit.read" />,
                    handle: crumb("Audit log"),
                    children: [{ index: true, element: <AuditLogPage /> }],
                  },
                  {
                    path: "usage",
                    element: <RequirePermission permission="usage.read" />,
                    handle: crumb("Usage"),
                    children: [{ index: true, element: <UsagePage /> }],
                  },
                  {
                    path: "health",
                    element: <RequirePermission permission="usage.read" />,
                    handle: crumb("System health"),
                    children: [{ index: true, element: <SystemHealthPage /> }],
                  },
                ],
              },
              { path: "*", element: <NotFoundPage />, handle: crumb("Page not found") },
            ],
          },
        ],
      },
    ],
  },
];
