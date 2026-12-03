import { ArrowLeft } from "lucide-react";
import { Link, Navigate, useParams } from "react-router";

import { Alert } from "@/components/ui/Alert";
import { PageHeader } from "@/components/ui/Layout";
import { Spinner } from "@/components/ui/Spinner";
import { ActiveBadge, Card, HistoryList, SystemTag } from "@/features/rbac/components";
import { usePermission } from "@/features/rbac/hooks";
import { ADMINISTRATOR_ONLY } from "@/features/rbac/keys";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { ApiError } from "@/services/apiClient";
import { errorMessage } from "@/utils/errors";

/** One built-in permission: what it lets people do, which roles have it, and its history. Read-only. */
export function PermissionDetailPage() {
  const { permissionId = "" } = useParams();
  const isNew = permissionId === "new";
  const detail = usePermission(permissionId, !isNew && permissionId !== "");
  useDocumentTitle(detail.data?.name ?? "Permission");

  if (isNew || permissionId === "") return <Navigate to="/admin/permissions" replace />;

  const back = (
    <Link to="/admin/permissions" className="inline-flex items-center gap-1.5 rounded-xs text-sm text-fg-muted hover:text-fg">
      <ArrowLeft aria-hidden="true" className="h-4 w-4" /> All permissions
    </Link>
  );

  if (detail.isPending) return <Spinner label="Loading permission" />;
  if (detail.isError) {
    const missing = detail.error instanceof ApiError && detail.error.status === 404;
    return (
      <div className="space-y-4">
        {back}
        <Alert tone="error">{missing ? "This permission does not exist or was removed." : errorMessage(detail.error)}</Alert>
      </div>
    );
  }
  const permission = detail.data;
  const adminOnly = permission.administrator_only ?? ADMINISTRATOR_ONLY.has(permission.key);

  return (
    <div className="space-y-section">
      <PageHeader
        eyebrow={back}
        title={permission.name}
        description={permission.description ?? undefined}
        meta={
          <>
            <ActiveBadge active={permission.is_active} />
            {permission.is_system && <SystemTag />}
          </>
        }
      />
      <div className="grid gap-section lg:grid-cols-3">
        <div className="min-w-0 space-y-section lg:col-span-2">
          <Card title="About this permission">
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-fg-muted">Use case</dt>
                <dd className="text-fg">{permission.group || "Other access"}</dd>
              </div>
              <div>
                <dt className="text-fg-muted">Who can have it</dt>
                <dd className="text-fg">{adminOnly ? "Only the built-in Administrator role" : "Any role, or a user directly"}</dd>
              </div>
            </dl>
            <p className="mt-4 text-xs text-fg-muted">
              Permissions are provided by OpsPilot and cannot be changed. Each one looks after the data it needs on its own. To give
              someone this permission, add it to one of their roles.
            </p>
          </Card>
        </div>
        <div className="min-w-0 space-y-section">
          <Card title="Roles" description={permission.roles.length ? undefined : "No role has this permission."}>
            {permission.roles.length > 0 && (
              <ul className="space-y-1 text-sm" aria-label="Roles with this permission">
                {permission.roles.map((role) => (
                  <li key={role.id}>
                    <Link to={`/admin/roles/${role.id}`} className="font-medium text-fg hover:underline">
                      {role.name}
                    </Link>
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-3 text-xs text-fg-muted">Granted directly to {permission.user_count === 1 ? "1 user" : `${permission.user_count} users`}.</p>
          </Card>
          <Card title="History">
            <HistoryList events={permission.history} label="Permission history" />
          </Card>
        </div>
      </div>
    </div>
  );
}
