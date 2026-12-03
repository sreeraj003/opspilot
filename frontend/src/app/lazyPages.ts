import { lazy } from "react";

// Administration pages load on demand (AppLayout's <Suspense> shows a loading state), keeping the
// first download small for people who never open them.
export const UsersPage = lazy(() => import("@/pages/UsersPage").then((m) => ({ default: m.UsersPage })));
export const UserDetailPage = lazy(() => import("@/pages/UserDetailPage").then((m) => ({ default: m.UserDetailPage })));
export const RolesPage = lazy(() => import("@/pages/RolesPage").then((m) => ({ default: m.RolesPage })));
export const RoleDetailPage = lazy(() => import("@/pages/RoleDetailPage").then((m) => ({ default: m.RoleDetailPage })));
export const PermissionsPage = lazy(() => import("@/pages/PermissionsPage").then((m) => ({ default: m.PermissionsPage })));
export const SchemasPage = lazy(() => import("@/pages/SchemasPage").then((m) => ({ default: m.SchemasPage })));
export const SchemaDetailPage = lazy(() => import("@/pages/SchemaDetailPage").then((m) => ({ default: m.SchemaDetailPage })));
export const PermissionDetailPage = lazy(() => import("@/pages/PermissionDetailPage").then((m) => ({ default: m.PermissionDetailPage })));
export const ConnectorsPage = lazy(() => import("@/pages/ConnectorsPage").then((m) => ({ default: m.ConnectorsPage })));
export const ConnectorDetailPage = lazy(() => import("@/pages/ConnectorDetailPage").then((m) => ({ default: m.ConnectorDetailPage })));
export const AIProviderPage = lazy(() => import("@/pages/AIProviderPage").then((m) => ({ default: m.AIProviderPage })));
export const BusinessTermsPage = lazy(() => import("@/pages/BusinessTermsPage").then((m) => ({ default: m.BusinessTermsPage })));
export const QuestionPreviewPage = lazy(() => import("@/pages/QuestionPreviewPage").then((m) => ({ default: m.QuestionPreviewPage })));
export const SqlGenerationPage = lazy(() => import("@/pages/SqlGenerationPage").then((m) => ({ default: m.SqlGenerationPage })));
export const QueryExecutionsPage = lazy(() => import("@/pages/QueryExecutionsPage").then((m) => ({ default: m.QueryExecutionsPage })));
export const QueryExecutionDetailPage = lazy(() =>
  import("@/pages/QueryExecutionDetailPage").then((m) => ({ default: m.QueryExecutionDetailPage })),
);
export const ExportsPage = lazy(() => import("@/pages/ExportsPage").then((m) => ({ default: m.ExportsPage })));
export const SettingsPage = lazy(() => import("@/pages/SettingsPage").then((m) => ({ default: m.SettingsPage })));
export const AuditLogPage = lazy(() => import("@/pages/AuditLogPage").then((m) => ({ default: m.AuditLogPage })));
export const UsagePage = lazy(() => import("@/pages/UsagePage").then((m) => ({ default: m.UsagePage })));
export const SystemHealthPage = lazy(() => import("@/pages/SystemHealthPage").then((m) => ({ default: m.SystemHealthPage })));
export const ChatPage = lazy(() => import("@/pages/ChatPage").then((m) => ({ default: m.ChatPage })));
